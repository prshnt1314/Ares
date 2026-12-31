"""Route-aware ingestion for the global cached-fare radar.

Coverage records provider request outcomes independently from fare observations:
an empty successful cache response is not a failed request and is not a fare.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from ares.database import connect_database, execute_script
from ares.identity import normalize_name
from ares.providers.travelpayouts import TravelpayoutsClient
from scripts.refresh_cached_fares import normalize_cached_fare_row
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "schema.sql"
PROVIDER = "Travelpayouts Aviasales Data API"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _request_signature(*, currency: str, market: str, trip_duration: int, trip_class: int) -> str:
    params = {
        "currency": currency.lower(), "market": market.lower(),
        "trip_duration": int(trip_duration), "trip_class": int(trip_class),
        "period_type": "year", "one_way": False,
    }
    return hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()


def _load_routes(conn, origin: str):
    rows = conn.execute(
        """SELECT id,canonical_name,airport_codes_json
           FROM destination ORDER BY canonical_name COLLATE NOCASE,id"""
    ).fetchall()
    routes = {}
    destinations_without_airport = []
    for raw in rows:
        row = dict(raw)
        try:
            codes = json.loads(row.get("airport_codes_json") or "[]")
        except (TypeError, ValueError):
            codes = []
        codes = [str(code).strip().upper() for code in codes if str(code).strip()]
        if not codes:
            destinations_without_airport.append(row["canonical_name"])
            continue
        # First mapped IATA code is the maintained primary gateway for this destination.
        airport = codes[0]
        routes.setdefault(airport, []).append(row)
    return routes, destinations_without_airport


def refresh_global_fares(database: str, client: TravelpayoutsClient, origin: str = "BLR",
                         trip_duration: int = 7, market: str = "in", currency: str = "inr",
                         progress=None, success_ttl_hours: int = 24,
                         empty_ttl_hours: int = 6, failure_retry_minutes: int = 30) -> dict:
    """Refresh stale mapped BLR routes once each, across the full destination master."""
    if not getattr(client, "token", None):
        raise RuntimeError("TRAVELPAYOUTS_TOKEN is not configured")
    origin = origin.strip().upper()
    signature = _request_signature(currency=currency, market=market,
                                   trip_duration=trip_duration, trip_class=0)
    params = {
        "currency": currency.lower(), "market": market.lower(),
        "trip_duration": int(trip_duration), "trip_class": 0,
        "period_type": "year", "one_way": False,
    }
    c = connect_database(database, timeout=30)
    try:
        execute_script(c, SCHEMA.read_text(encoding="utf-8"))
        routes, no_airport = _load_routes(c, origin)
        c.commit()
    finally:
        c.close()

    now = _now()
    stale_before = {
        "success_with_rows": _iso(now - timedelta(hours=max(1, success_ttl_hours))),
        "success_empty": _iso(now - timedelta(hours=max(1, empty_ttl_hours))),
        "failed": _iso(now - timedelta(minutes=max(1, failure_retry_minutes))),
    }
    c = connect_database(database, timeout=30)
    fetched = inserted = skipped_fresh = empty = failed = 0
    route_errors = []
    try:
        for index, (airport, destinations) in enumerate(routes.items(), start=1):
            coverage = c.execute(
                """SELECT status,attempted_at FROM fare_route_coverage
                   WHERE provider=? AND origin_airport=? AND destination_airport=?
                     AND request_signature=?""",
                (PROVIDER, origin, airport, signature),
            ).fetchone()
            if coverage and coverage["status"] in stale_before and coverage["attempted_at"] >= stale_before[coverage["status"]]:
                skipped_fresh += 1
                if progress:
                    progress(f"Fare coverage: {index}/{len(routes)} — {airport} recently checked")
                continue

            attempted_at = _iso(_now())
            route_id = "frc_" + hashlib.sha256(f"{PROVIDER}|{origin}|{airport}|{signature}".encode()).hexdigest()[:32]
            primary = destinations[0]
            try:
                response = client.latest_prices(origin, airport, currency=currency, market=market,
                                                 trip_duration=trip_duration, trip_class=0)
                retrieved_at = _iso(_now())
                route_inserted = 0
                for row in response.rows:
                    normalized, reason = normalize_cached_fare_row(
                        row, currency=currency, trip_class=0, retrieved_at=retrieved_at
                    )
                    if normalized is None:
                        continue
                    identity = "|".join(str(x or "") for x in (
                        origin, airport, normalized["depart_date"], normalized["return_date"],
                        normalized["price"], normalized["found_at"], normalized["provider_agent"],
                        normalized["trip_class"]
                    ))
                    fare_id = "tp_" + hashlib.sha256(identity.encode()).hexdigest()[:32]
                    c.execute(
                        """INSERT OR IGNORE INTO cached_fare_observation
                        (id,provider,origin_airport,destination_airport,destination_id,depart_date,
                         return_date,trip_duration_days,trip_class,price,currency,stops,provider_agent,
                         found_at,retrieved_at,actual,source_payload_json)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (fare_id, PROVIDER, origin, airport, primary["id"], normalized["depart_date"],
                         normalized["return_date"], trip_duration, normalized["trip_class"], normalized["price"],
                         normalized["currency"], normalized["stops"], normalized["provider_agent"],
                         normalized["found_at"], normalized["retrieved_at"], normalized["actual"],
                         json.dumps(row, separators=(",", ":"), ensure_ascii=False)),
                    )
                    route_inserted += max(c.execute("SELECT changes()").fetchone()[0], 0)
                    # A route observation can be relevant to multiple catalogue
                    # destinations sharing the same primary gateway airport.
                    fare_row = c.execute(
                        """SELECT id FROM cached_fare_observation
                           WHERE provider=? AND origin_airport=? AND destination_airport=?
                             AND depart_date=? AND return_date IS ? AND price=? AND found_at=?
                           ORDER BY retrieved_at DESC LIMIT 1""",
                        (PROVIDER, origin, airport, normalized["depart_date"],
                         normalized["return_date"], normalized["price"], normalized["found_at"]),
                    ).fetchone()
                    if fare_row:
                        for mapped_destination in destinations:
                            c.execute(
                                """INSERT OR IGNORE INTO cached_fare_destination_map
                                   (fare_observation_id,destination_id) VALUES(?,?)""",
                                (fare_row["id"], mapped_destination["id"]),
                            )
                status = "success_with_rows" if response.rows else "success_empty"
                c.execute(
                    """INSERT INTO fare_route_coverage
                    (id,provider,origin_airport,destination_airport,request_signature,status,
                     attempted_at,succeeded_at,provider_row_count,observations_inserted,
                     request_params_json)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(provider,origin_airport,destination_airport,request_signature)
                    DO UPDATE SET status=excluded.status,attempted_at=excluded.attempted_at,
                      succeeded_at=excluded.succeeded_at,provider_row_count=excluded.provider_row_count,
                      observations_inserted=excluded.observations_inserted,error_message=NULL,
                      request_params_json=excluded.request_params_json""",
                    (route_id, PROVIDER, origin, airport, signature, status, attempted_at,
                     retrieved_at, len(response.rows), route_inserted,
                     json.dumps(params, sort_keys=True, separators=(",", ":"))),
                )
                inserted += route_inserted
                if not response.rows:
                    empty += 1
                fetched += 1
            except Exception as exc:
                failed += 1
                message = f"{type(exc).__name__}: {exc}"[:1000]
                route_errors.append({"destination_airport": airport, "destination": primary["canonical_name"], "error": message})
                c.execute(
                    """INSERT INTO fare_route_coverage
                    (id,provider,origin_airport,destination_airport,request_signature,status,
                     attempted_at,provider_row_count,observations_inserted,error_message,request_params_json)
                    VALUES(?,?,?,?,?,'failed',?,0,0,?,?)
                    ON CONFLICT(provider,origin_airport,destination_airport,request_signature)
                    DO UPDATE SET status='failed',attempted_at=excluded.attempted_at,
                      provider_row_count=0,observations_inserted=0,error_message=excluded.error_message,
                      request_params_json=excluded.request_params_json""",
                    (route_id, PROVIDER, origin, airport, signature, attempted_at, message,
                     json.dumps(params, sort_keys=True, separators=(",", ":"))),
                )
            c.commit()
            if progress:
                progress(f"Fare coverage: {index}/{len(routes)} — {airport}")
        return {
            "origin_airport": origin,
            "destinations_in_master": sum(len(items) for items in routes.values()) + len(no_airport),
            "unique_routes_in_master": len(routes),
            "routes_fetched": fetched,
            "routes_skipped_fresh": skipped_fresh,
            "routes_successfully_empty": empty,
            "routes_failed": failed,
            "observations_inserted": inserted,
            "destinations_without_airport": no_airport,
            "errors": route_errors,
            "request_params": params,
            "coverage_semantics": {
                "success_empty": "Provider request succeeded but returned no cached fare rows.",
                "failed": "Provider request failed; this is not evidence that fares or flights are unavailable.",
                "uncovered": "No successful provider check is recorded for the route and request parameters."
            }
        }
    finally:
        c.close()
