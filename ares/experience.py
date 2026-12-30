"""Explainable destination experience classification and aggregate profiles.

All inferred fields are labelled heuristic. Explicit provider tags are retained and
never upgraded into verified child suitability. Durations are planning estimates,
not provider facts or opening-hour guarantees.
"""
from __future__ import annotations
import json, hashlib
from datetime import datetime, timezone
from typing import Any

EXPERIENCE_MAP = {
    "park_garden": {"relaxed", "outdoor", "family"},
    "beach": {"relaxed", "outdoor", "family"},
    "zoo_aquarium": {"family", "outdoor"},
    "museum_culture": {"cultural", "indoor"},
    "theme_park": {"adventure", "family", "outdoor"},
    "water_activity": {"adventure", "outdoor", "family"},
    "viewpoint": {"sightseeing", "outdoor"},
    "playground": {"family", "outdoor", "relaxed"},
    "market_shopping": {"shopping", "urban"},
}
# Planning bands are category heuristics, not sourced visit-duration facts.
DURATION_MINUTES = {
    "park_garden": (60, 120), "beach": (90, 180), "zoo_aquarium": (120, 240),
    "museum_culture": (60, 150), "theme_park": (240, 480),
    "water_activity": (120, 240), "viewpoint": (30, 75),
    "playground": (30, 90), "market_shopping": (60, 150),
}


def classify_attraction(category: str, tags: dict[str, Any] | None = None) -> dict[str, Any]:
    tags = {str(k): str(v) for k, v in (tags or {}).items()}
    kinds = set(EXPERIENCE_MAP.get(category, {"sightseeing"}))
    if tags.get("indoor") == "yes" or tags.get("building"):
        environment, env_source = "indoor", "explicit_tag"
    elif tags.get("indoor") == "no":
        environment, env_source = "outdoor", "explicit_tag"
    elif "indoor" in kinds:
        environment, env_source = "indoor", "category_heuristic"
    elif "outdoor" in kinds:
        environment, env_source = "outdoor", "category_heuristic"
    else:
        environment, env_source = None, "unknown"
    lo, hi = DURATION_MINUTES.get(category, (45, 120))
    # Explicit duration tags, if supplied, take precedence; malformed values remain estimated.
    duration_source = "category_heuristic"
    if tags.get("duration"):
        import re
        m = re.fullmatch(r"(\d+)\s*(min|mins|minutes|h|hr|hours)", tags["duration"].strip().lower())
        if m:
            n = int(m.group(1)) * (60 if m.group(2) in {"h", "hr", "hours"} else 1)
            lo = hi = n; duration_source = "explicit_provider_tag"
    age = tags.get("min_age") or tags.get("age_range")
    return {
        "experience_types": sorted(kinds), "environment": environment,
        "environment_evidence": env_source,
        "estimated_visit_minutes_min": lo, "estimated_visit_minutes_max": hi,
        "duration_evidence": duration_source,
        "age_suitability": age if age else None,
        "family_verified": False,
        "nightlife": False,
        "classification_version": "0.1.0",
    }


def enrich_attraction_experiences(conn) -> dict[str, int]:
    rows = conn.execute("SELECT id,category,tags_json FROM attraction ORDER BY id").fetchall()
    updated = 0
    for row in rows:
        tags = json.loads(row[2] or "{}")
        profile = classify_attraction(row[1], tags)
        conn.execute("UPDATE attraction SET experience_json=? WHERE id=?", (json.dumps(profile, ensure_ascii=False), row[0]))
        updated += 1
    return {"attractions_classified": updated}


def build_destination_experience_profile(conn, destination_id: str) -> dict[str, Any] | None:
    rows = conn.execute("""SELECT a.category,a.experience_json,a.family_signals_json,da.confidence
      FROM attraction a JOIN destination_attraction da ON da.attraction_id=a.id
      WHERE da.destination_id=?""", (destination_id,)).fetchall()
    if not rows: return None
    types=set(); categories=set(); envs={}; lo=hi=0; duration_n=0; explicit_duration=0
    stroller=[]; age=[]; verified=0; confidence=[]
    for category, exp_json, sig_json, assoc_conf in rows:
        categories.add(category); exp=json.loads(exp_json or "{}")
        types.update(exp.get("experience_types", [])); env=exp.get("environment")
        if env: envs[env]=envs.get(env,0)+1
        if exp.get("estimated_visit_minutes_min") is not None:
            lo += int(exp["estimated_visit_minutes_min"]); hi += int(exp["estimated_visit_minutes_max"]); duration_n += 1
        if exp.get("duration_evidence")=="explicit_provider_tag": explicit_duration += 1
        if exp.get("age_suitability"): age.append(exp["age_suitability"])
        if exp.get("family_verified"): verified += 1
        sig=json.loads(sig_json or "{}")
        if sig.get("stroller_access") is not None: stroller.append(bool(sig["stroller_access"]))
        confidence.append(float(assoc_conf))
    n=len(rows); variety=min(100.0, 20*len(types) + 8*len(categories))
    # Profile coverage is evidence completeness, not a claim that attractions are good.
    known_env=sum(envs.values()); coverage=(known_env + len(stroller) + len(age) + explicit_duration)/(4*n)
    return {
      "destination_id": destination_id, "attraction_count": n,
      "category_count": len(categories), "categories": sorted(categories),
      "experience_types": sorted(types), "experience_type_count": len(types),
      "experience_variety_score": round(variety,1),
      "environment_counts": envs,
      "estimated_total_visit_minutes_min": lo if duration_n else None,
      "estimated_total_visit_minutes_max": hi if duration_n else None,
      "duration_estimate_attraction_count": duration_n,
      "explicit_duration_count": explicit_duration,
      "stroller_access_observations": len(stroller),
      "stroller_access_positive_rate": round(sum(stroller)/len(stroller),3) if stroller else None,
      "age_suitability_observations": len(age), "family_verified_count": verified,
      "association_confidence_mean": round(sum(confidence)/len(confidence),3),
      "evidence_coverage": round(coverage,3),
      "limitations": ["Visit durations are category planning heuristics unless explicitly tagged.",
        "Mapped attraction volume and variety do not establish family suitability.",
        "No verified child-age or stroller suitability is inferred from missing tags."],
      "profile_version": "0.1.0",
    }


def persist_destination_profiles(conn, computed_at: str | None = None) -> int:
    computed_at=computed_at or datetime.now(timezone.utc).isoformat()
    ids=[r[0] for r in conn.execute("SELECT DISTINCT destination_id FROM destination_attraction")]
    count=0
    for did in ids:
        p=build_destination_experience_profile(conn,did)
        if not p: continue
        pid="dep_"+hashlib.sha256(f"{did}|{p['profile_version']}".encode()).hexdigest()[:20]
        conn.execute("""INSERT INTO destination_experience_profile
          (id,destination_id,profile_version,profile_json,computed_at) VALUES(?,?,?,?,?)
          ON CONFLICT(destination_id,profile_version) DO UPDATE SET profile_json=excluded.profile_json,computed_at=excluded.computed_at""",
          (pid,did,p["profile_version"],json.dumps(p,ensure_ascii=False),computed_at))
        count+=1
    return count
