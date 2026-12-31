import base64
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from ares.api.app import create_app
from ares.cost_components import build_cost_rollup

ROOT = Path(__file__).resolve().parents[1]


class CostComponentRollupTests(unittest.TestCase):
    def test_missing_categories_never_become_zero_or_complete_totals(self):
        result = build_cost_rollup(
            {"currency": "INR", "flight_cost": 50000},
            [{"category": "meals", "scope": "mandatory", "amount": 12000,
              "evidence_status": "user_estimate"}],
        )
        self.assertEqual(result["flight_full_party_total"], 50000)
        self.assertIsNone(result["mandatory_trip_total"])
        self.assertEqual(result["mandatory_known_subtotal"], 62000)
        self.assertIsNone(result["all_in_trip_total"])
        self.assertIn("local_transport", result["mandatory_unknown_categories"])
        self.assertIn("activities", result["all_in_unknown_categories"])

    def test_discretionary_scope_cannot_resolve_mandatory_category(self):
        components = [
            {"category": category, "scope": "mandatory", "amount": 0,
             "evidence_status": "not_applicable"}
            for category in ("local_transport", "transfers", "baggage", "visa",
                             "insurance", "taxes_fees", "forex_fees")
        ]
        components.append({"category": "meals", "scope": "discretionary",
                           "amount": 12000, "evidence_status": "user_estimate"})
        components.append({"category": "activities", "scope": "discretionary",
                           "amount": 5000, "evidence_status": "user_estimate"})
        result = build_cost_rollup(
            {"currency": "INR", "flight_cost": 50000},
            components,
        )
        self.assertIsNone(result["mandatory_trip_total"])
        self.assertIn("meals", result["mandatory_unknown_categories"])
        self.assertIsNone(result["all_in_trip_total"])

    def test_explicit_not_applicable_categories_allow_complete_rollup(self):
        components = [
            {"category": category, "scope": "mandatory", "amount": 0,
             "evidence_status": "not_applicable"}
            for category in ("meals", "local_transport", "transfers", "baggage",
                             "visa", "insurance", "taxes_fees", "forex_fees")
        ]
        components.append({"category": "activities", "scope": "discretionary",
                           "amount": 15000, "evidence_status": "user_estimate"})
        result = build_cost_rollup(
            {"currency": "INR", "flight_cost": 50000},
            components,
        )
        self.assertEqual(result["mandatory_trip_total"], 50000)
        self.assertEqual(result["all_in_trip_total"], 65000)
        self.assertEqual(result["mandatory_cost_status"], "complete")
        self.assertEqual(result["all_in_cost_status"], "complete")


class TripCostComponentApiTests(unittest.TestCase):
    def setUp(self):
        clock=mock.patch("ares.fares.utc_now",return_value=datetime(2026,12,31,9,tzinfo=timezone.utc)); clock.start(); self.addCleanup(clock.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "f4.sqlite"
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
                VALUES('f4-goa','Goa','India','now','now')""")
            conn.execute("""INSERT INTO search_destination
                (id,trip_search_id,destination_id,discovery_source)
                VALUES('f4-sd',?,'f4-goa','test')""", (self.trip,))
            conn.execute("""INSERT INTO flight_search
                (id,trip_search_id,destination_id,origin_airport,destination_airport,outbound_date,return_date,
                 adults,children,currency,provider,searched_at)
                VALUES('f4-fs',?,'f4-goa','BLR','GOI','2027-04-12','2027-04-18',2,0,'INR','test',?)""",
                (self.trip, datetime.now(timezone.utc).isoformat()))
            conn.execute("""INSERT INTO flight_itinerary
                (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops)
                VALUES('f4-fi','f4-fs','one',50000,'INR','round_trip',0)""")

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_component_validation_and_currency_match(self):
        base = {"destination_id": "f4-goa", "category": "meals", "scope": "mandatory",
                "label": "Food allowance", "currency": "INR", "evidence_status": "user_estimate",
                "amount": 12000}
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/cost-components",
                                          json={**base, "amount": None}).status_code, 422)
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/cost-components",
                                          json={**base, "currency": "USD"}).status_code, 422)
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/cost-components",
                                          json={**base, "evidence_status": "official_source",
                                                "source_url": None}).status_code, 422)

    def test_create_list_and_delete_component(self):
        response = self.client.post(f"/api/trips/{self.trip}/cost-components", json={
            "destination_id": "f4-goa", "category": "meals", "scope": "mandatory",
            "label": "Food allowance for full party", "amount": 12000,
            "currency": "INR", "evidence_status": "user_estimate",
        })
        self.assertEqual(response.status_code, 201, response.text)
        component_id = response.json()["id"]
        listing = self.client.get(f"/api/trips/{self.trip}/cost-components")
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(len(listing.json()["items"]), 1)
        rollup = listing.json()["destination_rollups"][0]["cost_rollup"]
        self.assertEqual(rollup["flight_full_party_total"], 50000)
        self.assertIsNone(rollup["mandatory_trip_total"])
        self.assertEqual(rollup["mandatory_known_subtotal"], 62000)
        self.assertTrue(self.client.delete(
            f"/api/trips/{self.trip}/cost-components/{component_id}").json()["deleted"])
        self.assertEqual(self.client.get(
            f"/api/trips/{self.trip}/cost-components").json()["items"], [])

    def test_unknown_component_is_explicit_and_not_counted_as_zero(self):
        response = self.client.post(f"/api/trips/{self.trip}/cost-components", json={
            "destination_id": "f4-goa", "category": "visa", "scope": "mandatory",
            "label": "Visa cost not yet verified", "amount": None,
            "currency": "INR", "evidence_status": "unknown",
        })
        self.assertEqual(response.status_code, 201, response.text)
        item = self.client.get(f"/api/trips/{self.trip}/cost-components").json()["items"][0]
        self.assertIsNone(item["amount"])
        self.assertEqual(item["evidence_status"], "unknown")


if __name__ == "__main__":
    unittest.main()
