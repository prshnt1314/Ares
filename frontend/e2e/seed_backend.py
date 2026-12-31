"""Seed a disposable local SQLite database for the browser smoke test."""
import os
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = Path(os.environ["ARES_DB_PATH"])
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
today = date.today()
departure = today.replace(day=min(15, today.day))
returned = departure.fromordinal(departure.toordinal() + 7)
now = datetime.now(timezone.utc).isoformat()

with sqlite3.connect(DB_PATH) as conn:
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    conn.execute(
        """INSERT INTO destination
        (id,canonical_name,country_name,country_code,airport_codes_json,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?)""",
        ("e2e_bali", "Bali", "Indonesia", "ID", '["DPS"]', now, now),
    )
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
print(f"Seeded {DB_PATH} with Bali and one fare observation for {departure.isoformat()}")
