"""Polite, cached OpenStreetMap Overpass client for destination attraction enrichment.

One request at a time; no background scheduler and no API key. Respect the
public service policy and configure a private/hosted endpoint for production.
"""
from __future__ import annotations
import hashlib, json, time, urllib.parse, urllib.request, urllib.error
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from ares.enrichment import normalize_overpass, persist_attractions

DEFAULT_ENDPOINT = "https://overpass-api.de/api/interpreter"

@dataclass
class FetchResult:
    destination_id: str
    status: str
    cache_hit: bool
    element_count: int
    attraction_count: int
    retrieved_at: str
    payload_sha256: str | None = None
    error: str | None = None


def build_query(lat: float, lon: float, radius_m: int = 15000) -> str:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid destination coordinates")
    if not (1000 <= radius_m <= 50000):
        raise ValueError("radius_m must be between 1km and 50km")
    selectors = [
        '"leisure"="park"', '"leisure"="garden"', '"leisure"="nature_reserve"',
        '"natural"="beach"', '"tourism"="zoo"', '"tourism"="aquarium"',
        '"tourism"="museum"', '"tourism"="gallery"', '"tourism"="theme_park"',
        '"leisure"="water_park"', '"tourism"="viewpoint"', '"leisure"="playground"',
        '"amenity"="marketplace"'
    ]
    blocks=[]
    for selector in selectors:
        blocks += [f"node(around:{radius_m},{lat},{lon})[{selector}];",
                   f"way(around:{radius_m},{lat},{lon})[{selector}];",
                   f"relation(around:{radius_m},{lat},{lon})[{selector}];"]
    return "[out:json][timeout:60];(" + "".join(blocks) + ");out center tags;"

class OverpassClient:
    def __init__(self, endpoint=DEFAULT_ENDPOINT, user_agent="ARES-Destination-Enrichment/0.6 (contact: configure-your-contact)",
                 timeout=75, ttl_hours=168, min_interval_seconds=12, opener=None, clock=None, sleeper=None):
        self.endpoint=endpoint; self.user_agent=user_agent; self.timeout=timeout
        self.ttl=timedelta(hours=ttl_hours); self.min_interval=min_interval_seconds
        self.opener=opener or urllib.request.urlopen; self.clock=clock or (lambda: datetime.now(timezone.utc))
        self.sleeper=sleeper or time.sleep; self._last_request=0.0

    def _request(self, query):
        body=urllib.parse.urlencode({"data":query}).encode()
        req=urllib.request.Request(self.endpoint,data=body,headers={"User-Agent":self.user_agent,"Accept":"application/json","Content-Type":"application/x-www-form-urlencoded"},method="POST")
        now=time.monotonic(); wait=self.min_interval-(now-self._last_request)
        if wait>0: self.sleeper(wait)
        self._last_request=time.monotonic()
        with self.opener(req,timeout=self.timeout) as resp:
            if resp.status != 200: raise RuntimeError(f"Overpass HTTP {resp.status}")
            data=resp.read()
        payload=json.loads(data.decode("utf-8"))
        if not isinstance(payload.get("elements"),list): raise ValueError("Overpass response missing elements array")
        return payload

    def fetch_destination(self, conn, destination_id, lat, lon, radius_m=15000, force=False):
        now=self.clock().astimezone(timezone.utc); now_s=now.isoformat()
        query=build_query(float(lat),float(lon),int(radius_m))
        key=hashlib.sha256(f"{self.endpoint}|{query}".encode()).hexdigest()
        cached=conn.execute("SELECT payload_json,retrieved_at,payload_sha256 FROM enrichment_fetch_cache WHERE cache_key=?",(key,)).fetchone()
        if cached and not force:
            try: fresh=datetime.fromisoformat(cached["retrieved_at"]) + self.ttl > now
            except Exception: fresh=False
            if fresh:
                payload=json.loads(cached["payload_json"])
                attractions=normalize_overpass(payload,None)
                count=_associate_and_persist(conn,destination_id,lat,lon,radius_m,attractions,now_s)
                return FetchResult(destination_id,"success",True,len(payload["elements"]),count,cached["retrieved_at"],cached["payload_sha256"])
        try:
            payload=self._request(query)
            raw=json.dumps(payload,ensure_ascii=False,separators=(",",":"))
            digest=hashlib.sha256(raw.encode()).hexdigest()
            conn.execute("""INSERT INTO enrichment_fetch_cache(cache_key,provider,request_json,payload_json,payload_sha256,retrieved_at,expires_at,http_status)
            VALUES(?,?,?,?,?,?,?,200) ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json,
            payload_sha256=excluded.payload_sha256,retrieved_at=excluded.retrieved_at,expires_at=excluded.expires_at,http_status=200,error_message=NULL""",
            (key,"openstreetmap_overpass",json.dumps({"lat":lat,"lon":lon,"radius_m":radius_m}),raw,digest,now_s,(now+self.ttl).isoformat()))
            attractions=normalize_overpass(payload,None)
            count=_associate_and_persist(conn,destination_id,lat,lon,radius_m,attractions,now_s)
            return FetchResult(destination_id,"success",False,len(payload["elements"]),count,now_s,digest)
        except Exception as exc:
            conn.execute("""INSERT INTO enrichment_fetch_cache(cache_key,provider,request_json,retrieved_at,expires_at,http_status,error_message)
            VALUES(?,?,?,?,?,0,?) ON CONFLICT(cache_key) DO UPDATE SET retrieved_at=excluded.retrieved_at,error_message=excluded.error_message,http_status=0""",
            (key,"openstreetmap_overpass",json.dumps({"lat":lat,"lon":lon,"radius_m":radius_m}),now_s,(now+timedelta(minutes=15)).isoformat(),str(exc)[:1000]))
            return FetchResult(destination_id,"error",False,0,0,now_s,error=str(exc))

def _distance_m(lat1,lon1,lat2,lon2):
    import math
    p1,p2=math.radians(lat1),math.radians(lat2); dp=math.radians(lat2-lat1); dl=math.radians(lon2-lon1)
    a=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 6371000*2*math.atan2(math.sqrt(a),math.sqrt(1-a))

def _associate_and_persist(conn,destination_id,lat,lon,radius_m,attractions,retrieved_at):
    # Only associate records with actual coordinates inside the requested radius.
    accepted=[]
    for a in attractions:
        if a.latitude is None or a.longitude is None: continue
        distance=_distance_m(float(lat),float(lon),a.latitude,a.longitude)
        if distance <= radius_m:
            accepted.append(a)
    persist_attractions(conn,accepted,retrieved_at)
    for a in accepted:
        from ares.enrichment import _id
        aid=_id(a.provider,a.provider_id)
        conn.execute("""INSERT INTO destination_attraction(destination_id,attraction_id,association_method,confidence,created_at)
        VALUES(?,?,?,?,?) ON CONFLICT(destination_id,attraction_id) DO UPDATE SET association_method=excluded.association_method,
        confidence=excluded.confidence""",(destination_id,aid,"overpass_radius",0.85,retrieved_at))
    return len(accepted)
