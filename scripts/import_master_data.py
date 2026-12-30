#!/usr/bin/env python3
"""Idempotently load ARES master CSVs into SQLite or Turso/libSQL."""
from __future__ import annotations

import argparse
import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from ares.database import connect_database, database_target_from_env
from ares.identity import DestinationResolver
from ares.repositories.sqlite_repository import SQLiteRepository

ROOT = Path(__file__).resolve().parents[1]


def read_rows(path: Path, required: set[str]) -> list[dict]:
    if not path.is_file():
        raise FileNotFoundError(f"Required CSV not found: {path}")
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name} is missing columns: {', '.join(sorted(missing))}")
        return list(reader)


def load(database: str, csv_dir: Path, dry_run: bool = False) -> tuple[int, int]:
    destinations = read_rows(csv_dir / "destinations.csv", {
        "destination_name", "country_name", "latitude", "longitude", "airport_code"
    })
    calendar = read_rows(csv_dir / "calendar_dates.csv", {
        "calendar_date", "calendar_year", "calendar_month", "day_of_month",
        "day_of_week", "day_name", "month_name", "quarter", "iso_week", "is_weekend"
    })
    # Parse and validate all source rows before opening a write transaction.
    for row in destinations:
        if not row["destination_name"].strip() or not row["airport_code"].strip():
            raise ValueError("Every destination row must have a name and IATA airport code")
        float(row["latitude"]); float(row["longitude"])
    for row in calendar:
        datetime.strptime(row["calendar_date"], "%Y-%m-%d")
        for key in ("calendar_year", "calendar_month", "day_of_month", "day_of_week", "quarter", "iso_week"):
            int(row[key])
        if row["is_weekend"] not in {"0", "1"}:
            raise ValueError("calendar_dates.csv is_weekend must be 0 or 1")

    if dry_run:
        return len(destinations), len(calendar)

    schema = ROOT / "schema.sql"
    repository = SQLiteRepository(database, schema)
    resolver = DestinationResolver(repository)
    now = datetime.now(timezone.utc).isoformat()
    for row in destinations:
        # City identity must not be resolved by a gateway airport: multiple
        # destinations can legitimately share one airport (e.g. Munnar/Kochi).
        resolved = resolver.resolve(
            name=row["destination_name"],
            country=row["country_name"] or None,
            latitude=float(row["latitude"]),
            longitude=float(row["longitude"]),
            source=row.get("source") or "ares_master_csv",
        )
        destination_id = resolved["destination_id"]
        if destination_id:
            conn = connect_database(database)
            try:
                existing = conn.execute("SELECT airport_codes_json FROM destination WHERE id=?", (destination_id,)).fetchone()
                codes = json.loads(existing["airport_codes_json"] or "[]") if existing else []
                airport_code = row["airport_code"].strip().upper()
                if airport_code and airport_code not in codes:
                    codes.append(airport_code)
                conn.execute("UPDATE destination SET airport_codes_json=?,updated_at=? WHERE id=?",
                             (json.dumps(sorted(set(codes))), now, destination_id))
                conn.commit()
            finally:
                conn.close()

    conn = connect_database(database)
    try:
        conn.execute("BEGIN")
        for row in calendar:
            conn.execute(
                """INSERT INTO calendar_date
                (calendar_date,calendar_year,calendar_month,day_of_month,day_of_week,
                 day_name,month_name,quarter,iso_week,is_weekend)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(calendar_date) DO UPDATE SET
                  calendar_year=excluded.calendar_year,
                  calendar_month=excluded.calendar_month,
                  day_of_month=excluded.day_of_month,
                  day_of_week=excluded.day_of_week,
                  day_name=excluded.day_name,
                  month_name=excluded.month_name,
                  quarter=excluded.quarter,
                  iso_week=excluded.iso_week,
                  is_weekend=excluded.is_weekend""",
                (row["calendar_date"], int(row["calendar_year"]), int(row["calendar_month"]),
                 int(row["day_of_month"]), int(row["day_of_week"]), row["day_name"],
                 row["month_name"], int(row["quarter"]), int(row["iso_week"]), int(row["is_weekend"])),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(destinations), len(calendar)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv-dir", type=Path, default=ROOT / "data" / "master")
    parser.add_argument("--database", default=database_target_from_env(),
                        help="SQLite path or Turso libsql:// URL; defaults to ARES_DATABASE_MODE configuration")
    parser.add_argument("--dry-run", action="store_true", help="Validate CSVs without writing to the database")
    args = parser.parse_args()
    destinations, calendar = load(args.database, args.csv_dir, args.dry_run)
    mode = "Validated (dry run)" if args.dry_run else f"Loaded into {args.database}"
    print(f"{mode}: {destinations} destination rows and {calendar} calendar dates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
