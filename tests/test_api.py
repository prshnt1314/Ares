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

    def test_global_discover_is_trip_independent_and_returns_lowest_observed_fare(self):
        import sqlite3
        c=sqlite3.connect(self.db)
        c.execute("""INSERT INTO destination
            (id,canonical_name,country_name,country_code,latitude,longitude,airport_codes_json,created_at,updated_at)
            VALUES ('dest_bali','Bali','Indonesia','ID',-8.4,115.2,'["DPS"]','2026-12-31','2026-12-31')""")
        c.execute("""INSERT INTO cached_fare_observation
            (id,provider,origin_airport,destination_airport,destination_id,depart_date,return_date,
             trip_duration_days,trip_class,price,currency,stops,provider_agent,found_at,retrieved_at,actual,source_payload_json)
            VALUES ('fare_1','test','BLR','DPS','dest_bali','2027-02-10','2027-02-17',7,0,18500,'INR',1,
                    'Test Airline','2026-12-30T10:00:00+00:00','2026-12-31T01:00:00+00:00',0,'{}')""")
        c.execute("""INSERT INTO cached_fare_observation
            (id,provider,origin_airport,destination_airport,destination_id,depart_date,return_date,
             trip_duration_days,trip_class,price,currency,stops,provider_agent,found_at,retrieved_at,actual,source_payload_json)
            VALUES ('fare_2','test','BLR','DPS','dest_bali','2027-03-10','2027-03-17',7,0,22000,'INR',0,
                    'Test Airline','2026-12-30T11:00:00+00:00','2026-12-31T01:00:00+00:00',0,'{}')""")
        c.execute("""INSERT INTO destination
            (id,canonical_name,country_name,country_code,latitude,longitude,airport_codes_json,created_at,updated_at)
            VALUES ('dest_bali_alt','South Bali','Indonesia','ID',-8.7,115.1,'["DPS"]','2026-12-31','2026-12-31')""")
        c.execute("INSERT INTO cached_fare_destination_map (fare_observation_id,destination_id) VALUES ('fare_1','dest_bali_alt')")
        c.commit(); c.close()
        response=self.client.get('/api/discover')
        self.assertEqual(response.status_code,200,response.text)
        body=response.json()
        self.assertEqual(body['origin_airport'],'BLR')
        self.assertEqual(body['total_destinations'],2)
        self.assertEqual(body['destinations_with_fares'],2)
        self.assertEqual(body['items'][0]['lowest_observed_price'],18500)
        self.assertEqual(body['items'][0]['observation_count'],2)
        self.assertEqual(body['items'][0]['observed_departure_date'],'2027-02-10')
        self.assertEqual(body['items'][0]['fare_currency'],'INR')
        mapped = next(item for item in body['items'] if item['id']=='dest_bali_alt')
        self.assertEqual(mapped['lowest_observed_price'],18500)
        self.assertEqual(mapped['destination_airport'],'DPS')

    def test_destination_fare_calendar_returns_observed_dates_and_explicit_gaps(self):
        import sqlite3
        c=sqlite3.connect(self.db)
        c.execute("""INSERT INTO destination
            (id,canonical_name,country_name,country_code,airport_codes_json,created_at,updated_at)
            VALUES ('dest_bali','Bali','Indonesia','ID','["DPS"]','2026-12-31','2026-12-31')""")
        rows = (
            ("fare_1","2027-02-10","2027-02-17",18500,0,7,"2026-12-30T10:00:00+00:00","2026-12-31T01:00:00+00:00"),
            ("fare_2","2027-02-10","2027-02-17",18000,0,7,"2026-12-30T11:00:00+00:00","2026-12-31T02:00:00+00:00"),
            ("fare_3","2027-02-12","2027-02-19",22000,0,7,"2026-12-30T12:00:00+00:00","2026-12-31T03:00:00+00:00"),
            ("fare_other_duration","2027-02-11","2027-02-18",15000,0,10,"2026-12-30T12:00:00+00:00","2026-12-31T03:00:00+00:00"),
        )
        for fare_id, depart, returned, price, trip_class, duration, found, retrieved in rows:
            c.execute("""INSERT INTO cached_fare_observation
                (id,provider,origin_airport,destination_airport,destination_id,depart_date,return_date,
                 trip_duration_days,trip_class,price,currency,found_at,retrieved_at,source_payload_json)
                VALUES(?, 'test','BLR','DPS','dest_bali',?,?,?,?,?,'INR',?,?, '{}')""",
                (fare_id,depart,returned,duration,trip_class,price,found,retrieved))
        import hashlib, json
        request_params = {"currency":"inr","market":"in","trip_duration":7,
                          "trip_class":0,"period_type":"year","one_way":False}
        signature = hashlib.sha256(json.dumps(request_params, sort_keys=True).encode()).hexdigest()
        # A newer scan for a different trip duration must not be surfaced.
        c.execute("""INSERT INTO fare_route_coverage
            (id,provider,origin_airport,destination_airport,request_signature,status,attempted_at,
             succeeded_at,provider_row_count,request_params_json)
            VALUES('coverage_wrong','Travelpayouts Aviasales Data API','BLR','DPS','other',
                   'success_empty','2026-12-31T04:00:00+00:00',
                   '2026-12-31T04:00:00+00:00',0,'{}')""")
        c.execute("""INSERT INTO fare_route_coverage
            (id,provider,origin_airport,destination_airport,request_signature,status,attempted_at,
             succeeded_at,provider_row_count,request_params_json)
            VALUES('coverage_1','Travelpayouts Aviasales Data API','BLR','DPS',?,
                   'success_with_rows','2026-12-31T02:00:00+00:00',
                   '2026-12-31T02:00:00+00:00',3,?)""",
            (signature, json.dumps(request_params, sort_keys=True)))
        c.commit(); c.close()

        response=self.client.get(
            '/api/destinations/dest_bali/fare-calendar',
            params={'from_date':'2027-02-10','to_date':'2027-02-13'}
        )
        self.assertEqual(response.status_code,200,response.text)
        body=response.json()
        self.assertEqual(body['summary']['calendar_days'],4)
        self.assertEqual(body['summary']['days_with_observations'],2)
        self.assertEqual(body['summary']['days_without_observations'],2)
        self.assertEqual(body['summary']['observation_count'],3)
        self.assertEqual(body['route_coverage']['status'],'success_with_rows')
        self.assertEqual(body['days'][0]['status'],'observed')
        self.assertEqual(body['days'][0]['fare']['lowest_observed_price'],18000)
        self.assertEqual(body['days'][0]['fare']['return_date'],'2027-02-17')
        self.assertEqual(body['days'][0]['fare']['observation_count'],2)
        self.assertEqual(body['days'][1]['status'],'unobserved')
        self.assertIsNone(body['days'][1]['fare'])
        self.assertEqual(body['days'][2]['fare']['lowest_observed_price'],22000)
        self.assertEqual(body['days'][3]['status'],'unobserved')

    def test_destination_fare_calendar_validates_range_and_destination(self):
        self.assertEqual(self.client.get('/api/destinations/missing/fare-calendar').status_code,404)
        too_wide=self.client.get('/api/destinations/missing/fare-calendar',
            params={'from_date':'2027-01-01','to_date':'2028-01-02'})
        self.assertEqual(too_wide.status_code,422)

    def test_global_fare_refresh_api_is_trip_independent_and_admin_protected(self):
        import sqlite3
        from types import SimpleNamespace
        manager = SimpleNamespace(
            enqueue=lambda: "gfr_test123",
            latest=lambda: {"id":"gfr_test123","status":"completed"},
            get=lambda job_id: {"id":job_id,"status":"completed"} if job_id=="gfr_test123" else None,
        )
        self.client.app.state.global_fare_refresh_manager = manager
        response = self.client.post('/api/global-fare-refresh')
        self.assertEqual(response.status_code,202,response.text)
        self.assertEqual(response.json()['origin_airport'],'BLR')
        self.assertEqual(response.json()['job_id'],'gfr_test123')
        self.assertEqual(self.client.get('/api/global-fare-refresh/gfr_test123').json()['status'],'completed')
        self.assertEqual(self.client.get('/api/global-fare-refresh/latest').json()['job']['id'],'gfr_test123')
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trip_search").fetchone()[0],0)

    def test_destination_not_found(self):
        self.assertEqual(self.client.get('/api/destinations/nope').status_code,404)

if __name__=='__main__': unittest.main()
