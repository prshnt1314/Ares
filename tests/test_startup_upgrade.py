"""Startup must bring databases from earlier releases up to the current schema."""
import base64
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from ares.api.app import create_app
from ares.database import ADDITIVE_COLUMNS
from ares.sync_handlers import ProviderSyncHandlers

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = (ROOT / "schema.sql").read_text(encoding="utf-8")
HOST = "immigration.example.gov"


class StartupUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "old.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def execute(self, *statements):
        conn = sqlite3.connect(self.db)
        try:
            for statement in statements:
                conn.execute(statement)
            conn.commit()
        finally:
            conn.close()

    def rows(self, sql):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def client(self):
        def fetch(url, allowed_hosts):
            return {"source_host": HOST, "http_status": 200, "content_type": "text/html",
                    "page_title": "Entry", "extracted_text": "Rules", "content_sha256": "a" * 64}
        client = TestClient(create_app(self.db, sync_username="admin", sync_password="secret",
                                       visa_source_fetcher=fetch))
        client.headers["Authorization"] = "Basic " + base64.b64encode(b"admin:secret").decode()
        return client

    def test_old_database_supports_visa_registry_and_recheck(self):
        conn = sqlite3.connect(self.db)
        conn.executescript(SCHEMA)
        conn.close()
        with self.client() as client:
            trip = client.post("/api/trips", json={
                "origin_airport": "BLR", "outbound_date": "2027-04-12",
                "return_date": "2027-04-18"}).json()["trip_id"]
        ProviderSyncHandlers().destination_discovery(str(self.db), trip, lambda message: None)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM destination WHERE country_code IS NULL"), [(0,)])

        # Recreate the state left by earlier releases.
        self.execute("UPDATE destination SET country_code=NULL",
                     *(f"ALTER TABLE {table} DROP COLUMN {column}" for table, column, _ in ADDITIVE_COLUMNS
                       if column != "registry_id"),
                     "DROP TABLE visa_source_observation",
                     """CREATE TABLE visa_source_observation (
                        id TEXT PRIMARY KEY, trip_search_id TEXT NOT NULL, destination_id TEXT NOT NULL,
                        passport_nationality TEXT NOT NULL, source_url TEXT NOT NULL, source_host TEXT,
                        retrieved_at TEXT NOT NULL, http_status INTEGER, content_type TEXT, page_title TEXT,
                        extracted_text TEXT, content_sha256 TEXT, fetch_status TEXT NOT NULL, error_message TEXT)""")

        with patch.dict("os.environ", {"ARES_VISA_OFFICIAL_HOSTS": HOST}), self.client() as client:
            for table, column, _ in ADDITIVE_COLUMNS:
                self.assertIn(column, [row[1] for row in self.rows(f"PRAGMA table_info({table})")])
            self.assertEqual(self.rows("SELECT country_code FROM destination WHERE canonical_name='Bangkok'"),
                             [("TH",)])
            created = client.post("/api/visa/source-registry", json={
                "passport_nationality": "IND", "destination_country_code": "TH",
                "source_authority": "Immigration", "source_url": f"https://{HOST}/entry"})
            self.assertEqual(created.status_code, 201, created.text)
            checked = client.post(f"/api/trips/{trip}/visa/source-observations/recheck-due",
                                  json={"passport_nationality": "IND"})
            self.assertEqual(checked.status_code, 200, checked.text)
            self.assertTrue(checked.json()["results"])
            self.assertEqual({r["fetch_status"] for r in checked.json()["results"]}, {"success"})
        self.assertEqual(self.rows("SELECT DISTINCT registry_id FROM visa_source_observation"),
                         [(created.json()["id"],)])

        with self.client():  # a second start is a no-op
            pass

    def test_unknown_country_keeps_unknown_code(self):
        conn = sqlite3.connect(self.db)
        conn.executescript(SCHEMA)
        conn.close()
        self.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) "
                     "VALUES('d','Atlantis','Nowhere','now','now')")
        with self.client():
            pass
        self.assertEqual(self.rows("SELECT country_code FROM destination"), [(None,)])


if __name__ == "__main__":
    unittest.main()
