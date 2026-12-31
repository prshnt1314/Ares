import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from ares.fare_refresh import GlobalFareRefreshManager


class GlobalFareRefreshManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "global-fares.sqlite")

    def tearDown(self):
        self.tmp.cleanup()

    def wait(self, manager, job_id):
        for _ in range(300):
            job = manager.get(job_id)
            if job["status"] not in ("queued", "running"):
                return job
            time.sleep(0.01)
        self.fail("global fare refresh timed out")

    def test_refresh_runs_without_trip_and_persists_summary_and_progress(self):
        calls = []
        def refresh_fn(db_path, client, origin, progress):
            calls.append((db_path, origin))
            progress("Cached fares: 1/1 — Bali")
            return {
                "destinations_selected": 1,
                "routes_fetched": 1,
                "observations_inserted": 3,
                "errors": [],
                "destinations_without_airport": [],
            }
        manager = GlobalFareRefreshManager(
            self.db, client=SimpleNamespace(token="configured"), refresh_fn=refresh_fn
        )
        try:
            job_id = manager.enqueue()
            job = self.wait(manager, job_id)
            self.assertEqual(job["status"], "completed")
            self.assertEqual(job["origin_airport"], "BLR")
            self.assertEqual(job["summary"]["observations_inserted"], 3)
            self.assertEqual(calls, [(self.db, "BLR")])
            with sqlite3.connect(self.db) as conn:
                tables = {row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
            self.assertIn("global_fare_refresh_job", tables)
            self.assertNotIn("trip_search", tables)
        finally:
            manager.shutdown()

    def test_refresh_rejects_missing_token_and_duplicate_active_job(self):
        manager = GlobalFareRefreshManager(
            self.db, client=SimpleNamespace(token=""),
            refresh_fn=lambda *args, **kwargs: {},
        )
        try:
            with self.assertRaisesRegex(RuntimeError, "TRAVELPAYOUTS_TOKEN"):
                manager.enqueue()
        finally:
            manager.shutdown()

        entered = threading.Event()
        release = threading.Event()
        def slow_refresh(*args, **kwargs):
            entered.set()
            release.wait(2)
            return {"errors": [], "destinations_without_airport": []}
        manager = GlobalFareRefreshManager(
            self.db, client=SimpleNamespace(token="configured"), refresh_fn=slow_refresh
        )
        try:
            manager.enqueue()
            self.assertTrue(entered.wait(2))
            with self.assertRaisesRegex(RuntimeError, "global_fare_refresh_already_active"):
                manager.enqueue()
            release.set()
        finally:
            release.set()
            manager.shutdown()


if __name__ == "__main__":
    unittest.main()
