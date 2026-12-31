#!/usr/bin/env python3
"""Search live Google Flights fares from your own computer and save them to the Ares database.

    python scripts/daily_fares.py            the places marked "Interested" on Discover,
                                             or the 10 most favoured if there are none
    python scripts/daily_fares.py --limit 2  a quick first try

It searches the dates and travellers saved on Discover. With --samples 20 it also
takes 20 samples for the usual fare per month: one adult, one round trip per
destination in each coming month, on random dates. Google does not answer these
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

from ares.database import connect_database, execute_script  # noqa: E402
from ares.fare_samples import collect_samples, plan_samples  # noqa: E402
from ares.fares import TripFares, origin_today  # noqa: E402
from ares.identity import DestinationResolver, add_missing_catalogue_destinations, match_catalogue  # noqa: E402
from ares.live_search import LiveFlightSearcher  # noqa: E402
from ares.repositories.sqlite_repository import SQLiteRepository  # noqa: E402
from ares.resync import build_resync_handlers  # noqa: E402
from ares.sync_handlers import build_default_sync_handlers  # noqa: E402

FRESH_HOURS = 12
DAILY_PLACES = 10
PAUSE_SECONDS = 30.0


class NoDates(Exception):
    """Discover has no dates to search."""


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
        raise NoDates("No dates are saved yet. Sign in on Discover, choose dates and press \"Save dates only\".")
    fares = TripFares(conn, row["id"])
    if fares.departed():
        raise NoDates("The dates saved on Discover have passed. Choose new ones there and press \"Save dates only\".")
    ranks = match_catalogue(conn)
    chosen: dict[int, str] = {}
    for item in fares.destinations:
        if item["id"] in ranks and item["airport_codes"]:
            chosen.setdefault(ranks[item["id"]], item["id"])
    marked = shortlist(conn, fares.trip["id"])
    ids = [chosen[rank] for rank in sorted(chosen) if not marked or chosen[rank] in marked][:limit]
    since = (datetime.now(timezone.utc) - timedelta(hours=FRESH_HOURS)).isoformat()
    recent = set() if search_again else {r["destination_id"] for r in conn.execute(
        "SELECT destination_id FROM flight_search WHERE trip_search_id=? AND searched_at>=? AND travel_class=?",
        (fares.trip["id"], since, fares.travel_class)).fetchall()}
    return fares, [did for did in ids if did not in recent], sum(did in recent for did in ids)


def shortlist(conn, trip_id: str) -> set[str]:
    """Places whose latest mark on Discover is "Interested"."""
    latest = {row["destination_id"]: row["feedback_type"] for row in conn.execute(
        """SELECT destination_id,feedback_type FROM trip_feedback WHERE trip_search_id=?
           AND feedback_type IN ('interested','not_interested') ORDER BY created_at""", (trip_id,)).fetchall()}
    return {did for did, mark in latest.items() if mark == "interested"}


def link(conn, trip_id: str, ids: list[str]) -> None:
    linked = {r["destination_id"] for r in conn.execute(
        "SELECT destination_id FROM search_destination WHERE trip_search_id=?", (trip_id,)).fetchall()}
    for did in ids:
        if did not in linked:
            conn.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES(?,?,?,'daily_fares')",
                         ("sd_" + secrets.token_hex(10), trip_id, did))


def sample_months(database: str, count: int, pause: float = PAUSE_SECONDS, client=None) -> int:
    """Take the next samples for the usual fare per month."""
    conn = connect_database(database)
    try:
        # The table is new, and this can run before the website's backend has added it.
        execute_script(conn, (ROOT / "schema.sql").read_text(encoding="utf-8"))
        conn.commit()
        items, due = plan_samples(conn, origin_today(), count)
    finally:
        conn.close()
    if not items:
        print("Usual fares per month are up to date.")
        return 0
    print(f"Sampling usual fares per month: {len(items)} now, {due} due in all")
    stored, stopped = collect_samples(lambda: connect_database(database), items, client, pause,
                                      lambda message: print(f"  {message}", flush=True))
    print(f"Saved {stored} samples." + (" Stopped, because Google refused. Run it again in a few hours; it continues where it stopped." if stopped else ""))
    return 1 if stopped else 0


def search_chosen_dates(database: str, limit: int | None = None, search_again: bool = False, pause: float = PAUSE_SECONDS,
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
    stopped = any(problem["message"].startswith("Not tried") for problem in result["provider_warnings"])
    return 1 if stopped or not result["destinations_with_live_fares"] else 0


def add_new_places(database: str) -> None:
    """Store places newly added to the list, which the website's backend may not have done yet."""
    conn = connect_database(database)
    try:
        added = add_missing_catalogue_destinations(conn, DestinationResolver(SQLiteRepository(database, ROOT / "schema.sql")))
    finally:
        conn.close()
    if added:
        print(f"Added {added} new destinations.")


def run(database: str, limit: int | None = None, search_again: bool = False, samples: int = 0,
        pause: float = PAUSE_SECONDS, client=None, enrich=None) -> int:
    add_new_places(database)
    try:
        failed = search_chosen_dates(database, limit, search_again, pause, client, enrich)
    except NoDates as exc:
        print(exc)
        failed = 0
    if failed:
        print("Usual fares per month are not sampled now, because Google did not answer.")
        return failed
    return sample_months(database, samples, pause, client) if samples else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Save live Google Flights fares to the Ares database.")
    parser.add_argument("--limit", type=int, default=DAILY_PLACES, help="search at most N destinations (normally %(default)s)")
    parser.add_argument("--again", action="store_true", help=f"also search destinations done in the last {FRESH_HOURS} hours")
    parser.add_argument("--local", metavar="FILE", help="save to this SQLite file instead of the live database")
    parser.add_argument("--samples", type=int, default=0, help="how many monthly fare samples to take as well (normally none)")
    parser.add_argument("--pause", type=float, default=PAUSE_SECONDS, help="seconds between searches (normally %(default)g, at least 10)")
    args = parser.parse_args()
    load_env(ROOT / ".env")
    if args.local and not Path(args.local).exists():
        raise SystemExit(f"No database file at {args.local}")
    database = args.local or os.getenv("ARES_DATABASE_URL", "").strip()
    if not database or not (args.local or os.getenv("TURSO_AUTH_TOKEN", "").strip()):
        raise SystemExit(f"Add ARES_DATABASE_URL and TURSO_AUTH_TOKEN to {ROOT / '.env'}, with the values Render has.")
    print("Saving to " + ("the local file " + args.local if args.local else "the live Ares database"))
    return run(database, args.limit, args.again, max(0, args.samples), max(10.0, args.pause))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nStopped. Fares found so far are saved; run it again to continue.")
