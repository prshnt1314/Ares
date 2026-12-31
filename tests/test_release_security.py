import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from argon2 import PasswordHasher
from ares.api.app import create_app

ROOT = Path(__file__).resolve().parents[1]

class PersistentAdminSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "security.sqlite"
        with sqlite3.connect(self.db) as c:
            c.executescript((ROOT / "schema.sql").read_text())
        self.env = patch.dict(os.environ, {
            "ARES_ADMIN_PASSWORD_HASH": PasswordHasher().hash("test-password-strong"),
            "ARES_COOKIE_SECURE": "false",
            "ARES_COOKIE_SAMESITE": "lax",
        })
        self.env.start()
        self.client = TestClient(create_app(self.db, sync_username="admin", sync_password=""))

    def tearDown(self):
        self.client.close()
        self.env.stop()
        self.tmp.cleanup()

    def test_health_reports_argon2_session_authentication_as_configured(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["sync_auth_configured"])

    def test_admin_session_survives_new_app_instance_and_logout_revokes_it(self):
        login = self.client.post("/api/admin/session", json={"username":"admin","password":"test-password-strong"})
        self.assertEqual(login.status_code, 200, login.text)
        cookie = self.client.cookies.get("ares_admin_session")
        self.assertTrue(cookie)
        with sqlite3.connect(self.db) as c:
            row = c.execute("SELECT session_hash FROM admin_session").fetchone()
        self.assertIsNotNone(row)
        import hashlib
        self.assertEqual(row[0], hashlib.sha256(cookie.encode()).hexdigest())

        second = TestClient(create_app(self.db, sync_username="admin", sync_password=""))
        second.cookies.set("ares_admin_session", cookie)
        self.assertTrue(second.get("/api/admin/session").json()["authenticated"])
        second.delete("/api/admin/session")
        self.assertFalse(second.get("/api/admin/session").json()["authenticated"])
        second.close()

    def test_failed_login_throttle_is_shared_across_app_instances(self):
        for _ in range(5):
            response = self.client.post("/api/admin/session", json={"username":"admin","password":"wrong"})
            self.assertEqual(response.status_code, 401)
        second = TestClient(create_app(self.db, sync_username="admin", sync_password=""))
        response = second.post("/api/admin/session", json={"username":"admin","password":"test-password-strong"})
        self.assertEqual(response.status_code, 429, response.text)
        self.assertEqual(response.headers.get("Retry-After"), "900")
        second.close()

if __name__ == "__main__":
    unittest.main()
