"""Live and cached fares joined for one trip, and everything Resync updates from them."""
import base64
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from ares.destination_catalog import load_destination_catalog
from ares.api.app import create_app
from ares.climate import ClimateLoader, REQUESTS_PER_MINUTE, comfort, daily_normals
from ares.fares import TripFares, origin_today
from ares.identity import DestinationResolver
from ares.journey import assess_usable_time
from ares.providers.fast_flights import FastFlightsProviderError, LiveFlightOffer, NormalizedFlightLeg
from ares.resync import build_resync_handlers
from ares.scoring import build_trip_scores, cheapness, convenience, score_card
from scripts.refresh_global_fares import refresh_global_fares

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.now(timezone.utc)
OUT = origin_today(NOW) + timedelta(days=100)
BACK = OUT + timedelta(days=7)


def ago(**kwargs):
    return (NOW - timedelta(**kwargs)).isoformat()


class FakeLive:
    def __init__(self, price=40000.0, fail=False):
        self.price, self.fail, self.calls = price, fail, []

    def search_round_trip(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise FastFlightsProviderError("blocked")
        leg = NormalizedFlightLeg(leg_type="outbound", leg_order=1, departure_airport="BLR", arrival_airport="BKK",
                                  departure_at=f"{OUT}T18:00", arrival_at=f"{OUT}T23:30", duration_minutes=240, segments=[])
        return [LiveFlightOffer(provider_option_key="one", quoted_total=self.price, currency="INR",
                                airlines=["Example Air"], legs=[leg], stops=0, total_duration_minutes=240)]


class JoinedFareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "fares.sqlite"
        with sqlite3.connect(self.db) as c:
            c.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        self.app = create_app(self.db, sync_username="admin", sync_password="secret",
                              sync_handlers={"attractions": lambda *args: {}})
        self.live = FakeLive()
        self.app.state.live_search.client = self.live
        self.app.state.fast_flights_enabled = True
        self.client = TestClient(self.app)
        self.client.headers["Authorization"] = "Basic " + base64.b64encode(b"admin:secret").decode()
        self.trip = self.client.post("/api/trips", json={"origin_airport": "BLR", "outbound_date": str(OUT),
            "return_date": str(BACK), "adults": 2, "children": 2, "child_ages": [8, 2]}).json()["trip_id"]
        for did, name, country, code, airport in (("bkk", "Bangkok", "Thailand", "TH", "BKK"),
                                                  ("sin", "Singapore", "Singapore", "SG", "SIN"),
                                                  ("goa", "Goa", "India", "IN", "GOI")):
            self.sql("""INSERT INTO destination(id,canonical_name,country_name,country_code,airport_codes_json,created_at,updated_at)
                VALUES(?,?,?,?,?,'now','now')""", did, name, country, code, f'["{airport}"]')

    def tearDown(self):
        self.client.close()
        self.app.state.sync_manager.shutdown()
        self.tmp.cleanup()

    def sql(self, statement, *args):
        with sqlite3.connect(self.db) as c:
            c.execute(statement, args)

    def add_live(self, did, price, found_at, key="x", trip=None):
        sid = f"fs-{did}-{key}"
        self.sql("""INSERT INTO flight_search(id,trip_search_id,destination_id,origin_airport,destination_airport,outbound_date,
            return_date,adults,children,currency,provider,searched_at) VALUES(?,?,?,'BLR','XXX',?,?,2,2,'INR','fast_flights',?)""",
            sid, self.trip, did, str(OUT), str(BACK), found_at)
        self.sql("""INSERT INTO flight_itinerary(id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops)
            VALUES(?,?,'one',?,'INR','round_trip_total',0)""", "fi-" + sid, sid, price)

    def add_cached(self, did, price, found_at, out=OUT, back=BACK, airport="XXX", stops=0):
        self.sql("""INSERT INTO cached_fare_observation(id,provider,origin_airport,destination_airport,destination_id,depart_date,
            return_date,trip_class,price,currency,stops,found_at,retrieved_at) VALUES(?,?,'BLR',?,?,?,?,0,?,'INR',?,?,?)""",
            f"cf-{did}-{price}-{found_at}", "Travelpayouts", airport, did, str(out), str(back), price, stops, found_at, found_at)

    def fares(self):
        c = sqlite3.connect(self.db)
        c.row_factory = sqlite3.Row
        self.addCleanup(c.close)
        return c, TripFares(c, self.trip)

    def overview(self):
        response = self.client.get(f"/api/trips/{self.trip}/overview")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["destinations"]

    def resync(self, *ids, **extra):
        response = self.client.post(f"/api/trips/{self.trip}/resync", json={"destination_ids": list(ids), **extra})
        self.assertEqual(response.status_code, 202, response.text)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            job = self.client.get(response.json()["status_url"]).json()
            if job["status"] not in ("queued", "running"):
                return job
            time.sleep(.02)
        self.fail("Resync did not finish")

    def test_live_fare_of_any_age_wins_then_cached_then_none(self):
        self.add_live("bkk", 40000, ago(hours=2))
        self.add_cached("bkk", 9000, ago(hours=1))
        self.add_live("sin", 60000, ago(hours=30))
        self.add_cached("sin", 14000, ago(hours=3))
        self.add_cached("goa", 5000, ago(hours=1))
        cards = self.overview()
        self.assertEqual((cards["bkk"]["fare"]["status"], cards["bkk"]["fare"]["party_price"]), ("live", 40000))
        self.assertTrue(cards["bkk"]["fare"]["is_fresh"])
        self.assertNotIn("newer_cached_fare", cards["bkk"]["fare"])
        sin = cards["sin"]["fare"]
        self.assertEqual((sin["status"], sin["price"], sin["is_fresh"]), ("live", 60000, False))
        self.assertEqual((sin["newer_cached_fare"]["price"], sin["newer_cached_fare"]["price_covers"]), (14000, "one_adult"))
        self.assertEqual(cards["sin"]["cost"]["flight"]["amount"], 60000)
        goa = cards["goa"]["fare"]
        self.assertEqual((goa["status"], goa["price"], goa["price_covers"]), ("cached", 5000, "one_adult"))
        self.assertEqual((goa["party_price"], goa["party_price_is_estimate"]), (20000, True))

    def test_no_fare_means_no_score(self):
        card = self.overview()["goa"]
        self.assertEqual(card["fare"]["status"], "none")
        self.assertIsNone(card["score"]["value"])

    def test_cached_refresh_keeps_live_fares_also_for_a_place_stored_twice(self):
        for did, name in (("bali", "Bali"), ("dps", "Denpasar (Bali)")):
            self.sql("""INSERT INTO destination(id,canonical_name,country_name,country_code,airport_codes_json,created_at,updated_at)
                VALUES(?,?,'Indonesia','ID','["DPS"]','now','now')""", did, name)
        self.trip = self.choose().json()["trip_id"]
        shown = next(did for did in self.discover()[1] if did in ("bali", "dps"))
        for did in ("bkk", shown):
            self.assertEqual(self.resync(did)["status"], "completed")
        self.sql("""INSERT INTO fare_sample(destination_id,origin_airport,depart_date,return_date,price,currency,stops,provider,searched_at)
            VALUES(?,'BLR',?,?,21000,'INR',0,'fast_flights',?)""", shown, str(OUT), str(BACK), ago(hours=1))
        stored = lambda: [sqlite3.connect(self.db).execute(f"SELECT * FROM {table} ORDER BY 1,2").fetchall()
                          for table in ("flight_search", "flight_itinerary", "fare_sample")]
        before = stored()

        class Cache:
            token = "test"
            def latest_prices(self, origin, destination, **kwargs):
                return SimpleNamespace(rows=[{"depart_date": str(OUT), "return_date": str(BACK), "value": 4000,
                                              "found_at": NOW.isoformat(), "number_of_changes": 0}])

        summary = refresh_global_fares(str(self.db), Cache())
        self.assertGreater(summary["observations_inserted"], 0)
        self.assertEqual(stored(), before)
        items = self.discover()[1]
        now_shown = next(did for did in items if did in ("bali", "dps"))
        self.assertNotEqual(now_shown, shown)  # The refresh makes the page pick the other row.
        for did in ("bkk", now_shown):
            fare = items[did]["overview"]["fare"]
            self.assertEqual((fare["status"], fare["price"]), ("live", 40000), did)
        estimates = self.client.get("/api/fare-estimates").json()["items"]
        self.assertEqual(estimates[now_shown][str(OUT)[:7]]["average"], 21000)

    def test_trip_cards_carry_the_visa_answer_for_the_trip_date(self):
        cards = self.overview()
        self.assertEqual(cards["bkk"]["visa"]["status"], "visa_free")
        self.assertEqual(cards["bkk"]["visa"]["applies_on"], str(OUT))
        self.assertEqual(cards["goa"]["visa"], {"status": "domestic"})

    def discover(self, client=None):
        body = (client or self.client).get("/api/discover").json()
        return body["search"], {item["id"]: item for item in body["items"]}

    def choose(self, **extra):
        return self.client.put("/api/discover/search", json={"outbound_date": str(OUT), "return_date": str(BACK),
            "adults": 2, "children": 2, "child_ages": [8, 2], **extra})

    def test_discover_resync_shows_live_fares_without_a_visible_trip(self):
        search, items = self.discover()
        self.assertIsNone(search)
        self.assertIsNone(items["bkk"]["overview"])
        chosen = self.choose()
        self.assertEqual(chosen.status_code, 200, chosen.text)
        self.trip = chosen.json()["trip_id"]
        self.assertEqual(self.resync("bkk")["status"], "completed")
        search, items = self.discover()
        card = items["bkk"]["overview"]
        self.assertEqual((card["fare"]["status"], card["fare"]["price"]), ("live", 40000))
        self.assertIsNotNone(card["score"]["value"])
        self.assertEqual(card["visa"]["status"], "visa_free")
        self.assertEqual(search["trip_id"], self.trip)
        with TestClient(self.app) as anonymous:
            public, items = self.discover(anonymous)
        self.assertNotIn("trip_id", public)
        self.assertEqual(items["bkk"]["overview"]["fare"]["price"], 40000)
        self.assertNotIn("budget", items["bkk"]["overview"]["cost"])

    def test_startup_loads_every_place_in_order_without_duplicates(self):
        self.sql("""INSERT INTO destination(id,canonical_name,country_name,country_code,airport_codes_json,created_at,updated_at)
            VALUES('old','Mysuru','India','IN','["MYQ"]','now','now')""")
        for _ in range(2):
            app = create_app(self.db, sync_username="admin", sync_password="secret", load_catalogue=True)
            body = TestClient(app).get("/api/discover?sort=popularity").json()
            app.state.sync_manager.shutdown()
            self.assertEqual(body["total_destinations"], len(load_destination_catalog()))
            self.assertEqual([item["popularity"] for item in body["items"]], list(range(1, len(load_destination_catalog()) + 1)))
            self.assertEqual([item["canonical_name"] for item in body["items"][:4]], ["Goa", "Dubai", "Mumbai", "Bangkok"])
            self.assertTrue(all(item["airport_codes"] and item["visa"] for item in body["items"]))
        self.assertEqual(body["items"][0]["airport_codes"], ["GOI"])
        self.assertEqual(body["items"][3]["id"], "bkk")
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM destination").fetchone()[0], len(load_destination_catalog()) + 1)

    def test_startup_survives_a_leftover_alias_and_a_place_it_cannot_store(self):
        with sqlite3.connect(self.db) as c:
            c.execute("PRAGMA foreign_keys=OFF")
            c.execute("INSERT INTO destination_alias VALUES('left','gone','Istanbul','istanbul','Turkey','old','now')")
        resolve = DestinationResolver.resolve
        def broken(resolver, name, *args, **options):
            if name == "Tbilisi":
                raise RuntimeError("database refused")
            return resolve(resolver, name, *args, **options)
        with mock.patch.object(DestinationResolver, "resolve", broken), self.assertLogs("ares.identity", "ERROR") as logs:
            app = create_app(self.db, sync_username="admin", sync_password="secret", load_catalogue=True)
        names = {item["canonical_name"] for item in TestClient(app).get("/api/discover").json()["items"]}
        app.state.sync_manager.shutdown()
        self.assertEqual(len(names), len(load_destination_catalog()) - 1)
        self.assertIn("Istanbul", names)
        self.assertIn("Tbilisi", logs.output[0])

    def test_discover_dates_can_change_and_come_back(self):
        first = self.choose().json()["trip_id"]
        second = self.choose(return_date=str(BACK + timedelta(days=1))).json()["trip_id"]
        self.assertNotEqual(first, second)
        self.assertEqual(self.discover()[0]["return_date"], str(BACK + timedelta(days=1)))
        self.assertEqual(self.choose().json()["trip_id"], first)
        self.assertEqual(self.discover()[0]["return_date"], str(BACK))

    def test_discover_dates_need_the_admin_and_valid_travellers(self):
        with TestClient(self.app) as anonymous:
            self.assertEqual(anonymous.put("/api/discover/search", json={"outbound_date": str(OUT), "return_date": str(BACK)}).status_code, 401)
        for bad in ({"return_date": str(OUT)}, {"outbound_date": "2020-01-01"}, {"child_ages": [8]}, {"adults": 8},
                    {"infants_on_lap": 1}, {"child_ages": [8, 40]}):
            self.assertEqual(self.choose(**bad).status_code, 422, bad)
        self.assertIsNone(self.discover()[0])
        self.assertEqual(self.choose(child_ages=[8, 1], infants_on_lap=1).status_code, 200)

    def test_other_dates_are_shown_apart_and_never_used_as_the_trip_fare(self):
        self.add_cached("goa", 5000, ago(days=1), out=OUT + timedelta(days=1) if (OUT + timedelta(days=1)).month == OUT.month else OUT - timedelta(days=1))
        card = self.overview()["goa"]
        self.assertEqual(card["fare"]["status"], "none")
        self.assertEqual(card["fare"]["other_dates_fare"]["price"], 5000)
        self.assertIsNone(card["cost"]["flight"]["amount"])

    def test_departed_trip_shows_no_fare(self):
        self.add_live("bkk", 40000, ago(hours=1))
        c, _ = self.fares()
        later = datetime.combine(OUT + timedelta(days=2), datetime.min.time(), timezone.utc)
        self.assertEqual(TripFares(c, self.trip, now=later).current("bkk"), {"status": "none", "reason": "departure_passed"})

    def test_deal_needs_five_earlier_days_from_the_same_source(self):
        self.add_live("bkk", 30000, ago(hours=1), key="now")
        for day in range(1, 5):
            self.add_live("bkk", 50000, ago(days=day), key=day)
        for day in range(1, 9):
            self.add_cached("bkk", 90000 + day, ago(days=day))
        self.assertEqual(self.overview()["bkk"]["deal"]["comparable_observation_count"], 4)
        self.assertNotEqual(self.overview()["bkk"]["deal"]["classification"], "historical_deal")
        self.add_live("bkk", 50000, ago(days=5), key=5)
        self.assertEqual(self.overview()["bkk"]["deal"]["classification"], "historical_deal")

    def test_nonstop_setting_filters_fares(self):
        self.add_cached("bkk", 9000, ago(hours=1), stops=1)
        self.client.put("/api/settings", json={"nonstop_preference": "require"})
        self.assertEqual(self.overview()["bkk"]["fare"]["status"], "none")
        self.client.put("/api/settings", json={"nonstop_preference": "prefer"})
        self.assertEqual(self.overview()["bkk"]["fare"]["price"], 9000)

    def test_one_resync_updates_card_history_cost_score_and_alerts(self):
        self.add_live("bkk", 50000, ago(days=2), key="old")
        self.sql("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('sd',?,'bkk','test')", self.trip)
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/watchlist", json={"destination_id": "bkk"}).status_code, 201)
        self.assertFalse(self.overview()["bkk"]["fare"]["is_fresh"])
        job = self.resync("bkk")
        self.assertEqual(job["status"], "completed", job)
        self.assertEqual(self.live.calls[0]["children"], 2)
        card = self.overview()["bkk"]
        self.assertEqual((card["fare"]["status"], card["fare"]["price"]), ("live", 40000))
        self.assertEqual(card["cost"]["known_total"], 40000)
        self.assertIsNotNone(card["score"]["value"])
        history = self.client.get(f"/api/trips/{self.trip}/fare-history?destination_id=bkk").json()["trend_groups"]
        self.assertIn(40000, [group["minimum"] for group in history])
        alerts = self.client.get("/api/watchlist/alerts").json()["items"]
        self.assertEqual([(a["title"], a["alert_type"]) for a in alerts], [("Fare dropped", "fare_dropped")])
        self.client.post("/api/watchlist/evaluate", params={"trip_id": self.trip})
        self.assertEqual(len(self.client.get("/api/watchlist/alerts").json()["items"]), 1)

    def test_failed_resync_keeps_the_earlier_fare_and_says_so(self):
        self.add_live("bkk", 50000, ago(hours=5))
        self.live.fail = True
        job = self.resync("bkk")
        self.assertEqual(job["status"], "completed_with_warnings")
        fare = self.overview()["bkk"]["fare"]
        self.assertEqual((fare["status"], fare["price"]), ("live", 50000))
        self.assertAlmostEqual(fare["age_hours"], 5, delta=.2)
        self.assertIn("live_search_failed_at", fare)

    def test_resync_stops_after_two_failures(self):
        self.live.fail = True
        self.app.state.sync_manager.handlers.update(build_resync_handlers(self.app.state.live_search, pause_seconds=0))
        job = self.resync("bkk", "sin", "goa")
        self.assertEqual(len(self.live.calls), 2)
        self.assertEqual(job["summary"]["stages"]["live_flights"]["provider_warnings"][0]["message"],
                         "Google Flights search failed: blocked")
        self.assertEqual(job["summary"]["stages"]["live_flights"]["provider_warnings"][2]["message"],
                         "Not tried, because the searches before it failed.")

    def test_a_place_not_yet_on_the_trip_can_be_saved_but_an_unknown_one_cannot(self):
        saved = self.client.post(f"/api/trips/{self.trip}/watchlist", json={"destination_id": "sin"})
        self.assertLess(saved.status_code, 300, saved.text)
        unknown = self.client.post(f"/api/trips/{self.trip}/resync", json={"destination_ids": ["nowhere"]})
        self.assertEqual(unknown.status_code, 422)

    def test_resync_needs_the_admin_and_at_most_ten_places(self):
        with TestClient(self.app) as anonymous:
            self.assertEqual(anonymous.post(f"/api/trips/{self.trip}/resync", json={"destination_ids": ["bkk"]}).status_code, 401)
        eleven = self.client.post(f"/api/trips/{self.trip}/resync", json={"destination_ids": [str(n) for n in range(11)]})
        self.assertEqual(eleven.status_code, 422)
        self.app.state.fast_flights_enabled = False
        self.assertEqual(self.client.post(f"/api/trips/{self.trip}/resync", json={"destination_ids": ["bkk"]}).status_code, 503)
        self.assertEqual(self.live.calls, [])

    def test_ordinary_sync_cannot_ask_for_live_fares(self):
        response = self.client.post(f"/api/trips/{self.trip}/sync", json={"scopes": ["live_flights"]})
        self.assertEqual(response.status_code, 422)

    def test_visa_fee_budget_and_typed_costs(self):
        self.add_live("sin", 60000, ago(hours=1))
        self.client.put("/api/settings", json={"international_budget_inr": 80000})
        self.sql("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('sd2',?,'sin','test')", self.trip)
        cost = self.overview()["sin"]["cost"]
        self.assertEqual(cost["visa"]["amount"], 4 * 2100)
        self.assertEqual(cost["known_total"], 68400)
        self.assertEqual((cost["budget"]["status"], cost["budget"]["left_inr"]), ("left_before_hotels", 11600))
        self.assertIn("meals", cost["missing"])
        self.assertNotIn("accommodation", cost["missing"])
        self.client.post(f"/api/trips/{self.trip}/cost-components", json={"destination_id": "sin", "category": "meals",
            "scope": "mandatory", "label": "Food", "amount": 20000, "currency": "INR", "evidence_status": "user_estimate"})
        self.assertEqual(self.overview()["sin"]["cost"]["budget"]["over_by_inr"], 8400)
        with TestClient(self.app) as anonymous:
            public = anonymous.get(f"/api/trips/{self.trip}/overview").json()["destinations"]["sin"]["cost"]
        self.assertEqual(public["known_total"], 68400)
        self.assertNotIn("budget", public)

    def test_score_parts_missing_parts_and_feedback(self):
        self.add_live("bkk", 40000, ago(hours=1), key="now")
        for day in range(1, 6):
            self.add_live("bkk", 40000, ago(days=day), key=day)
        c, fares = self.fares()
        card = {s.destination_id: score_card(s) for s in build_trip_scores(c, fares)}["bkk"]
        parts = {part["key"]: part["score"] for part in card["parts"]}
        self.assertEqual(parts, {"flight_price": 50, "visa_ease": 100, "flight_convenience": 100})
        self.assertEqual({part["key"] for part in card["missing"]}, {"weather", "family_things"})
        self.assertEqual(card["value"], round((40 * 50 + 20 * 100 + 15 * 100) / 75, 1))
        for n in range(9):
            self.sql("INSERT INTO trip_feedback(id,trip_search_id,destination_id,feedback_type,created_at) VALUES(?,?,'bkk','not_interested','now')", str(n), self.trip)
        c, fares = self.fares()
        lower = {s.destination_id: s for s in build_trip_scores(c, fares)}["bkk"]
        self.assertEqual(lower.desirability_score, round(card["value"] - 8, 1))

    def test_itinerary_reality_check_uses_only_the_chosen_flight(self):
        self.sql("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('sd3',?,'bkk','test')", self.trip)
        self.client.post(f"/api/trips/{self.trip}/watchlist", json={"destination_id": "bkk"})
        self.resync("bkk")
        self.add_live("bkk", 99000, ago(hours=3), key="other")
        self.sql("INSERT INTO flight_leg(id,itinerary_id,leg_type,leg_order,duration_minutes) VALUES('l','fi-fs-bkk-other','outbound',1,999)")
        itinerary = self.client.post(f"/api/trips/{self.trip}/itineraries", json={"destination_id": "bkk"}).json()["id"]
        detail = self.client.get(f"/api/itineraries/{itinerary}").json()
        self.assertEqual((detail["known_flight_total"], len(detail["flight_options"])), (40000, 1))
        check = self.client.get(f"/api/itineraries/{itinerary}/reality-check").json()
        self.assertEqual(check["recorded_flight_minutes"], 240)
        self.assertEqual(len(check["warnings"]), 1)
        self.assertEqual(self.client.put(f"/api/itineraries/{itinerary}/flight", json={"flight_itinerary_id": "fi-fs-bkk-other"}).status_code, 200)
        self.assertEqual(self.client.get(f"/api/itineraries/{itinerary}/reality-check").json()["recorded_flight_minutes"], 999)
        self.assertEqual(self.client.put(f"/api/itineraries/{itinerary}/flight", json={"flight_itinerary_id": "nope"}).status_code, 422)

    def test_discover_and_calendar_hide_departed_fares(self):
        yesterday = origin_today() - timedelta(days=1)
        self.add_cached("goa", 3000, ago(days=5), out=yesterday, back=yesterday + timedelta(days=7), airport="GOI")
        items = {d["id"]: d for d in self.client.get("/api/discover").json()["items"]}
        self.assertFalse(items["goa"]["has_observed_fare"])
        self.add_cached("goa", 7000, ago(days=1), airport="GOI")
        items = {d["id"]: d for d in self.client.get("/api/discover").json()["items"]}
        self.assertEqual(items["goa"]["lowest_observed_price"], 7000)

    def test_shared_trip_shows_the_joined_fare(self):
        self.add_live("bkk", 40000, ago(hours=1))
        self.sql("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES('sd4',?,'bkk','test')", self.trip)
        code = self.client.post(f"/api/trips/{self.trip}/share", json={}).json()["code"]
        shared = self.client.get(f"/api/share/{code}").json()["destinations"]
        self.assertEqual(shared[0]["fare"]["price"], 40000)

    @mock.patch("ares.fares.utc_now", return_value=datetime(2027, 1, 1, tzinfo=timezone.utc))
    def test_best_fares_fit_inside_the_window(self, _clock):
        def find():
            r = self.client.get("/api/calendar/long-weekends?year=2027&max_leave_days=2").json()
            return next(w for w in r["items"] if w["start_date"] == window["start_date"] and w["end_date"] == window["end_date"])
        window = self.client.get("/api/calendar/long-weekends?year=2027&max_leave_days=2").json()["items"][-1]
        self.assertEqual(window["best_fares"], [])
        self.add_cached("goa", 4000, ago(days=1), out=window["start_date"], back=window["end_date"])
        self.add_cached("bkk", 3000, ago(days=1), out=window["start_date"], back=str(BACK + timedelta(days=700)))
        self.assertEqual([f["canonical_name"] for f in find()["best_fares"]], ["Goa"])
        month = int(window["start_date"][5:7]) % 12 + 1
        self.client.put("/api/settings", json={"travel_months": [month]})
        months = {w["start_date"][5:7] for w in self.client.get("/api/calendar/long-weekends?year=2027").json()["items"]}
        self.assertLessEqual(months, {f"{month:02d}"})


class ScoreMathTests(unittest.TestCase):
    def test_cheapness_and_convenience(self):
        self.assertEqual([cheapness(p, [100, 100, 100]) for p in (50, 100, 150)], [100, 50, 0])
        self.assertEqual(convenience(0, 120, 14), 100)
        self.assertEqual(convenience(0, 120, 23), 80)
        self.assertIsNone(convenience(None, None, 23))
        self.assertGreater(convenience(0, 300, None), convenience(2, 300, None))

    def test_comfort_and_daily_normals(self):
        self.assertEqual((comfort(20, 0), comfort(27, 0), comfort(20, 100)), (100, 65, 65))
        rows = daily_normals({"daily": {"time": ["2024-04-01", "2025-04-01"], "temperature_2m_mean": [20, 22], "precipitation_sum": [0, 4]}})
        self.assertEqual(rows, [("04-01", 21.0, 2.0, 2)])

    def test_weather_requests_are_paced(self):
        clock, waits = [0.0], []
        def sleep(seconds):
            waits.append(seconds); clock[0] += seconds
        client = type("Client", (), {"archive": lambda *args: {}})()
        loader = ClimateLoader(client, sleep=sleep, clock=lambda: clock[0])
        for _ in range(REQUESTS_PER_MINUTE + 1):
            loader.fetch({"latitude": 1, "longitude": 1}, OUT)
        self.assertEqual(waits, [61])

    def test_airport_time_zones_complete_a_naive_schedule(self):
        result = assess_usable_time([
            {"leg_type": "outbound", "leg_order": 1, "departure_airport": "BLR", "arrival_airport": "BKK",
             "departure_at": "2027-04-12T08:00", "arrival_at": "2027-04-12T13:30", "duration_minutes": 240},
            {"leg_type": "return", "leg_order": 1, "departure_airport": "BKK", "arrival_airport": "BLR",
             "departure_at": "2027-04-18T15:00", "arrival_at": "2027-04-18T17:30", "duration_minutes": 240}])
        self.assertEqual(result["outbound_elapsed_minutes"], 240)
        self.assertEqual(result["journey_time_status"], "complete")


if __name__ == "__main__":
    unittest.main()
