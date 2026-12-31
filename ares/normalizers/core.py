"""Pure-Python normalizers for retained travel observations and public data providers.

No network access and no database writes occur here. Functions return normalized
records so callers can persist them transactionally and retain raw JSON separately.
"""
from __future__ import annotations
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import uuid

PARSER_VERSION = "0.1.0"

def uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"

def iso_now():
    return datetime.now(timezone.utc).isoformat()

def as_float(v):
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None

def as_int(v):
    try:
        return int(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None

def payload_hash(payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(raw.encode("utf-8")).hexdigest()

def make_observation(provider, kind, payload, retrieved_at=None, raw_payload_uri=None,
                     http_status=200, provider_status=None, request_key=None):
    return {
        "id": uid("obs"), "provider": provider, "kind": kind,
        "request_key": request_key, "http_status": http_status,
        "provider_status": provider_status, "retrieved_at": retrieved_at or iso_now(),
        "raw_payload_uri": raw_payload_uri, "raw_payload_sha256": payload_hash(payload),
        "parser_version": PARSER_VERSION, "error_message": None,
        "metadata_json": "{}"
    }

def normalize_explore(payload, trip_search_id, source_observation_id, source_name):
    rows = []
    for rank, d in enumerate(payload.get("destinations") or [], start=1):
        coords = d.get("gps_coordinates") or {}
        rows.append({
            "id": uid("sd"), "trip_search_id": trip_search_id,
            "destination_id": d.get("destination_id") or uid("dst"),
            "canonical_name": d.get("name"),
            "country_name": d.get("country"),
            "latitude": as_float(coords.get("latitude")),
            "longitude": as_float(coords.get("longitude")),
            "image_url": d.get("thumbnail"),
            "discovery_source": source_name,
            "provider_destination_id": d.get("destination_id"),
            "airport_code": ((d.get("destination_airport") or {}).get("code") if isinstance(d.get("destination_airport"), dict) else None),
            "discovered_start_date": d.get("start_date"),
            "discovered_end_date": d.get("end_date"),
            "discovery_rank": rank,
            "source_observation_id": source_observation_id
        })
    return rows

def _flight_options(payload):
    for group in ("best_flights", "other_flights"):
        for idx, opt in enumerate(payload.get(group) or []):
            yield group, idx, opt

def _segments(option):
    # Stage 1 Google Flights uses "flights"; some normalized Stage 2 summaries use "segments".
    return option.get("flights") or option.get("segments") or []

def _airport_id(segment, key):
    airport = segment.get(key) or segment.get(key.replace("_airport", "")) or {}
    return airport.get("id") if isinstance(airport, dict) else None

def _flight_leg(option, itinerary_id, leg_type, source_observation_id):
    segs = _segments(option)
    first, last = (segs[0], segs[-1]) if segs else ({}, {})
    dep = first.get("departure_airport") or first.get("departure") or {}
    arr = last.get("arrival_airport") or last.get("arrival") or {}
    duration = option.get("total_duration")
    if duration is None:
        duration = option.get("total_duration_minutes")
    if duration is None:
        duration = sum(as_int(s.get("duration")) or 0 for s in segs) or None
    return {
        "id": uid("leg"), "itinerary_id": itinerary_id, "leg_type": leg_type,
        "leg_order": 1,
        "departure_airport": dep.get("id"), "arrival_airport": arr.get("id"),
        "departure_at": dep.get("time"), "arrival_at": arr.get("time"),
        "duration_minutes": as_int(duration),
        "segments_json": json.dumps(segs, ensure_ascii=False),
        "source_observation_id": source_observation_id
    }

def normalize_flights(payload, flight_search_id, source_observation_id, leg_type="outbound"):
    itineraries, legs = [], []
    currency = (payload.get("search_parameters") or {}).get("currency") or "INR"
    for group, idx, opt in _flight_options(payload):
        itinerary_id = uid("fit")
        segs = _segments(opt)
        airlines = sorted({s.get("airline") for s in segs if s.get("airline")})
        stops = opt.get("stops")
        if stops is None:
            stops = len(segs) - 1 if segs else None
        price = as_float(opt.get("price"))
        baggage_evidence = []
        for segment in segs:
            for item in (segment.get("extensions") or []):
                if isinstance(item, str) and any(k in item.lower() for k in ("baggage", "carry-on", "carry on")):
                    baggage_evidence.append(item)
        baggage_status = "unknown"
        if any(("not included" in x.lower() or "extra fee" in x.lower() or "fee applies" in x.lower() or "extra" in x.lower()) for x in baggage_evidence):
            baggage_status = "provider_reported_extra_or_excluded"
        elif any(("included" in x.lower() or "allowance" in x.lower()) for x in baggage_evidence):
            baggage_status = "provider_reported_included"
        # Providers may attach the layover descriptor to either adjacent segment.
        layovers = [s.get("layover") for s in segs if isinstance(s.get("layover"), dict)]
        airport_changes = []
        for previous, following in zip(segs, segs[1:]):
            arrival = (previous.get("arrival_airport") or {}).get("id")
            departure = (following.get("departure_airport") or {}).get("id")
            if arrival and departure and arrival != departure:
                airport_changes.append({"from": arrival, "to": departure})
        friction = {
            "stops": as_int(stops),
            "layovers": layovers,
            "airport_changes": airport_changes,
            "overnight_connection": "unknown",
            "evidence_source": "provider_segment_payload",
            "evidence_status": "partial" if (layovers or airport_changes) else "limited"
        }
        itineraries.append({
            "id": itinerary_id, "flight_search_id": flight_search_id,
            "baggage_status": baggage_status,
            "baggage_evidence_json": json.dumps(baggage_evidence, ensure_ascii=False),
            "friction_json": json.dumps(friction, ensure_ascii=False),
            "provider_option_key": f"{group}:{idx}",
            "quoted_total": price, "currency": currency,
            # Legacy flight payloads label these options "Round trip"; preserve the provider's
            # stated scope, but don't infer taxes or add prices from return-token calls.
            "quote_scope": "provider_round_trip_label" if opt.get("type") == "Round trip" else "provider_unspecified",
            "stops": as_int(stops),
            "total_duration_minutes": as_int(opt.get("total_duration") or opt.get("total_duration_minutes")),
            "airlines_json": json.dumps(airlines),
            "price_confidence": "provider_reported_unverified",
            "source_observation_id": source_observation_id
        })
        legs.append(_flight_leg(opt, itinerary_id, leg_type, source_observation_id))
    return {"itineraries": itineraries, "legs": legs}

def normalize_hotels(payload, trip_search_id, destination_id, party_id,
                     source_observation_id, retrieved_at=None):
    params = payload.get("search_parameters") or {}
    adults = as_int(params.get("adults")) or 1
    children = as_int(params.get("children")) or 0
    ages_raw = params.get("children_ages") or ""
    ages = [int(x) for x in re.findall(r"\d+", str(ages_raw))]
    check_in, check_out = params.get("check_in_date"), params.get("check_out_date")
    currency = params.get("currency") or "INR"
    now = retrieved_at or iso_now()
    properties, offers = [], []
    for idx, p in enumerate(payload.get("properties") or []):
        coords = p.get("gps_coordinates") or {}
        prop_id = p.get("property_token") or f"unkeyed:{idx}:{p.get('name','unknown')}"
        prices = p.get("prices") or []
        explicit_guest_counts = [as_int(x.get("num_guests")) for x in prices if x.get("num_guests") is not None]
        if explicit_guest_counts and adults + children in explicit_guest_counts:
            occupancy = "confirmed"
        elif explicit_guest_counts:
            occupancy = "mismatch"
        else:
            occupancy = "provider_unspecified"
        total_obj = p.get("total_rate") or {}
        nightly_obj = p.get("rate_per_night") or {}
        total = as_float(total_obj.get("extracted_display_price"))
        nightly = as_float(nightly_obj.get("extracted_display_price"))
        state = "observed" if total is not None else ("parse_failed" if total_obj.get("display_price") else "not_returned")
        if occupancy != "confirmed" and total is not None:
            state = "occupancy_unverified" if occupancy == "provider_unspecified" else "occupancy_mismatch"
        properties.append({
            "id": uid("prop"), "canonical_name": p.get("name") or "Unnamed property",
            "property_type": p.get("type"), "latitude": as_float(coords.get("latitude")),
            "longitude": as_float(coords.get("longitude")), "address": p.get("address"),
            "rating": as_float(p.get("overall_rating") or p.get("rating")),
            "image_url": ((p.get("images") or [{}])[0].get("thumbnail")),
            "provider_property_id": prop_id,
            "provider": "Legacy hotel provider", "created_at": now, "updated_at": now
        })
        offers.append({
            "id": uid("offer"), "property_id": properties[-1]["id"], "provider_property_key": prop_id,
            "trip_search_id": trip_search_id, "property_name": p.get("name"),
            "party_id": party_id, "check_in": check_in, "check_out": check_out,
            "adults": adults, "children": children, "child_ages_json": json.dumps(ages),
            "total_price": total, "nightly_price": nightly, "currency": currency,
            "tax_status": "unknown", "occupancy_status": occupancy,
            "price_state": state,
            "cancellation_status": "free_cancellation" if any(x.get("free_cancellation") for x in prices) else "unknown",
            "provider_offer_name": ", ".join(sorted({x.get("source","") for x in prices if x.get("source")})) or None,
            "source_observation_id": source_observation_id, "retrieved_at": now
        })
    return {"properties": properties, "offers": offers}

def normalize_weather(payload, destination_id, source_observation_id, retrieved_at=None,
                      data_type="historical"):
    daily = payload.get("daily") or {}
    dates = daily.get("time") or []
    out = []
    for i, day in enumerate(dates):
        def at(key):
            values = daily.get(key) or []
            return as_float(values[i]) if i < len(values) else None
        out.append({
            "id": uid("wx"), "destination_id": destination_id,
            "observation_date": day, "data_type": data_type,
            "mean_temp_c": at("temperature_2m_mean"),
            "min_temp_c": at("temperature_2m_min"),
            "max_temp_c": at("temperature_2m_max"),
            "precipitation_mm": at("precipitation_sum"),
            "provider": "Open-Meteo", "retrieved_at": retrieved_at or iso_now(),
            "source_observation_id": source_observation_id
        })
    return out

def normalize_fx(payload, source_observation_id, retrieved_at=None):
    base, rate_date = payload.get("base"), payload.get("date")
    out = []
    for quote, rate in (payload.get("rates") or {}).items():
        value = as_float(rate)
        if value is None: continue
        out.append({
            "id": uid("fx"), "base_currency": base, "quote_currency": quote,
            "rate": value, "rate_date": (payload.get("dates") or {}).get(quote, rate_date),
            "retrieved_at": retrieved_at or iso_now(), "provider": "Frankfurter",
            "source_observation_id": source_observation_id
        })
    return out
