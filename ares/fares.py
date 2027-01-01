"""One view of live and cached fares for a saved trip.

Live fares are round-trip totals for the whole party. Cached fares are round-trip
prices for one adult. The two are never compared with each other.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ares.identity import match_catalogue
from ares.pricing import duration_days, evaluate_fare

ROUND_TRIP_SCOPES = ("round_trip", "provider_round_trip_label", "round_trip_total")
CACHED_CLASS = {"economy": 0, "business": 1, "first": 2}
LIVE_FRESH_HOURS = 24
ORIGIN_ZONE = ZoneInfo("Asia/Kolkata")  # Bengaluru is the only starting airport.


def utc_now() -> datetime:
    """The one clock behind fare ages and departed trips, so tests can fix the date."""
    return datetime.now(timezone.utc)


def origin_today(now: datetime | None = None) -> date:
    return (now or utc_now()).astimezone(ORIGIN_ZONE).date()


def parse_time(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _loads(value, fallback):
    try:
        return json.loads(value) if value else fallback
    except (TypeError, ValueError):
        return fallback


def _rows(conn, sql, args=()):
    return [dict(row) for row in conn.execute(sql, args).fetchall()]


class TripFares:
    """Loads everything a trip needs in a few queries; the database can be remote."""

    def __init__(self, conn, trip_id: str, now: datetime | None = None):
        self.now = now or utc_now()
        self.today = origin_today(self.now)
        trip = conn.execute("SELECT * FROM trip_search WHERE id=?", (trip_id,)).fetchone()
        if not trip:
            raise KeyError("trip_not_found")
        self.trip = dict(trip)
        party = conn.execute(
            "SELECT * FROM travel_party WHERE trip_search_id=? ORDER BY created_at LIMIT 1", (trip_id,)).fetchone()
        self.party = dict(party) if party else {"adults": 1, "children": 0}
        self.travellers = int(self.party["adults"]) + int(self.party["children"])
        settings = conn.execute("SELECT * FROM app_settings WHERE id=1").fetchone()
        self.settings = dict(settings) if settings else {}
        self.travel_class = self.settings.get("default_travel_class") or "economy"
        self.stops_preference = self.settings.get("nonstop_preference") or "any"
        self.duration = duration_days(self.trip["outbound_date"], self.trip["return_date"])
        self.destinations = _rows(conn, """SELECT id,canonical_name,country_name,country_code,airport_codes_json
            FROM destination ORDER BY canonical_name""")
        for item in self.destinations:
            item["airport_codes"] = _loads(item.pop("airport_codes_json"), [])
        self._load_live(conn)
        self._load_cached(conn)
        self._share_between_duplicates(conn)
        self._load_failures(conn)

    # Loading -----------------------------------------------------------------
    def _load_live(self, conn):
        month = self.trip["outbound_date"][5:7]
        scopes = ",".join("?" for _ in ROUND_TRIP_SCOPES)
        self._live: dict[str, list[dict]] = {}
        for row in _rows(conn, f"""SELECT fs.id AS search_id,fs.destination_id,fs.outbound_date AS depart_date,
                fs.return_date,fs.searched_at AS found_at,fs.provider,fs.travel_class,fs.source_observation_id,
                fi.id AS itinerary_id,fi.quoted_total AS price,fi.currency,fi.stops,
                fi.total_duration_minutes AS duration_minutes,fi.airlines_json
                FROM flight_search fs JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
                WHERE fs.origin_airport=? AND substr(fs.outbound_date,6,2)=? AND fs.adults=? AND fs.children=?
                  AND fi.currency=? AND fi.quoted_total>0 AND fi.quote_scope IN ({scopes})
                ORDER BY fs.searched_at DESC,fi.quoted_total ASC""",
                (self.trip["origin_airport"], month, self.party["adults"], self.party["children"],
                 self.trip["currency"], *ROUND_TRIP_SCOPES)):
            if (row.pop("travel_class") or "economy") != self.travel_class or not self._similar_length(row):
                continue
            row["airlines"] = _loads(row.pop("airlines_json"), [])
            if str(row["provider"] or "").casefold() == "serpapi":
                row["provider"] = "Legacy historical source"
            self._live.setdefault(row["destination_id"], []).append(row)

    def _load_cached(self, conn):
        self._cached: dict[str, list[dict]] = {}
        if self.travel_class not in CACHED_CLASS:
            return
        by_airport: dict[str, list[str]] = {}
        for item in self.destinations:
            for code in item["airport_codes"]:
                by_airport.setdefault(code, []).append(item["id"])
        for row in _rows(conn, """SELECT id AS observation_id,destination_id,destination_airport,depart_date,
                return_date,price,currency,stops,provider,provider_agent,found_at FROM cached_fare_observation
                WHERE origin_airport=? AND substr(depart_date,6,2)=? AND return_date IS NOT NULL
                  AND currency=? AND COALESCE(trip_class,0)=? AND price>0
                ORDER BY found_at DESC,price ASC""",
                (self.trip["origin_airport"], self.trip["outbound_date"][5:7], self.trip["currency"],
                 CACHED_CLASS[self.travel_class])):
            if not self._similar_length(row):
                continue
            # Destinations that share an airport share its fares.
            owners = set(by_airport.get(row["destination_airport"], []))
            if row["destination_id"]:
                owners.add(row["destination_id"])
            for owner in owners:
                self._cached.setdefault(owner, []).append(row)

    def _share_between_duplicates(self, conn):
        """An old database can store one place twice. Either row then shows the fares saved under both."""
        places: dict[int, list[str]] = {}
        for did, rank in match_catalogue(conn).items():
            places.setdefault(rank, []).append(did)
        for ids in places.values():
            for fares in (self._live, self._cached) if len(ids) > 1 else ():
                # A cached fare can already belong to both, through their shared airport.
                rows = list({id(row): row for did in ids for row in fares.get(did, [])}.values())
                rows.sort(key=lambda row: row["price"])
                rows.sort(key=lambda row: row["found_at"], reverse=True)
                fares.update({did: rows for did in ids if rows})

    def _load_failures(self, conn):
        self._failures: dict[str, str] = {}
        for row in _rows(conn, """SELECT requested_at,metadata_json FROM api_call_log
                WHERE provider='fast_flights' AND trip_search_id=? AND status='failed'
                ORDER BY requested_at DESC LIMIT 200""", (self.trip["id"],)):
            did = _loads(row["metadata_json"], {}).get("destination_id")
            if did:
                self._failures.setdefault(did, row["requested_at"])

    def _similar_length(self, row) -> bool:
        try:
            days = duration_days(row["depart_date"], row["return_date"])
        except (TypeError, ValueError):
            return False
        return abs(days - self.duration) <= max(2, round(self.duration * .25))

    # Choosing ----------------------------------------------------------------
    def _same_dates(self, row) -> bool:
        return row["depart_date"] == self.trip["outbound_date"] and row["return_date"] == self.trip["return_date"]

    def _by_stops(self, rows: list[dict]) -> list[dict]:
        nonstop = [row for row in rows if row["stops"] == 0]
        if self.stops_preference == "require":
            return nonstop
        return nonstop or rows if self.stops_preference == "prefer" else rows

    def _fare(self, row: dict, source: str) -> dict:
        found = parse_time(row["found_at"])
        age = max(0.0, (self.now - found).total_seconds() / 3600) if found else None
        live = source == "live"
        return {**{key: value for key, value in row.items() if key not in ("destination_id", "search_id")},
                "source": source, "age_hours": round(age, 1) if age is not None else None,
                "price_covers": "whole_party" if live else "one_adult",
                "travellers": self.travellers, "travel_class": self.travel_class,
                "party_price": row["price"] if live else round(row["price"] * self.travellers, 2),
                "party_price_is_estimate": not live and self.travellers > 1}

    def newest(self, destination_id: str, source: str) -> dict | None:
        """The newest fare from one source for exactly this trip's dates and party."""
        rows = [row for row in (self._live if source == "live" else self._cached).get(destination_id, [])
                if self._same_dates(row)]
        if source == "live" and rows:
            rows = [row for row in rows if row["search_id"] == rows[0]["search_id"]]
            rows.sort(key=lambda row: row["price"])
        rows = self._by_stops(rows)
        return self._fare(rows[0], source) if rows else None

    def departed(self) -> bool:
        return date.fromisoformat(self.trip["outbound_date"]) < self.today

    def current(self, destination_id: str) -> dict:
        """The newest live fare of any age, else the newest cached fare, else none.

        A cached fare never takes the place of a live one. Once the live fare is a day
        old, a cached fare found after it is added next to it.
        """
        if self.departed():
            return {"status": "none", "reason": "departure_passed"}
        live, cached = self.newest(destination_id, "live"), self.newest(destination_id, "cached")
        if live:
            fresh = live["age_hours"] is not None and live["age_hours"] < LIVE_FRESH_HOURS
            result = {"status": "live", "is_fresh": fresh, **live}
            if not fresh and cached and (cached["age_hours"] or 0) < (live["age_hours"] or 0):
                result["newer_cached_fare"] = cached
        elif cached:
            result = {"status": "cached", **cached}
        else:
            result = {"status": "none", "reason": "no_fare_found_yet"}
        if result["status"] == "none":
            result["other_dates_fare"] = self._other_dates(destination_id)
        failed, searched = parse_time(self._failures.get(destination_id)), parse_time(live and live["found_at"])
        if failed and (not searched or failed > searched):
            result["live_search_failed_at"] = self._failures[destination_id]
        return result

    def _other_dates(self, destination_id: str) -> dict | None:
        rows = self._by_stops([row for row in self._cached.get(destination_id, [])
                               if date.fromisoformat(row["depart_date"]) >= self.today])
        return self._fare(min(rows, key=lambda row: row["price"]), "cached") if rows else None

    # History -----------------------------------------------------------------
    def earlier_prices(self, destination_id: str, fare: dict) -> list[float]:
        """Lowest price on each earlier day, from the same source, for the same kind of trip."""
        found = parse_time(fare.get("found_at"))
        if not found:
            return []
        by_day: dict[date, float] = {}
        for row in (self._live if fare["source"] == "live" else self._cached).get(destination_id, []):
            seen = parse_time(row["found_at"])
            if seen and seen.date() < found.date() and row["stops"] == fare["stops"]:
                by_day[seen.date()] = min(row["price"], by_day.get(seen.date(), row["price"]))
        return list(by_day.values())

    def deal(self, destination_id: str, fare: dict) -> dict | None:
        if fare["status"] == "none":
            return None
        return evaluate_fare(float(fare["price"]), self.earlier_prices(destination_id, fare))


def long_weekend_fares(conn, windows: list[dict], settings: dict, flexibility: int, now=None, limit: int = 3) -> None:
    """Attach the cheapest cached fares that fit inside each long weekend."""
    if not windows:
        return
    today = origin_today(now).isoformat()
    first = (date.fromisoformat(min(w["start_date"] for w in windows)) - timedelta(days=flexibility)).isoformat()
    last = (date.fromisoformat(max(w["end_date"] for w in windows)) + timedelta(days=flexibility)).isoformat()
    travel_class = CACHED_CLASS.get(settings.get("default_travel_class") or "economy")
    nonstop = " AND cf.stops=0" if settings.get("nonstop_preference") == "require" else ""
    rows = [] if travel_class is None else _rows(conn, f"""SELECT d.id AS destination_id,d.canonical_name,d.country_code,
        cf.depart_date,cf.return_date,cf.currency,cf.stops,cf.provider,cf.found_at,MIN(cf.price) AS price
        FROM cached_fare_observation cf JOIN destination d ON d.id=cf.destination_id
        WHERE cf.origin_airport='BLR' AND cf.currency='INR' AND cf.price>0 AND COALESCE(cf.trip_class,0)=?
          AND cf.depart_date>=? AND cf.depart_date>=? AND cf.return_date<=?{nonstop}
        GROUP BY d.id,cf.depart_date,cf.return_date ORDER BY price""", (travel_class, today, first, last))
    for window in windows:
        earliest = (date.fromisoformat(window["start_date"]) - timedelta(days=flexibility)).isoformat()
        latest = (date.fromisoformat(window["end_date"]) + timedelta(days=flexibility)).isoformat()
        best: dict[str, dict] = {}
        for row in rows:
            if row["destination_id"] in best or row["depart_date"] < earliest or row["return_date"] > latest:
                continue
            days = duration_days(row["depart_date"], row["return_date"]) + 1
            kind = "domestic" if row["country_code"] == "IN" else "international"
            shortest = settings.get(f"{kind}_duration_min_days") or 2
            longest = settings.get(f"{kind}_duration_max_days") or 90
            if shortest <= days <= longest:
                best[row["destination_id"]] = {**row, "price_covers": "one_adult", "source": "cached"}
                if len(best) == limit:
                    break
        window["best_fares"] = list(best.values())
