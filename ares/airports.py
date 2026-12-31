"""Airport time zones and coordinates from the bundled airportsdata package."""
from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from math import asin, cos, radians, sin, sqrt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@lru_cache(maxsize=1)
def _airports() -> dict:
    import airportsdata
    return airportsdata.load("IATA")


def airport_timezone(code: str | None) -> ZoneInfo | None:
    airport = _airports().get((code or "").strip().upper())
    try:
        return ZoneInfo(airport["tz"]) if airport and airport["tz"] else None
    except (ZoneInfoNotFoundError, ValueError):
        return None


def coordinates(code: str | None) -> tuple[float, float] | None:
    airport = _airports().get((code or "").strip().upper())
    return (airport["lat"], airport["lon"]) if airport else None


def distance_km(first: str | None, second: str | None) -> float | None:
    a, b = coordinates(first), coordinates(second)
    if not a or not b:
        return None
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * asin(sqrt(h))


def with_offset(timestamp: str | None, airport: str | None) -> str | None:
    """Add the airport's UTC offset to a local clock time.

    A time that already has an offset, or whose airport is unknown, is returned unchanged.
    """
    if not timestamp:
        return timestamp
    try:
        parsed = datetime.fromisoformat(timestamp.strip().replace("Z", "+00:00"))
    except ValueError:
        return timestamp
    zone = airport_timezone(airport)
    if parsed.tzinfo is not None or zone is None or len(timestamp.strip()) <= 10:
        return timestamp
    return parsed.replace(tzinfo=zone).isoformat()


def localize_legs(legs: list[dict]) -> list[dict]:
    return [{**leg,
             "departure_at": with_offset(leg.get("departure_at"), leg.get("departure_airport")),
             "arrival_at": with_offset(leg.get("arrival_at"), leg.get("arrival_airport"))}
            for leg in legs]
