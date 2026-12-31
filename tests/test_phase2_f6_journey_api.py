import base64
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from ares.api.app import create_app

ROOT = Path(__file__).resolve().parents[1]


class FlightLegEvidenceApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "f6.sqlite"
        with sqlite3.connect(self.db) as conn:
            conn.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        self.client = TestClient(create_app(self.db, sync_username="admin", sync_password="secret"))
        self.client.__enter__()
        token = base64.b64encode(b"admin:secret").decode("ascii")
        self.client.headers.update({"Authorization": "Basic " + token})
        self.trip = self.client.post("/api/trips", json={
            "origin_airport": "BLR", "outbound_date": "2027-04-12",
            "return_date": "2027-04-18", "currency": "INR", "adults": 2,
        }).json()["trip_id"]
        with sqlite3.connect(self.db) as conn:
            conn.execute("""INSERT INTO destination
                (id,canonical_name,country_name,created_at,updated_at)
                VALUES('f6-destination','Bangkok','Thailand','now','now')""")
            conn.execute("""INSERT INTO search_destination
                (id,trip_search_id,destination_id,discovery_source)
                VALUES('f6-sd',?,'f6-destination','test')""", (self.trip,))
            conn.execute("""INSERT INTO flight_search
                (id,trip_search_id,destination_id,origin_airport,destination_airport,
                 outbound_date,return_date,adults,children,currency,provider,searched_at)
                VALUES('f6-search',?,'f6-destination','BLR','BKK','2027-04-12',
                       '2027-04-18',2,0,'INR','test','2026-12-31T00:00:00Z')""",
                (self.trip,))
            conn.execute("""INSERT INTO flight_itinerary
                (id,flight_search_id,provider_option_key,currency,stops)
                VALUES('f6-itinerary','f6-search','test-option','INR',1)""")

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_ingests_outbound_and_return_legs_and_exposes_usable_time(self):
        response = self.client.put(
            f"/api/trips/{self.trip}/itineraries/f6-itinerary/legs",
            json={"legs": [
                {"leg_type": "outbound", "leg_order": 1, "departure_airport": "blr",
                 "arrival_airport": "bkk", "departure_at": "2027-04-12T08:00:00+05:30",
                 "arrival_at": "2027-04-12T16:00:00+07:00", "duration_minutes": 330},
                {"leg_type": "return", "leg_order": 1, "departure_airport": "bkk",
                 "arrival_airport": "blr", "departure_at": "2027-04-18T15:00:00+07:00",
                 "arrival_at": "2027-04-18T20:00:00+05:30", "duration_minutes": 300},
            ]},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["return_legs"], 1)
        assessment = self.client.get(f"/api/trips/{self.trip}/usable-time").json()
        self.assertEqual(assessment["items"][0]["journey_time_status"], "complete")
        self.assertEqual(assessment["items"][0]["usable_destination_window_hours"], 143.0)

    def test_rejects_duplicate_leg_order_and_invalid_timestamp(self):
        base = {"leg_type": "return", "leg_order": 1, "duration_minutes": 300}
        duplicate = self.client.put(
            f"/api/trips/{self.trip}/itineraries/f6-itinerary/legs",
            json={"legs": [base, base]},
        )
        self.assertEqual(duplicate.status_code, 422)
        invalid = self.client.put(
            f"/api/trips/{self.trip}/itineraries/f6-itinerary/legs",
            json={"legs": [{**base, "departure_at": "not-a-date"}]},
        )
        self.assertEqual(invalid.status_code, 422)

    def test_itinerary_must_belong_to_trip(self):
        response = self.client.put(
            f"/api/trips/{self.trip}/itineraries/not-this-trip/legs",
            json={"legs": [{"leg_type": "return", "leg_order": 1}]},
        )
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
