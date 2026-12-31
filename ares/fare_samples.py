"""Usual fare per destination and month, from a few live sample searches.

Each sample is the cheapest economy round trip for one adult on a 7-day trip
from Bengaluru, leaving on a day picked at random. Every month gets two new days
per destination every 30 days, and its estimate is the average of the last 90 days'
samples, so it improves as they build up.
"""
from __future__ import annotations

import json
import random
import time
from datetime import date, datetime, timedelta, timezone

from ares.identity import match_catalogue
from ares.providers.fast_flights import FastFlightsClient, FastFlightsProviderError
from ares.resync import STOP_AFTER_FAILURES

ORIGIN, CURRENCY = "BLR", "INR"
TRIP_DAYS = 7
MONTHS_AHEAD = 11  # Airlines open bookings about 330 days ahead.
LAST_RETURN_DAYS = 330
FIRST_DEPARTURE_DAYS = 7
SAMPLES_PER_MONTH = 2
REFRESH_DAYS = 30
USE_DAYS = 90
SPREAD_DAYS = 5  # Keep a month's two days apart, so they are not the same weekend.


def months_from(today: date) -> list[str]:
    return [f"{today.year + (today.month - 1 + n) // 12}-{(today.month - 1 + n) % 12 + 1:02d}"
            for n in range(MONTHS_AHEAD + 1)]


def bookable_days(month: str, today: date) -> list[date]:
    """Departure days in the month that are neither too close nor too far ahead to be on sale."""
    day = max(date.fromisoformat(month + "-01"), today + timedelta(days=FIRST_DEPARTURE_DAYS))
    last = today + timedelta(days=LAST_RETURN_DAYS - TRIP_DAYS)
    days = []
    while day <= last and day.isoformat()[:7] == month:
        days.append(day)
        day += timedelta(days=1)
    return days


def pick_day(days: list[date], used: list[str], rng) -> date | None:
    """A random day that was not used yet, away from the used ones where possible."""
    taken = [date.fromisoformat(value) for value in used]
    free = [day for day in days if day not in taken]
    apart = [day for day in free if all(abs((day - other).days) >= SPREAD_DAYS for other in taken)]
    return rng.choice(apart or free) if free else None


def _first_airport(codes_json) -> str | None:
    try:
        codes = json.loads(codes_json or "[]")
    except ValueError:
        return None
    return str(codes[0]).strip().upper() if codes else None


def plan_samples(conn, today: date, limit: int, now: datetime | None = None, rng=random) -> tuple[list[dict], int]:
    """What to search next, and how many samples are due in all.

    A destination and month without any sample comes first, nearest month and most
    favoured destination first. Those that have waited longest follow.
    """
    ranks = match_catalogue(conn)
    places: dict[int, dict] = {}
    for row in conn.execute("SELECT id,canonical_name,airport_codes_json FROM destination").fetchall():
        airport = _first_airport(row["airport_codes_json"])
        if row["id"] in ranks and airport:
            places.setdefault(ranks[row["id"]], {"id": row["id"], "name": row["canonical_name"], "airport": airport})
    since = ((now or datetime.now(timezone.utc)) - timedelta(days=REFRESH_DAYS)).isoformat()
    done: dict[tuple[str, str], list[dict]] = {}
    for row in conn.execute("SELECT destination_id,depart_date,searched_at FROM fare_sample WHERE origin_airport=? AND currency=?",
                            (ORIGIN, CURRENCY)).fetchall():
        done.setdefault((row["destination_id"], row["depart_date"][:7]), []).append(dict(row))
    due = []
    for month in months_from(today):
        days = bookable_days(month, today)
        for rank, place in sorted(places.items()) if days else ():
            samples = done.get((place["id"], month), [])
            recent = [row["depart_date"] for row in samples if row["searched_at"] >= since]
            latest = max((row["searched_at"] for row in samples), default="")
            for turn in range(len(recent), min(SAMPLES_PER_MONTH, len(days))):
                due.append(((turn, latest, month, rank), place, days, recent))
    due.sort(key=lambda item: item[0])
    items, picked = [], {}
    for (_, _, month, _), place, days, recent in due[:limit]:
        used = picked.setdefault((place["id"], month), list(recent))
        day = pick_day(days, used, rng)
        if day:
            used.append(day.isoformat())
            items.append({**place, "depart": day.isoformat(), "return": (day + timedelta(days=TRIP_DAYS)).isoformat()})
    return items, len(due)


def collect_samples(connect, items: list[dict], client=None, pause: float = 10.0, show=lambda message: None) -> tuple[int, bool]:
    """Search and store each sample at once. Returns how many were stored and whether it had to stop."""
    client = client or FastFlightsClient()
    stored = failures = 0
    for index, item in enumerate(items):
        if index:
            time.sleep(pause)
        show(f"{item['name']}, {item['depart']} ({index + 1} of {len(items)})")
        try:
            offers = client.search_round_trip(
                origin=ORIGIN, destination=item["airport"], outbound_date=item["depart"], return_date=item["return"],
                adults=1, children=0, currency=CURRENCY, travel_class="economy", max_results=1)
        except FastFlightsProviderError as exc:
            failures += 1
            show(f"{item['name']}: {exc}")
            if failures >= STOP_AFTER_FAILURES:
                return stored, True
            continue
        failures = 0
        best = offers[0] if offers else None
        conn = connect()
        try:
            conn.execute("""INSERT INTO fare_sample
                (destination_id,origin_airport,depart_date,return_date,price,currency,stops,provider,searched_at)
                VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(destination_id,origin_airport,depart_date,return_date,currency) DO UPDATE SET
                price=excluded.price,stops=excluded.stops,provider=excluded.provider,searched_at=excluded.searched_at""",
                (item["id"], ORIGIN, item["depart"], item["return"], best.quoted_total if best else None, CURRENCY,
                 best.stops if best else None, FastFlightsClient.PROVIDER, datetime.now(timezone.utc).isoformat()))
            conn.commit()
        finally:
            conn.close()
        stored += 1
    return stored, False


def monthly_estimates(conn, today: date, now: datetime | None = None) -> dict:
    """Average, lowest and highest sample per destination and month, for one adult."""
    months = months_from(today)
    since = ((now or datetime.now(timezone.utc)) - timedelta(days=USE_DAYS)).isoformat()
    items: dict[str, dict[str, dict]] = {}
    for row in conn.execute("""SELECT destination_id,substr(depart_date,1,7) AS month,AVG(price) AS average,
            MIN(price) AS lowest,MAX(price) AS highest,COUNT(*) AS samples,MIN(searched_at) AS oldest_search
            FROM fare_sample WHERE origin_airport=? AND currency=? AND price IS NOT NULL AND substr(depart_date,1,7)>=? AND searched_at>=?
            GROUP BY destination_id,substr(depart_date,1,7)""", (ORIGIN, CURRENCY, months[0], since)).fetchall():
        row = dict(row)
        items.setdefault(row.pop("destination_id"), {})[row.pop("month")] = {**row, "average": round(row["average"])}
    return {"origin_airport": ORIGIN, "currency": CURRENCY, "trip_days": TRIP_DAYS, "price_covers": "one_adult",
            "months": months, "items": items,
            "method": "Average of the cheapest economy round trip for one adult on a few random days in the month, "
                      f"for a {TRIP_DAYS}-day trip. An estimate, not a price on offer."}
