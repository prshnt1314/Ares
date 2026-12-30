#!/usr/bin/env python3
"""Export ARES trip-independent master data to CSV files.

Default output covers calendar year 2027. Use --start-date and --days for a
rolling 365-day refresh, e.g. --start-date 2028-01-01 --days 365.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "data" / "destinations" / "curated_fallback_v1.json"


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def build_destination_rows() -> tuple[dict, list[dict]]:
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    rows = []
    for item in catalog["destinations"]:
        coordinates = item.get("gps_coordinates") or {}
        airport = item.get("destination_airport") or {}
        rows.append({
            "destination_name": item["name"].strip(),
            "country_name": (item.get("country") or "").strip(),
            "latitude": coordinates.get("latitude", ""),
            "longitude": coordinates.get("longitude", ""),
            "airport_code": (airport.get("code") or "").strip().upper(),
            "catalog_version": catalog["version"],
            "catalog_updated_at": catalog["updated_at"],
            "source": "ares_curated_catalog_v1",
        })
    return catalog, rows


def build_calendar_rows(start: date, days: int) -> list[dict]:
    rows = []
    for offset in range(days):
        current = start + timedelta(days=offset)
        iso_year, iso_week, _ = current.isocalendar()
        rows.append({
            "calendar_date": current.isoformat(),
            "calendar_year": current.year,
            "calendar_month": current.month,
            "day_of_month": current.day,
            "day_of_week": current.isoweekday(),
            "day_name": current.strftime("%A"),
            "month_name": current.strftime("%B"),
            "quarter": (current.month - 1) // 3 + 1,
            "iso_week": iso_week,
            "is_weekend": int(current.isoweekday() >= 6),
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data" / "master")
    parser.add_argument("--start-date", default="2027-01-01", help="Inclusive ISO date (default: 2027-01-01)")
    parser.add_argument("--days", type=int, default=365, help="Number of consecutive calendar days (default: 365)")
    args = parser.parse_args()
    if args.days < 1 or args.days > 3660:
        parser.error("--days must be between 1 and 3660")
    try:
        start = date.today() if args.start_date.strip().lower() == "today" else date.fromisoformat(args.start_date)
    except ValueError:
        parser.error("--start-date must be YYYY-MM-DD")

    catalog, destinations = build_destination_rows()
    calendar = build_calendar_rows(start, args.days)
    write_csv(args.output_dir / "destinations.csv", [
        "destination_name", "country_name", "latitude", "longitude",
        "airport_code", "catalog_version", "catalog_updated_at", "source"
    ], destinations)
    write_csv(args.output_dir / "calendar_dates.csv", [
        "calendar_date", "calendar_year", "calendar_month", "day_of_month",
        "day_of_week", "day_name", "month_name", "quarter", "iso_week", "is_weekend"
    ], calendar)
    print(f"Exported {len(destinations)} destinations from catalog {catalog['version']}")
    print(f"Exported {len(calendar)} calendar dates: {start.isoformat()} to {calendar[-1]['calendar_date']}")
    print(f"CSV directory: {args.output_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
