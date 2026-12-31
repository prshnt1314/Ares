import contextlib
import io
import os
import random
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from ares.destination_catalog import load_destination_catalog
from ares.api.app import create_app
from ares.database import connect_database, execute_script
from ares.fare_samples import collect_samples, monthly_estimates, plan_samples
from ares.fares import origin_today
from ares.providers.fast_flights import FastFlightsProviderError, LiveFlightOffer, NormalizedFlightLeg, RobotCheckError
from scripts import daily_fares

ROOT = Path(__file__).resolve().parents[1]


PLACES = len(load_destination_catalog())


class FakeGoogle:
    def __init__(self, fail_from=None, error=None):
        self.error = error or FastFlightsProviderError("blocked")
        self.asked, self.queries, self.fail_from = [], [], fail_from

    def search_round_trip(self, **query):
        self.asked.append(query["destination"])
        self.queries.append(query)
        if self.fail_from is not None and len(self.asked) > self.fail_from:
            raise self.error
        leg = NormalizedFlightLeg("outbound", 1, "BLR", query["destination"], query["outbound_date"] + "T08:00",
                                  query["outbound_date"] + "T12:00", 240, [])
        return [LiveFlightOffer(query["destination"], 40000.0, "INR", ["IndiGo"], [leg], 0, 240)]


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
        self.assertEqual((code, len(google.asked), google.asked[:3]), (0, PLACES, ["GOI", "DXB", "BOM"]))
        self.assertIn(f"Saved live fares for {PLACES} of {PLACES}", printed)
        self.assertEqual(len(self.enriched[0]["destination_ids"]), PLACES)
        items = self.site.get("/api/discover").json()["items"]
        self.assertTrue(all(item["overview"]["fare"]["source"] == "live" for item in items))

    def test_a_second_run_does_only_what_is_missing(self):
        self.save_dates()
        google = FakeGoogle(fail_from=3)
        code, printed = self.run_script(google, samples=50)
        self.assertEqual((code, len(google.asked)), (1, 5))  # No sampling once Google refuses.
        self.assertIn(f"Saved live fares for 3 of {PLACES}", printed)
        self.assertIn("blocked", printed)
        with mock.patch("ares.live_search.COOLDOWN_SECONDS", 0):
            google = FakeGoogle()
            self.run_script(google, limit=5)
            self.assertEqual(len(google.asked), 2)
            self.assertIn("Nothing left", self.run_script(FakeGoogle(), limit=5)[1])
            again = FakeGoogle()
            self.run_script(again, limit=5, search_again=True)
            self.assertEqual(len(again.asked), 5)

    def test_a_place_new_to_the_list_is_added_and_searched(self):
        self.save_dates()
        conn = connect_database(self.db)
        conn.execute("DELETE FROM destination_alias WHERE destination_id IN (SELECT id FROM destination WHERE canonical_name='Dubai')")
        conn.execute("DELETE FROM destination WHERE canonical_name='Dubai'")
        conn.commit()
        conn.close()
        google = FakeGoogle()
        code, printed = self.run_script(google, limit=2)
        self.assertIn("Added 1 new destinations.", printed)
        self.assertEqual((code, google.asked), (0, ["GOI", "DXB"]))

    def test_places_marked_interested_are_the_only_ones_searched(self):
        self.save_dates()
        body = self.site.get("/api/discover").json()
        conn = connect_database(self.db)
        trip = conn.execute("SELECT id FROM trip_search WHERE status='discover'").fetchone()["id"]
        conn.close()
        ids = {item["canonical_name"]: item["id"] for item in body["items"]}
        for name, mark in (("Tokyo", "interested"), ("Goa", "interested"), ("Dubai", "interested"), ("Dubai", "not_interested")):
            answer = self.site.post(f"/api/trips/{trip}/feedback", auth=("admin", "secret"),
                                    json={"destination_id": ids[name], "feedback_type": mark})
            self.assertEqual(answer.status_code, 201, answer.text)
        google = FakeGoogle()
        self.run_script(google)
        self.assertEqual(google.asked, ["GOI", "HND"])

    def test_total_failure_is_reported_and_dates_are_required(self):
        google = FakeGoogle()
        self.assertIn("Save dates only", self.run_script(google)[1])
        self.assertEqual(google.asked, [])
        self.save_dates()
        google = FakeGoogle(fail_from=0)
        self.assertEqual(self.run_script(google)[0], 1)
        self.assertEqual(len(google.asked), 2)
        self.assertEqual(self.enriched, [])

    def store_samples(self, items, searched_at, price=40000):
        conn = connect_database(self.db)
        for item in items:
            conn.execute("INSERT INTO fare_sample VALUES(?,'BLR',?,?,?,'INR',0,'fast_flights',?)",
                         (item["id"], item["depart"], item["return"], price, searched_at.isoformat()))
        conn.commit()
        conn.close()

    def test_the_script_samples_the_nearest_month_first(self):
        google = FakeGoogle()
        with mock.patch("ares.fares.utc_now", return_value=datetime(2027, 1, 2, tzinfo=timezone.utc)):
            code, printed = self.run_script(google, samples=60)
            self.assertEqual(code, 0, printed)
            self.assertIn("Save dates only", printed)
            self.assertEqual([q["outbound_date"][:7] for q in google.queries], ["2027-01"] * PLACES + ["2027-02"] * (60 - PLACES))
            self.assertEqual(google.asked[:2], ["GOI", "DXB"])
            self.assertGreater(len({q["outbound_date"] for q in google.queries[:PLACES]}), 5)
            self.assertTrue(all((q["adults"], q["children"]) == (1, 0) for q in google.queries))
            body = self.site.get("/api/fare-estimates").json()
        self.assertEqual(body["months"][:2], ["2027-01", "2027-02"])
        self.assertEqual(len(body["items"]), PLACES)

    def test_each_month_gets_one_random_trip_and_a_new_one_after_30_days(self):
        start = datetime(2027, 1, 2, tzinfo=timezone.utc)
        conn = connect_database(self.db)
        self.addCleanup(conn.close)
        items, due = plan_samples(conn, start.date(), 5000, start, random.Random(1))
        self.assertEqual((len(items), due), (11 * PLACES, 11 * PLACES))
        self.assertEqual(len({(item["id"], item["depart"][:7]) for item in items}), 11 * PLACES)
        lengths = set()
        for item in items:
            out, back = date.fromisoformat(item["depart"]), date.fromisoformat(item["return"])
            lengths.add((back - out).days)
            self.assertGreaterEqual(out, start.date() + timedelta(days=7))
            self.assertLessEqual(back, start.date() + timedelta(days=330))
        self.assertEqual(lengths, set(range(3, 11)))
        self.assertGreater(len({item["depart"] for item in items}), 200)
        self.assertNotEqual(items, plan_samples(conn, start.date(), 5000, start, random.Random(2))[0])
        self.store_samples(items, start)
        self.assertEqual(plan_samples(conn, start.date(), 5, start), ([], 0))
        later = start + timedelta(days=31)
        renewed = plan_samples(conn, later.date(), 5000, later)[0]
        self.assertGreater(len(renewed), 450)
        self.assertFalse({(x["id"], x["depart"]) for x in renewed} & {(x["id"], x["depart"]) for x in items})

    def test_estimate_averages_recent_samples_only(self):
        now = datetime(2027, 1, 2, tzinfo=timezone.utc)
        conn = connect_database(self.db)
        self.addCleanup(conn.close)
        goa = plan_samples(conn, now.date(), 1, now)[0][0]
        for day, price, age in (("10", 30000, 1), ("20", 50000, 80), ("25", 90000, 100), ("27", None, 1)):
            self.store_samples([{**goa, "depart": f"2027-04-{day}"}], now - timedelta(days=age), price)
        month = monthly_estimates(conn, now.date(), now)["items"][goa["id"]]["2027-04"]
        self.assertEqual((month["average"], month["lowest"], month["highest"], month["samples"]), (40000, 30000, 50000, 2))

    def test_sampling_stops_when_google_refuses_twice(self):
        place = {"id": "x", "name": "Goa", "airport": "GOI", "depart": "2027-06-09", "return": "2027-06-16"}
        refused = FakeGoogle(fail_from=0)
        self.assertEqual(collect_samples(None, [place] * 5, refused, 0), (0, True))
        self.assertEqual(len(refused.asked), 2)

    def test_a_robot_check_stops_everything_at_once(self):
        self.save_dates()
        google = FakeGoogle(fail_from=1, error=RobotCheckError("robot check"))
        code, printed = self.run_script(google, samples=50)
        self.assertEqual((code, len(google.asked)), (1, 2))
        self.assertIn(f"Saved live fares for 1 of {PLACES}", printed)
        google = FakeGoogle(fail_from=0, error=RobotCheckError("robot check"))
        self.assertEqual(collect_samples(None, [{"name": "Goa", "airport": "GOI", "depart": "a", "return": "b"}] * 5, google, 0), (0, True))
        self.assertEqual(len(google.asked), 1)

    def test_env_file_is_read_without_overriding_what_is_set(self):
        path = Path(self.db).with_name("env")
        path.write_text("# note\nARES_T1 = 'libsql://x=y'\nARES_T2=file\n\n", encoding="utf-8-sig")
        with mock.patch.dict(os.environ, {"ARES_T2": "set"}):
            daily_fares.load_env(path)
            self.assertEqual((os.environ["ARES_T1"], os.environ["ARES_T2"]), ("libsql://x=y", "set"))


if __name__ == "__main__":
    unittest.main()
