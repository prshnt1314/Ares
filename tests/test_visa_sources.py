import base64
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from ares.api.app import create_app
from ares.visa_sources import VisaSourceFetchError, fetch_official_source

ROOT = Path(__file__).resolve().parents[1]


class _Response:
    status = 200
    def __init__(self, body, content_type="text/html; charset=utf-8"):
        self.body = body
        self.headers = {"Content-Type": content_type, "Content-Length": str(len(body))}
    def getheader(self, name, default=""):
        return self.headers.get(name, default)
    def read(self, size=-1):
        return self.body[:size]


class _Connection:
    def __init__(self, response):
        self.response = response
        self.request_args = None
        self.closed = False
    def request(self, method, path, headers):
        self.request_args = (method, path, headers)
    def getresponse(self):
        return self.response
    def close(self):
        self.closed = True


class VisaSourceFetcherTests(unittest.TestCase):
    def test_extracts_page_title_and_text_and_hashes_original_bytes(self):
        body = b"<html><head><title>Immigration rules</title><script>ignore me</script></head><body><h1>Entry</h1><p>Visa required for this category.</p></body></html>"
        connection = _Connection(_Response(body))
        result = fetch_official_source(
            "https://immigration.example.gov/entry?lang=en",
            allowed_hosts={"immigration.example.gov"},
            resolver=lambda *args, **kwargs: [(None, None, None, None, ("8.8.8.8", 443))],
            connection_factory=lambda host, address, timeout: connection,
        )
        self.assertEqual(result["page_title"], "Immigration rules")
        self.assertIn("Visa required for this category.", result["extracted_text"])
        self.assertNotIn("ignore me", result["extracted_text"])
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(connection.request_args[0:2], ("GET", "/entry?lang=en"))
        self.assertTrue(connection.closed)
        self.assertEqual(len(result["content_sha256"]), 64)

    def test_rejects_unlisted_host_and_private_dns(self):
        with self.assertRaisesRegex(VisaSourceFetchError, "not in ARES_VISA_OFFICIAL_HOSTS"):
            fetch_official_source("https://evil.example/visa", allowed_hosts={"immigration.example.gov"})
        with self.assertRaisesRegex(VisaSourceFetchError, "non-public"):
            fetch_official_source(
                "https://immigration.example.gov/visa",
                allowed_hosts={"immigration.example.gov"},
                resolver=lambda *args, **kwargs: [(None, None, None, None, ("127.0.0.1", 443))],
            )

    def test_rejects_redirects_instead_of_following_them(self):
        response = _Response(b"")
        response.status = 302
        response.headers["Location"] = "https://127.0.0.1/private"
        connection = _Connection(response)
        with self.assertRaisesRegex(VisaSourceFetchError, "Redirects are not followed"):
            fetch_official_source(
                "https://immigration.example.gov/visa",
                allowed_hosts={"immigration.example.gov"},
                resolver=lambda *args, **kwargs: [(None, None, None, None, ("8.8.8.8", 443))],
                connection_factory=lambda *args: connection,
            )


class VisaSourceCaptureApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "visa-source.sqlite"
        with sqlite3.connect(self.db) as conn:
            conn.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        self.trip = "trip-source"
        with sqlite3.connect(self.db) as conn:
            conn.execute("""INSERT INTO trip_search
                (id,origin_airport,outbound_date,return_date,currency,created_at)
                VALUES(?, 'BLR','2027-02-01','2027-02-08','INR','now')""", (self.trip,))
            conn.execute("""INSERT INTO destination
                (id,canonical_name,country_name,country_code,created_at,updated_at)
                VALUES('source-destination','Bangkok','Thailand','TH','now','now')""")
            conn.execute("""INSERT INTO search_destination
                (id,trip_search_id,destination_id,discovery_source)
                VALUES('source-sd',?,'source-destination','test')""", (self.trip,))
        self.fake_calls = []
        def fake_fetch(url, allowed_hosts):
            self.fake_calls.append((url, allowed_hosts))
            return {"source_host":"immigration.example.gov","http_status":200,
                    "content_type":"text/html","page_title":"Official entry rules",
                    "extracted_text":"The official page says check entry conditions.",
                    "content_sha256":"a" * 64}
        self.client = TestClient(create_app(
            self.db, sync_username="admin", sync_password="secret",
            visa_source_fetcher=fake_fetch))
        self.client.__enter__()
        token = base64.b64encode(b"admin:secret").decode()
        self.client.headers.update({"Authorization":"Basic " + token})
        self.env = patch.dict("os.environ", {"ARES_VISA_OFFICIAL_HOSTS":"immigration.example.gov"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_fetches_and_lists_source_capture_without_creating_assessment(self):
        payload = {"destination_id":"source-destination","passport_nationality":"IND",
                   "source_url":"https://immigration.example.gov/entry"}
        response = self.client.post(f"/api/trips/{self.trip}/visa/source-observations", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["fetch_status"], "success")
        self.assertIn("official page", response.json()["extracted_text"])
        self.assertEqual(self.fake_calls[0][1], {"immigration.example.gov"})
        listed = self.client.get(f"/api/trips/{self.trip}/visa/source-observations?passport_nationality=IND")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()["items"]), 1)
        self.assertEqual(listed.json()["items"][0]["content_sha256"], "a" * 64)
        visa = self.client.get(f"/api/trips/{self.trip}/visa?passport_nationality=IND")
        self.assertIsNone(visa.json()["items"][0]["assessment"])

    def test_requires_admin_and_trip_destination_ownership(self):
        anonymous = TestClient(create_app(self.db, sync_username="admin", sync_password="secret"))
        response = anonymous.post(f"/api/trips/{self.trip}/visa/source-observations", json={
            "destination_id":"source-destination","passport_nationality":"IND",
            "source_url":"https://immigration.example.gov/entry"})
        self.assertEqual(response.status_code, 401)
        anonymous.close()
        response = self.client.post(f"/api/trips/{self.trip}/visa/source-observations", json={
            "destination_id":"not-linked","passport_nationality":"IND",
            "source_url":"https://immigration.example.gov/entry"})
        self.assertEqual(response.status_code, 422)

    def test_requires_explicit_allowlist_configuration(self):
        with patch.dict("os.environ", {"ARES_VISA_OFFICIAL_HOSTS":""}):
            response = self.client.post(f"/api/trips/{self.trip}/visa/source-observations", json={
                "destination_id":"source-destination","passport_nationality":"IND",
                "source_url":"https://immigration.example.gov/entry"})
        self.assertEqual(response.status_code, 503)



    def test_registry_entry_rechecks_due_source_without_reentering_url(self):
        created = self.client.post("/api/visa/source-registry", json={
            "passport_nationality":"IND","destination_country_code":"TH",
            "source_authority":"Thailand Immigration","source_type":"government",
            "source_url":"https://immigration.example.gov/entry","check_interval_hours":168})
        self.assertEqual(created.status_code, 201, created.text)
        registry_id = created.json()["id"]
        listed = self.client.get("/api/visa/source-registry?passport_nationality=IND")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()["items"]), 1)
        self.assertEqual(listed.json()["items"][0]["id"], registry_id)
        rechecked = self.client.post(f"/api/trips/{self.trip}/visa/source-observations/recheck-due",
            json={"passport_nationality":"IND"})
        self.assertEqual(rechecked.status_code, 200, rechecked.text)
        self.assertEqual(rechecked.json()["sources_due"], 1)
        self.assertEqual(rechecked.json()["results"][0]["fetch_status"], "success")
        self.assertEqual(self.fake_calls[-1][0], "https://immigration.example.gov/entry")
        with sqlite3.connect(self.db) as conn:
            row = conn.execute("SELECT registry_id,fetch_status FROM visa_source_observation").fetchone()
            self.assertEqual(row, (registry_id, "success"))
            last = conn.execute("SELECT last_fetch_status FROM visa_source_registry WHERE id=?",
                                (registry_id,)).fetchone()
            self.assertEqual(last[0], "success")
        second = self.client.post(f"/api/trips/{self.trip}/visa/source-observations/recheck-due",
            json={"passport_nationality":"IND"})
        self.assertEqual(second.json()["sources_due"], 0)

    def test_registry_rejects_unallowlisted_hostname(self):
        response = self.client.post("/api/visa/source-registry", json={
            "passport_nationality":"IND","destination_country_code":"TH",
            "source_authority":"Unverified","source_type":"government",
            "source_url":"https://evil.example/entry","check_interval_hours":168})
        self.assertEqual(response.status_code, 422)

    def test_registry_requires_admin(self):
        anonymous = TestClient(create_app(self.db, sync_username="admin", sync_password="secret"))
        response = anonymous.post("/api/visa/source-registry", json={
            "passport_nationality":"IND","destination_country_code":"TH",
            "source_authority":"Thailand Immigration","source_type":"government",
            "source_url":"https://immigration.example.gov/entry"})
        self.assertEqual(response.status_code, 401)
        anonymous.close()

if __name__ == "__main__":
    unittest.main()
