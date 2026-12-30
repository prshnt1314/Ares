import json
import sqlite3
import tempfile
from pathlib import Path

from ares.database import connect_database
from ares.sync_handlers import ProviderSyncHandlers, _tracked_call

class FakeCachedFares:
    token = "test-token"
    def __init__(self, rows=None):
        self.rows = rows or []
        self.routes = []
    def latest_prices(self, origin, destination, **kwargs):
        self.routes.append((origin, destination))
        return type("CachedResponse", (), {"rows":self.rows})()

ROOT = Path(__file__).resolve().parents[1]


def db_with_trip(tmp):
    db = str(Path(tmp) / "sync.sqlite")
    c = sqlite3.connect(db)
    c.executescript((ROOT / "schema.sql").read_text())
    c.execute("INSERT INTO trip_search VALUES(?,?,?,?,?,?,?,?)",
              ("t1", "BLR", "2027-04-12", "2027-04-19", "INR", "now", "{}", "draft"))
    c.execute("INSERT INTO travel_party VALUES(?,?,?,?,?,?)", ("p1", "t1", 2, 0, "[]", "now"))
    c.commit()
    c.close()
    return db


def test_destination_discovery_loads_curated_catalog_without_external_fare_provider():
    with tempfile.TemporaryDirectory() as tmp:
        db = db_with_trip(tmp)
        handler = ProviderSyncHandlers()
        result = handler.destination_discovery(db, "t1", lambda _: None)
        assert result["destinations_linked"] == 50
        assert result["discovery_source"] == "ares_curated_catalog_v1"
        with connect_database(db) as c:
            assert c.execute("SELECT COUNT(*) FROM search_destination WHERE trip_search_id='t1'").fetchone()[0] == 50
            assert c.execute("SELECT COUNT(DISTINCT d.canonical_name) FROM search_destination sd JOIN destination d ON d.id=sd.destination_id WHERE sd.trip_search_id='t1'").fetchone()[0] == 50
            assert c.execute("SELECT COUNT(*) FROM source_observation WHERE provider='ARES Curated Destination Catalog'").fetchone()[0] == 1
            assert c.execute("SELECT COUNT(*) FROM api_call_log").fetchone()[0] == 0


def test_flights_stage_reports_cached_observations_without_live_search():
    with tempfile.TemporaryDirectory() as tmp:
        db = db_with_trip(tmp)
        client = FakeCachedFares()
        handler = ProviderSyncHandlers(travelpayouts=client)
        handler.destination_discovery(db, "t1", lambda _: None)
        with connect_database(db) as c:
            dest_id = c.execute("SELECT destination_id FROM search_destination WHERE trip_search_id='t1' LIMIT 1").fetchone()[0]
            c.execute("""INSERT INTO cached_fare_observation
                (id,provider,origin_airport,destination_airport,destination_id,depart_date,return_date,
                 trip_duration_days,trip_class,price,currency,found_at,retrieved_at,actual,source_payload_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("fare1","Travelpayouts Aviasales Data API","BLR","GOI",dest_id,"2027-04-12","2027-04-19",
                 7,0,5000,"INR","2026-12-30","2026-12-30",1,"{}"))
            c.commit()
        result = handler.flights(db, "t1", lambda _: None)
        assert result["master_destinations_processed"] == 50
        assert result["routes_fetched"] == 50
        assert len(client.routes) == 50
        assert "no live flight search" in result["note"].lower()
        with connect_database(db) as c:
            assert c.execute("SELECT COUNT(*) FROM flight_search").fetchone()[0] == 0
            assert c.execute("SELECT COUNT(*) FROM api_call_log").fetchone()[0] == 0


def test_stays_stage_does_not_infer_or_search_hotel_prices():
    with tempfile.TemporaryDirectory() as tmp:
        db = db_with_trip(tmp)
        result = ProviderSyncHandlers().stays(db, "t1", lambda _: None)
        assert result["hotel_searches"] == 0
        assert result["offers"] == 0
        assert result["provider_warnings"][0]["code"] == "cached_hotel_source_unavailable"
        with connect_database(db) as c:
            assert c.execute("SELECT COUNT(*) FROM accommodation_offer").fetchone()[0] == 0


def test_tracked_call_still_logs_remaining_provider_failures():
    with tempfile.TemporaryDirectory() as tmp:
        db = db_with_trip(tmp)
        def fail():
            raise RuntimeError("provider unavailable")
        try:
            _tracked_call(db, "t1", "Open-Meteo", "forecast", fail)
            assert False, "expected provider error"
        except RuntimeError:
            pass
        with connect_database(db) as c:
            row = c.execute("SELECT provider,operation,status,error_message FROM api_call_log").fetchone()
            assert tuple(row[:3]) == ("Open-Meteo", "forecast", "failed")
            assert "provider unavailable" in row["error_message"]



def test_attractions_stage_initializes_schema_and_skips_provider_calls_when_disabled():
    with tempfile.TemporaryDirectory() as tmp:
        db = db_with_trip(tmp)
        handler = ProviderSyncHandlers(overpass_enabled=False)
        result = handler.attractions(db, "t1", lambda _: None)
        assert result["attractions_linked"] == 0
        assert result["weather_forecast_rows"] == 0
        assert result["provider_errors"] == []
