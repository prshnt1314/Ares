import contextlib
import io
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from ares.api.app import create_app
from ares.database import connect_database, execute_script
from ares.fare_samples import collect_samples, plan_samples
from ares.fares import origin_today
from ares.providers.fast_flights import FastFlightsProviderError, LiveFlightOffer, NormalizedFlightLeg
from scripts import daily_fares

ROOT = Path(__file__).resolve().parents[1]


class FakeGoogle:
    def __init__(self, fail_from=None, prices=None):
        self.asked, self.queries, self.fail_from, self.prices = [], [], fail_from, prices or {}

    def search_round_trip(self, **query):
        self.asked.append(query["destination"])
        self.queries.append(query)
        if self.fail_from is not None and len(self.asked) > self.fail_from:
            raise FastFlightsProviderError("blocked")
        leg = NormalizedFlightLeg("outbound", 1, "BLR", query["destination"], query["outbound_date"] + "T08:00",
                                  query["outbound_date"] + "T12:00", 240, [])
        price = float(self.prices.get(query["outbound_date"], 40000))
        return [LiveFlightOffer(query["destination"], price, "INR", ["IndiGo"], [leg], 0, 240)]


class DailyFaresTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = str(Path(folder.name) / "ares.sqlite")
        conn = connect_database(self.db)
        execute_script(conn, (ROOT / "schema.sql").read_text(encoding="utf-8"))
        conn.commit()
        conn.close()
        app = create_app(self.db, sync_username="admin", sync_password="secret", load_catalogue=True)
        self.site = TestClient(app)
        self.site.__enter__()
        self.addCleanup(self.site.__exit__, None, None, None)

    def save_dates(self):
        out = origin_today() + timedelta(days=60)
        saved = self.site.put("/api/discover/search", auth=("admin", "secret"), json={
            "outbound_date": out.isoformat(), "return_date": (out + timedelta(days=6)).isoformat(),
            "adults": 2, "children": 1, "child_ages": [1], "infants_on_lap": 1})
        self.assertEqual(saved.status_code, 200, saved.text)

    def run_script(self, google, samples=0, **options):
        self.enriched = []
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            code = daily_fares.run(self.db, pause=0, samples=samples, client=google,
                                   enrich=lambda db, trip, progress, context: self.enriched.append(context) or {}, **options)
        return code, printed.getvalue()

    def test_every_destination_is_searched_in_order_and_shown_on_discover(self):
        self.save_dates()
        google = FakeGoogle()
        code, printed = self.run_script(google)
        self.assertEqual((code, len(google.asked), google.asked[:3]), (0, 50, ["GOI", "DXB", "BOM"]))
        self.assertIn("Saved live fares for 50 of 50", printed)
        self.assertEqual(len(self.enriched[0]["destination_ids"]), 50)
        items = self.site.get("/api/discover").json()["items"]
        self.assertTrue(all(item["overview"]["fare"]["source"] == "live" for item in items))

    def test_a_second_run_does_only_what_is_missing(self):
        self.save_dates()
        google = FakeGoogle(fail_from=3)
        code, printed = self.run_script(google, samples=50)
        self.assertEqual((code, len(google.asked)), (1, 5))  # No sampling once Google refuses.
        self.assertIn("Saved live fares for 3 of 50", printed)
        self.assertIn("blocked", printed)
        with mock.patch("ares.live_search.COOLDOWN_SECONDS", 0):
            google = FakeGoogle()
            self.run_script(google, limit=5)
            self.assertEqual(len(google.asked), 2)
            self.assertIn("Nothing left", self.run_script(FakeGoogle(), limit=5)[1])
            again = FakeGoogle()
            self.run_script(again, limit=5, search_again=True)
            self.assertEqual(len(again.asked), 5)

    def test_total_failure_is_reported_and_dates_are_required(self):
        google = FakeGoogle()
        self.assertIn("Save dates only", self.run_script(google)[1])
        self.assertEqual(google.asked, [])
        self.save_dates()
        google = FakeGoogle(fail_from=0)
        self.assertEqual(self.run_script(google)[0], 1)
        self.assertEqual(len(google.asked), 2)
        self.assertEqual(self.enriched, [])

    def test_monthly_samples_become_a_usual_fare(self):
        google = FakeGoogle(prices={"2027-01-13": 30000, "2027-01-16": 50000})
        with mock.patch("ares.fares.utc_now", return_value=datetime(2027, 1, 2, tzinfo=timezone.utc)):
            code, printed = self.run_script(google, samples=60)
            self.assertEqual(code, 0, printed)
            self.assertIn("Save dates only", printed)
            # Nearest month first for every place, then the next month in the same order.
            self.assertEqual([q["outbound_date"] for q in google.queries], ["2027-01-13"] * 50 + ["2027-02-10"] * 10)
            self.assertEqual(google.asked[:2], ["GOI", "DXB"])
            self.assertTrue(all((q["adults"], q["children"]) == (1, 0) for q in google.queries))
            following = FakeGoogle()
            self.run_script(following, samples=1)
            self.assertNotIn(following.asked[0], google.asked[50:])
            conn = connect_database(self.db)
            goa = dict(conn.execute("SELECT * FROM fare_sample WHERE price=30000 LIMIT 1").fetchone())
            conn.execute("""INSERT INTO fare_sample VALUES(?,'BLR','2027-01-16','2027-01-23',50000,'INR',0,'fast_flights','x')""",
                         (goa["destination_id"],))
            conn.commit()
            conn.close()
            body = self.site.get("/api/fare-estimates").json()
        self.assertEqual(body["months"][:2], ["2027-01", "2027-02"])
        month = body["items"][goa["destination_id"]]["2027-01"]
        self.assertEqual((month["average"], month["lowest"], month["highest"], month["samples"]), (40000, 30000, 50000, 2))

    def test_samples_are_renewed_after_a_month_and_stop_when_refused(self):
        start = datetime(2027, 1, 2, tzinfo=timezone.utc)
        place = {"id": None, "name": "Goa", "airport": "GOI", "depart": "2027-06-09", "return": "2027-06-16"}
        conn = connect_database(self.db)
        self.addCleanup(conn.close)
        first = plan_samples(conn, start.date(), 2000, start)
        self.assertEqual(len(first[0]), first[1])
        with mock.patch("ares.fare_samples.time.sleep"):
            stored = collect_samples(lambda: connect_database(self.db), first[0], FakeGoogle(), 0)
        self.assertEqual(stored, (first[1], False))
        self.assertEqual(plan_samples(conn, start.date(), 5, datetime.now(timezone.utc)), ([], 0))
        self.assertEqual(plan_samples(conn, start.date(), 5, datetime.now(timezone.utc) + timedelta(days=31))[1], first[1])
        refused = FakeGoogle(fail_from=0)
        self.assertEqual(collect_samples(None, [place] * 5, refused, 0), (0, True))
        self.assertEqual(len(refused.asked), 2)

    def test_env_file_is_read_without_overriding_what_is_set(self):
        path = Path(self.db).with_name("env")
        path.write_text("# note\nARES_T1 = 'libsql://x=y'\nARES_T2=file\n\n", encoding="utf-8-sig")
        with mock.patch.dict(os.environ, {"ARES_T2": "set"}):
            daily_fares.load_env(path)
            self.assertEqual((os.environ["ARES_T1"], os.environ["ARES_T2"]), ("libsql://x=y", "set"))


if __name__ == "__main__":
    unittest.main()
