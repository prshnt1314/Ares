"""Conservative destination identity resolution for ARES.

Strong keys (provider IDs, IATA codes) resolve automatically. Name/country and
coordinates are used only as corroborating evidence; ambiguous cases are queued.
"""
from __future__ import annotations
import hashlib, json, logging, math, re, unicodedata
from datetime import datetime, timezone
from ares.destination_catalog import country_code_for, load_destination_catalog

logger = logging.getLogger(__name__)

def _now(): return datetime.now(timezone.utc).isoformat()
def normalize_name(value):
    value = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower()
    value = re.sub(r"[^a-z0-9]+", " ", value).strip()
    return re.sub(r"\s+", " ", value)
def _id(prefix, value): return prefix + "_" + hashlib.sha256(value.encode()).hexdigest()[:20]
def _distance_km(a_lat,a_lon,b_lat,b_lon):
    r=6371; p1,p2=math.radians(a_lat),math.radians(b_lat); dp=math.radians(b_lat-a_lat); dl=math.radians(b_lon-a_lon)
    x=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*r*math.asin(math.sqrt(x))

class DestinationResolver:
    def __init__(self, repo): self.repo=repo
    def resolve(self, name, country=None, provider=None, external_id=None, airport_code=None,
                latitude=None, longitude=None, image_url=None, source="unknown"):
        name=(name or "Unknown").strip(); norm=normalize_name(name); country_norm=normalize_name(country)
        now=_now(); candidates=[]; method=None
        with self.repo.transaction() as c:
            if provider and external_id:
                row=c.execute("SELECT destination_id FROM destination_external_id WHERE provider=? AND external_id=?",(provider,str(external_id))).fetchone()
                if row: candidates=[row["destination_id"]]; method="provider_external_id"
            if not candidates and airport_code:
                code=str(airport_code).upper().strip()
                rows=c.execute("SELECT id FROM destination WHERE airport_codes_json LIKE ?",('%"'+code+'"%',)).fetchall()
                if len(rows)==1: candidates=[rows[0]["id"]]; method="iata_code"
                elif len(rows)>1: candidates=[r["id"] for r in rows]
            if not candidates and norm:
                rows=c.execute("SELECT DISTINCT d.id,d.latitude,d.longitude FROM destination d JOIN destination_alias a ON a.destination_id=d.id WHERE a.normalized_alias=? AND COALESCE(LOWER(a.country_name),'')=COALESCE(LOWER(?),'')",(norm,country or "")).fetchall()
                if len(rows)==1: candidates=[rows[0]["id"]]; method="name_country_alias"
                elif len(rows)>1: candidates=[r["id"] for r in rows]
            if not candidates and latitude is not None and longitude is not None and norm:
                rows=c.execute("SELECT id,latitude,longitude FROM destination WHERE LOWER(COALESCE(country_name,''))=LOWER(?) AND latitude IS NOT NULL AND longitude IS NOT NULL",(country or "",)).fetchall()
                near=[r for r in rows if _distance_km(latitude,longitude,r["latitude"],r["longitude"])<=15]
                if len(near)==1: candidates=[near[0]["id"]]; method="nearby_coordinates_country"
                elif len(near)>1: candidates=[r["id"] for r in near]
            if len(candidates)>1:
                rid=_id("dir",json.dumps([name,country,provider,external_id,airport_code],sort_keys=True))
                c.execute("INSERT OR IGNORE INTO destination_identity_review VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (rid,name,country,provider,str(external_id) if external_id else None,airport_code,json.dumps(candidates),"multiple_candidate_matches", "pending",now))
                return {"destination_id":None,"resolution":"ambiguous","review_id":rid,"candidate_ids":candidates}
            if candidates:
                did=candidates[0]
                c.execute("UPDATE destination SET latitude=COALESCE(latitude,?),longitude=COALESCE(longitude,?),image_url=COALESCE(image_url,?),updated_at=? WHERE id=?",(latitude,longitude,image_url,now,did))
            else:
                stable=(provider+":"+str(external_id)) if provider and external_id else (("iata:"+airport_code.upper()) if airport_code else (norm+"|"+country_norm))
                did=_id("dst",stable)
                c.execute("INSERT OR IGNORE INTO destination (id,canonical_name,country_name,country_code,latitude,longitude,airport_codes_json,image_url,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (did,name,country,country_code_for(country),latitude,longitude,json.dumps([airport_code.upper()] if airport_code else []),image_url,now,now))
                method="new_destination"
            if airport_code:
                row=c.execute("SELECT airport_codes_json FROM destination WHERE id=?",(did,)).fetchone()
                codes=json.loads(row[0] or "[]"); code=airport_code.upper()
                if code not in codes: codes.append(code)
                c.execute("UPDATE destination SET airport_codes_json=?,updated_at=? WHERE id=?",(json.dumps(sorted(set(codes))),now,did))
            alias_id=_id("dal",did+"|"+norm+"|"+source)
            c.execute("INSERT OR IGNORE INTO destination_alias VALUES (?,?,?,?,?,?,?)",(alias_id,did,name,norm,country,source,now))
            if provider and external_id:
                c.execute("INSERT OR IGNORE INTO destination_external_id VALUES (?,?,?,?,?)",(_id("dex",provider+":"+str(external_id)),did,provider,str(external_id),now))
            return {"destination_id":did,"resolution":method,"review_id":None,"candidate_ids":[]}


def match_catalogue(conn) -> dict[str, int]:
    """Position in the catalogue (from 1) for each stored destination that is on it."""
    position: dict[str, int] = {}
    for index, item in enumerate(load_destination_catalog(), 1):
        # "Denpasar (Bali)" is also stored as "Bali".
        for name in (item["name"], *re.findall(r"\(([^)]+)\)", item["name"])):
            position[normalize_name(name)] = index
    found: dict[str, int] = {}
    marks = ",".join("?" for _ in position)
    for row in conn.execute(f"SELECT destination_id,normalized_alias FROM destination_alias WHERE normalized_alias IN ({marks})",
                            tuple(position)).fetchall():
        found[row["destination_id"]] = position[row["normalized_alias"]]
    stored = conn.execute("SELECT id,canonical_name FROM destination").fetchall()
    # An alias can outlive its destination in an old database.
    known = {row["id"] for row in stored}
    found = {did: rank for did, rank in found.items() if did in known}
    for row in stored:
        name = normalize_name(row["canonical_name"])
        if name in position:
            found.setdefault(row["id"], position[name])
    return found


def add_missing_catalogue_destinations(conn, resolver: DestinationResolver) -> int:
    """Store catalogue places the database lacks, so Discover lists all of them without a sync.

    A place that cannot be stored is logged and left out, so it never stops the website from starting.
    """
    have = match_catalogue(conn)
    airports = {row["id"]: row["airport_codes_json"] for row in conn.execute("SELECT id,airport_codes_json FROM destination").fetchall()}
    aliased = {row["normalized_alias"] for row in conn.execute("SELECT normalized_alias FROM destination_alias").fetchall()}
    by_position = {position: did for did, position in have.items()}
    changed = 0
    for position, item in enumerate(load_destination_catalog(), 1):
        did = by_position.get(position)
        if did and normalize_name(item["name"]) in aliased and json.loads(airports[did] or "[]"):
            continue
        try:
            changed += _store_catalogue_place(resolver, item, did)
        except Exception:
            logger.exception("Could not store the catalogue place %s", item["name"])
    return changed


def _store_catalogue_place(resolver: DestinationResolver, item: dict, did: str | None) -> bool:
    code, name, gps = item["destination_airport"]["code"], normalize_name(item["name"]), item["gps_coordinates"]
    if did:
        # The fare refresh finds places by alias, so give a place stored without one its alias.
        with resolver.repo.transaction() as c:
            c.execute("INSERT OR IGNORE INTO destination_alias VALUES (?,?,?,?,?,?,?)",
                      (_id("dal", did + "|" + name + "|ares_curated_catalog_v1"), did, item["name"], name, item["country"],
                       "ares_curated_catalog_v1", _now()))
            c.execute("UPDATE destination SET latitude=COALESCE(latitude,?),longitude=COALESCE(longitude,?) WHERE id=?",
                      (gps["latitude"], gps["longitude"], did))
    else:
        result = resolver.resolve(item["name"], item["country"], latitude=gps["latitude"], longitude=gps["longitude"],
                                  source="ares_curated_catalog_v1")
        did = result["destination_id"]
    if not did:
        logger.warning("The catalogue place %s matches several stored places: %s", item["name"], result["candidate_ids"])
        return False
    # Nearby places can share an airport, so it is set after the place is identified by name.
    with resolver.repo.transaction() as c:
        c.execute("UPDATE destination SET airport_codes_json=? WHERE id=? AND airport_codes_json IN ('','[]')",
                  (json.dumps([code]), did))
    return True
