"""Explainable ARES destination scoring; desirability and evidence confidence stay separate."""
from __future__ import annotations
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import exp
from typing import Mapping

from ares.airports import distance_km
from ares.climate import trip_weather
from ares.enrichment import things_to_do_score
from ares.journey import assess_usable_time
from ares.pricing import percentile
from ares.visa_table import visa_answer

SCORE_VERSION = "1.0.0"
DEFAULT_WEIGHTS = {
    "flight_price": 0.40,
    "weather": 0.20,
    "visa_ease": 0.20,
    "flight_convenience": 0.15,
    "family_things": 0.05,
}
LABELS = {
    "flight_price": "Flight price", "weather": "Weather", "visa_ease": "Visa ease",
    "flight_convenience": "Flight convenience", "family_things": "Family things to do",
}
VISA_EASE = {"domestic": 100, "visa_free": 100, "eta": 90, "visa_on_arrival": 80, "evisa": 60, "visa_required": 20}
VISA_WORDS = {"domestic": "no visa needed at home", "visa_free": "no visa needed", "eta": "free online permit",
              "visa_on_arrival": "visa on arrival", "evisa": "e-visa", "visa_required": "visa needed in advance"}
MAX_FEEDBACK_POINTS = 8.0

@dataclass(frozen=True)
class FeatureEvidence:
    score: float | None
    observed_at: str | None = None
    source_quality: float = 0.7       # 0..1
    validation_quality: float = 0.7   # 0..1
    note: str = ""
    temporal_class: str = "current"   # current, historical_baseline, user_input

@dataclass
class DestinationScore:
    destination_id: str
    destination_name: str
    desirability_score: float | None
    evidence_confidence: float
    component_scores: dict[str, float | None]
    applied_weights: dict[str, float]
    confidence_breakdown: dict[str, float]
    evidence_notes: list[str]
    part_notes: dict[str, str] = field(default_factory=dict)
    missing: dict[str, str] = field(default_factory=dict)
    feedback_points: float = 0.0


def _clamp(v, lo=0.0, hi=100.0): return max(lo, min(hi, float(v)))

def _freshness(e: FeatureEvidence, now: datetime) -> float:
    if e.temporal_class == "historical_baseline": return 0.35
    if e.temporal_class == "user_input": return 1.0
    if not e.observed_at: return 0.25
    try:
        dt = datetime.fromisoformat(e.observed_at.replace("Z", "+00:00"))
        if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (now - dt).total_seconds() / 86400)
    except (ValueError, TypeError): return 0.2
    return exp(-age_days / 14.0)


def score_destination(destination_id: str, destination_name: str,
                      evidence: Mapping[str, FeatureEvidence],
                      weights: Mapping[str, float] | None = None,
                      now: datetime | None = None) -> DestinationScore:
    """Compute weighted desirability over available features and independent confidence.

    Missing dimensions are excluded and remaining weights renormalized. Confidence
    separately reflects coverage, freshness, validation and source quality.
    """
    w = dict(weights or DEFAULT_WEIGHTS)
    if any(v < 0 for v in w.values()) or sum(w.values()) <= 0:
        raise ValueError("Weights must be non-negative with a positive sum")
    now = now or datetime.now(timezone.utc)
    valid = {k: e for k, e in evidence.items() if k in w and e.score is not None}
    total_w = sum(w[k] for k in valid)
    components = {k: (_clamp(e.score) if k in valid else None) for k, e in ((k, evidence.get(k)) for k in w)}
    applied = {k: (w[k] / total_w if k in valid and total_w else 0.0) for k in w}
    desirability = (sum(components[k] * applied[k] for k in valid) if valid else None)

    coverage = sum(w[k] for k in valid) / sum(w.values())
    if valid:
        freshness = sum(applied[k] * _freshness(e, now) for k, e in valid.items())
        validation = sum(applied[k] * _clamp(e.validation_quality, 0, 1) for k, e in valid.items())
        source = sum(applied[k] * _clamp(e.source_quality, 0, 1) for k, e in valid.items())
    else:
        freshness = validation = source = 0.0
    # Confidence is a 0..100 evidence-quality indicator, never a desirability multiplier.
    confidence = 100 * (0.30 * coverage + 0.25 * freshness + 0.25 * validation + 0.20 * source)
    notes = [f"{k}: {e.note}" for k, e in valid.items() if e.note]
    missing = [k for k in w if k not in valid]
    if missing: notes.append("Not scored (no usable evidence): " + ", ".join(missing))
    return DestinationScore(destination_id, destination_name,
        round(desirability, 1) if desirability is not None else None,
        round(confidence, 1), {k: round(v, 1) if v is not None else None for k, v in components.items()},
        {k: round(v, 4) for k, v in applied.items()},
        {"coverage": round(coverage*100,1), "freshness": round(freshness*100,1),
         "validation": round(validation*100,1), "source_quality": round(source*100,1)}, notes,
        {k: e.note for k, e in valid.items()})


def cheapness(price: float, others: list[float]) -> float:
    """50 at the usual (median) price, 100 at half of it or less, 0 at one and a half times it or more."""
    usual = percentile(others, .5)
    return _clamp(50 + 100 * (usual - price) / usual)


def convenience(stops: int | None, minutes: float | None, arrival_hour: int | None) -> float | None:
    """Half stops, 30% journey length, 20% arriving at a reasonable hour; unknown parts are left out."""
    parts = []
    if stops is not None:
        parts.append((.5, {0: 100, 1: 60, 2: 25}.get(int(stops), 0)))
    if minutes is not None:
        parts.append((.3, _clamp(100 * (20 * 60 - minutes) / (18 * 60))))
    if not parts:
        return None
    if arrival_hour is not None:
        parts.append((.2, 0 if arrival_hour >= 22 or arrival_hour < 6 else 100))
    return sum(weight * score for weight, score in parts) / sum(weight for weight, _ in parts)


def _journeys(conn, itinerary_ids: list[str]) -> dict[str, tuple[float | None, int | None]]:
    """Outbound minutes door to door between airports, and the local arrival hour."""
    if not itinerary_ids:
        return {}
    legs: dict[str, list] = {}
    for row in conn.execute(f"""SELECT * FROM flight_leg WHERE leg_type='outbound'
            AND itinerary_id IN ({','.join('?' for _ in itinerary_ids)}) ORDER BY leg_order""", itinerary_ids).fetchall():
        legs.setdefault(row["itinerary_id"], []).append(dict(row))
    out = {}
    for itinerary_id, rows in legs.items():
        journey = assess_usable_time(rows)
        minutes = journey["outbound_elapsed_minutes"]
        arrival = rows[-1]["arrival_at"]
        try:
            hour = datetime.fromisoformat(arrival.replace("Z", "+00:00")).hour if arrival and len(arrival) > 10 else None
        except ValueError:
            hour = None
        out[itinerary_id] = (minutes if minutes is not None else journey["outbound_journey_minutes"], hour)
    return out


def _comparable_places(destination: dict, fares, current: dict) -> list[float]:
    """Prices from the same source for places at a similar distance, home and abroad kept apart."""
    fare = current[destination["id"]]
    distance = _distance(destination, fares)
    prices = []
    for other in fares.destinations:
        other_fare = current[other["id"]]
        if other["id"] == destination["id"] or other_fare.get("source") != fare["source"]:
            continue
        other_distance = _distance(other, fares)
        if (other["country_code"] == "IN") == (destination["country_code"] == "IN") and distance and other_distance \
                and .6 <= other_distance / distance <= 1.67:
            prices.append(float(other_fare["price"]))
    return prices


def _distance(destination: dict, fares) -> float | None:
    codes = destination["airport_codes"]
    return distance_km(fares.trip["origin_airport"], codes[0]) if codes else None


def build_trip_scores(conn, fares) -> list[DestinationScore]:
    """Score every destination for one trip. Without a fare there is no score."""
    trip_id = fares.trip["id"]
    current = {item["id"]: fares.current(item["id"]) for item in fares.destinations}
    journeys = _journeys(conn, [fare["itinerary_id"] for fare in current.values() if fare.get("itinerary_id")])
    weather = trip_weather(conn, fares.trip["outbound_date"], fares.trip["return_date"])
    things = {row["destination_id"]: (row["attractions"], row["categories"]) for row in conn.execute(
        """SELECT da.destination_id,COUNT(*) AS attractions,COUNT(DISTINCT a.category) AS categories
           FROM destination_attraction da JOIN attraction a ON a.id=da.attraction_id GROUP BY da.destination_id""").fetchall()}
    feedback = {row["destination_id"]: (int(row["positive"] or 0), int(row["negative"] or 0)) for row in conn.execute(
        """SELECT destination_id,SUM(CASE WHEN feedback_type IN ('interested','saved') THEN 1 ELSE 0 END) AS positive,
           SUM(CASE WHEN feedback_type IN ('not_interested','dismissed') THEN 1 ELSE 0 END) AS negative
           FROM trip_feedback WHERE trip_search_id=? GROUP BY destination_id""", (trip_id,)).fetchall()}
    scores = []
    for destination in fares.destinations:
        did, fare = destination["id"], current[destination["id"]]
        evidence, missing = {}, {}
        if fare["status"] == "none":
            missing["flight_price"] = missing["flight_convenience"] = "no fare found yet"
        else:
            earlier = fares.earlier_prices(did, fare)
            others = [] if len(earlier) >= 5 else _comparable_places(destination, fares, current)
            if len(earlier) >= 5:
                evidence["flight_price"] = FeatureEvidence(cheapness(fare["price"], earlier), fare["found_at"], .7, .7,
                    f"compared with {len(earlier)} earlier days of prices on this route")
            elif len(others) >= 2:
                evidence["flight_price"] = FeatureEvidence(cheapness(fare["price"], others), fare["found_at"], .7, .5,
                    f"compared with {len(others)} places at a similar distance")
            else:
                missing["flight_price"] = "not enough earlier prices or similar places to compare with"
            minutes, hour = journeys.get(fare.get("itinerary_id"), (fare.get("duration_minutes"), None))
            value = convenience(fare["stops"], minutes, hour)
            if value is None:
                missing["flight_convenience"] = "stops and journey time are unknown"
            else:
                stops = "stops unknown" if fare["stops"] is None else "nonstop" if fare["stops"] == 0 \
                    else f"{fare['stops']} stop{'s' if fare['stops'] > 1 else ''}"
                length = f", {int(minutes) // 60}h {int(minutes) % 60:02d}m" if minutes is not None else ""
                late = ", arrives late at night" if hour is not None and (hour >= 22 or hour < 6) else ""
                evidence["flight_convenience"] = FeatureEvidence(value, fare["found_at"], .7, .6, stops + length + late)
        if did in weather:
            usual = weather[did]
            rain = f", {usual['rain_mm_per_day']:g} mm of rain a day" if usual["rain_mm_per_day"] is not None else ""
            evidence["weather"] = FeatureEvidence(usual["score"], usual["retrieved_at"], .8, .7,
                f"usually {usual['mean_temp_c']:g}°C{rain} on these dates", "historical_baseline")
        else:
            missing["weather"] = "past weather not loaded yet"
        visa = visa_answer(destination["country_code"], destination["country_name"],
                           fares.trip["outbound_date"], fares.today)
        if visa and visa["status"] in VISA_EASE:
            late = visa.get("too_late_to_apply")
            evidence["visa_ease"] = FeatureEvidence(0 if late else VISA_EASE[visa["status"]], visa.get("checked_at"), .8, .7,
                "the trip starts sooner than the visa usually takes" if late else VISA_WORDS[visa["status"]])
        else:
            missing["visa_ease"] = "no visa answer for this country"
        if did in things:
            count, categories = things[did]
            evidence["family_things"] = FeatureEvidence(things_to_do_score(count, categories), None, .45, .35,
                f"{count} mapped places of {categories} kinds")
        else:
            missing["family_things"] = "no mapped places yet"
        score = score_destination(did, destination["canonical_name"], evidence, now=fares.now)
        score.missing = missing
        if fare["status"] == "none":
            score.desirability_score = None
        positive, negative = feedback.get(did, (0, 0))
        points = max(-MAX_FEEDBACK_POINTS, min(MAX_FEEDBACK_POINTS, 2.0 * positive - 3.0 * negative))
        if points and score.desirability_score is not None:
            score.feedback_points = points
            score.desirability_score = round(_clamp(score.desirability_score + points), 1)
        scores.append(score)
    return sorted(scores, key=lambda x: (x.desirability_score is None, -(x.desirability_score or 0), x.destination_name))


def score_card(score: DestinationScore) -> dict:
    """What a destination card shows: the score, each part, and what is missing."""
    notes = score.part_notes
    return {"value": score.desirability_score,
            "parts": [{"key": key, "label": LABELS[key], "score": value, "weight": round(DEFAULT_WEIGHTS[key] * 100),
                       "note": notes.get(key, "")} for key, value in score.component_scores.items() if value is not None],
            "missing": [{"key": key, "label": LABELS[key], "reason": reason} for key, reason in score.missing.items()],
            "feedback_points": score.feedback_points, "hotels_included": False}


def save_scores(conn, trip_id: str, scores: list[DestinationScore]) -> None:
    """Keep a dated copy; pages always work the score out again from current fares."""
    now = datetime.now(timezone.utc).isoformat()
    for score in scores:
        sid = "dsc_" + hashlib.sha256(f"{trip_id}|{score.destination_id}|{SCORE_VERSION}".encode()).hexdigest()[:20]
        conn.execute("""INSERT INTO destination_score VALUES (?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(trip_search_id,destination_id,score_version) DO UPDATE SET
            desirability_score=excluded.desirability_score,evidence_confidence=excluded.evidence_confidence,
            component_scores_json=excluded.component_scores_json,applied_weights_json=excluded.applied_weights_json,
            confidence_breakdown_json=excluded.confidence_breakdown_json,evidence_notes_json=excluded.evidence_notes_json,
            computed_at=excluded.computed_at""",
            (sid, trip_id, score.destination_id, SCORE_VERSION, score.desirability_score, score.evidence_confidence,
             json.dumps(score.component_scores), json.dumps(score.applied_weights),
             json.dumps(score.confidence_breakdown), json.dumps(score.evidence_notes), now))
