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
                    depart = row.get("depart_date") or row.get("departure_at")
                    returned = row.get("return_date") or row.get("return_at")
                    value = row.get("value") if row.get("value") is not None else row.get("price")
                    found_at = row.get("found_at") or row.get("created_at")
                    if not depart or value is None or not found_at:
                        continue
                    try:
                        price = float(value)
                    except (TypeError, ValueError):
                        continue
                    if price <= 0:
                        continue
                    identity = "|".join(str(x or "") for x in (
                        origin, code, depart, returned, price, found_at, row.get("gate"), row.get("trip_class")
                    ))
                    fare_id = "tp_" + hashlib.sha256(identity.encode()).hexdigest()[:32]
                    conn.execute(
                        """INSERT OR IGNORE INTO cached_fare_observation
                        (id,provider,origin_airport,destination_airport,destination_id,depart_date,
                         return_date,trip_duration_days,trip_class,price,currency,stops,provider_agent,
                         found_at,retrieved_at,actual,source_payload_json)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (fare_id, "Travelpayouts Aviasales Data API", origin, code,
                         destination["id"], str(depart)[:10], str(returned)[:10] if returned else None,
                         trip_duration, int(row.get("trip_class", 0)), price, currency.upper(),
                         row.get("number_of_changes"), row.get("gate") or row.get("airline"),
                         str(found_at), retrieved_at, 1 if row.get("actual") is True else 0,
                         json.dumps(row, separators=(",", ":"), ensure_ascii=False)),
                    )
                    inserted += max(conn.execute("SELECT changes()").fetchone()[0], 0)
                conn.commit()
            except Exception as exc:
                errors.append({"destination": destination["canonical_name"], "error": f"{type(exc).__name__}: {exc}"})
            if progress:
                progress(f"Cached fares: {index}/{len(selected)} — {destination['canonical_name']}")
        return {"destinations_selected": len(selected), "routes_fetched": route_count,
                "observations_inserted": inserted, "destinations_without_airport": empty,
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
