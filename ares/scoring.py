"""Explainable ARES destination scoring; desirability and evidence confidence stay separate."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import date, datetime, timezone
from math import exp
from typing import Any, Mapping

DEFAULT_WEIGHTS = {
    "flight_affordability": 0.23,
    "stay_affordability": 0.18,
    "weather_comfort": 0.22,
    "travel_convenience": 0.12,
    "family_fit": 0.15,
    "experience_variety": 0.10,
}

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
         "validation": round(validation*100,1), "source_quality": round(source*100,1)}, notes)


def _price_score(value: float, low: float, high: float) -> float:
    if high <= low: return 75.0
    return _clamp(100 - 100 * (value-low)/(high-low))

def _weather_score(rows: list[dict[str, Any]]) -> float | None:
    usable=[r for r in rows if r.get('mean_temp_c') is not None]
    if not usable: return None
    vals=[]
    for r in usable:
        t=float(r['mean_temp_c']); rain=max(0.0,float(r.get('precipitation_mm') or 0))
        # User's preferred daytime/mean range: 15–22C; smooth penalty outside it.
        temp=max(0,100-7*max(15-t,0)-7*max(t-22,0))
        vals.append(_clamp(temp - min(rain*2,35)))
    return sum(vals)/len(vals)


def build_phase0_scores(db_path: str, trip_search_id: str) -> list[DestinationScore]:
    """Build transparent indicative scores from persisted Phase 0 observations.

    Weather is historical 2023 baseline, not a 2027 forecast. Hotel prices are
    indicative even when occupancy/taxes are unverified. Family fit is not inferred.
    """
    from ares.database import connect_database
    from ares.destination_catalog import load_destination_catalog
    from ares.identity import normalize_name
    c=connect_database(db_path)
    catalogue_names = [normalize_name(item["name"]) for item in load_destination_catalog()]
    placeholders = ",".join("?" for _ in catalogue_names)
    dests=c.execute(f'''SELECT DISTINCT d.* FROM destination d
        JOIN destination_alias da ON da.destination_id=d.id AND da.normalized_alias IN ({placeholders})
        WHERE d.id IN (
        SELECT destination_id FROM search_destination WHERE trip_search_id=? UNION
        SELECT destination_id FROM flight_search WHERE trip_search_id=? )
        ORDER BY d.canonical_name''',(*catalogue_names,trip_search_id,trip_search_id)).fetchall()
    raw=[]
    for d in dests:
        fs=c.execute('''SELECT fi.quoted_total,fi.stops,fi.total_duration_minutes,fi.currency,fi.quote_scope,
            fs.searched_at FROM flight_search fs JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
            WHERE fs.trip_search_id=? AND fs.destination_id=? AND fs.adults=2 AND fs.children=2
            AND fi.quoted_total IS NOT NULL AND fs.destination_airport NOT IN ('')''',(trip_search_id,d['id'])).fetchall()
        airport_codes=__import__('json').loads(d['airport_codes_json'] or '[]')
        code=airport_codes[0] if airport_codes else None
        hotels=[]
        if code:
            rows=c.execute('''SELECT ao.total_price,ao.currency,ao.occupancy_status,ao.tax_status,ao.retrieved_at,
                so.raw_payload_uri FROM accommodation_offer ao
                JOIN source_observation so ON so.id=ao.source_observation_id
                WHERE ao.trip_search_id=? AND ao.total_price IS NOT NULL''',(trip_search_id,)).fetchall()
            suffix=f"hotel_{code.lower()}.json"
            hotels=[x for x in rows if (x['raw_payload_uri'] or '').lower().endswith(suffix)]
        wx=c.execute('SELECT mean_temp_c,precipitation_mm,retrieved_at FROM weather_observation WHERE destination_id=? AND data_type="historical"',(d['id'],)).fetchall()
        raw.append({'d':d,'flights':fs,'hotels':hotels,'weather':wx})
    # Flight and hotel prices are ranked relative to observed sample values, not market benchmarks.
    flight_values=[min(float(x['quoted_total']) for x in r['flights']) for r in raw if r['flights']]
    hotel_values=[min(float(x['total_price']) for x in r['hotels']) for r in raw if r['hotels']]
    fl,fh=(min(flight_values),max(flight_values)) if flight_values else (0,0)
    hl,hh=(min(hotel_values),max(hotel_values)) if hotel_values else (0,0)
    out=[]
    for r in raw:
        d=r['d']; ev={}
        if r['flights']:
            best=min(r['flights'],key=lambda x:float(x['quoted_total']))
            ev['flight_affordability']=FeatureEvidence(_price_score(float(best['quoted_total']),fl,fh),best['searched_at'],.7,.55,
                f"Lowest observed provider quote ₹{float(best['quoted_total']):,.0f}; relative to this small Phase 0 sample. Round-trip label is provider-reported, unverified.")
            stops=best['stops']; dur=best['total_duration_minutes']
            if stops is not None:
                s=100 if int(stops)==0 else (75 if int(stops)==1 else max(25,65-15*(int(stops)-1)))
                if dur: s-=max(0,(float(dur)-120)/30)
                ev['travel_convenience']=FeatureEvidence(_clamp(s),best['searched_at'],.7,.55,
                    f"Based on observed lowest-price option: {stops} stop(s); duration {dur if dur is not None else 'unknown'} minutes.")
        if r['hotels']:
            best=min(r['hotels'],key=lambda x:float(x['total_price']))
            ev['stay_affordability']=FeatureEvidence(_price_score(float(best['total_price']),hl,hh),best['retrieved_at'],.55,.4,
                f"Lowest displayed hotel total ₹{float(best['total_price']):,.0f}; occupancy={best['occupancy_status']}, taxes={best['tax_status']}.")
        if r['weather']:
            wxrows=[dict(x) for x in r['weather']]
            val=_weather_score(wxrows)
            if val is not None:
                ev['weather_comfort']=FeatureEvidence(val,wxrows[-1]['retrieved_at'],.65,.55,
                    "Historical 12–18 April 2023 weather baseline; not a 2027 forecast.","historical_baseline")
        # Family-fit is only populated when destination-attraction links exist.
        try:
            from .enrichment import family_fit_evidence
            fit=family_fit_evidence(c,d['id'])
        except Exception:
            fit=None
        if fit:
            ev['family_fit']=FeatureEvidence(fit['score'],None,.45,.35,
                fit['note'] + f" Mapped attractions: {fit['attraction_count']} across {fit['category_count']} categories.","current")
        profile_row=c.execute("SELECT profile_json,computed_at FROM destination_experience_profile WHERE destination_id=? AND profile_version='0.1.0'",(d['id'],)).fetchone()
        if profile_row:
            profile=__import__('json').loads(profile_row['profile_json'])
            ev['experience_variety']=FeatureEvidence(profile['experience_variety_score'],profile_row['computed_at'],.55,.45,
                f"Mapped experience variety across {profile['experience_type_count']} experience types and {profile['category_count']} attraction categories. Visit durations are planning estimates; family suitability is not verified.","current")
        out.append(score_destination(d['id'],d['canonical_name'],ev))
    c.close()
    return sorted(out,key=lambda x:(x.desirability_score is None,-(x.desirability_score or 0),-x.evidence_confidence))


def to_dict(score: DestinationScore): return asdict(score)
