import base64
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from ares.api.app import create_app

ROOT = Path(__file__).resolve().parents[1]


class VisaEvidenceApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "f7.sqlite"
        with sqlite3.connect(self.db) as conn:
            conn.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        self.client = TestClient(create_app(self.db, sync_username="admin", sync_password="secret"))
        self.client.__enter__()
        token = base64.b64encode(b"admin:secret").decode("ascii")
        self.client.headers.update({"Authorization": "Basic " + token})
        self.trip = self.client.post("/api/trips", json={
            "origin_airport": "BLR", "outbound_date": "2027-01-10",
            "return_date": "2027-01-15", "currency": "INR", "adults": 2,
        }).json()["trip_id"]
        with sqlite3.connect(self.db) as conn:
            conn.execute("""INSERT INTO destination
                (id,canonical_name,country_name,created_at,updated_at)
                VALUES('f7-destination','Bangkok','Thailand','now','now')""")
            conn.execute("""INSERT INTO search_destination
                (id,trip_search_id,destination_id,discovery_source)
                VALUES('f7-sd',?,'f7-destination','test')""", (self.trip,))

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def payload(self):
        return {
            "destination_id": "f7-destination",
            "passport_nationality": "IND",
            "visa_status": "evisa",
            "source_authority": "Example Ministry of Foreign Affairs",
            "source_url": "https://example.gov/visas",
            "source_type": "government",
            "evidence_confidence": "high",
            "visa_fee_amount": 2500,
            "visa_fee_currency": "THB",
            "processing_days_min": 3,
            "processing_days_max": 14,
            "recommended_lead_days": 30,
            "max_stay_days": 60,
            "entry_conditions": ["Passport validity must meet official requirements"],
        }

    def test_saves_fee_processing_and_derives_insufficient_time_warning(self):
        response = self.client.post(f"/api/trips/{self.trip}/visa", json=self.payload())
        self.assertEqual(response.status_code, 201, response.text)
        result = self.client.get(f"/api/trips/{self.trip}/visa?passport_nationality=IND")
        self.assertEqual(result.status_code, 200, result.text)
        item = result.json()["items"][0]
        self.assertEqual(item["assessment"]["visa_fee_amount"], 2500)
        self.assertEqual(item["assessment"]["visa_fee_currency"], "THB")
        self.assertEqual(item["assessment"]["processing_days_max"], 14)
        self.assertEqual(item["assessment"]["recommended_lead_days"], 30)
        self.assertEqual(item["application_warning"]["code"], "insufficient_application_time")
        self.assertIn("official instructions", item["application_warning"]["message"])

    def test_rejects_non_https_and_high_confidence_non_official_source(self):
        payload = self.payload()
        payload["source_url"] = "http://example.gov/visas"
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/visa", json=payload).status_code, 422)
        payload = self.payload()
        payload["source_type"] = "airline"
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/visa", json=payload).status_code, 422)

    def test_rejects_incomplete_fee_and_inverted_processing_range(self):
        payload = self.payload()
        payload["visa_fee_currency"] = None
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/visa", json=payload).status_code, 422)
        payload = self.payload()
        payload["processing_days_min"] = 15
        payload["processing_days_max"] = 4
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/visa", json=payload).status_code, 422)

    def test_unknown_status_does_not_require_a_source_and_is_not_fresh(self):
        payload = {
            "destination_id": "f7-destination", "passport_nationality": "IND",
            "visa_status": "unknown", "evidence_confidence": "unverified",
        }
        response = self.client.post(f"/api/trips/{self.trip}/visa", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        item = self.client.get(f"/api/trips/{self.trip}/visa?passport_nationality=IND").json()["items"][0]
        self.assertEqual(item["freshness"], "unverified")
        self.assertIsNone(item["application_warning"])

    def test_rejects_destination_outside_trip(self):
        payload = self.payload()
        payload["destination_id"] = "not-linked"
        response = self.client.post(f"/api/trips/{self.trip}/visa", json=payload)
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
