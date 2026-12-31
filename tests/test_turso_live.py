"""Opt-in integration checks against a dedicated Turso test database.

Set ARES_TURSO_TEST_DATABASE_URL and TURSO_AUTH_TOKEN to run:
    python -m unittest tests.test_turso_live -v

Never point this test at production: it creates and drops uniquely named tables.
"""
import os
import secrets
import unittest

from ares.database import connect_database

TURSO_TEST_URL = os.getenv("ARES_TURSO_TEST_DATABASE_URL", "").strip()


@unittest.skipUnless(TURSO_TEST_URL, "ARES_TURSO_TEST_DATABASE_URL is not configured")
class TursoLiveReleaseTests(unittest.TestCase):
    def test_foreign_keys_and_transaction_commit_rollback(self):
        production_url = os.getenv("ARES_DATABASE_URL", "").strip()
        if production_url and production_url == TURSO_TEST_URL:
            self.fail("Turso release tests must use a dedicated database, not ARES_DATABASE_URL")

        suffix = secrets.token_hex(6)
        parent = f"ares_release_parent_{suffix}"
        child = f"ares_release_child_{suffix}"
        conn = connect_database(TURSO_TEST_URL)
        try:
            fk_state = conn.execute("PRAGMA foreign_keys").fetchone()
            self.assertIsNotNone(fk_state)
            self.assertEqual(int(fk_state[0]), 1, "foreign-key enforcement is disabled")

            conn.execute(f'CREATE TABLE "{parent}" (id INTEGER PRIMARY KEY)')
            conn.execute(
                f'CREATE TABLE "{child}" (id INTEGER PRIMARY KEY, parent_id INTEGER NOT NULL, '
                f'FOREIGN KEY(parent_id) REFERENCES "{parent}"(id))'
            )
            conn.commit()

            conn.execute("BEGIN")
            conn.execute(f'INSERT INTO "{parent}" (id) VALUES (?)', (1,))
            conn.execute(f'INSERT INTO "{child}" (id, parent_id) VALUES (?, ?)', (1, 1))
            conn.rollback()
            self.assertEqual(
                conn.execute(f'SELECT COUNT(*) FROM "{parent}"').fetchone()[0], 0
            )
            self.assertEqual(
                conn.execute(f'SELECT COUNT(*) FROM "{child}"').fetchone()[0], 0
            )

            conn.execute("BEGIN")
            conn.execute(f'INSERT INTO "{parent}" (id) VALUES (?)', (2,))
            conn.execute(f'INSERT INTO "{child}" (id, parent_id) VALUES (?, ?)', (2, 2))
            conn.commit()
            self.assertEqual(
                conn.execute(f'SELECT COUNT(*) FROM "{child}"').fetchone()[0], 1
            )

            conn.execute("BEGIN")
            with self.assertRaises(Exception):
                conn.execute(f'INSERT INTO "{child}" (id, parent_id) VALUES (?, ?)', (3, 999))
            conn.rollback()
        finally:
            try:
                conn.execute(f'DROP TABLE IF EXISTS "{child}"')
                conn.execute(f'DROP TABLE IF EXISTS "{parent}"')
                conn.commit()
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
