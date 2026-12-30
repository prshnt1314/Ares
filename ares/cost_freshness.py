"""Freshness assessment for the underlying observations in a trip-cost estimate."""
from __future__ import annotations
import os
from datetime import datetime, timezone

def _parse(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None

def assess_cost_freshness(flight_observed_at, accommodation_observed_at, now=None):
    """Both components need timezone-aware source timestamps to call the estimate fresh."""
    threshold = max(1, int(os.getenv("ARES_COST_FRESH_HOURS", "72")))
    current = now or datetime.now(timezone.utc)
    flight = _parse(flight_observed_at)
    stay = _parse(accommodation_observed_at)
    flight_age = None if flight is None else round(max(0.0, (current-flight).total_seconds()/3600), 1)
    stay_age = None if stay is None else round(max(0.0, (current-stay).total_seconds()/3600), 1)
    if flight is None or stay is None:
        missing = []
        if flight is None: missing.append("flight observation timestamp missing or invalid")
        if stay is None: missing.append("accommodation observation timestamp missing or invalid")
        return {"status":"unverified","threshold_hours":threshold,"flight_age_hours":flight_age,
                "accommodation_age_hours":stay_age,"reason":"; ".join(missing)}
    status = "fresh" if max(flight_age, stay_age) <= threshold else "stale"
    reason = ("both source observations are within the freshness threshold" if status == "fresh"
              else "one or more source observations exceed the freshness threshold")
    return {"status":status,"threshold_hours":threshold,"flight_age_hours":flight_age,
            "accommodation_age_hours":stay_age,"reason":reason}
