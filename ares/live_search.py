"""Runs and stores one live Google Flights round-trip search for a saved trip."""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from ares.database import connect_database, is_remote_database

COOLDOWN_SECONDS = 60


class LiveSearchError(Exception):
    def __init__(self, status: int, detail: str, headers: dict | None = None):
        super().__init__(detail)
        self.status, self.detail, self.headers = status, detail, headers


def _loads(value, fallback):
    try:
        return json.loads(value) if value else fallback
    except (TypeError, ValueError):
        return fallback


def under_two(party: dict) -> int:
    ages = _loads(party.get("child_ages_json"), [])
    if not isinstance(ages, list):
        return 0
    return sum(1 for age in ages if isinstance(age, int) and not isinstance(age, bool) and 0 <= age < 2)


class LiveFlightSearcher:
    """Holds the provider client and lets only one search run at a time."""

    def __init__(self, db_path: str, client=None):
        self.db_path = db_path
        self.client = client
        self._lock = threading.Lock()

    @contextmanager
    def _connect(self):
        c = connect_database(self.db_path, timeout=30)
        if not is_remote_database(self.db_path):
            c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def search(self, trip_id: str, destination_id: str, *, travel_class: str = "economy", max_results: int = 10,
               infants_in_seat: int = 0, infants_on_lap: int = 0, wait_seconds: float = 0) -> dict:
        locked = self._lock.acquire(timeout=wait_seconds) if wait_seconds else self._lock.acquire(blocking=False)
        if not locked:
            raise LiveSearchError(429, "Another live flight search is already running; retry shortly",
                                  {"Retry-After": "30"})
        try:
            return self._search(trip_id, destination_id, travel_class, max_results, infants_in_seat, infants_on_lap)
        finally:
            self._lock.release()

    def _search(self, trip_id, destination_id, travel_class, max_results, infants_in_seat, infants_on_lap) -> dict:
        def one(c, sql, args=()):
            row = c.execute(sql, args).fetchone()
            return dict(row) if row else None

        def many(c, sql, args=()):
            return [dict(row) for row in c.execute(sql, args).fetchall()]

        with self._connect() as c:
            trip = one(c, """SELECT ts.*,tp.id AS party_id,tp.adults,tp.children,
                tp.child_ages_json FROM trip_search ts
                JOIN travel_party tp ON tp.trip_search_id=ts.id
                WHERE ts.id=? ORDER BY tp.created_at LIMIT 1""", (trip_id,))
            if not trip:
                if not one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,)):
                    raise LiveSearchError(404, "Trip not found")
                raise LiveSearchError(422, "Trip has no saved travel party")
            destination = one(c, """SELECT d.* FROM destination d
                JOIN search_destination sd ON sd.destination_id=d.id
                WHERE sd.trip_search_id=? AND d.id=?""", (trip_id, destination_id))
            if not destination:
                raise LiveSearchError(422, "Destination must belong to this trip")
            airport_codes = _loads(destination.get("airport_codes_json"), [])
            airport_codes = [str(code).strip().upper() for code in airport_codes if isinstance(code, str)]
            if not airport_codes:
                raise LiveSearchError(422, "Destination has no mapped airport code")
            destination_airport = airport_codes[0]
            if len(destination_airport) != 3:
                raise LiveSearchError(422, "Destination's primary airport mapping is invalid")
            total_children = int(trip["children"])
            infant_count = infants_in_seat + infants_on_lap
            if infant_count > total_children:
                raise LiveSearchError(422, "Infant passenger counts cannot exceed the saved child count")
            child_ages = _loads(trip.get("child_ages_json"), [])
            under_two_count = under_two(trip)
            if isinstance(child_ages, list) and len(child_ages) == total_children and infant_count != under_two_count:
                raise LiveSearchError(422, "Infant seat/lap counts must match the saved traveller ages under 2.")
            if under_two_count > infant_count:
                raise LiveSearchError(422, "This trip includes a child under 2. Specify whether each infant travels in a seat or on an adult's lap.")
            if int(trip["adults"]) + total_children > 9:
                raise LiveSearchError(422, "fast-flights supports at most 9 passengers; this trip's party is larger")
            if infants_on_lap > int(trip["adults"]):
                raise LiveSearchError(422, "There must be at least one adult per infant travelling on a lap")

            recent_rows = many(c, """SELECT requested_at,metadata_json FROM api_call_log
                WHERE provider='fast_flights' AND trip_search_id=?
                ORDER BY requested_at DESC LIMIT 20""", (trip_id,))
            now_dt = datetime.now(timezone.utc)
            for logged in recent_rows:
                metadata = _loads(logged.get("metadata_json"), {})
                if metadata.get("destination_id") != destination_id:
                    continue
                try:
                    last = datetime.fromisoformat(logged["requested_at"].replace("Z", "+00:00"))
                    if last.tzinfo is None:
                        last = last.replace(tzinfo=timezone.utc)
                    elapsed = (now_dt - last).total_seconds()
                except (TypeError, ValueError):
                    continue
                if 0 <= elapsed < COOLDOWN_SECONDS:
                    raise LiveSearchError(429, "This destination was searched recently; wait before retrying",
                                        {"Retry-After": str(max(1, int(COOLDOWN_SECONDS - elapsed)))})

        from ares.providers.fast_flights import FastFlightsClient, FastFlightsProviderError
        client = self.client
        if client is None:
            client = FastFlightsClient()
            self.client = client
        requested_at = datetime.now(timezone.utc).isoformat()
        request_key = hashlib.sha256(json.dumps({
            "trip_id": trip_id, "destination_id": destination_id,
            "origin": trip["origin_airport"], "destination_airport": destination_airport,
            "outbound_date": trip["outbound_date"], "return_date": trip["return_date"],
            "adults": trip["adults"], "children": trip["children"],
            "travel_class": travel_class, "currency": trip["currency"],
        }, sort_keys=True).encode()).hexdigest()
        try:
            offers = client.search_round_trip(
                origin=trip["origin_airport"], destination=destination_airport,
                outbound_date=trip["outbound_date"], return_date=trip["return_date"],
                adults=int(trip["adults"]),
                children=total_children - infant_count,
                infants_in_seat=infants_in_seat,
                infants_on_lap=infants_on_lap,
                currency=trip["currency"], travel_class=travel_class,
                max_results=max_results,
            )
        except ValueError as exc:
            raise LiveSearchError(422, str(exc)) from exc
        except FastFlightsProviderError as exc:
            with self._connect() as c:
                c.execute("""INSERT INTO api_call_log
                    (id,provider,operation,trip_search_id,requested_at,status,estimated_units,error_message,metadata_json)
                    VALUES(?,?,?,?,?,'failed',1,?,?)""",
                    ("call_" + secrets.token_hex(12), "fast_flights", "round_trip_search",
                     trip_id, requested_at, str(exc)[:1000],
                     json.dumps({"destination_id": destination_id, "request_key": request_key})))
            raise LiveSearchError(502, "Live Google Flights search failed; no flight availability conclusion was recorded") from exc

        retrieved_at = datetime.now(timezone.utc).isoformat()
        observation_id = "obs_" + secrets.token_hex(12)
        search_id = "fsearch_" + secrets.token_hex(12)
        skipped_unpriced = getattr(offers, "skipped_unpriced", 0)
        skipped_unreadable = getattr(offers, "skipped_unreadable", 0)
        metadata = {
            "skipped_unpriced": skipped_unpriced,
            "skipped_unreadable": skipped_unreadable,
            "destination_id": destination_id,
            "destination_airport": destination_airport,
            "request_key": request_key,
            "result_count": len(offers),
            "travel_class": travel_class,
            "passengers": {
                "adults": int(trip["adults"]),
                "children": total_children - infant_count,
                "infants_in_seat": infants_in_seat,
                "infants_on_lap": infants_on_lap,
            },
            "timestamp_semantics": "Google Flights local wall-clock values; timezone offset not supplied by fast-flights",
            "provider_note": "Scraped Google Flights data; fares and schedules are indicative and may change.",
        }
        with self._connect() as c:
            c.execute("""INSERT INTO source_observation
                (id,provider,kind,request_key,provider_status,retrieved_at,parser_version,metadata_json)
                VALUES(?,?,?,?,?,?,?,?)""",
                (observation_id, "fast_flights", "live_round_trip_search", request_key,
                 "success" if offers else "success_empty", retrieved_at,
                 FastFlightsClient.PARSER_VERSION, json.dumps(metadata)))
            c.execute("""INSERT INTO flight_search
                (id,trip_search_id,destination_id,party_id,origin_airport,destination_airport,
                 outbound_date,return_date,adults,children,child_ages_json,travel_class,currency,
                 provider,searched_at,source_observation_id)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (search_id, trip_id, destination_id, trip["party_id"],
                 trip["origin_airport"], destination_airport, trip["outbound_date"],
                 trip["return_date"], trip["adults"], trip["children"],
                 trip.get("child_ages_json") or "[]", travel_class, trip["currency"],
                 "fast_flights", retrieved_at, observation_id))
            persisted = []
            for offer in offers:
                itinerary_id = "fit_" + secrets.token_hex(12)
                c.execute("""INSERT INTO flight_itinerary
                    (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,
                     stops,total_duration_minutes,airlines_json,price_confidence,baggage_status,
                     baggage_evidence_json,friction_json,source_observation_id)
                    VALUES(?,?,?,?,?,?,?,?,?,'unverified','unknown','[]',?,?)""",
                    (itinerary_id, search_id, offer.provider_option_key, offer.quoted_total,
                     offer.currency, offer.quote_scope, offer.stops, offer.total_duration_minutes,
                     json.dumps(offer.airlines), json.dumps({
                         "evidence_status": "unknown",
                         "note": "fast-flights does not establish checked-baggage allowance or connection handling."
                     }), observation_id))
                for leg in offer.legs:
                    c.execute("""INSERT INTO flight_leg
                        (id,itinerary_id,leg_type,leg_order,departure_airport,arrival_airport,
                         departure_at,arrival_at,duration_minutes,segments_json,source_observation_id)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        ("leg_" + secrets.token_hex(12), itinerary_id, leg.leg_type,
                         leg.leg_order, leg.departure_airport, leg.arrival_airport,
                         leg.departure_at, leg.arrival_at, leg.duration_minutes,
                         json.dumps(leg.segments), observation_id))
                persisted.append({
                    "itinerary_id": itinerary_id, "quoted_total": offer.quoted_total,
                    "currency": offer.currency, "airlines": offer.airlines,
                    "stops": offer.stops, "legs_stored": len(offer.legs),
                    "outbound_present": any(x.leg_type == "outbound" for x in offer.legs),
                    "return_present": any(x.leg_type == "return" for x in offer.legs),
                    "quote_scope": offer.quote_scope,
                })
            c.execute("""INSERT INTO api_call_log
                (id,provider,operation,trip_search_id,requested_at,status,estimated_units,metadata_json)
                VALUES(?,?,?,?,?,?,1,?)""",
                ("call_" + secrets.token_hex(12), "fast_flights", "round_trip_search",
                 trip_id, requested_at, "success" if offers else "success_empty",
                 json.dumps(metadata)))
        return {
            "trip_id": trip_id, "destination_id": destination_id,
            "destination_airport": destination_airport, "provider": "fast_flights",
            "search_id": search_id, "source_observation_id": observation_id,
            "searched_at": retrieved_at, "result_count": len(persisted),
            "skipped_unpriced": skipped_unpriced,
            "skipped_unreadable": skipped_unreadable,
            "items": persisted,
            "status": "results_returned" if persisted else "provider_returned_no_options",
            "note": "Google Flights results are scraped, indicative observations—not guaranteed availability or bookable inventory. Each price is the round-trip total for the whole party, as Google Flights showed it; confirm it at checkout. Schedule times are local to each airport. Missing return-leg data remains missing.",
        }
