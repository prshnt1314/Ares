import base64, tempfile, unittest
from pathlib import Path
from fastapi.testclient import TestClient
from ares.api.app import create_app

ROOT=Path(__file__).resolve().parents[1]

class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=Path(self.tmp.name)/'test.sqlite'
        # Initialize the complete schema using the API's SQLite-compatible schema.
        import sqlite3
        c=sqlite3.connect(self.db); c.executescript((ROOT/'schema.sql').read_text()); c.close()
        self.client=TestClient(create_app(self.db,sync_username="admin",sync_password="test-admin-secret")); self.client.headers.update({"Authorization":"Basic "+base64.b64encode(b"admin:test-admin-secret").decode("ascii")})

    def tearDown(self): self.tmp.cleanup()

    def test_health_and_create_trip(self):
        health=self.client.get('/health')
        self.assertEqual(health.status_code,200)
        self.assertEqual(health.json()['version'],'1.9.0')
        r=self.client.post('/api/trips',json={'origin_airport':'BLR','outbound_date':'2027-04-12','return_date':'2027-04-18','adults':2,'children':2,'child_ages':[8,2]})
        self.assertEqual(r.status_code,201,r.text); trip=r.json()['trip_id']
        detail=self.client.get(f'/api/trips/{trip}')
        self.assertEqual(detail.status_code,200); self.assertEqual(detail.json()['parties'][0]['child_ages'],[8,2])

    def test_trip_validation(self):
        r=self.client.post('/api/trips',json={'origin_airport':'BLR','outbound_date':'2027-04-18','return_date':'2027-04-12'})
        self.assertEqual(r.status_code,422)

    def test_share_roundtrip(self):
        trip=self.client.post('/api/trips',json={'origin_airport':'BLR','outbound_date':'2027-04-12','return_date':'2027-04-18'}).json()['trip_id']
        share=self.client.post(f'/api/trips/{trip}/share',json={})
        self.assertEqual(share.status_code,201,share.text); code=share.json()['code']
        self.assertEqual(len(code),6)
        resolved=self.client.get(f'/api/share/{code}')
        self.assertEqual(resolved.status_code,200); self.assertEqual(resolved.json()['trip']['id'],trip)

    def test_destination_not_found(self):
        self.assertEqual(self.client.get('/api/destinations/nope').status_code,404)

if __name__=='__main__': unittest.main()
