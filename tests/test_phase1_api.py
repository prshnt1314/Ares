import base64, sqlite3, tempfile, unittest
from pathlib import Path
from fastapi.testclient import TestClient
from ares.api.app import create_app
from ares.pricing import evaluate_fare, percentile
ROOT=Path(__file__).resolve().parents[1]

class Phase1ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=Path(self.tmp.name)/'phase1.sqlite'
        c=sqlite3.connect(self.db); c.executescript((ROOT/'schema.sql').read_text()); c.close()
        self.app=create_app(self.db,sync_username="admin",sync_password="test-admin-secret"); self.client=TestClient(self.app); self.client.headers.update({"Authorization":"Basic "+base64.b64encode(b"admin:test-admin-secret").decode("ascii")}); self.client.__enter__()
        self.trip=self.client.post('/api/trips',json={'origin_airport':'BLR','outbound_date':'2027-04-12','return_date':'2027-04-18','adults':2,'children':2,'child_ages':[8,2]}).json()['trip_id']
    def tearDown(self):
        self.client.__exit__(None,None,None)
        self.tmp.cleanup()

    def test_settings_roundtrip_and_validation(self):
        r=self.client.put('/api/settings',json={'home_airport':'blr','passport_nationality':'IND','domestic_budget_inr':100000,
            'international_budget_inr':300000,'travel_months':[3,4,12],'date_flexibility_days':5,
            'nonstop_preference':'prefer','hotel_tier':'midscale'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['travel_months'],[3,4,12])
        self.assertEqual(r.json()['home_airport'],'BLR')
        self.assertEqual(self.client.get('/api/settings').json()['passport_nationality'],'IND')
        bad=self.client.put('/api/settings',json={'travel_months':[4,4]})
        self.assertEqual(bad.status_code,422)

    def test_traveller_profile_roundtrip(self):
        r=self.client.put('/api/traveller-profile',json={'adults':2,'children':2,'child_ages':[8,2],'rooms':1,'preferred_occupancy':'family_room'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['child_ages'],[8,2])
        self.assertEqual(self.client.get('/api/traveller-profile').json()['rooms'],1)
        self.assertEqual(self.client.put('/api/traveller-profile',json={'adults':2,'children':1,'child_ages':[8,2],'rooms':1}).status_code,422)

    def test_visa_evidence_is_passport_specific_and_freshness_aware(self):
        import base64
        from datetime import datetime, timezone, timedelta
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,country_code,created_at,updated_at) VALUES('visa-d1','Bangkok','Thailand','TH','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('visa-sd1',?,'visa-d1','test')",(self.trip,))
        admin=create_app(self.db,sync_username="admin",sync_password="secret")
        with TestClient(admin) as client:
            token=base64.b64encode(b"admin:secret").decode()
            headers={"Authorization":"Basic "+token}
            checked=datetime.now(timezone.utc).isoformat()
            created=client.post(f"/api/trips/{self.trip}/visa",headers=headers,json={
                "destination_id":"visa-d1","passport_nationality":"IND","visa_status":"evisa",
                "max_stay_days":60,"entry_conditions":["Apply before departure"],
                "source_authority":"Official immigration portal","source_url":"https://immigration.example.gov/visa",
                "source_type":"government","evidence_checked_at":checked,"evidence_confidence":"high"})
            self.assertEqual(created.status_code,201,created.text)
            self.assertEqual(client.get(f"/api/trips/{self.trip}/visa").json()["items"][0]["freshness"],"unverified")
            fresh=client.get(f"/api/trips/{self.trip}/visa?passport_nationality=IND")
            self.assertEqual(fresh.status_code,200,fresh.text)
            self.assertEqual(fresh.json()["items"][0]["assessment"]["visa_status"],"evisa")
            self.assertEqual(fresh.json()["items"][0]["freshness"],"fresh")
            other=client.get(f"/api/trips/{self.trip}/visa?passport_nationality=USA")
            self.assertIsNone(other.json()["items"][0]["assessment"])
            self.assertEqual(client.post(f"/api/trips/{self.trip}/visa",json={
                "destination_id":"visa-d1","passport_nationality":"IND","visa_status":"visa_free"}).status_code,401)

    def test_visa_evidence_rejects_unattributed_policy_and_reports_expired(self):
        import base64
        from datetime import datetime, timezone, timedelta
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) VALUES('visa-d2','Test City','Example','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('visa-sd2',?,'visa-d2','test')",(self.trip,))
        admin=create_app(self.db,sync_username="admin",sync_password="secret")
        with TestClient(admin) as client:
            token=base64.b64encode(b"admin:secret").decode()
            headers={"Authorization":"Basic "+token}
            payload={"destination_id":"visa-d2","passport_nationality":"IND","visa_status":"visa_free",
                "source_url":"https://example.gov/immigration","source_type":"government",
                "evidence_checked_at":(datetime.now(timezone.utc)-timedelta(days=120)).isoformat(),
                "evidence_confidence":"high"}
            saved=client.post(f"/api/trips/{self.trip}/visa",headers=headers,json=payload)
            self.assertEqual(saved.status_code,201,saved.text)
            result=client.get(f"/api/trips/{self.trip}/visa?passport_nationality=IND")
            self.assertEqual(result.json()["items"][0]["freshness"],"stale")
            missing=client.post(f"/api/trips/{self.trip}/visa",headers=headers,json={
                "destination_id":"visa-d2","passport_nationality":"IND","visa_status":"visa_free"})
            self.assertEqual(missing.status_code,422)
            wrong_trip=client.post(f"/api/trips/{self.trip}/visa",headers=headers,json={
                "destination_id":"not-linked","passport_nationality":"IND","visa_status":"unknown"})
            self.assertEqual(wrong_trip.status_code,422)

    def test_fare_history_and_deal_endpoint_empty(self):
        self.assertEqual(self.client.get(f'/api/trips/{self.trip}/fare-history').status_code,200)
        r=self.client.get(f'/api/trips/{self.trip}/deals')
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['items'],[])
        self.assertEqual(self.client.get('/api/trips/missing/fare-history').status_code,404)

    def test_fare_history_groups_by_route_and_uses_one_price_per_observation_date(self):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,country_code,created_at,updated_at) VALUES('hist-d1','Goa','India','IN','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('hist-sd1',?,'hist-d1','test')",(self.trip,))
            rows=[
                ('hist-fs1','2027-04-12','2026-12-28T08:00:00Z',50000),
                ('hist-fs2','2027-04-12','2026-12-28T16:00:00Z',48000),
                ('hist-fs3','2027-04-12','2026-12-29T08:00:00Z',52000),
            ]
            for fsid,outbound,searched,price in rows:
                c.execute("""INSERT INTO flight_search
                    (id,trip_search_id,destination_id,origin_airport,destination_airport,outbound_date,return_date,
                     adults,children,currency,provider,searched_at)
                    VALUES(?,?,'hist-d1','BLR','GOI',?,'2027-04-18',2,2,'INR','test',?)""",
                    (fsid,self.trip,outbound,searched))
                c.execute("""INSERT INTO flight_itinerary
                    (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops)
                    VALUES(?,?,?,?,'INR','round_trip',0)""",(fsid.replace('fs','fi'),fsid,'option',price))
        response=self.client.get(f'/api/trips/{self.trip}/fare-history')
        self.assertEqual(response.status_code,200,response.text)
        trend=response.json()['trend_groups']
        self.assertEqual(len(trend),1)
        self.assertEqual(trend[0]['snapshot_count'],3)
        self.assertEqual(trend[0]['distinct_observation_dates'],2)
        self.assertEqual(trend[0]['comparable_sample_count'],2)
        self.assertEqual(trend[0]['minimum'],48000.0)
        self.assertEqual(trend[0]['maximum'],52000.0)

    def test_private_settings_require_admin_and_share_view_is_read_only(self):
        anonymous=TestClient(self.app)
        self.assertEqual(anonymous.get("/api/settings").status_code,401)
        self.assertEqual(anonymous.get("/api/traveller-profile").status_code,401)
        anonymous.close()
        created=self.client.post(f"/api/trips/{self.trip}/share",json={})
        self.assertEqual(created.status_code,201,created.text)
        code=created.json()["code"]
        shared=self.client.get(f"/api/share/{code}")
        self.assertEqual(shared.status_code,200,shared.text)
        self.assertEqual(shared.json()["trip"]["id"],self.trip)
        self.assertEqual(shared.json()["destinations"],[])
        self.assertIn("read-only",shared.json()["note"].lower())

    def test_deals_returns_explainable_insufficient_history(self):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,country_code,created_at,updated_at) VALUES('d1','Goa','India','IN','now','now')")
            c.execute("INSERT INTO flight_search(id,trip_search_id,destination_id,origin_airport,destination_airport,outbound_date,return_date,adults,children,currency,provider,searched_at) VALUES('fs1',?,'d1','BLR','GOI','2027-04-12','2027-04-18',2,2,'INR','test','2026-12-29T10:00:00Z')",(self.trip,))
            c.execute("INSERT INTO flight_itinerary(id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops) VALUES('fi1','fs1','option1',50000,'INR','round_trip',0)")
        r=self.client.get(f"/api/trips/{self.trip}/deals")
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['items'][0]['assessment']['classification'],'insufficient_history')
        self.assertEqual(r.json()['items'][0]['trip_cost_status'],'not_available')
        self.assertEqual(r.json()['items'][0]['budget_qualification']['status'],'unknown')
        self.assertEqual(r.json()['items'][0]['budget_qualification']['reason'],'no_saved_cost_estimate')

    def test_deal_comparisons_do_not_count_multiple_date_windows_from_same_fetch_date(self):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,country_code,created_at,updated_at) VALUES('dedupe-d1','Goa','India','IN','now','now')")
            c.execute("""INSERT INTO flight_search
                (id,trip_search_id,destination_id,origin_airport,destination_airport,outbound_date,return_date,
                 adults,children,travel_class,currency,provider,searched_at)
                VALUES('dedupe-current',?,'dedupe-d1','BLR','GOI','2027-04-12','2027-04-18',2,2,'economy','INR','test','2026-12-30T10:00:00Z')""",(self.trip,))
            c.execute("""INSERT INTO flight_itinerary
                (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops)
                VALUES('dedupe-current-fi','dedupe-current','current',50000,'INR','round_trip',0)""")
            for i,day in enumerate([1,2,3,4,5],start=1):
                outbound=f"2027-04-{day:02d}"
                from datetime import date,timedelta
                ret=(date.fromisoformat(outbound)+timedelta(days=6)).isoformat()
                fsid=f"dedupe-history-{i}"
                c.execute("""INSERT INTO flight_search
                    (id,trip_search_id,destination_id,origin_airport,destination_airport,outbound_date,return_date,
                     adults,children,travel_class,currency,provider,searched_at)
                    VALUES(?,?,'dedupe-d1','BLR','GOI',?,?,2,2,'economy','INR','test','2026-12-29T10:00:00Z')""",
                    (fsid,self.trip,outbound,ret))
                c.execute("""INSERT INTO flight_itinerary
                    (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops)
                    VALUES(?,?,?,60000,'INR','round_trip',0)""",(fsid,fsid,"history"))
        response=self.client.get(f"/api/trips/{self.trip}/deals")
        self.assertEqual(response.status_code,200,response.text)
        deal=next(x for x in response.json()["items"] if x["itinerary_id"]=="dedupe-current-fi")
        self.assertEqual(deal["assessment"]["classification"],"limited_history_signal")
        self.assertEqual(deal["evidence"]["comparable_observation_dates"],1)

    def test_trip_cost_estimates_match_party_dates_and_persist_snapshot(self):
        c=sqlite3.connect(self.db)
        try:
            party_id=c.execute("SELECT id FROM travel_party WHERE trip_search_id=?",(self.trip,)).fetchone()[0]
            c.execute("INSERT INTO destination(id,canonical_name,country_name,country_code,created_at,updated_at) VALUES('cost-d1','Goa','India','IN','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('cost-sd1',?,'cost-d1','test')",(self.trip,))
            c.execute("""INSERT INTO flight_search
              (id,trip_search_id,destination_id,party_id,origin_airport,destination_airport,outbound_date,return_date,
               adults,children,child_ages_json,currency,provider,searched_at)
              VALUES('cost-fs1',?,'cost-d1',?,'BLR','GOI','2027-04-12','2027-04-18',2,2,'[8, 2]','INR','test','2026-12-29T10:00:00Z')""",
              (self.trip,party_id))
            c.execute("""INSERT INTO flight_itinerary
              (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops,price_confidence)
              VALUES('cost-fi1','cost-fs1','roundtrip',50000,'INR','round_trip',0,'provider_reported_unverified')""")
            c.execute("""INSERT INTO accommodation_property
              (id,canonical_name,provider,provider_property_id,created_at,updated_at)
              VALUES('cost-p1','Family Stay','test','hotel-1','now','now')""")
            c.execute("""INSERT INTO accommodation_destination
              (property_id,destination_id,association_method,confidence,created_at)
              VALUES('cost-p1','cost-d1','provider_search',0.95,'now')""")
            c.execute("""INSERT INTO accommodation_offer
              (id,property_id,trip_search_id,party_id,check_in,check_out,adults,children,child_ages_json,
               total_price,currency,tax_status,occupancy_status,price_state,retrieved_at)
              VALUES('cost-o1','cost-p1',?,?,'2027-04-12','2027-04-18',2,2,'[8, 2]',
               30000,'INR','unknown','confirmed','observed','2026-12-29T10:00:00Z')""",
              (self.trip,party_id))
            c.commit()
        finally:
            c.close()
        created=self.client.post(f"/api/trips/{self.trip}/cost-estimates")
        self.assertEqual(created.status_code,201,created.text)
        body=created.json()
        self.assertEqual(body["snapshot_count"],1)
        self.assertEqual(body["items"][0]["cost_status"],"flight_and_stay")
        self.assertEqual(body["items"][0]["estimated_total"],80000)
        self.assertEqual(body["items"][0]["estimate_completeness"],"partial")
        self.assertTrue(any("tax inclusion is not confirmed" in x for x in body["items"][0]["warnings"]))
        saved=self.client.get(f"/api/trips/{self.trip}/cost-estimates")
        self.assertEqual(saved.status_code,200,saved.text)
        self.assertEqual(saved.json()["batch_id"],body["batch_id"])
        self.assertEqual(saved.json()["items"][0]["estimated_total"],80000)
        self.assertEqual(saved.json()["items"][0]["cost_freshness"]["status"],"fresh")
        self.client.put("/api/settings",json={"domestic_budget_inr":100000})
        deals=self.client.get(f"/api/trips/{self.trip}/deals")
        self.assertEqual(deals.status_code,200,deals.text)
        deal=next(x for x in deals.json()["items"] if x["destination_id"]=="cost-d1")
        self.assertEqual(deal["budget_qualification"]["status"],"within_budget")
        self.assertEqual(deal["budget_qualification"]["estimated_total"],80000)
        self.assertEqual(deal["trip_cost_status"],"flight_and_stay")
        self.assertEqual(deal["cost_freshness"]["status"],"fresh")

    def test_trip_cost_estimate_excludes_unspecified_flight_scope(self):
        c=sqlite3.connect(self.db)
        try:
            party_id=c.execute("SELECT id FROM travel_party WHERE trip_search_id=?",(self.trip,)).fetchone()[0]
            c.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) VALUES('cost-d2','Unknown Route','India','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('cost-sd2',?,'cost-d2','test')",(self.trip,))
            c.execute("""INSERT INTO flight_search
              (id,trip_search_id,destination_id,party_id,origin_airport,destination_airport,outbound_date,return_date,
               adults,children,child_ages_json,currency,provider,searched_at)
              VALUES('cost-fs2',?,'cost-d2',?,'BLR','XYZ','2027-04-12','2027-04-18',2,2,'[8, 2]','INR','test','2026-12-29T10:00:00Z')""",
              (self.trip,party_id))
            c.execute("""INSERT INTO flight_itinerary
              (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope)
              VALUES('cost-fi2','cost-fs2','unknown',12000,'INR','provider_unspecified')""")
            c.commit()
        finally:
            c.close()
        result=self.client.post(f"/api/trips/{self.trip}/cost-estimates")
        self.assertEqual(result.status_code,201,result.text)
        self.assertEqual(result.json()["items"],[])
        self.assertEqual(result.json()["unpriced_destinations"][0]["destination"],"Unknown Route")

    def test_journey_evidence_api_exposes_baggage_and_friction_with_unknowns(self):
        import json
        c=sqlite3.connect(self.db)
        try:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) VALUES('friction-d1','Singapore','Singapore','now','now')")
            c.execute("""INSERT INTO flight_search
              (id,trip_search_id,destination_id,origin_airport,destination_airport,outbound_date,return_date,
               adults,children,currency,provider,searched_at)
              VALUES('friction-fs1',?,'friction-d1','BLR','SIN','2027-04-12','2027-04-18',2,2,'INR','test','2026-12-30T10:00:00Z')""",
              (self.trip,))
            c.execute("""INSERT INTO flight_itinerary
              (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops,
               baggage_status,baggage_evidence_json,friction_json)
              VALUES('friction-fi1','friction-fs1','option1',50000,'INR','round_trip',1,
               'provider_reported_extra_or_excluded',?,?)""",
              (json.dumps(["Cabin baggage not included","Checked baggage extra fee"]),
               json.dumps({"stops":1,"layovers":[{"duration":"2 hours","name":"Doha"}],
                 "airport_changes":[{"from":"DOH","to":"DIA"}],"overnight_connection":"unknown",
                 "evidence_source":"provider_segment_payload","evidence_status":"partial"})))
            c.execute("""INSERT INTO flight_leg
              (id,itinerary_id,leg_type,leg_order,departure_airport,arrival_airport,segments_json)
              VALUES('friction-leg1','friction-fi1','outbound',1,'BLR','DOH',?)""",
              (json.dumps([{"departure_airport":{"id":"BLR"},"arrival_airport":{"id":"DOH"},
                 "extensions":["Cabin baggage not included"]}]),))
            c.commit()
        finally:
            c.close()
        result=self.client.get(f"/api/trips/{self.trip}/journey-evidence")
        self.assertEqual(result.status_code,200,result.text)
        body=result.json()
        self.assertEqual(body["summary"]["itineraries_assessed"],1)
        item=body["items"][0]
        self.assertEqual(item["baggage"]["status"],"provider_reported_extra_or_excluded")
        self.assertEqual(len(item["baggage"]["evidence"]),2)
        self.assertEqual(item["friction"]["evidence_status"],"partial")
        self.assertEqual(item["friction"]["overnight_connection"],"unknown")
        self.assertEqual(item["legs"][0]["segments"][0]["departure_airport"]["id"],"BLR")
        self.assertEqual(self.client.get(f"/api/trips/{self.trip}/journey-evidence?destination_id=missing").json()["items"],[])
        self.assertEqual(self.client.get("/api/trips/missing/journey-evidence").status_code,404)

    def test_usable_time_api_requires_complete_timezone_aware_legs(self):
        c=sqlite3.connect(self.db)
        try:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) VALUES('time-d1','Bangkok','Thailand','now','now')")
            c.execute("""INSERT INTO flight_search
              (id,trip_search_id,destination_id,origin_airport,destination_airport,outbound_date,return_date,
               adults,children,currency,provider,searched_at)
              VALUES('time-fs1',?,'time-d1','BLR','BKK','2027-04-12','2027-04-18',2,2,'INR','test','2026-12-30T10:00:00Z')""",
              (self.trip,))
            c.execute("""INSERT INTO flight_itinerary
              (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops)
              VALUES('time-fi1','time-fs1','roundtrip',50000,'INR','round_trip',1)""")
            c.executemany("""INSERT INTO flight_leg
              (id,itinerary_id,leg_type,leg_order,departure_airport,arrival_airport,departure_at,arrival_at,duration_minutes)
              VALUES(?,?,?,?,?,?,?,?,?)""", [
                ('time-out','time-fi1','outbound',1,'BLR','BKK','2027-04-12T08:00:00+05:30','2027-04-12T16:00:00+07:00',330),
                ('time-ret','time-fi1','return',1,'BKK','BLR','2027-04-18T15:00:00+07:00','2027-04-18T20:00:00+05:30',300)
              ])
            c.commit()
        finally:
            c.close()
        result=self.client.get(f"/api/trips/{self.trip}/usable-time")
        self.assertEqual(result.status_code,200,result.text)
        body=result.json()
        self.assertEqual(body["summary"]["complete"],1)
        self.assertEqual(body["items"][0]["journey_time_status"],"complete")
        self.assertEqual(body["items"][0]["known_total_journey_minutes"],630)
        self.assertEqual(body["items"][0]["usable_destination_window_hours"],143.0)

    def test_usable_time_api_reports_outbound_only_as_partial(self):
        c=sqlite3.connect(self.db)
        try:
            c.execute("INSERT INTO destination(id,canonical_name,created_at,updated_at) VALUES('time-d2','Sample','now','now')")
            c.execute("""INSERT INTO flight_search
              (id,trip_search_id,destination_id,origin_airport,destination_airport,outbound_date,return_date,
               adults,children,currency,provider,searched_at)
              VALUES('time-fs2',?,'time-d2','BLR','XYZ','2027-04-12','2027-04-18',2,2,'INR','test','2026-12-30T10:00:00Z')""",
              (self.trip,))
            c.execute("""INSERT INTO flight_itinerary
              (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope)
              VALUES('time-fi2','time-fs2','outbound',20000,'INR','provider_unspecified')""")
            c.execute("""INSERT INTO flight_leg
              (id,itinerary_id,leg_type,leg_order,duration_minutes)
              VALUES('time-out2','time-fi2','outbound',1,300)""")
            c.commit()
        finally:
            c.close()
        result=self.client.get(f"/api/trips/{self.trip}/usable-time?destination_id=time-d2")
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()["items"][0]["journey_time_status"],"partial")
        self.assertIsNone(result.json()["items"][0]["usable_destination_window_hours"])

    def test_invalid_sync_scope_rejected(self):
        import base64
        token=base64.b64encode(b"u:p").decode()
        app=create_app(self.db,sync_username="u",sync_password="p")
        client=TestClient(app)
        r=client.post(f"/api/trips/{self.trip}/sync",headers={"Authorization":"Basic "+token},json={"scopes":["unknown"]})
        self.assertEqual(r.status_code,422,r.text)

    def test_sync_estimate_has_no_paid_flight_search_quota_gate(self):
        import base64
        token=base64.b64encode(b"u:p").decode()
        app=create_app(self.db,sync_username="u",sync_password="p",sync_handlers={"destination_discovery":lambda *args:{"ok":True}})
        with TestClient(app) as client:
            headers={"Authorization":"Basic "+token}
            estimate=client.get(f"/api/trips/{self.trip}/sync-estimate?scopes=destination_discovery",headers=headers)
            self.assertEqual(estimate.status_code,200)
            self.assertEqual(estimate.json()["live_flight_searches"],0)
            self.assertEqual(estimate.json()["live_hotel_searches"],0)
            started=client.post(f"/api/trips/{self.trip}/sync",headers=headers,json={"scopes":["destination_discovery"]})
            self.assertEqual(started.status_code,202,started.text)
            job_id=started.json()["job_id"]
            import time
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                job=client.get(f"/api/sync-jobs/{job_id}",headers=headers)
                if job.json()["status"] not in ("queued","running"):
                    break
                time.sleep(0.02)
            self.assertIn(job.json()["status"],("completed","completed_with_warnings","completed_with_errors","failed"))

    def test_global_sync_status_requires_admin_and_returns_empty_state(self):
        import base64
        token=base64.b64encode(b"u:p").decode()
        client=TestClient(create_app(self.db,sync_username="u",sync_password="p"))
        r=client.get('/api/sync-status',headers={"Authorization":"Basic "+token})
        self.assertEqual(r.status_code,200,r.text)
        self.assertIsNone(r.json()['active_job'])
        self.assertEqual(r.json()['sync_mode'],'on_demand_only')

    def test_provider_usage_endpoint_is_admin_protected(self):
        anonymous=TestClient(self.app)
        self.assertEqual(anonymous.get('/api/usage/providers').status_code,401)
        anonymous.close()
        import base64
        token=base64.b64encode(b"u:p").decode()
        client=TestClient(create_app(self.db,sync_username="u",sync_password="p"))
        r=client.get('/api/usage/providers',headers={"Authorization":"Basic "+token})
        self.assertEqual(r.status_code,200,r.text)
        self.assertIn('note',r.json())
        self.assertNotIn('quota_limit',r.json())

    def test_percentile_and_deal_confidence(self):
        self.assertEqual(percentile([100,200,300,400,500],.5),300)
        result=evaluate_fare(90,[100,110,120,130,140])
        self.assertEqual(result['classification'],'historical_deal')
        self.assertEqual(result['confidence'],'medium')
        self.assertEqual(evaluate_fare(100,[])['classification'],'insufficient_history')
        self.assertEqual(evaluate_fare(90,[100,110,120,130])['classification'],'limited_history_signal')


    def test_watchlist_crud_and_destination_validation(self):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) VALUES('watch-d1','Goa','India','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('watch-sd1',?,'watch-d1','test')",(self.trip,))
        saved=self.client.post(f"/api/trips/{self.trip}/watchlist",json={"destination_id":"watch-d1"})
        self.assertEqual(saved.status_code,201,saved.text)
        self.assertFalse(saved.json()["already_saved"])
        duplicate=self.client.post(f"/api/trips/{self.trip}/watchlist",json={"destination_id":"watch-d1"})
        self.assertEqual(duplicate.status_code,201)
        self.assertTrue(duplicate.json()["already_saved"])
        items=self.client.get(f"/api/watchlist?trip_id={self.trip}")
        self.assertEqual(len(items.json()["items"]),1)
        self.assertEqual(self.client.delete(f"/api/watchlist/{saved.json()['id']}").status_code,200)
        self.assertEqual(self.client.get(f"/api/watchlist?trip_id={self.trip}").json()["items"],[])
        again=self.client.post(f"/api/trips/{self.trip}/watchlist",json={"destination_id":"watch-d1"})
        self.assertEqual(again.status_code,201,again.text)
        self.assertFalse(again.json()["already_saved"])
        self.assertEqual(len(self.client.get(f"/api/watchlist?trip_id={self.trip}").json()["items"]),1)
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/watchlist",json={"destination_id":"missing"}).status_code,422)

    def test_watchlist_alerts_are_created_only_for_changed_observations_and_deduplicated(self):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) VALUES('watch-d2','Goa','India','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('watch-sd2',?,'watch-d2','test')",(self.trip,))
            c.execute("""INSERT INTO flight_search(id,trip_search_id,destination_id,origin_airport,destination_airport,outbound_date,return_date,
                adults,children,currency,provider,searched_at) VALUES('watch-fs1',?,'watch-d2','BLR','GOI','2027-04-12','2027-04-18',2,2,'INR','test','2026-12-28T10:00:00Z')""",(self.trip,))
            c.execute("INSERT INTO flight_itinerary(id,flight_search_id,provider_option_key,quoted_total,currency) VALUES('watch-fi1','watch-fs1','one',50000,'INR')")
        saved=self.client.post(f"/api/trips/{self.trip}/watchlist",json={"destination_id":"watch-d2"}).json()
        self.assertEqual(self.client.post("/api/watchlist/evaluate",params={"trip_id":self.trip}).json()["alerts"],[])
        # A new fetch timestamp with the same quote is not a fare change.
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE flight_search SET searched_at='2026-12-29T10:00:00Z' WHERE id='watch-fs1'")
        unchanged=self.client.post("/api/watchlist/evaluate",params={"trip_id":self.trip})
        self.assertEqual(unchanged.json()["alerts"],[])
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE flight_itinerary SET quoted_total=42000 WHERE id='watch-fi1'")
            c.execute("UPDATE flight_search SET searched_at='2026-12-30T10:00:00Z' WHERE id='watch-fs1'")
        first=self.client.post("/api/watchlist/evaluate",params={"trip_id":self.trip})
        self.assertEqual(len(first.json()["alerts"]),1)
        second=self.client.post("/api/watchlist/evaluate",params={"trip_id":self.trip})
        self.assertEqual(len(second.json()["alerts"]),1)
        self.assertEqual(len(self.client.get("/api/watchlist/alerts").json()["items"]),1)

    def test_structured_trip_feedback_is_saved_and_free_text_is_context_only(self):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) VALUES('feedback-d1','Kyoto','Japan','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('feedback-sd1',?,'feedback-d1','test')",(self.trip,))
        response=self.client.post(f"/api/trips/{self.trip}/feedback",json={
            "destination_id":"feedback-d1","feedback_type":"interested","reason_code":"family_activities",
            "free_text":"Good parks and relaxed pace"})
        self.assertEqual(response.status_code,201,response.text)
        self.assertEqual(response.json()["ranking_effect"],"structured feedback is stored for ranking; free_text is contextual only")
        rows=self.client.get(f"/api/trips/{self.trip}/feedback").json()["items"]
        self.assertEqual(rows[0]["reason_code"],"family_activities")
        self.assertEqual(rows[0]["free_text"],"Good parks and relaxed pace")
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/feedback",json={
            "destination_id":"missing","feedback_type":"interested"}).status_code,422)


    def test_karnataka_long_weekend_finder_uses_notified_holidays_and_leave_days(self):
        response=self.client.get("/api/calendar/long-weekends?year=2027&max_leave_days=2")
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()
        self.assertEqual(data["holiday_count"],18)
        self.assertTrue(any(x["start_date"]=="2027-01-15" and x["end_date"]=="2027-01-17" and x["leave_days"]==0 for x in data["items"]))
        self.assertTrue(all(x["leave_days"]<=2 for x in data["items"]))
        self.assertEqual(self.client.get("/api/calendar/long-weekends?year=2028").status_code,404)

    def test_itinerary_created_from_saved_destination_and_running_budget(self):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) VALUES('itin-d1','Goa','India','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('itin-sd1',?,'itin-d1','test')",(self.trip,))
            c.execute("INSERT INTO trip_cost_estimate(id,batch_id,trip_search_id,destination_id,currency,flight_cost,accommodation_cost,estimated_total,cost_status,created_at) VALUES('itin-ce1','batch1',?,'itin-d1','INR',25000,12000,37000,'partial','2026-12-29')",(self.trip,))
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/itineraries",json={"destination_id":"itin-d1"}).status_code,422)
        self.client.post(f"/api/trips/{self.trip}/watchlist",json={"destination_id":"itin-d1"})
        created=self.client.post(f"/api/trips/{self.trip}/itineraries",json={"destination_id":"itin-d1"})
        self.assertEqual(created.status_code,201,created.text)
        itinerary_id=created.json()["id"]
        detail=self.client.get(f"/api/itineraries/{itinerary_id}").json()
        self.assertEqual(len(detail["days"]),7)
        self.assertEqual(detail["known_flight_accommodation_total"],37000)
        day_id=detail["days"][0]["id"]
        item=self.client.post(f"/api/itinerary-days/{day_id}/items",json={"title":"Beach visit","category":"activity","estimated_cost":1500})
        self.assertEqual(item.status_code,201,item.text)
        detail=self.client.get(f"/api/itineraries/{itinerary_id}").json()
        self.assertEqual(detail["user_added_estimates_total"],1500)
        self.assertEqual(detail["planned_known_total"],38500)
        self.assertEqual(self.client.put(f"/api/itinerary-days/{day_id}",json={"title":"Arrival and beach"}).status_code,200)
        self.assertEqual(self.client.put(f"/api/itinerary-items/{item.json()['id']}",json={"estimated_cost":2000}).status_code,200)
        self.assertEqual(self.client.get(f"/api/itineraries/{itinerary_id}").json()["user_added_estimates_total"],2000)
        self.assertEqual(self.client.delete(f"/api/itinerary-items/{item.json()['id']}").status_code,200)


if __name__=='__main__': unittest.main()
