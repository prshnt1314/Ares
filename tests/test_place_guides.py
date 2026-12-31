import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from ares.api.app import create_app
from ares.place_guides import _validate, load_guides

ROOT = Path(__file__).resolve().parents[1]


class Rates:
    def rates(self, base, symbols):
        return {"base": base, "date": "2026-12-31", "dates": {}, "rates": {"THB": 0.4}}


class PlaceGuideTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "guide.sqlite"
        with sqlite3.connect(self.db) as c:
            c.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        self.app = create_app(self.db, sync_username="admin", sync_password="secret", load_catalogue=True)
        self.addCleanup(self.app.state.sync_manager.shutdown)
        self.app.state.fx_client = Rates()
        self.site = TestClient(self.app)
        self.ids = {item["canonical_name"]: item for item in self.site.get("/api/discover").json()["items"]}

    def test_guide_comes_with_the_rate_in_rupees(self):
        self.assertTrue(self.ids["Bangkok"]["has_guide"])
        guide = self.site.get(f"/api/destinations/{self.ids['Bangkok']['id']}/guide").json()
        self.assertEqual((guide["currency"], guide["inr_per_unit"], guide["rate_date"]), ("THB", 2.5, "2026-12-31"))

    def test_guide_still_opens_without_a_rate(self):
        self.app.state.fx_retry_after = float("inf")
        guide = self.site.get(f"/api/destinations/{self.ids['Bangkok']['id']}/guide")
        self.assertEqual(guide.status_code, 200)
        self.assertIsNone(guide.json()["inr_per_unit"])

    def test_a_place_without_a_guide_says_so(self):
        self.assertFalse(self.ids["Goa"]["has_guide"])
        self.assertEqual(self.site.get(f"/api/destinations/{self.ids['Goa']['id']}/guide").status_code, 404)

    def test_every_fact_needs_a_listed_source(self):
        guide = copy.deepcopy(next(iter(load_guides().values())))
        guide["warnings"][0]["sources"] = ["reddit"]
        with self.assertRaisesRegex(ValueError, "without a listed source"):
            _validate([guide])
