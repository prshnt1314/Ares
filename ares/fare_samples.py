"""Usual fare per destination and month, from a few live sample searches.

Each sample is the cheapest economy round trip for one adult on a 7-day trip
from Bengaluru. A month's estimate is the plain average of its sample dates.
"""
from __future__ import annotations

import json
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
REFRESH_DAYS = 30


def months_from(today: date) -> list[str]:
    return [f"{today.year + (today.month - 1 + n) // 12}-{(today.month - 1 + n) % 12 + 1:02d}"
            for n in range(MONTHS_AHEAD + 1)]


def sample_dates(month: str, today: date) -> list[date | None]:
    """The second Wednesday and the third Saturday: one weekday and one weekend departure.

    None stands for a date that is too close or not on sale yet.
    """
    first = date.fromisoformat(month + "-01")
    days = [first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * weeks) for weekday, weeks in ((2, 1), (5, 2))]
    return [day if today + timedelta(days=FIRST_DEPARTURE_DAYS) <= day
            and day + timedelta(days=TRIP_DAYS) <= today + timedelta(days=LAST_RETURN_DAYS) else None for day in days]


def _first_airport(codes_json) -> str | None:
    try:
        codes = json.loads(codes_json or "[]")
    except ValueError:
        return None
    return str(codes[0]).strip().upper() if codes else None


def plan_samples(conn, today: date, limit: int, now: datetime | None = None) -> tuple[list[dict], int]:
    """What to search next and how much is due in all.

    New dates come first, one date in every month before the second, nearest month
    and most favoured destination first. Then samples older than 30 days, oldest first.
    """
    ranks = match_catalogue(conn)
    places: dict[int, dict] = {}
    for row in conn.execute("SELECT id,canonical_name,airport_codes_json FROM destination").fetchall():
        airport = _first_airport(row["airport_codes_json"])
        if row["id"] in ranks and airport:
            places.setdefault(ranks[row["id"]], {"id": row["id"], "name": row["canonical_name"], "airport": airport})
    done = {(r["destination_id"], r["depart_date"]): r["searched_at"] for r in conn.execute(
        "SELECT destination_id,depart_date,searched_at FROM fare_sample WHERE origin_airport=? AND currency=?",
        (ORIGIN, CURRENCY)).fetchall()}
    stale = ((now or datetime.now(timezone.utc)) - timedelta(days=REFRESH_DAYS)).isoformat()
    new, old = [], []
    for month in months_from(today):
        for turn, day in enumerate(sample_dates(month, today)):
            for rank in sorted(places) if day else ():
                place = places[rank]
                item = {**place, "depart": day.isoformat(), "return": (day + timedelta(days=TRIP_DAYS)).isoformat()}
                searched = done.get((place["id"], item["depart"]))
                if searched is None:
                    new.append(((turn, month, rank), item))
                elif searched < stale:
                    old.append(((searched, rank), item))
    due = [item for _, item in sorted(new, key=lambda x: x[0]) + sorted(old, key=lambda x: x[0])]
    return due[:limit], len(due)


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


def monthly_estimates(conn, today: date) -> dict:
    """Average, lowest and highest sample per destination and month, for one adult."""
    months = months_from(today)
    items: dict[str, dict[str, dict]] = {}
    for row in conn.execute("""SELECT destination_id,substr(depart_date,1,7) AS month,AVG(price) AS average,
            MIN(price) AS lowest,MAX(price) AS highest,COUNT(*) AS samples,MIN(searched_at) AS oldest_search
            FROM fare_sample WHERE origin_airport=? AND currency=? AND price IS NOT NULL AND substr(depart_date,1,7)>=?
            GROUP BY destination_id,substr(depart_date,1,7)""", (ORIGIN, CURRENCY, months[0])).fetchall():
        row = dict(row)
        items.setdefault(row.pop("destination_id"), {})[row.pop("month")] = {**row, "average": round(row["average"])}
    return {"origin_airport": ORIGIN, "currency": CURRENCY, "trip_days": TRIP_DAYS, "price_covers": "one_adult",
            "months": months, "items": items,
            "method": "Average of the cheapest economy round trip for one adult on one or two sample dates in the month, "
                      f"for a {TRIP_DAYS}-day trip. An estimate, not a price on offer."}
