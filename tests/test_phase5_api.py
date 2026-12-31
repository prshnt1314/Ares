import base64, sqlite3, tempfile, unittest
from pathlib import Path
from fastapi.testclient import TestClient
from ares.api.app import create_app

ROOT=Path(__file__).resolve().parents[1]

class FakeRates:
    def __init__(self): self.calls=0
    def rates(self,base,symbols):
        self.calls+=1
        return {"base":base,"date":"2026-12-31","dates":{},"rates":{"NPR":1.6,"JPY":2.0}}

class Phase5ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=Path(self.tmp.name)/"phase5.sqlite"
        c=sqlite3.connect(self.db); c.executescript((ROOT/"schema.sql").read_text()); c.close()
        self.app=create_app(self.db,sync_username="admin",sync_password="test-admin-secret")
        self.fx=FakeRates(); self.app.state.fx_client=self.fx
        self.client=TestClient(self.app)
        self.client.__enter__()
        self.client.headers.update({"Authorization":"Basic "+base64.b64encode(b"admin:test-admin-secret").decode("ascii")})
        self.trip=self.client.post("/api/trips",json={"origin_airport":"BLR","outbound_date":"2027-04-12","return_date":"2027-04-18","adults":2}).json()["trip_id"]
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) VALUES('p5-d1','Tokyo','Japan','now','now')")
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('p5-sd',?,'p5-d1','test')",(self.trip,))
            c.execute("INSERT INTO fx_rate(id,base_currency,quote_currency,rate,rate_date,retrieved_at,provider) VALUES('fx1','INR','JPY',1.8,'2026-12-29','2026-12-30T00:00:00Z','Frankfurter')")
    def tearDown(self):
        self.client.__exit__(None,None,None); self.tmp.cleanup()

    def _itinerary(self):
        self.client.post(f"/api/trips/{self.trip}/watchlist",json={"destination_id":"p5-d1"})
        r=self.client.post(f"/api/trips/{self.trip}/itineraries",json={"destination_id":"p5-d1"})
        self.assertEqual(r.status_code,201,r.text); return r.json()["id"]

    def test_season_score_does_not_invent_missing_weather_crowds_or_closures(self):
        r=self.client.get("/api/destinations/p5-d1/season-score?year=2027")
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["status"],"not_loaded")
        self.assertIsNone(r.json()["months"][0]["weather_score"])

    def test_season_guide_averages_past_years_by_month(self):
        with sqlite3.connect(self.db) as c:
            for day,temp in (("04-01",20),("04-02",24)):
                c.execute("INSERT INTO destination_climate VALUES('p5-d1',?,?,0,3,2025,'Open-Meteo','2026-12-31')",(day,temp))
        guide=self.client.get("/api/destinations/p5-d1/season-score?year=2027").json()
        self.assertEqual(guide["based_on"],"2023 to 2025")
        self.assertEqual(guide["months"][3]["mean_temp_c"],22)
        self.assertEqual(guide["months"][3]["weather_score"],93)
        self.assertIsNone(guide["months"][0]["weather_score"])

    def test_missing_rate_is_fetched_once_and_stored(self):
        url="/api/forex/estimate?base=INR&quote=NPR&local_spend=1600&card_markup_percent=0"
        r=self.client.get(url)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["estimated_total_base"],1000)
        self.client.get(url)
        self.assertEqual(self.fx.calls,1)

    def test_forex_reference_rate_and_explicit_fee_assumptions(self):
        self.app.state.fx_retry_after=float("inf")
        r=self.client.get("/api/forex/estimate?base=INR&quote=JPY&local_spend=18000&card_markup_percent=3.5&atm_withdrawal_foreign=10000&atm_fee_foreign=220")
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["estimated_card_cost_base"],10350.0)
        self.assertAlmostEqual(r.json()["estimated_atm_cost_base"],5677.78,places=2)
        self.assertIn("not a quoted card rate",r.json()["disclaimer"])

    def test_actual_expenses_compare_only_with_known_snapshot_and_label_scope(self):
        itinerary=self._itinerary()
        r=self.client.post(f"/api/itineraries/{itinerary}/expenses",json={"expense_date":"2027-04-13","category":"food","description":"Dinner","amount":2500,"currency":"INR"})
        self.assertEqual(r.status_code,201,r.text)
        report=self.client.get(f"/api/itineraries/{itinerary}/expenses")
        self.assertEqual(report.status_code,200,report.text)
        self.assertEqual(report.json()["actual_totals_by_currency"]["INR"],2500)
        self.assertIsNone(report.json()["actual_minus_known_estimate"])
        self.assertEqual(report.json()["estimate_scope"],"flight_only")

    def test_reality_check_is_explicitly_unavailable_without_flight_legs(self):
        itinerary=self._itinerary()
        r=self.client.get(f"/api/itineraries/{itinerary}/reality-check")
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["status"],"unavailable")
        self.assertIsNone(r.json()["recorded_flight_minutes"])

if __name__=="__main__": unittest.main()
