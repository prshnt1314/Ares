import copy
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from ares.api.app import create_app
from ares.destination_catalog import load_destination_catalog
from ares.place_guides import _validate, load_guides, needs_check
from scripts.check_guides import dead_links, report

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

    def test_every_place_in_the_list_has_a_guide(self):
        self.assertEqual({guide["place"] for guide in load_guides().values()},
                         {item["name"] for item in load_destination_catalog()})
        self.assertTrue(all(item["has_guide"] for item in self.ids.values()))

    def test_indian_places_need_no_exchange_rate(self):
        self.app.state.fx_retry_after = float("inf")
        guide = self.site.get(f"/api/destinations/{self.ids['Goa']['id']}/guide").json()
        self.assertEqual((guide["currency"], guide["inr_per_unit"], guide["rate_date"]), ("INR", 1, None))

    def test_a_place_without_a_guide_says_so(self):
        with patch("ares.api.app.load_guides", return_value={}):
            self.assertEqual(self.site.get(f"/api/destinations/{self.ids['Goa']['id']}/guide").status_code, 404)

    def test_a_score_needs_a_source_but_a_gap_does_not(self):
        guide = copy.deepcopy(next(iter(load_guides().values())))
        guide["ratings"][0].update(score=None, sources=[])
        _validate([guide])
        guide["ratings"][0]["score"] = 4
        with self.assertRaisesRegex(ValueError, "without a listed source"):
            _validate([guide])

    def test_old_guides_and_dead_links_are_reported(self):
        guide = {"place": "Goa", "checked_at": "2026-12-31", "ratings": [{"label": "Stroller", "score": None}],
                 "sources": {"a": {"url": "https://a.test"}, "b": {"url": "https://b.test"}}}
        self.assertFalse(needs_check(guide, date(2027, 6, 1)))
        self.assertEqual(report([guide], ["Goa", "Surat"], date(2027, 8, 1)),
                         ["2026-12-31  Goa  CHECK AGAIN  not rated: Stroller", "no guide    Surat"])
        self.assertEqual(dead_links(guide, {"https://a.test": 404, "https://b.test": 403}.get), ["https://a.test (404)"])

        def offline(url):
            raise OSError("no network")
        self.assertEqual(dead_links(guide, offline), ["https://a.test (no connection: OSError)", "https://b.test (no connection: OSError)"])

    def test_every_fact_needs_a_listed_source(self):
        guide = copy.deepcopy(next(iter(load_guides().values())))
        guide["warnings"][0]["sources"] = ["reddit"]
        with self.assertRaisesRegex(ValueError, "without a listed source"):
            _validate([guide])
