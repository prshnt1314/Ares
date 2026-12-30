#!/usr/bin/env python3
"""Refresh the local fare cache from Travelpayouts' cached Aviasales Data API."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from ares.database import connect_database, execute_script, database_target_from_env
from ares.destination_catalog import load_destination_catalog
from ares.identity import normalize_name
from ares.providers.travelpayouts import TravelpayoutsClient

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "schema.sql"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def select_destinations(destinations: list[dict]) -> list[dict]:
    """Return the fixed 50-destination shortlist in curated popularity order."""
    by_name = {}
    for row in destinations:
        key = row.get("catalogue_key") or normalize_name(row.get("canonical_name"))
        by_name[key] = row
    return [by_name[normalize_name(item["name"])] for item in load_destination_catalog()
            if normalize_name(item["name"]) in by_name]


def _first_present(row: dict, *keys):
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip() != "":
            return value
    return None


def _date_text(value, *, timestamp: bool = False) -> str | None:
    """Normalize provider dates/timestamps without inventing a date."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), timezone.utc).isoformat() if timestamp else datetime.fromtimestamp(float(value), timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if timestamp:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.isoformat()
        return parsed.date().isoformat()
    except ValueError:
        pass
    try:
        from datetime import date
        return date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        return None


def normalize_cached_fare_row(row: dict, *, currency: str, trip_class: int,
                              retrieved_at: str) -> tuple[dict | None, str | None]:
    """Map documented and observed provider field variants into the ARES cache schema."""
    depart = _date_text(_first_present(row, "depart_date", "departure_at", "departure_date", "departure"))
    returned = _date_text(_first_present(row, "return_date", "return_at", "return_departure_at", "return_departure_date"))
    found = _date_text(_first_present(row, "found_at", "created_at", "updated_at", "observed_at", "fetched_at", "timestamp"), timestamp=True)
    raw_price = _first_present(row, "value", "price", "amount")
    if not depart:
        return None, "missing_or_invalid_departure_date"
    if raw_price is None:
        return None, "missing_price"
    try:
        price = float(raw_price)
    except (TypeError, ValueError):
        return None, "invalid_price"
    if price <= 0:
        return None, "non_positive_price"
    if not found:
        return None, "missing_or_invalid_found_at"

    raw_stops = _first_present(row, "number_of_changes", "stops", "transfers")
    try:
        stops = int(raw_stops) if raw_stops is not None else None
        if stops is not None and stops < 0:
            stops = None
    except (TypeError, ValueError):
        stops = None
    raw_class = _first_present(row, "trip_class")
    try:
        parsed_class = int(raw_class) if raw_class is not None else trip_class
    except (TypeError, ValueError):
        parsed_class = trip_class
    raw_actual = _first_present(row, "actual", "is_actual")
    actual = raw_actual is True or (isinstance(raw_actual, (int, float)) and raw_actual == 1) or (isinstance(raw_actual, str) and raw_actual.strip().lower() in {"1", "true", "yes"})
    return {
        "depart_date": depart,
        "return_date": returned,
        "price": price,
        "currency": str(_first_present(row, "currency") or currency).upper(),
        "found_at": found,
        "retrieved_at": retrieved_at,
        "stops": stops,
        "trip_class": parsed_class,
        "provider_agent": _first_present(row, "gate", "airline", "airline_name", "carrier"),
        "actual": 1 if actual else 0,
    }, None


def refresh(database: str, client: TravelpayoutsClient, origin: str = "BLR",
            trip_duration: int = 7, market: str = "in", currency: str = "inr", progress=None) -> dict:
    conn = connect_database(database)
    try:
        execute_script(conn, SCHEMA.read_text(encoding="utf-8"))
        catalogue_keys = [normalize_name(item["name"]) for item in load_destination_catalog()]
        placeholders = ",".join("?" for _ in catalogue_keys)
        destinations = [dict(row) for row in conn.execute(
            f"""SELECT DISTINCT d.id,d.canonical_name,d.country_name,d.airport_codes_json,
                da.normalized_alias AS catalogue_key
                FROM destination d JOIN destination_alias da ON da.destination_id=d.id
                WHERE da.normalized_alias IN ({placeholders})""",
            catalogue_keys,
        ).fetchall()]
    finally:
        conn.close()

    selected = select_destinations(destinations)
    retrieved_at = utc_now()
    route_count = 0
    inserted = 0
    empty = []
    errors = []
    skipped_invalid = 0
    skip_reasons = {}

    conn = connect_database(database)
    try:
        for index, destination in enumerate(selected, start=1):
            codes = json.loads(destination.get("airport_codes_json") or "[]")
            if not codes:
                empty.append(destination["canonical_name"])
                if progress: progress(f"Cached fares: {index}/{len(selected)} — no airport mapping for {destination['canonical_name']}")
                continue
            code = str(codes[0]).strip().upper()
            try:
                result = client.latest_prices(origin, code, currency=currency, market=market,
                                              trip_duration=trip_duration, trip_class=0)
                route_count += 1
                for row in result.rows:
                    normalized, skip_reason = normalize_cached_fare_row(
                        row, currency=currency, trip_class=0, retrieved_at=retrieved_at
                    )
                    if normalized is None:
                        skipped_invalid += 1
                        skip_reasons[skip_reason] = skip_reasons.get(skip_reason, 0) + 1
                        continue
                    identity = "|".join(str(x or "") for x in (
                        origin, code, normalized["depart_date"], normalized["return_date"],
                        normalized["price"], normalized["found_at"], normalized["provider_agent"],
                        normalized["trip_class"]
                    ))
                    fare_id = "tp_" + hashlib.sha256(identity.encode()).hexdigest()[:32]
                    conn.execute(
                        """INSERT OR IGNORE INTO cached_fare_observation
                        (id,provider,origin_airport,destination_airport,destination_id,depart_date,
                         return_date,trip_duration_days,trip_class,price,currency,stops,provider_agent,
                         found_at,retrieved_at,actual,source_payload_json)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (fare_id, "Travelpayouts Aviasales Data API", origin, code,
                         destination["id"], normalized["depart_date"], normalized["return_date"],
                         trip_duration, normalized["trip_class"], normalized["price"], normalized["currency"],
                         normalized["stops"], normalized["provider_agent"], normalized["found_at"],
                         normalized["retrieved_at"], normalized["actual"],
                         json.dumps(row, separators=(",", ":"), ensure_ascii=False)),
                    )
                    inserted += max(conn.execute("SELECT changes()").fetchone()[0], 0)
                conn.commit()
            except Exception as exc:
                errors.append({"destination": destination["canonical_name"], "error": f"{type(exc).__name__}: {exc}"})
            if progress:
                progress(f"Cached fares: {index}/{len(selected)} — {destination['canonical_name']}")
        return {"destinations_selected": len(selected), "routes_fetched": route_count,
                "observations_inserted": inserted, "rows_skipped_invalid": skipped_invalid,
                "skip_reasons": skip_reasons, "destinations_without_airport": empty,
                "errors": errors, "retrieved_at": retrieved_at,
                "source_note": "Cached Aviasales user-search observations; not live availability or guaranteed prices."}
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=database_target_from_env())
    parser.add_argument("--origin", default="BLR")
    parser.add_argument("--trip-duration", type=int, default=7)
    parser.add_argument("--market", default="in")
    parser.add_argument("--currency", default="inr")
    args = parser.parse_args()
    summary = refresh(args.database, TravelpayoutsClient(), args.origin, args.trip_duration, args.market, args.currency)
    print(json.dumps(summary, indent=2))
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
