"""Replay Stage 1 and Stage 2 raw JSON ZIPs into local normalized persistence."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib, json, re, zipfile
from ares.normalizers.core import make_observation, normalize_flights, normalize_hotels, normalize_weather, normalize_fx, uid
from ares.repositories.sqlite_repository import SQLiteRepository
from ares.identity import DestinationResolver
from ares.storage.raw_store import LocalRawStore

COUNTRIES={"GOI":"India","JAI":"India","BKK":"Thailand","KUL":"Malaysia"}
NAMES={"GOI":"Goa","JAI":"Jaipur","BKK":"Bangkok","KUL":"Kuala Lumpur"}
def _now(): return datetime.now(timezone.utc).isoformat()
def _upsert_dest(repo,name,country,obs_id=None,source="route",provider_id=None,lat=None,lon=None,image=None,rank=None,start=None,end=None,airport_code=None):
    resolution=DestinationResolver(repo).resolve(name,country,provider="google_travel_explore" if provider_id else None,
        external_id=provider_id,airport_code=airport_code,latitude=lat,longitude=lon,image_url=image,source=source)
    did=resolution["destination_id"]
    if did and obs_id:
        with repo.transaction() as c:
            repo.upsert_search_destination(c,{"id":uid("sd"),"trip_search_id":"trip_phase0_demo","destination_id":did,
                "discovery_source":source,"provider_destination_id":provider_id,"discovered_start_date":start,
                "discovered_end_date":end,"discovery_rank":rank,"source_observation_id":obs_id})
    return did

def _seed(repo):
    now=_now()
    with repo.transaction() as c:
        c.execute("""INSERT INTO trip_search(id,origin_airport,outbound_date,return_date,currency,created_at,preferences_json,status)
        VALUES('trip_phase0_demo','BLR','2027-04-12','2027-04-18','INR',?,'{}','phase0_replay') ON CONFLICT(id) DO NOTHING""",(now,))
        c.execute("""INSERT INTO travel_party(id,trip_search_id,adults,children,child_ages_json,created_at)
        VALUES('party_phase0_demo','trip_phase0_demo',2,2,'[8,2]',?) ON CONFLICT(id) DO NOTHING""",(now,))

def replay(stage1_zip,stage2_zip,database_path,raw_root):
    root=Path(__file__).resolve().parents[1]; repo=SQLiteRepository(database_path,root/"schema.sql"); store=LocalRawStore(raw_root); _seed(repo)
    stats={"observations":0,"destinations_discovered":0,"flight_searches":0,"flight_itineraries":0,
           "flight_legs":0,"hotel_properties":0,"hotel_offers":0,"weather_rows":0,"fx_rows":0,"return_candidates":0,"identity_unresolved":0}
    for stage,zippath in [("stage1",stage1_zip),("stage2",stage2_zip)]:
        with zipfile.ZipFile(zippath) as z:
            for member in z.namelist():
                if not member.endswith(".json") or "/raw/" not in member: continue
                payload=json.loads(z.read(member).decode("utf-8-sig")); name=Path(member).name
                if "destinations" in payload: kind="google_travel_explore"
                elif "properties" in payload: kind="google_hotels"
                elif "best_flights" in payload or "other_flights" in payload: kind="google_flights"
                elif "daily" in payload: kind="open_meteo_archive"
                elif "rates" in payload: kind="frankfurter"
                else: continue
                stored=store.put_json(f"{stage}/{name}",payload)
                digest=stored["sha256"]
                # Stable observation ID makes replay idempotent.
                oid="obs_"+hashlib.sha256(f"{stage}|{name}|{digest}".encode()).hexdigest()[:24]
                provider="SerpApi" if kind.startswith("google_") else ("Open-Meteo" if kind.startswith("open_") else "Frankfurter")
                obs=make_observation(provider,kind,payload,raw_payload_uri=stored["uri"])
                obs["id"]=oid; obs["raw_payload_sha256"]=digest; obs["request_key"]=f"{stage}/{name}"
                with repo.transaction() as c: repo.insert_observation(c,obs)
                stats["observations"]+=1
                if kind=="google_travel_explore":
                    source="explore_domestic" if "domestic" in name else "explore_global"
                    for rank,d in enumerate(payload.get("destinations") or [],1):
                        _upsert_dest(repo,d.get("name") or "Unknown",d.get("country"),oid,source,d.get("destination_id"),
                            (d.get("gps_coordinates") or {}).get("latitude"),(d.get("gps_coordinates") or {}).get("longitude"),
                            d.get("thumbnail"),rank,d.get("start_date"),d.get("end_date"),(d.get("destination_airport") or {}).get("code"))
                        stats["destinations_discovered"]+=1
                elif kind=="google_flights":
                    params=payload.get("search_parameters") or {}; code=params.get("arrival_id","UNK")
                    dest_name=NAMES.get(code,code); country=COUNTRIES.get(code)
                    did=_upsert_dest(repo,dest_name,country,airport_code=code)
                    if not did:
                        stats["identity_unresolved"]+=1; continue
                    fsid="fs_"+hashlib.sha256(f"{stage}|{name}".encode()).hexdigest()[:24]
                    fs={"id":fsid,"trip_search_id":"trip_phase0_demo","destination_id":did,"party_id":"party_phase0_demo",
                        "origin_airport":params.get("departure_id","BLR"),"destination_airport":code,
                        "outbound_date":params.get("outbound_date","2027-04-12"),"return_date":params.get("return_date","2027-04-18"),
                        "adults":int(params.get("adults",2)),"children":int(params.get("children",2)),
                        "child_ages_json":"[8,2]" if int(params.get("children",2))==2 else "[]",
                        "travel_class":"economy","currency":params.get("currency","INR"),"provider":"SerpApi",
                        "searched_at":obs["retrieved_at"],"source_observation_id":oid}
                    with repo.transaction() as c: repo.insert_flight_search(c,fs)
                    is_return=stage=="stage2" and name.startswith("return_")
                    normalized=normalize_flights(payload,fsid,oid,"return" if is_return else "outbound")
                    with repo.transaction() as c: repo.insert_flight_results(c,normalized)
                    stats["flight_searches"]+=1; stats["flight_itineraries"]+=len(normalized["itineraries"]); stats["flight_legs"]+=len(normalized["legs"])
                    if is_return: stats["return_candidates"]+=len(normalized["itineraries"])
                elif kind=="google_hotels":
                    dest_name={"07_hotel_goi.json":"Goa","08_hotel_jai.json":"Jaipur","09_hotel_bkk.json":"Bangkok","10_hotel_kul.json":"Kuala Lumpur"}.get(name,"Unknown")
                    country={"Goa":"India","Jaipur":"India","Bangkok":"Thailand","Kuala Lumpur":"Malaysia"}.get(dest_name)
                    did=_upsert_dest(repo,dest_name,country,airport_code={"Goa":"GOI","Jaipur":"JAI","Bangkok":"BKK","Kuala Lumpur":"KUL"}.get(dest_name))
                    if not did:
                        stats["identity_unresolved"]+=1; continue
                    n=normalize_hotels(payload,"trip_phase0_demo",did,"party_phase0_demo",oid)
                    with repo.transaction() as c:
                        for prop,offer in zip(n["properties"],n["offers"]):
                            pid=repo.upsert_property(c,prop); offer["property_id"]=pid
                            offer["id"]="offer_"+hashlib.sha256(f"{oid}|{prop.get('provider_property_id')}".encode()).hexdigest()[:24]
                            repo.upsert_offer(c,offer)
                    stats["hotel_properties"]+=len(n["properties"]); stats["hotel_offers"]+=len(n["offers"])
                elif kind=="open_meteo_archive":
                    code=name.removeprefix("weather_").removesuffix(".json"); dest_name=NAMES.get(code.upper(),code)
                    did=_upsert_dest(repo,dest_name,COUNTRIES.get(code.upper()),airport_code=code.upper())
                    if not did:
                        stats["identity_unresolved"]+=1; continue
                    rows=normalize_weather(payload,did,oid)
                    with repo.transaction() as c:
                        for row in rows: repo.upsert_weather(c,row)
                    stats["weather_rows"]+=len(rows)
                elif kind=="frankfurter":
                    rows=normalize_fx(payload,oid)
                    with repo.transaction() as c:
                        for row in rows: repo.upsert_fx(c,row)
                    stats["fx_rows"]+=len(rows)
    stats["db_counts"]=repo.counts(); return stats
