"""Default provider-to-database handlers for ARES on-demand trip sync.

The handlers deliberately retain raw provider payload hashes and normalize into the
existing schema. They make no claims about taxes, occupancy, live availability, or
forecast reliability beyond what each provider actually returns.
"""
from __future__ import annotations
import hashlib, json, os
from datetime import datetime, timezone
from pathlib import Path
from ares.database import connect_database, execute_script, is_remote_database
from ares.repositories.sqlite_repository import SQLiteRepository
from ares.identity import DestinationResolver
from ares.normalizers.core import (make_observation, normalize_explore, normalize_flights,
    normalize_hotels, normalize_weather, normalize_fx)
from ares.providers.serpapi import SerpApiClient, SerpApiError
from ares.providers.open_meteo import OpenMeteoClient
from ares.providers.frankfurter import FrankfurterClient
from ares.providers.overpass import OverpassClient

ROOT = Path(__file__).resolve().parents[1]

def _now(): return datetime.now(timezone.utc).isoformat()
def _repo(db): return SQLiteRepository(db, ROOT / "schema.sql")
def _trip_and_party(db, trip_id):
    c=connect_database(db)
    try:
        trip=c.execute("SELECT * FROM trip_search WHERE id=?",(trip_id,)).fetchone()
        if not trip: raise KeyError("trip_not_found")
        party=c.execute("SELECT * FROM travel_party WHERE trip_search_id=? ORDER BY created_at LIMIT 1",(trip_id,)).fetchone()
        if not party: raise ValueError("Trip has no travel party")
        return dict(trip),dict(party)
    finally: c.close()
def _observation(repo, provider, kind, payload, request_key, elapsed=None, trip_id=None, metadata=None):
    obs=make_observation(provider,kind,payload,request_key=request_key)
    details=dict(metadata or {})
    if elapsed is not None: details["elapsed_seconds"]=elapsed
    obs["metadata_json"]=json.dumps(details)
    with repo.transaction() as c:
        repo.insert_observation(c,obs)
    return obs["id"]

def _tracked_call(db, trip_id, provider, operation, fn):
    """Record both successful and failed provider requests for quota accounting."""
    call_id = "call_" + hashlib.sha256(f"{trip_id}|{provider}|{operation}|{_now()}".encode()).hexdigest()[:20]
    requested_at = _now()
    try:
        result = fn()
        c = connect_database(db)
        try:
            c.execute("""INSERT INTO api_call_log(id,provider,operation,trip_search_id,requested_at,status,estimated_units,metadata_json)
              VALUES(?,?,?,?,?,'success',1,?)""", (call_id,provider,operation,trip_id,requested_at,json.dumps({"elapsed_seconds":getattr(result,"elapsed_seconds",None)})))
            c.commit()
        finally: c.close()
        return result
    except Exception as exc:
        c = connect_database(db)
        try:
            c.execute("""INSERT INTO api_call_log(id,provider,operation,trip_search_id,requested_at,status,estimated_units,error_message,metadata_json)
              VALUES(?,?,?,?,?,'failed',1,?, '{}')""", (call_id,provider,operation,trip_id,requested_at,f"{type(exc).__name__}: {exc}"))
            c.commit()
        finally: c.close()
        raise

def _destination_rows(db, trip_id, destination_ids=None):
    c=connect_database(db)
    try:
        sql = """SELECT d.*,sd.discovery_rank,sd.discovery_source FROM search_destination sd JOIN destination d ON d.id=sd.destination_id WHERE sd.trip_search_id=?"""
        args = [trip_id]
        if destination_ids:
            sql += " AND sd.destination_id IN (" + ",".join("?" for _ in destination_ids) + ")"
            args.extend(destination_ids)
        sql += " ORDER BY sd.discovery_rank ASC,d.canonical_name ASC"
        return [dict(r) for r in c.execute(sql,args).fetchall()]
    finally: c.close()

class ProviderSyncHandlers:
    def __init__(self, serpapi=None, open_meteo=None, frankfurter=None, overpass=None,
                 overpass_enabled=False, raw_payloads_enabled=False):
        self.serpapi=serpapi or SerpApiClient()
        self.open_meteo=open_meteo or OpenMeteoClient()
        self.frankfurter=frankfurter or FrankfurterClient()
        self.overpass=overpass or OverpassClient(endpoint=os.getenv("OVERPASS_ENDPOINT","https://overpass-api.de/api/interpreter"),
            user_agent=os.getenv("ARES_OVERPASS_USER_AGENT","ARES-Destination-Intelligence/1.0 (configure ARES_OVERPASS_USER_AGENT)"))
        self.overpass_enabled=overpass_enabled
        self.raw_payloads_enabled=raw_payloads_enabled

    def destination_discovery(self, db, trip_id, progress):
        trip,party=_trip_and_party(db,trip_id); repo=_repo(db); resolver=DestinationResolver(repo)
        params={"engine":"google_travel_explore","departure_id":trip["origin_airport"],
          "outbound_date":trip["outbound_date"],"return_date":trip["return_date"],
          "currency":trip["currency"],"hl":"en","gl":"in"}
        progress("Searching destination candidates from " + trip["origin_airport"])
        provider_error=None
        response=None
        try:
            response=_tracked_call(db,trip_id,"SerpApi","google_travel_explore",lambda:self.serpapi.search(params))
            payload=response.payload
        except SerpApiError as exc:
            # Fall back only for the known empty-results response. Authentication,
            # quota and transport failures must remain visible as hard failures.
            if "Empty results for departure_id" not in str(exc):
                raise
            provider_error=str(exc)
            payload={"destinations":[]}
        provider_rows=normalize_explore(payload,trip_id,"pending","serpapi_google_travel_explore")
        used_fallback=not provider_rows
        if used_fallback:
            if response is not None:
                _observation(repo,"SerpApi","google_travel_explore",payload,"sync:explore",response.elapsed_seconds,trip_id=trip_id)
            catalog=json.loads((ROOT/"data"/"destinations"/"curated_fallback_v1.json").read_text(encoding="utf-8"))
            payload={"destinations":catalog["destinations"]}
            source_name="ares_curated_catalog_v1"
            oid=_observation(repo,"ARES Curated Destination Catalog","curated_destination_catalog",payload,
                "sync:curated-destinations:v1",metadata={"catalog_version":catalog["version"],
                "catalog_updated_at":catalog["updated_at"],"provider_error":provider_error})
            rows=normalize_explore(payload,trip_id,oid,source_name)
        else:
            source_name="serpapi_google_travel_explore"
            oid=_observation(repo,"SerpApi","google_travel_explore",payload,"sync:explore",response.elapsed_seconds,trip_id=trip_id)
            rows=normalize_explore(payload,trip_id,oid,source_name)
        created=0; ambiguous=0
        for row in rows:
            # Preserve provider's canonical destination ID as an external identity.
            resolved=resolver.resolve(row.get("canonical_name"),row.get("country_name"),
              provider=None if used_fallback else "serpapi_google_travel_explore",
              external_id=None if used_fallback else row.get("provider_destination_id"),
              airport_code=row.get("airport_code"),latitude=row.get("latitude"),longitude=row.get("longitude"),
              image_url=row.get("image_url"),source=source_name)
            did=resolved["destination_id"]
            if not did: ambiguous+=1; continue
            row["destination_id"]=did
            with repo.transaction() as c: repo.upsert_search_destination(c,row)
            created+=1
        progress(f"Destination scan complete: {created} linked, {ambiguous} ambiguous")
        warnings=[]
        if used_fallback:
            reason=provider_error or "SerpApi returned no destination candidates"
            warnings.append({"code":"curated_fallback_used","message":f"{reason}. Showing curated destination suggestions; these are not live provider recommendations or fare quotes.","discovery_source":source_name,"catalog_version":catalog["version"]})
        if ambiguous: warnings.append({"message":f"{ambiguous} destination candidates could not be resolved"})
        return {"provider":"SerpApi","discovery_source":source_name,"fallback_used":used_fallback,
            "destinations_returned":len(rows),"destinations_linked":created,"identity_ambiguous":ambiguous,
            "observation_id":oid,"provider_warnings":warnings}

    def flights(self, db, trip_id, progress, context=None):
        trip,party=_trip_and_party(db,trip_id); repo=_repo(db); destinations=_destination_rows(db,trip_id,(context or {}).get("destination_ids"))
        curated_pending=sum(1 for d in destinations if d.get("discovery_source")=="ares_curated_catalog_v1")
        # Curated suggestions are not sent to paid providers until selected.
        if not (context or {}).get("destination_ids"):
            destinations=[d for d in destinations if d.get("discovery_source")!="ares_curated_catalog_v1"]
        settings_conn=connect_database(db)
        try:
            settings_row=settings_conn.execute("SELECT default_travel_class FROM app_settings WHERE id=1").fetchone()
            travel_class=(dict(settings_row).get("default_travel_class") if settings_row else None) or "economy"
        finally:
            settings_conn.close()
        provider_travel_class={"economy":1,"premium_economy":2,"business":3,"first":4}.get(travel_class,1)
        searched=0; itineraries=0; skipped=[]
        for index,d in enumerate(destinations):
            codes=json.loads(d.get("airport_codes_json") or "[]")
            if not codes:
                skipped.append(d["id"]); continue
            code=str(codes[0]).upper()
            params={"engine":"google_flights","departure_id":trip["origin_airport"],"arrival_id":code,
              "outbound_date":trip["outbound_date"],"return_date":trip["return_date"],"adults":party["adults"],
              "children":party["children"],"currency":trip["currency"],"travel_class":provider_travel_class,"hl":"en","gl":"in"}
            progress(f"Searching flights for {d['canonical_name']} ({index+1}/{len(destinations)})")
            response=_tracked_call(db,trip_id,"SerpApi","google_flights",lambda:self.serpapi.search(params)); payload=response.payload
            oid=_observation(repo,"SerpApi","google_flights",payload,f"sync:flights:{d['id']}",response.elapsed_seconds,trip_id=trip_id)
            fsid="fs_"+hashlib.sha256(f"{trip_id}|{d['id']}|{code}|{oid}".encode()).hexdigest()[:24]
            fs={"id":fsid,"trip_search_id":trip_id,"destination_id":d["id"],"party_id":party["id"],
              "origin_airport":trip["origin_airport"],"destination_airport":code,"outbound_date":trip["outbound_date"],
              "return_date":trip["return_date"],"adults":party["adults"],"children":party["children"],
              "child_ages_json":party.get("child_ages_json") or "[]","travel_class":travel_class,"currency":trip["currency"],
              "provider":"SerpApi","searched_at":_now(),"source_observation_id":oid}
            with repo.transaction() as c: repo.insert_flight_search(c,fs)
            normalized=normalize_flights(payload,fsid,oid,"outbound")
            with repo.transaction() as c: repo.insert_flight_results(c,normalized)
            searched+=1; itineraries+=len(normalized["itineraries"])
            progress(f"Flights searched: {searched}/{len(destinations)}")
        warnings = ([{"message":f"{len(skipped)} destinations skipped because no airport code was mapped"}] if skipped else [])
        if curated_pending and not (context or {}).get("destination_ids"):
            warnings.append({"code":"curated_destinations_require_selection","message":f"{curated_pending} curated suggestions were not sent to Google Flights. Select destinations to request exact-date fares."})
        if searched and itineraries == 0: warnings.append({"message":"Flight searches completed but the provider returned no itineraries"})
        return {"flight_searches":searched,"itineraries":itineraries,"destinations_without_airport_code":len(skipped),"provider_warnings":warnings}

    def stays(self, db, trip_id, progress, context=None):
        trip,party=_trip_and_party(db,trip_id); repo=_repo(db); destinations=_destination_rows(db,trip_id,(context or {}).get("destination_ids"))
        curated_pending=sum(1 for d in destinations if d.get("discovery_source")=="ares_curated_catalog_v1")
        if not (context or {}).get("destination_ids"):
            destinations=[d for d in destinations if d.get("discovery_source")!="ares_curated_catalog_v1"]
        searched=0; properties=0; offers=0
        for d in destinations:
            params={"engine":"google_hotels","q":f"Hotels in {d['canonical_name']}, {d.get('country_name') or ''}".strip(" ,"),
              "check_in_date":trip["outbound_date"],"check_out_date":trip["return_date"],"adults":party["adults"],
              "children":party["children"],"currency":trip["currency"],"hl":"en","gl":"in"}
            ages=json.loads(party.get("child_ages_json") or "[]")
            if ages: params["children_ages"]=",".join(str(x) for x in ages)
            progress(f"Searching stays for {d['canonical_name']} ({searched+1}/{len(destinations)})")
            response=_tracked_call(db,trip_id,"SerpApi","google_hotels",lambda:self.serpapi.search(params)); payload=response.payload
            oid=_observation(repo,"SerpApi","google_hotels",payload,f"sync:hotels:{d['id']}",response.elapsed_seconds,trip_id=trip_id)
            normalized=normalize_hotels(payload,trip_id,d["id"],party["id"],oid)
            with repo.transaction() as c:
                for prop,offer in zip(normalized["properties"],normalized["offers"]):
                    prop_id=repo.upsert_property(c,prop); offer["property_id"]=prop_id
                    offer["id"]="offer_"+hashlib.sha256(f"{trip_id}|{d['id']}|{offer.get('provider_property_key')}|{offer.get('check_in')}|{oid}".encode()).hexdigest()[:24]
                    repo.upsert_offer(c,offer)
            searched+=1; properties+=len(normalized["properties"]); offers+=len(normalized["offers"])
            progress(f"Hotel searches: {searched}/{len(destinations)}")
        warnings = ([{"message":"Hotel provider returned no properties"}] if searched and properties == 0 else [])
        if curated_pending and not (context or {}).get("destination_ids"):
            warnings.append({"code":"curated_destinations_require_selection","message":f"{curated_pending} curated suggestions were not sent to Google Hotels. Select destinations to request exact-date accommodation offers."})
        return {"hotel_searches":searched,"properties":properties,"offers":offers,"provider_warnings":warnings,
                "price_caveat":"Provider tax inclusion and occupancy are retained as unknown unless explicitly returned."}

    def attractions(self, db, trip_id, progress, context=None):
        trip,party=_trip_and_party(db,trip_id); repo=_repo(db); destinations=_destination_rows(db,trip_id,(context or {}).get("destination_ids"))
        if not (context or {}).get("destination_ids"):
            destinations=[d for d in destinations if d.get("discovery_source")!="ares_curated_catalog_v1"]
        c=connect_database(db)
        try: execute_script(c,(ROOT/"schema.sql").read_text(encoding="utf-8")); c.commit()
        finally: c.close()
        attractions=0; weather_rows=0; errors=[]
        for d in destinations:
            if d.get("latitude") is None or d.get("longitude") is None: continue
            if self.overpass_enabled:
                c=connect_database(db)
                try:
                    result=self.overpass.fetch_destination(c,d["id"],d["latitude"],d["longitude"])
                    c.commit(); attractions+=result.attraction_count
                    log = connect_database(db)
                    try:
                        log.execute("""INSERT INTO api_call_log(id,provider,operation,trip_search_id,requested_at,status,estimated_units,error_message,metadata_json)
                          VALUES(?,?,?,?,?,?,?,?,?)""", ("call_"+hashlib.sha256(f"{trip_id}|Overpass|{d['id']}|{_now()}".encode()).hexdigest()[:20],
                          "Overpass","attraction_enrichment",trip_id,_now(),"success" if result.status=="success" else "failed",1,result.error,
                          json.dumps({"destination_id":d["id"],"cache_hit":result.cache_hit})))
                        log.commit()
                    finally: log.close()
                    if result.status!="success": errors.append({"destination":d["canonical_name"],"provider":"Overpass","error":result.error})
                finally: c.close()
            try:
                payload=_tracked_call(db,trip_id,"Open-Meteo","forecast",lambda:self.open_meteo.forecast(d["latitude"],d["longitude"],trip["outbound_date"],trip["return_date"]))
                oid=_observation(repo,"Open-Meteo","forecast",payload,f"sync:weather:{d['id']}",trip_id=trip_id)
                rows=normalize_weather(payload,d["id"],oid,data_type="forecast")
                with repo.transaction() as c:
                    for row in rows: repo.upsert_weather(c,row)
                weather_rows+=len(rows)
            except Exception as exc: errors.append({"destination":d["canonical_name"],"provider":"Open-Meteo","error":f"{type(exc).__name__}: {exc}"})
            progress(f"Destination enrichment: {d['canonical_name']}")
        # Reference rates are advisory only; never treated as bank/card conversion prices.
        try:
            base=trip["currency"]; symbols=sorted({"INR","USD","EUR","GBP","THB","MYR","LKR","AED"}-{base})
            payload=_tracked_call(db,trip_id,"Frankfurter","fx_reference",lambda:self.frankfurter.rates(base,symbols))
            oid=_observation(repo,"Frankfurter","fx_reference",payload,"sync:fx:latest",trip_id=trip_id)
            rows=normalize_fx(payload,oid)
            with repo.transaction() as c:
                for row in rows: repo.upsert_fx(c,row)
        except Exception as exc: errors.append({"provider":"Frankfurter","error":f"{type(exc).__name__}: {exc}"})
        return {"attractions_linked":attractions,"weather_forecast_rows":weather_rows,"provider_errors":errors,
          "weather_note":"Forecasts are only available within the provider's forecast horizon; absent dates remain absent.",
          "fx_note":"Frankfurter rates are reference rates, not bank/card rates."}

def build_default_sync_handlers():
    """Return only stages whose required providers are configured/usable."""
    handlers={}; client=ProviderSyncHandlers(overpass_enabled=os.getenv("ARES_OVERPASS_ENABLED","false").lower() in {"1","true","yes"})
    if os.getenv("SERPAPI_KEY","").strip():
        handlers.update({"destination_discovery":client.destination_discovery,"flights":client.flights,"stays":client.stays})
    # No API key is needed for Open-Meteo/Frankfurter. Overpass remains opt-in.
    handlers["attractions"]=client.attractions
    return handlers
