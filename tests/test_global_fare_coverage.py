import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from ares.database import connect_database, execute_script
from scripts.refresh_global_fares import refresh_global_fares

ROOT = Path(__file__).resolve().parents[1]


class FakeClient:
    token = "test-token"

    def __init__(self):
        self.calls = []

    def latest_prices(self, origin, destination, **kwargs):
        self.calls.append((origin, destination))
        if destination == "BKK":
            raise RuntimeError("provider timeout")
        if destination == "DPS":
            return SimpleNamespace(rows=[])
        return SimpleNamespace(rows=[{
            "depart_date": "2027-04-10",
            "return_date": "2027-04-17",
            "value": 19000,
            "found_at": "2026-12-30T10:00:00+00:00",
            "number_of_changes": 1,
            "gate": "Test Air",
            "actual": True,
        }])


class GlobalFareCoverageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "coverage.sqlite")
        conn = connect_database(self.db)
        execute_script(conn, (ROOT / "schema.sql").read_text(encoding="utf-8"))
        for dest_id, name, airport in (
            ("dest_singapore", "Singapore", "SIN"),
            ("dest_singapore_alt", "Singapore Island", "SIN"),
            ("dest_bali", "Bali", "DPS"),
            ("dest_bangkok", "Bangkok", "BKK"),
        ):
            conn.execute(
                """INSERT INTO destination
                   (id,canonical_name,airport_codes_json,created_at,updated_at)
                   VALUES(?,?,?,'2026-12-31','2026-12-31')""",
                (dest_id, name, f'["{airport}"]'),
            )
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_catalogue_tracks_empty_success_and_failure_separately(self):
        client = FakeClient()
        summary = refresh_global_fares(self.db, client)
        self.assertEqual(summary["unique_routes_in_master"], 3)
        self.assertEqual(summary["routes_fetched"], 2)
        self.assertEqual(summary["routes_successfully_empty"], 1)
        self.assertEqual(summary["routes_failed"], 1)
        self.assertEqual(summary["observations_inserted"], 1)
        self.assertEqual(set(client.calls), {("BLR", "SIN"), ("BLR", "DPS"), ("BLR", "BKK")})

        with sqlite3.connect(self.db) as conn:
            states = dict(conn.execute(
                "SELECT destination_airport,status FROM fare_route_coverage"
            ).fetchall())
            self.assertEqual(states["DPS"], "success_empty")
            self.assertEqual(states["SIN"], "success_with_rows")
            self.assertEqual(states["BKK"], "failed")
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM cached_fare_observation"
            ).fetchone()[0], 1)
            self.assertEqual(conn.execute(
                """SELECT COUNT(*) FROM cached_fare_destination_map
                   WHERE destination_id IN ('dest_singapore','dest_singapore_alt')"""
            ).fetchone()[0], 2)

    def test_recently_checked_routes_are_not_requested_again(self):
        client = FakeClient()
        first = refresh_global_fares(self.db, client)
        self.assertEqual(first["routes_fetched"], 2)
        second = refresh_global_fares(self.db, client)
        self.assertEqual(second["routes_fetched"], 0)
        self.assertEqual(second["routes_skipped_fresh"], 3)
        self.assertEqual(len(client.calls), 3)


if __name__ == "__main__":
    unittest.main()
