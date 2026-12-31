"""Provider-neutral attraction enrichment and conservative family-fit features.

Accepts OpenStreetMap Overpass JSON (or normalized feature dictionaries). It does
not call a provider: callers own fetch, caching, attribution and rate limiting.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import hashlib, json, math, re
from typing import Any

TAXONOMY = {
    "park_garden": ("leisure", {"park", "garden", "nature_reserve"}),
    "beach": ("natural", {"beach"}),
    "zoo_aquarium": ("tourism", {"zoo", "aquarium"}),
    "museum_culture": ("tourism", {"museum", "gallery"}),
    "theme_park": ("tourism", {"theme_park",}),
    "water_activity": ("leisure", {"water_park", "marina"}),
    "viewpoint": ("tourism", {"viewpoint"}),
    "playground": ("leisure", {"playground"}),
    "market_shopping": ("amenity", {"marketplace"}),
}

@dataclass(frozen=True)
class Attraction:
    provider: str
    provider_id: str
    name: str
    category: str
    latitude: float | None
    longitude: float | None
    destination_id: str | None
    family_signals: dict[str, Any]
    tags: dict[str, str]
    source_url: str | None = None

    def to_dict(self): return asdict(self)

def _coords(el):
    if el.get("lat") is not None and el.get("lon") is not None:
        return float(el["lat"]), float(el["lon"])
    center=el.get("center") or {}
    if center.get("lat") is not None and center.get("lon") is not None:
        return float(center["lat"]), float(center["lon"])
    return None, None

def _category(tags):
    for cat,(key,values) in TAXONOMY.items():
        if tags.get(key) in values: return cat
    return None

def _signals(tags):
    # Only explicit provider tags become positive/negative evidence.
    stroller = tags.get("wheelchair")
    stroller_value = True if stroller == "yes" else False if stroller == "no" else None
    indoor = tags.get("indoor") == "yes" or tags.get("building") is not None
    return {
        "stroller_access": stroller_value,
        "indoor": indoor if (tags.get("indoor") or tags.get("building")) else None,
        "fee_required": True if tags.get("fee") == "yes" else False if tags.get("fee") == "no" else None,
        "opening_hours_known": bool(tags.get("opening_hours")),
        "age_suitability": None,
        "family_verified": False,
    }

def normalize_overpass(payload: dict, destination_id: str | None = None) -> list[Attraction]:
    out=[]
    for el in payload.get("elements", []):
        tags={str(k):str(v) for k,v in (el.get("tags") or {}).items()}
        category=_category(tags); name=tags.get("name")
        if not category or not name: continue
        lat,lon=_coords(el)
        pid=f"{el.get('type','element')}/{el.get('id')}"
        out.append(Attraction("openstreetmap",pid,name,category,lat,lon,destination_id,
                              _signals(tags),tags,f"https://www.openstreetmap.org/{pid}"))
    return out

def _id(provider, provider_id):
    return hashlib.sha256(f"{provider}:{provider_id}".encode()).hexdigest()[:24]

def persist_attractions(conn, attractions: list[Attraction], retrieved_at: str | None = None,
                         source_observation_id: str | None = None) -> int:
    retrieved_at=retrieved_at or datetime.now(timezone.utc).isoformat()
    count=0
    for a in attractions:
        aid=_id(a.provider,a.provider_id)
        conn.execute("""INSERT INTO attraction(id,provider,provider_id,name,category,latitude,longitude,
        family_signals_json,tags_json,source_url,retrieved_at,source_observation_id)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(provider,provider_id) DO UPDATE SET
        name=excluded.name,category=excluded.category,latitude=COALESCE(excluded.latitude,attraction.latitude),
        longitude=COALESCE(excluded.longitude,attraction.longitude),family_signals_json=excluded.family_signals_json,
        tags_json=excluded.tags_json,source_url=excluded.source_url,retrieved_at=excluded.retrieved_at,
        source_observation_id=excluded.source_observation_id""",
        (aid,a.provider,a.provider_id,a.name,a.category,a.latitude,a.longitude,json.dumps(a.family_signals),
         json.dumps(a.tags,ensure_ascii=False),a.source_url,retrieved_at,source_observation_id))
        if a.destination_id:
            conn.execute("INSERT OR IGNORE INTO destination_attraction(destination_id,attraction_id,association_method,confidence,created_at) VALUES(?,?,?,?,?)",
                         (a.destination_id,aid,"caller_assigned",0.7,retrieved_at))
        count+=1
    return count

def things_to_do_score(attractions: int, categories: int) -> float:
    """Saturating counts reward variety without letting raw listing volume dominate."""
    return min(100.0, 35 + 13*categories + 3*min(attractions,8))

def family_fit_evidence(conn, destination_id: str) -> dict | None:
    rows=conn.execute("""SELECT a.category,a.family_signals_json FROM attraction a
      JOIN destination_attraction da ON da.attraction_id=a.id WHERE da.destination_id=?""",(destination_id,)).fetchall()
    if not rows: return None
    categories={r[0] for r in rows}; n=len(rows)
    category_score=things_to_do_score(n,len(categories))
    signals=[json.loads(r[1] or "{}") for r in rows]
    known_stroller=[s["stroller_access"] for s in signals if s.get("stroller_access") is not None]
    stroller_rate=(sum(known_stroller)/len(known_stroller)) if known_stroller else None
    indoor=sum(1 for s in signals if s.get("indoor") is True)
    return {"score":round(category_score,1),"attraction_count":n,"category_count":len(categories),
            "categories":sorted(categories),"stroller_access_observations":len(known_stroller),
            "stroller_access_rate":round(stroller_rate,3) if stroller_rate is not None else None,
            "indoor_attraction_count":indoor,
            "note":"Proxy based on mapped attraction variety/count only; not a verified child-suitability assessment."}
