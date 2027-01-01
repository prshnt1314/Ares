"""Usual fare per destination and month, from a few live sample searches.

Each sample is the cheapest economy round trip for one adult from Bengaluru,
leaving on a random day and returning 3 to 10 days later, also picked at random.
Each destination gets one new trip per month of travel every 30 days. A month's
estimate averages the last 90 days' samples, so it improves as they build up.
"""
from __future__ import annotations

import json
import random
import time
from datetime import date, datetime, timedelta, timezone

from ares.identity import match_catalogue
from ares.providers.fast_flights import FastFlightsClient, FastFlightsProviderError, RobotCheckError
from ares.resync import STOP_AFTER_FAILURES

ORIGIN, CURRENCY = "BLR", "INR"
TRIP_DAYS = (3, 10)  # Shortest and longest sampled trip.
MONTHS_AHEAD = 11  # Airlines open bookings about 330 days ahead.
LAST_RETURN_DAYS = 330
FIRST_DEPARTURE_DAYS = 7
REFRESH_DAYS = 30
USE_DAYS = 90


def months_from(today: date) -> list[str]:
    return [f"{today.year + (today.month - 1 + n) // 12}-{(today.month - 1 + n) % 12 + 1:02d}"
            for n in range(MONTHS_AHEAD + 1)]


def bookable_days(month: str, today: date) -> list[date]:
    """Departure days in the month that are neither too close nor too far ahead to be on sale."""
    day = max(date.fromisoformat(month + "-01"), today + timedelta(days=FIRST_DEPARTURE_DAYS))
    last = today + timedelta(days=LAST_RETURN_DAYS - TRIP_DAYS[1])
    days = []
    while day <= last and day.isoformat()[:7] == month:
        days.append(day)
        day += timedelta(days=1)
    return days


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
            latest = max((row["searched_at"] for row in samples), default="")
            if latest < since:
                due.append(((latest, month, rank), place, days, {row["depart_date"] for row in samples}))
    due.sort(key=lambda item: item[0])
    items = []
    for _, place, days, used in due[:limit]:
        depart = rng.choice([day for day in days if day.isoformat() not in used] or days)
        back = depart + timedelta(days=rng.randint(*TRIP_DAYS))
        items.append({**place, "depart": depart.isoformat(), "return": back.isoformat()})
    return items, len(due)


def collect_samples(connect, items: list[dict], client=None, pause: float = 30.0, show=lambda message: None) -> tuple[int, bool]:
    """Search and store each sample at once. Returns how many were stored and whether it had to stop."""
    client = client or FastFlightsClient()
    stored = failures = 0
    for index, item in enumerate(items):
        if index:
            time.sleep(pause)
        show(f"{item['name']}, {item['depart']} to {item['return']} ({index + 1} of {len(items)})")
        try:
            offers = client.search_round_trip(
                origin=ORIGIN, destination=item["airport"], outbound_date=item["depart"], return_date=item["return"],
                adults=1, children=0, currency=CURRENCY, travel_class="economy", max_results=1)
        except FastFlightsProviderError as exc:
            failures += 1
            show(f"{item['name']}: {exc}")
            if failures >= STOP_AFTER_FAILURES or isinstance(exc, RobotCheckError):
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
    # An old database can store one place twice. Both rows then get the samples saved under either.
    ranks = match_catalogue(conn)
    places: dict = {}
    for did, rank in ranks.items():
        places.setdefault(rank, []).append(did)
    samples: dict[tuple, list[dict]] = {}
    for row in conn.execute("""SELECT destination_id,substr(depart_date,1,7) AS month,price,searched_at
            FROM fare_sample WHERE origin_airport=? AND currency=? AND price IS NOT NULL AND substr(depart_date,1,7)>=? AND searched_at>=?
            """, (ORIGIN, CURRENCY, months[0], since)).fetchall():
        samples.setdefault((ranks.get(row["destination_id"], row["destination_id"]), row["month"]), []).append(dict(row))
    items: dict[str, dict[str, dict]] = {}
    for (place, month), rows in samples.items():
        prices = [row["price"] for row in rows]
        estimate = {"average": round(sum(prices) / len(prices)), "lowest": min(prices), "highest": max(prices),
                    "samples": len(prices), "oldest_search": min(row["searched_at"] for row in rows)}
        for did in places.get(place, [place]):
            items.setdefault(did, {})[month] = estimate
    return {"origin_airport": ORIGIN, "currency": CURRENCY, "trip_days": list(TRIP_DAYS), "price_covers": "one_adult",
            "months": months, "items": items,
            "method": "Average of the cheapest economy round trip for one adult on a few random days in the month, "
                      f"for trips of {TRIP_DAYS[0]} to {TRIP_DAYS[1]} days. An estimate, not a price on offer."}
