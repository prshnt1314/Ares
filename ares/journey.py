"""Evidence-based journey burden and usable destination-time calculations."""
from __future__ import annotations

from datetime import datetime
from typing import Any


def _aware_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None and parsed.utcoffset() is not None else None


def assess_usable_time(legs: list[dict], trip_outbound_date: str | None = None,
                       trip_return_date: str | None = None) -> dict:
    """Assess known journey burden without inventing timezone or return-leg data.

    A complete destination stay window requires an outbound arrival and return
    departure carrying explicit UTC offsets. Naive provider-local timestamps are
    retained as unknown because airport timezone resolution is not yet available.
    """
    outbound = sorted((x for x in legs if x.get("leg_type") == "outbound"),
                      key=lambda x: x.get("leg_order") or 0)
    returning = sorted((x for x in legs if x.get("leg_type") == "return"),
                       key=lambda x: x.get("leg_order") or 0)

    def duration(rows: list[dict]) -> int | None:
        values = [x.get("duration_minutes") for x in rows if isinstance(x.get("duration_minutes"), (int, float)) and x["duration_minutes"] >= 0]
        return int(sum(values)) if values else None

    outbound_minutes = duration(outbound)
    return_minutes = duration(returning)
    total_known = (outbound_minutes or 0) + (return_minutes or 0)
    has_any_duration = outbound_minutes is not None or return_minutes is not None

    arrival = _aware_datetime(outbound[-1].get("arrival_at")) if outbound else None
    return_departure = _aware_datetime(returning[0].get("departure_at")) if returning else None
    destination_hours = None
    if arrival and return_departure and return_departure >= arrival:
        destination_hours = round((return_departure - arrival).total_seconds() / 3600, 1)

    complete = outbound_minutes is not None and return_minutes is not None and destination_hours is not None
    status = "complete" if complete else ("partial" if has_any_duration or outbound or returning else "unknown")
    return {
        "journey_time_status": status,
        "outbound_journey_minutes": outbound_minutes,
        "return_journey_minutes": return_minutes,
        "known_total_journey_minutes": total_known if has_any_duration else None,
        "usable_destination_window_hours": destination_hours,
        "usable_destination_window_status": "calculated" if destination_hours is not None else "unknown",
        "timezone_evidence": "explicit_offsets" if destination_hours is not None else "missing_or_naive",
        "trip_outbound_date": trip_outbound_date,
        "trip_return_date": trip_return_date,
        "assumptions": [
            "Journey durations are provider-reported leg durations; they are not independently verified.",
            "The destination window is elapsed time from outbound arrival to return departure, not sightseeing time.",
            "A complete window requires both leg schedules with explicit UTC offsets; naive local timestamps are not converted.",
            "Missing return-leg evidence is not estimated from the outbound leg."
        ]
    }
