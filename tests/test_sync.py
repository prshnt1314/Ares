import base64, os, sqlite3, tempfile, time, unittest, threading
from unittest.mock import patch
from argon2 import PasswordHasher
from pathlib import Path
from fastapi.testclient import TestClient
from ares.api.app import create_app
from ares.sync import SyncManager
ROOT=Path(__file__).resolve().parents[1]

class SyncManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=str(Path(self.tmp.name)/'sync.sqlite')
        c=sqlite3.connect(self.db); c.executescript((ROOT/'schema.sql').read_text());
        c.execute("INSERT INTO trip_search(id,origin_airport,outbound_date,return_date,currency,created_at,preferences_json,status) VALUES('t1','BLR','2027-04-12','2027-04-18','INR','now','{}','draft')"); c.commit(); c.close()
    def tearDown(self): self.tmp.cleanup()
    def wait(self,m,jid):
        for _ in range(200):
            x=m.get(jid)
            if x['status'] not in ('queued','running'): return x
            time.sleep(.01)
        self.fail('sync job timed out')
    def test_durable_job_and_skipped_unconfigured_stages(self):
        m=SyncManager(self.db,handlers={'scoring':lambda db,trip,progress:{'destinations_scored':3}})
        jid=m.enqueue('t1'); x=self.wait(m,jid)
        self.assertEqual(x['status'],'completed_with_warnings')
        self.assertEqual(x['tasks'][-1]['status'],'completed')
        self.assertTrue(all(t['status']=='skipped' for t in x['tasks'][:-1]))
    def test_progress_callback_is_persisted_and_readable(self):
        entered=threading.Event(); release=threading.Event()
        def handler(db,trip,progress):
            progress("Provider request 1 of 2")
            entered.set()
            release.wait(2)
            return {"searched":2}
        m=SyncManager(self.db,handlers={"flights":handler})
        jid=m.enqueue("t1",["flights"])
        self.assertTrue(entered.wait(2))
        running=m.get(jid)
        self.assertEqual(running["progress_message"],"Provider request 1 of 2")
        self.assertEqual(running["current_stage"],"flights")
        release.set()
        final=self.wait(m,jid)
        self.assertEqual(final["status"],"completed")
        self.assertEqual(final["progress_message"],"Sync finished")
        m.shutdown()

    def test_argon2_admin_session_protects_sync_and_logout_revokes_it(self):
        password_hash=PasswordHasher().hash("correct-horse-battery-staple")
        env={"ARES_ADMIN_USERNAME":"admin","ARES_ADMIN_PASSWORD_HASH":password_hash,
             "ARES_SYNC_USERNAME":"","ARES_SYNC_PASSWORD":"","ARES_COOKIE_SECURE":"false"}
        with patch.dict(os.environ,env,clear=False):
            app=create_app(self.db)
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/sync-status").status_code,401)
                bad=client.post("/api/admin/session",json={"username":"admin","password":"wrong"})
                self.assertEqual(bad.status_code,401)
                login=client.post("/api/admin/session",json={"username":"admin","password":"correct-horse-battery-staple"})
                self.assertEqual(login.status_code,200,login.text)
                self.assertTrue(login.json()["authenticated"])
                self.assertTrue(client.cookies.get("ares_admin_session"))
                self.assertEqual(client.get("/api/sync-status").status_code,200)
                self.assertEqual(client.get("/api/admin/session").json()["authenticated"],True)
                logout=client.delete("/api/admin/session")
                self.assertEqual(logout.status_code,200)
                self.assertEqual(client.get("/api/sync-status").status_code,401)

    def test_provider_empty_result_warning_is_not_reported_as_clean_success(self):
        m=SyncManager(self.db,handlers={"flights":lambda db,trip,progress:{"flight_searches":1,"itineraries":0,
            "provider_warnings":[{"message":"Provider returned no itineraries"}]}})
        result=self.wait(m,m.enqueue("t1",["flights"]))
        self.assertEqual(result["status"],"completed_with_warnings")
        self.assertEqual(result["summary"]["provider_warnings"][0]["message"],"Provider returned no itineraries")
        m.shutdown()

    def test_retry_then_success(self):
        calls={'n':0}
        def flaky(db,trip,progress):
            calls['n']+=1
            if calls['n']==1: raise RuntimeError('temporary')
            return {'ok':True}
        m=SyncManager(self.db,handlers={'flights':flaky},max_attempts=2,retry_backoff_seconds=0)
        x=self.wait(m,m.enqueue('t1'))
        self.assertEqual(x['tasks'][1]['status'],'completed')
        self.assertEqual(x['tasks'][1]['attempt'],2)
    def test_scoped_sync_only_creates_and_runs_requested_tasks(self):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,created_at,updated_at) VALUES('d1','Goa','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('sd1','t1','d1','test')")
        received={}
        def scoped(db,trip,progress,context=None): received.update(context or {}); return {"searched":1}
        m=SyncManager(self.db,handlers={"flights":scoped,"scoring":lambda *args:{"scored":1}})
        x=self.wait(m,m.enqueue("t1", ["flights", "scoring"], ["d1"]))
        self.assertEqual([t["stage"] for t in x["tasks"]], ["flights", "scoring"])
        self.assertEqual(x["status"], "completed")
        self.assertEqual(received["destination_ids"], ["d1"])
        self.assertEqual(x["destination_ids"], ["d1"])

    def test_legacy_sync_job_schema_is_upgraded_for_scope_metadata(self):
        legacy=str(Path(self.tmp.name)/"legacy.sqlite")
        c=sqlite3.connect(legacy)
        try:
            c.execute("CREATE TABLE trip_search(id TEXT PRIMARY KEY)")
            c.execute("CREATE TABLE sync_job(id TEXT PRIMARY KEY,trip_search_id TEXT,status TEXT,requested_at TEXT,started_at TEXT,finished_at TEXT,current_stage TEXT,progress_percent INTEGER,attempt INTEGER,error_message TEXT,summary_json TEXT)")
            c.execute("CREATE TABLE sync_job_task(id TEXT PRIMARY KEY,job_id TEXT,stage TEXT,status TEXT,started_at TEXT,finished_at TEXT,attempt INTEGER,error_message TEXT,result_json TEXT)")
            c.commit()
        finally:
            c.close()
        manager=SyncManager(legacy,handlers={})
        manager.shutdown()
        c=sqlite3.connect(legacy)
        try:
            columns={row[1] for row in c.execute("PRAGMA table_info(sync_job)")}
        finally:
            c.close()
        self.assertIn("scope_json",columns); self.assertIn("destination_ids_json",columns)

    def test_restart_fails_running_job_and_replays_queued_job(self):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO trip_search(id,origin_airport,outbound_date,return_date,created_at) VALUES('t2','BLR','2027-04-12','2027-04-18','now')")
            c.execute("INSERT INTO sync_job(id,trip_search_id,status,requested_at) VALUES('crashed','t1','running','2026-01-01')")
            c.execute("INSERT INTO sync_job_task(id,job_id,stage,status) VALUES('k1','crashed','flights','running')")
            c.execute("INSERT INTO sync_job(id,trip_search_id,status,requested_at) VALUES('waiting','t2','queued','2026-01-01')")
            c.execute("INSERT INTO sync_job_task(id,job_id,stage,status) VALUES('k2','waiting','flights','pending')")
        calls=[]
        m=SyncManager(self.db,handlers={"flights":lambda db,trip,progress:calls.append(trip) or {}})
        crashed=m.get("crashed")
        self.assertEqual(crashed["status"],"failed")
        self.assertEqual(crashed["tasks"][0]["status"],"failed")
        self.assertEqual(self.wait(m,"waiting")["status"],"completed")
        self.assertEqual(self.wait(m,m.enqueue("t1",["flights"]))["status"],"completed")
        m._run("waiting","t2")  # already claimed, so it must not run again
        self.assertEqual(calls,["t2","t1"])
        m.shutdown()

    def test_prevent_duplicate_active_job(self):
        import threading
        gate=threading.Event()
        m=SyncManager(self.db,handlers={'destination_discovery':lambda *args:(gate.wait(.5) or {})})
        m.enqueue('t1')
        with self.assertRaises(RuntimeError): m.enqueue('t1')
        gate.set()
        for _ in range(200):
            # Wait for the submitted worker to leave the temporary database.
            with sqlite3.connect(self.db) as c:
                row=c.execute("SELECT status FROM sync_job ORDER BY requested_at DESC LIMIT 1").fetchone()
            if row and row[0] not in ('queued','running'): break
            time.sleep(.01)

class SyncApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=Path(self.tmp.name)/'api.sqlite'
        c=sqlite3.connect(self.db); c.executescript((ROOT/'schema.sql').read_text()); c.close()
        self.client=TestClient(create_app(self.db,sync_username='syncuser',sync_password='syncpass',sync_handlers={'destination_discovery':lambda *args:{'found':2},'attractions':lambda *args:{'weather_forecast_rows':0}}))
        self.client.__enter__()
        self.trip=self.client.post('/api/trips',json={'origin_airport':'BLR','outbound_date':'2027-04-12','return_date':'2027-04-18'}).json()['trip_id']
    def tearDown(self):
        self.client.__exit__(None,None,None)
        self.tmp.cleanup()
    def test_sync_requires_auth_and_returns_job(self):
        self.assertEqual(self.client.post(f'/api/trips/{self.trip}/sync').status_code,401)
        token=base64.b64encode(b'syncuser:syncpass').decode()
        r=self.client.post(f'/api/trips/{self.trip}/sync',headers={'Authorization':'Basic '+token})
        self.assertEqual(r.status_code,202,r.text)
        import time
        deadline=time.monotonic()+5
        job=None
        while time.monotonic()<deadline:
            job=self.client.get(r.json()['status_url'],headers={'Authorization':'Basic '+token})
            self.assertEqual(job.status_code,200)
            if job.json()['status'] not in ('queued','running'):
                break
            time.sleep(.02)
        self.assertIn(job.json()['status'],('completed','completed_with_warnings','completed_with_errors','failed'))
    def test_sync_not_found(self):
        token=base64.b64encode(b'syncuser:syncpass').decode()
        self.assertEqual(self.client.post('/api/trips/missing/sync',headers={'Authorization':'Basic '+token}).status_code,404)

if __name__=='__main__': unittest.main()

def test_provider_errors_finish_with_warnings_not_false_success():
    with tempfile.TemporaryDirectory() as tmp:
        db=str(Path(tmp)/'warn.sqlite')
        c=sqlite3.connect(db); c.executescript((ROOT/'schema.sql').read_text())
        c.execute("INSERT INTO trip_search(id,origin_airport,outbound_date,return_date,currency,created_at,preferences_json,status) VALUES('t1','BLR','2027-04-12','2027-04-18','INR','now','{}','draft')"); c.commit(); c.close()
        m=SyncManager(db,handlers={'attractions':lambda *args:{'provider_errors':[{'provider':'weather','error':'outside horizon'}]}})
        jid=m.enqueue('t1')
        x=None
        for _ in range(200):
            x=m.get(jid)
            if x['status'] not in ('queued','running'): break
            import time; time.sleep(.01)
        assert x['status']=='completed_with_warnings'
        assert x['summary']['provider_warnings'][0]['provider']=='weather'
