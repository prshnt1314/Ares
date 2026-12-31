import base64
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from ares.api.app import create_app
from ares.providers.fast_flights import (
    LiveFlightOffer, NormalizedFlightLeg,
)

ROOT = Path(__file__).resolve().parents[1]


class FakeFastFlightsClient:
    def __init__(self, offers):
        self.offers = offers
        self.kwargs = None

    def search_round_trip(self, **kwargs):
        self.kwargs = kwargs
        return self.offers


def make_offer(include_return=True):
    outbound = NormalizedFlightLeg(
        leg_type="outbound", leg_order=1, departure_airport="BLR",
        arrival_airport="BKK", departure_at="2027-04-12T08:00",
        arrival_at="2027-04-12T14:00", duration_minutes=360,
        segments=[{"departure_airport":"BLR","arrival_airport":"BKK",
                   "departure_at":"2027-04-12T08:00","arrival_at":"2027-04-12T14:00",
                   "duration_minutes":360}],
    )
    legs = [outbound]
    if include_return:
        legs.append(NormalizedFlightLeg(
            leg_type="return", leg_order=1, departure_airport="BKK",
            arrival_airport="BLR", departure_at="2027-04-18T15:00",
            arrival_at="2027-04-18T20:30", duration_minutes=360,
            segments=[{"departure_airport":"BKK","arrival_airport":"BLR",
                       "departure_at":"2027-04-18T15:00","arrival_at":"2027-04-18T20:30",
                       "duration_minutes":360}],
        ))
    return LiveFlightOffer(
        provider_option_key="test-live-option", quoted_total=32000.0,
        currency="INR", airlines=["Example Air"], legs=legs, stops=0,
        total_duration_minutes=sum(x.duration_minutes for x in legs),
    )


class FastFlightsApiTests(unittest.TestCase):
    def setUp(self):
        clock=mock.patch("ares.fares.utc_now",return_value=datetime(2026,12,31,9,tzinfo=timezone.utc)); clock.start(); self.addCleanup(clock.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "fast-flights.sqlite"
        with sqlite3.connect(self.db) as conn:
            conn.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        self.app = create_app(self.db, sync_username="admin", sync_password="secret")
        self.app.state.fast_flights_enabled = True
        self.fake = FakeFastFlightsClient([make_offer()])
        self.app.state.live_search.client = self.fake
        self.client = TestClient(self.app)
        token = base64.b64encode(b"admin:secret").decode("ascii")
        self.client.headers.update({"Authorization": "Basic " + token})
        self.trip = self.client.post("/api/trips", json={
            "origin_airport": "BLR", "outbound_date": "2027-04-12",
            "return_date": "2027-04-18", "currency": "INR", "adults": 2,
        }).json()["trip_id"]
        with sqlite3.connect(self.db) as conn:
            conn.execute("""INSERT INTO destination
                (id,canonical_name,country_name,airport_codes_json,created_at,updated_at)
                VALUES('live-destination','Bangkok','Thailand','["BKK"]','now','now')""")
            conn.execute("""INSERT INTO search_destination
                (id,trip_search_id,destination_id,discovery_source)
                VALUES('live-sd',?,'live-destination','test')""", (self.trip,))

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_live_search_persists_source_offer_and_both_legs(self):
        response = self.client.post(
            f"/api/trips/{self.trip}/live-flights",
            json={"destination_id":"live-destination","travel_class":"economy","max_results":5},
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["provider"], "fast_flights")
        self.assertEqual(payload["result_count"], 1)
        self.assertEqual(payload["items"][0]["return_present"], True)
        self.assertEqual(self.fake.kwargs["origin"], "BLR")
        self.assertEqual(self.fake.kwargs["destination"], "BKK")
        with sqlite3.connect(self.db) as conn:
            conn.row_factory = sqlite3.Row
            search = conn.execute("SELECT * FROM flight_search WHERE id=?", (payload["search_id"],)).fetchone()
            self.assertEqual(search["provider"], "fast_flights")
            observation = conn.execute("SELECT * FROM source_observation WHERE id=?", (payload["source_observation_id"],)).fetchone()
            self.assertEqual(observation["provider"], "fast_flights")
            self.assertEqual(observation["provider_status"], "success")
            legs = conn.execute("""SELECT leg_type,departure_at FROM flight_leg
                WHERE itinerary_id=? ORDER BY leg_type""", (payload["items"][0]["itinerary_id"],)).fetchall()
            self.assertEqual({x["leg_type"] for x in legs}, {"outbound", "return"})
            self.assertTrue(all(len(x["departure_at"]) == 16 for x in legs))

    def test_live_price_feeds_trip_flight_cost(self):
        response = self.client.post(
            f"/api/trips/{self.trip}/live-flights", json={"destination_id":"live-destination"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["skipped_unpriced"], 0)
        estimate = self.client.get(f"/api/trips/{self.trip}/cost-estimates").json()["items"][0]
        self.assertEqual(estimate["flight"]["amount"], 32000.0)
        self.assertFalse(estimate["flight"]["is_estimate"])
        self.assertFalse(estimate["hotels_included"])

    def test_disabled_provider_is_not_called(self):
        self.app.state.fast_flights_enabled = False
        response = self.client.post(
            f"/api/trips/{self.trip}/live-flights",
            json={"destination_id":"live-destination"},
        )
        self.assertEqual(response.status_code, 503)
        self.assertIsNone(self.fake.kwargs)

    def test_destination_must_belong_to_trip(self):
        response = self.client.post(
            f"/api/trips/{self.trip}/live-flights",
            json={"destination_id":"not-in-trip"},
        )
        self.assertEqual(response.status_code, 422)

    def test_provider_empty_result_is_not_recorded_as_no_flights(self):
        self.app.state.live_search.client = FakeFastFlightsClient([])
        response = self.client.post(
            f"/api/trips/{self.trip}/live-flights",
            json={"destination_id":"live-destination"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "provider_returned_no_options")
        self.assertEqual(response.json()["result_count"], 0)
        self.assertIn("not guaranteed availability", response.json()["note"])

    def test_under_two_child_requires_explicit_infant_seat_type(self):
        trip_response = self.client.post("/api/trips", json={
            "origin_airport": "BLR", "outbound_date": "2027-04-12",
            "return_date": "2027-04-18", "currency": "INR",
            "adults": 1, "children": 1, "child_ages": [1],
        })
        self.assertEqual(trip_response.status_code, 201, trip_response.text)
        infant_trip = trip_response.json()["trip_id"]
        with sqlite3.connect(self.db) as conn:
            conn.execute("""INSERT INTO search_destination
                (id,trip_search_id,destination_id,discovery_source)
                VALUES('infant-sd',?,'live-destination','test')""", (infant_trip,))
        missing_mode = self.client.post(
            f"/api/trips/{infant_trip}/live-flights",
            json={"destination_id":"live-destination"},
        )
        self.assertEqual(missing_mode.status_code, 422)
        selected_mode = self.client.post(
            f"/api/trips/{infant_trip}/live-flights",
            json={"destination_id":"live-destination","infants_in_seat":1},
        )
        self.assertEqual(selected_mode.status_code, 200, selected_mode.text)
        self.assertEqual(self.fake.kwargs["children"], 0)
        self.assertEqual(self.fake.kwargs["infants_in_seat"], 1)

    def test_recent_search_is_rate_limited(self):
        first = self.client.post(
            f"/api/trips/{self.trip}/live-flights",
            json={"destination_id":"live-destination"},
        )
        self.assertEqual(first.status_code, 200, first.text)
        second = self.client.post(
            f"/api/trips/{self.trip}/live-flights",
            json={"destination_id":"live-destination"},
        )
        self.assertEqual(second.status_code, 429)


if __name__ == "__main__":
    unittest.main()
