#!/usr/bin/env python3
"""Search live Google Flights fares from your own computer and save them to the Ares database.

    python scripts/daily_fares.py            all 50 destinations, most favoured first
    python scripts/daily_fares.py --limit 2  a quick first try

It uses the dates and travellers saved on Discover. Google does not answer these
searches from the Render server, so they run where fast-flights works. Put
ARES_DATABASE_URL and TURSO_AUTH_TOKEN (the values Render has) in a file named
.env in the repository folder. Each fare is saved as soon as it is found, and a
second run on the same day does only what is missing.
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ares.database import connect_database  # noqa: E402
from ares.fares import TripFares  # noqa: E402
from ares.identity import match_catalogue  # noqa: E402
from ares.live_search import LiveFlightSearcher  # noqa: E402
from ares.resync import build_resync_handlers  # noqa: E402
from ares.sync_handlers import build_default_sync_handlers  # noqa: E402

FRESH_HOURS = 12


def load_env(path: Path) -> None:
    """Read NAME=value lines; values already set in the environment win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, found, value = line.strip().partition("=")
        if found and not name.startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def plan(conn, limit: int | None = None, search_again: bool = False) -> tuple[TripFares, list[str], int]:
    """The chosen trip, the destinations to search now, and how many were searched recently."""
    row = conn.execute("SELECT id FROM trip_search WHERE status='discover' ORDER BY created_at DESC LIMIT 1").fetchone()
    if not row:
        raise SystemExit("No dates are saved yet. Sign in on Discover, choose dates and press \"Save dates only\".")
    fares = TripFares(conn, row["id"])
    if fares.departed():
        raise SystemExit("The dates saved on Discover have passed. Choose new ones there and press \"Save dates only\".")
    ranks = match_catalogue(conn)
    chosen: dict[int, str] = {}
    for item in fares.destinations:
        if item["id"] in ranks and item["airport_codes"]:
            chosen.setdefault(ranks[item["id"]], item["id"])
    ids = [chosen[rank] for rank in sorted(chosen)][:limit]
    since = (datetime.now(timezone.utc) - timedelta(hours=FRESH_HOURS)).isoformat()
    recent = set() if search_again else {r["destination_id"] for r in conn.execute(
        "SELECT destination_id FROM flight_search WHERE trip_search_id=? AND searched_at>=? AND travel_class=?",
        (fares.trip["id"], since, fares.travel_class)).fetchall()}
    return fares, [did for did in ids if did not in recent], sum(did in recent for did in ids)


def link(conn, trip_id: str, ids: list[str]) -> None:
    linked = {r["destination_id"] for r in conn.execute(
        "SELECT destination_id FROM search_destination WHERE trip_search_id=?", (trip_id,)).fetchall()}
    for did in ids:
        if did not in linked:
            conn.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES(?,?,?,'daily_fares')",
                         ("sd_" + secrets.token_hex(10), trip_id, did))


def run(database: str, limit: int | None = None, search_again: bool = False, pause: float = 10.0,
        client=None, enrich=None) -> int:
    conn = connect_database(database)
    try:
        fares, ids, recent = plan(conn, limit, search_again)
        link(conn, fares.trip["id"], ids)
        conn.commit()
    finally:
        conn.close()
    trip, party = fares.trip, fares.party
    print(f"{trip['outbound_date']} to {trip['return_date']}, {party['adults']} adults, {party['children']} children")
    if recent:
        print(f"{recent} destinations were searched in the last {FRESH_HOURS} hours and are skipped.")
    if not ids:
        print("Nothing left to search.")
        return 0
    context = {"destination_ids": ids}
    show = lambda message: print(f"  {message}", flush=True)
    stages = build_resync_handlers(LiveFlightSearcher(database, client), pause_seconds=pause)
    result = stages["live_flights"](database, trip["id"], show, context)
    for problem in result["provider_warnings"]:
        print(f"  {problem['destination']}: {problem['message']}")
    print(f"Saved live fares for {result['destinations_with_live_fares']} of {len(ids)} destinations.")
    stages["watchlist"](database, trip["id"], show, None)
    if result["destinations_with_live_fares"]:
        print("Updating weather and exchange rates")
        try:
            extra = (enrich or build_default_sync_handlers()["attractions"])(database, trip["id"], lambda _: None, context)
            for error in extra.get("provider_errors", []):
                print(f"  {error.get('destination', '')} {error['provider']}: {error['error']}".rstrip())
        except Exception as exc:  # The fares are already saved.
            print(f"  Not updated ({type(exc).__name__}: {exc})")
    return 0 if result["destinations_with_live_fares"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Save live Google Flights fares to the Ares database.")
    parser.add_argument("--limit", type=int, help="search only the first N destinations")
    parser.add_argument("--again", action="store_true", help=f"also search destinations done in the last {FRESH_HOURS} hours")
    parser.add_argument("--local", metavar="FILE", help="save to this SQLite file instead of the live database")
    args = parser.parse_args()
    load_env(ROOT / ".env")
    if args.local and not Path(args.local).exists():
        raise SystemExit(f"No database file at {args.local}")
    database = args.local or os.getenv("ARES_DATABASE_URL", "").strip()
    if not database or not (args.local or os.getenv("TURSO_AUTH_TOKEN", "").strip()):
        raise SystemExit(f"Add ARES_DATABASE_URL and TURSO_AUTH_TOKEN to {ROOT / '.env'}, with the values Render has.")
    print("Saving to " + ("the local file " + args.local if args.local else "the live Ares database"))
    return run(database, args.limit, args.again)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nStopped. Fares found so far are saved; run it again to continue.")
