"""Default provider-to-database handlers for ARES on-demand sync.

Destination discovery uses the maintained ARES catalogue. Flight observations are
hydrated separately from the cached Travelpayouts data API by the manual refresh
script; this sync pipeline never issues live flight or hotel searches.
"""
from __future__ import annotations
import hashlib, json, os
from datetime import datetime, timezone
from pathlib import Path
from ares.database import connect_database, execute_script
from ares.repositories.sqlite_repository import SQLiteRepository
from ares.identity import DestinationResolver, normalize_name
from ares.normalizers.core import make_observation, normalize_explore, normalize_weather, normalize_fx
from ares.providers.open_meteo import OpenMeteoClient
from ares.providers.frankfurter import FrankfurterClient
from ares.providers.overpass import OverpassClient
from ares.providers.travelpayouts import TravelpayoutsClient
from ares.destination_catalog import load_destination_catalog
from scripts.refresh_cached_fares import refresh as refresh_cached_fares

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
    with repo.transaction() as c: repo.insert_observation(c,obs)
    return obs["id"]

def _tracked_call(db, trip_id, provider, operation, fn):
    """Record successful and failed calls to remaining non-flight providers."""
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
        keys = [normalize_name(item["name"]) for item in load_destination_catalog()]
        placeholders = ",".join("?" for _ in keys)
        sql = f"""SELECT d.*,sd.discovery_rank,sd.discovery_source
            FROM search_destination sd JOIN destination d ON d.id=sd.destination_id
            JOIN destination_alias da ON da.destination_id=d.id AND da.normalized_alias IN ({placeholders})
            WHERE sd.trip_search_id=?"""
        args = list(keys) + [trip_id]
        if destination_ids:
            sql += " AND sd.destination_id IN (" + ",".join("?" for _ in destination_ids) + ")"
            args.extend(destination_ids)
        sql += " GROUP BY d.id ORDER BY sd.discovery_rank ASC,d.canonical_name ASC"
        return [dict(r) for r in c.execute(sql,args).fetchall()]
    finally: c.close()

class ProviderSyncHandlers:
    def __init__(self, open_meteo=None, frankfurter=None, overpass=None, travelpayouts=None,
                 overpass_enabled=False, raw_payloads_enabled=False):
        self.open_meteo=open_meteo or OpenMeteoClient()
        self.frankfurter=frankfurter or FrankfurterClient()
        self.overpass=overpass or OverpassClient(endpoint=os.getenv("OVERPASS_ENDPOINT","https://overpass-api.de/api/interpreter"),
            user_agent=os.getenv("ARES_OVERPASS_USER_AGENT","ARES-Destination-Intelligence/1.0 (configure ARES_OVERPASS_USER_AGENT)"))
        self.travelpayouts=travelpayouts or TravelpayoutsClient()
        self.overpass_enabled=overpass_enabled
        self.raw_payloads_enabled=raw_payloads_enabled

    def destination_discovery(self, db, trip_id, progress):
        _trip, _party = _trip_and_party(db,trip_id)
        repo=_repo(db); resolver=DestinationResolver(repo)
        catalog=json.loads((ROOT/"data"/"destinations"/"curated_fallback_v1.json").read_text(encoding="utf-8"))
        payload={"destinations":catalog["destinations"]}
        oid=_observation(repo,"ARES Curated Destination Catalog","curated_destination_catalog",payload,
            "sync:curated-destinations:v1",metadata={"catalog_version":catalog["version"],"catalog_updated_at":catalog["updated_at"]})
        rows=normalize_explore(payload,trip_id,oid,"ares_curated_catalog_v1")
        created=0; ambiguous=0
        for row in rows:
            # Resolve identity by city name/country/coordinates first. Airport codes can
            # be shared by nearby destinations (e.g. Munnar and Kochi) and must not
            # collapse two distinct catalogue cards into one destination record.
            resolved=resolver.resolve(row.get("canonical_name"),row.get("country_name"),
                latitude=row.get("latitude"),longitude=row.get("longitude"),
                image_url=row.get("image_url"),source="ares_curated_catalog_v1")
            did=resolved["destination_id"]
            if not did: ambiguous+=1; continue
            airport_code=row.get("airport_code")
            if airport_code:
                with repo.transaction() as c:
                    existing=c.execute("SELECT airport_codes_json FROM destination WHERE id=?",(did,)).fetchone()
                    codes=json.loads(existing["airport_codes_json"] or "[]") if existing else []
                    code=str(airport_code).upper().strip()
                    if code and code not in codes: codes.append(code)
                    c.execute("UPDATE destination SET airport_codes_json=?,updated_at=? WHERE id=?",
                              (json.dumps(sorted(set(codes))),_now(),did))
            row["destination_id"]=did
            with repo.transaction() as c: repo.upsert_search_destination(c,row)
            created+=1
        progress(f"Loaded curated destination catalogue: {created} linked, {ambiguous} ambiguous")
        warnings=[]
        if ambiguous: warnings.append({"message":f"{ambiguous} destination candidates could not be resolved"})
        return {"provider":"ARES Curated Destination Catalog","discovery_source":"ares_curated_catalog_v1",
            "destinations_returned":len(rows),"destinations_linked":created,"identity_ambiguous":ambiguous,
            "observation_id":oid,"provider_warnings":warnings}

    def flights(self, db, trip_id, progress, context=None):
        """Refresh cached fare observations for the fixed 50-destination shortlist."""
        trip, _party = _trip_and_party(db,trip_id)
        if not self.travelpayouts.token:
            raise RuntimeError("TRAVELPAYOUTS_TOKEN is not configured; master fare refresh cannot run")
        summary = refresh_cached_fares(
            db, self.travelpayouts, origin=trip["origin_airport"],
            progress=progress,
        )
        warnings = [
            {"code":"cached_fare_route_failed","destination":item["destination"],"message":item["error"]}
            for item in summary["errors"]
        ]
        if summary["destinations_without_airport"]:
            warnings.extend(
                {"code":"destination_airport_unavailable","destination":name,
                 "message":"No airport code is mapped in the destination master."}
                for name in summary["destinations_without_airport"]
            )
        if summary.get("rows_skipped_invalid", 0):
            warnings.append({
                "code":"cached_fare_rows_rejected",
                "count":summary["rows_skipped_invalid"],
                "reasons":summary.get("skip_reasons", {}),
                "message":"Provider returned fare rows with missing or invalid date, price, or observation timestamp; these rows were not stored.",
            })
        return {
            "source":"Travelpayouts cached Aviasales observations",
            "master_destinations_processed":summary["destinations_selected"],
            "routes_fetched":summary["routes_fetched"],
            "observations_inserted":summary["observations_inserted"],
            "rows_skipped_invalid":summary.get("rows_skipped_invalid",0),
            "skip_reasons":summary.get("skip_reasons",{}),
            "destinations_without_airport":summary["destinations_without_airport"],
            "provider_warnings":warnings,
            "retrieved_at":summary["retrieved_at"],
            "note":"Master sync refreshed cached fares for the fixed 50-destination shortlist; no live flight search was performed.",
        }

    def stays(self, db, trip_id, progress, context=None):
        """Hotel price search is intentionally disabled until a valid cached source exists."""
        return {"hotel_searches":0,"properties":0,"offers":0,
            "provider_warnings":[{"code":"cached_hotel_source_unavailable","message":"No supported cached hotel-price source is configured. No live hotel search was performed."}],
            "price_caveat":"Hotel prices and availability are unavailable; no estimates are inferred."}

    def attractions(self, db, trip_id, progress, context=None):
        trip,party=_trip_and_party(db,trip_id); repo=_repo(db); destinations=_destination_rows(db,trip_id,(context or {}).get("destination_ids"))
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
    """Return stages backed by maintained catalogue or non-flight data providers."""
    handlers={}; client=ProviderSyncHandlers(overpass_enabled=os.getenv("ARES_OVERPASS_ENABLED","false").lower() in {"1","true","yes"})
    handlers.update({"destination_discovery":client.destination_discovery,"flights":client.flights,"stays":client.stays})
    handlers["attractions"]=client.attractions
    return handlers
