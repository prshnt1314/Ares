"""Seed a disposable local SQLite database for the browser smoke test."""
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = Path(os.environ["ARES_DB_PATH"])
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
# Bengaluru's date, because Ares hides fares that have already departed there.
departure = datetime.now(ZoneInfo("Asia/Kolkata")).date()
returned = departure + timedelta(days=7)
now = datetime.now(timezone.utc).isoformat()

with sqlite3.connect(DB_PATH) as conn:
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    conn.execute(
        """INSERT INTO destination
        (id,canonical_name,country_name,country_code,latitude,longitude,airport_codes_json,created_at,updated_at)
        VALUES(?,?,?,?,-8.65,115.22,?,?,?)""",
        ("e2e_bali", "Bali", "Indonesia", "ID", '["DPS"]', now, now),
    )
    conn.execute(
        """INSERT INTO destination_alias(id,destination_id,alias,normalized_alias,source,created_at)
        VALUES('e2e_alias','e2e_bali','Denpasar (Bali)','denpasar bali','fixture',?)""", (now,))
    conn.execute(
        """INSERT INTO cached_fare_observation
        (id,provider,origin_airport,destination_airport,destination_id,depart_date,return_date,
         trip_duration_days,trip_class,price,currency,stops,provider_agent,found_at,retrieved_at,
         actual,source_payload_json)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("e2e_fare_1", "ARES browser fixture", "BLR", "DPS", "e2e_bali",
         departure.isoformat(), returned.isoformat(), 7, 0, 18500, "INR", 0,
         "Fixture Airline", now, now, 0, "{}"),
    )
    # The dates chosen on Discover, with a two-hour-old live fare for the whole party.
    conn.execute(
        """INSERT INTO trip_search(id,origin_airport,outbound_date,return_date,currency,created_at,preferences_json,status)
        VALUES('trip_e2e','BLR',?,?,'INR',?,'{}','discover')""", (departure.isoformat(), returned.isoformat(), now))
    conn.execute(
        "INSERT INTO travel_party(id,trip_search_id,adults,children,child_ages_json,created_at) VALUES('party_e2e','trip_e2e',2,2,'[8, 2]',?)", (now,))
    conn.execute(
        """INSERT INTO flight_search(id,trip_search_id,destination_id,party_id,origin_airport,destination_airport,
        outbound_date,return_date,adults,children,child_ages_json,travel_class,currency,provider,searched_at)
        VALUES('fs_e2e','trip_e2e','e2e_bali','party_e2e','BLR','DPS',?,?,2,2,'[8, 2]','economy','INR','fast_flights',?)""",
        (departure.isoformat(), returned.isoformat(), (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()))
    conn.execute(
        """INSERT INTO flight_itinerary(id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops)
        VALUES('fi_e2e','fs_e2e','one',81200,'INR','round_trip_total',1)""")
    # One sampled date for the usual fare in the month of departure.
    conn.execute(
        """INSERT INTO fare_sample(destination_id,origin_airport,depart_date,return_date,price,currency,stops,provider,searched_at)
        VALUES('e2e_bali','BLR',?,?,21000,'INR',1,'fast_flights',?)""", (departure.isoformat(), returned.isoformat(), now))
print(f"Seeded {DB_PATH} with Bali and one fare observation for {departure.isoformat()}")
