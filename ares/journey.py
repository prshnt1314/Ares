"""Evidence-based journey burden and usable destination-time calculations."""
from __future__ import annotations

from datetime import datetime
from typing import Any


def _aware_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None and parsed.utcoffset() is not None else None


def _parsed_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(candidate)
    except ValueError:
        return None


def _leg_duration(rows: list[dict]) -> int | None:
    if not rows:
        return None
    values = [x.get("duration_minutes") for x in rows]
    if any(
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or value < 0
        for value in values
    ):
        return None
    return int(sum(values))


def _elapsed_and_connection(rows: list[dict], reported_minutes: int | None) -> tuple[int | None, int | None]:
    if not rows:
        return None, None
    first = _aware_datetime(rows[0].get("departure_at"))
    last = _aware_datetime(rows[-1].get("arrival_at"))
    if not first or not last or last < first:
        return None, None
    elapsed = int((last - first).total_seconds() // 60)
    if reported_minutes is None:
        return elapsed, None
    connection = elapsed - reported_minutes
    return elapsed, connection if connection >= 0 else None


def _night_events(rows: list[dict], direction: str) -> list[dict]:
    events = []
    for index, leg in enumerate(rows):
        for field, label in (("departure_at", "departure"), ("arrival_at", "arrival")):
            parsed = _parsed_datetime(leg.get(field))
            # The provider's wall-clock time is retained. Do not convert it to
            # another timezone or claim it is the airport's local time.
            if parsed and (parsed.hour >= 22 or parsed.hour < 6):
                events.append({
                    "direction": direction,
                    "leg_order": leg.get("leg_order") or index + 1,
                    "event": label,
                    "timestamp": leg.get(field),
                    "status": "provider_time_falls_in_late_night_window",
                })
    return events


def assess_usable_time(legs: list[dict], trip_outbound_date: str | None = None,
                       trip_return_date: str | None = None) -> dict:
    """Assess journey effort without inventing timezone or missing return-leg data.

    Journey elapsed time and connection time are calculated only when the first
    departure and final arrival in a direction carry explicit UTC offsets.
    Provider-reported segment durations remain separately visible.
    """
    outbound = sorted(
        (x for x in legs if x.get("leg_type") == "outbound"),
        key=lambda x: x.get("leg_order") or 0,
    )
    returning = sorted(
        (x for x in legs if x.get("leg_type") == "return"),
        key=lambda x: x.get("leg_order") or 0,
    )
    outbound_minutes = _leg_duration(outbound)
    return_minutes = _leg_duration(returning)
    total_known = (outbound_minutes or 0) + (return_minutes or 0)
    has_any_duration = outbound_minutes is not None or return_minutes is not None

    outbound_elapsed, outbound_connection = _elapsed_and_connection(outbound, outbound_minutes)
    return_elapsed, return_connection = _elapsed_and_connection(returning, return_minutes)

    arrival = _aware_datetime(outbound[-1].get("arrival_at")) if outbound else None
    return_departure = _aware_datetime(returning[0].get("departure_at")) if returning else None
    destination_hours = None
    if arrival and return_departure and return_departure >= arrival:
        destination_hours = round((return_departure - arrival).total_seconds() / 3600, 1)

    complete = (
        outbound_minutes is not None and return_minutes is not None
        and outbound_elapsed is not None and return_elapsed is not None
        and destination_hours is not None
    )
    status = "complete" if complete else (
        "partial" if has_any_duration or outbound or returning else "unknown"
    )

    night_events = _night_events(outbound, "outbound") + _night_events(returning, "return")
    warnings = []
    if not returning:
        warnings.append({
            "code": "return_leg_missing",
            "message": "Return journey schedule is not available; total journey burden is incomplete.",
        })
    if outbound and outbound_elapsed is None:
        warnings.append({
            "code": "outbound_elapsed_unknown",
            "message": "Outbound elapsed time needs explicit-offset departure and arrival timestamps.",
        })
    if returning and return_elapsed is None:
        warnings.append({
            "code": "return_elapsed_unknown",
            "message": "Return elapsed time needs explicit-offset departure and arrival timestamps.",
        })
    if any(x["status"] == "provider_time_falls_in_late_night_window" for x in night_events):
        warnings.append({
            "code": "late_night_schedule",
            "message": "One or more provider timestamps fall between 22:00 and 06:00; check local airport time and ground transport.",
        })
    if (outbound_elapsed is not None and outbound_minutes is not None and outbound_elapsed < outbound_minutes) or (
        return_elapsed is not None and return_minutes is not None and return_elapsed < return_minutes
    ):
        warnings.append({
            "code": "duration_inconsistent",
            "message": "Elapsed schedule time is shorter than the sum of provider-reported leg durations; connection-time calculation was withheld.",
        })

    return {
        "journey_time_status": status,
        "outbound_journey_minutes": outbound_minutes,
        "return_journey_minutes": return_minutes,
        "known_total_journey_minutes": total_known if has_any_duration else None,
        "outbound_elapsed_minutes": outbound_elapsed,
        "return_elapsed_minutes": return_elapsed,
        "outbound_connection_minutes": outbound_connection,
        "return_connection_minutes": return_connection,
        "known_total_elapsed_minutes": (
            outbound_elapsed + return_elapsed
            if outbound_elapsed is not None and return_elapsed is not None else None
        ),
        "usable_destination_window_hours": destination_hours,
        "usable_destination_window_days": round(destination_hours / 24, 2) if destination_hours is not None else None,
        "usable_destination_window_status": "calculated" if destination_hours is not None else "unknown",
        "timezone_evidence": (
            "explicit_offsets" if outbound_elapsed is not None and return_elapsed is not None and destination_hours is not None
            else "missing_or_naive"
        ),
        "late_night_events": night_events,
        "warnings": warnings,
        "trip_outbound_date": trip_outbound_date,
        "trip_return_date": trip_return_date,
        "assumptions": [
            "Journey durations are provider-reported leg durations; they are not independently verified.",
            "Elapsed journey time is measured from first departure to final arrival when both timestamps carry explicit UTC offsets.",
            "Connection time is elapsed journey time minus the sum of provider-reported leg durations; it is withheld if the result is negative or incomplete.",
            "Late-night flags use the timestamp's displayed clock time and are prompts to verify airport-local time, not timezone conversions.",
            "The destination window is elapsed time from outbound arrival to return departure, not sightseeing time.",
            "A complete window requires both leg schedules with explicit UTC offsets; naive local timestamps are not converted.",
            "Missing return-leg evidence is not estimated from the outbound leg.",
        ],
    }
