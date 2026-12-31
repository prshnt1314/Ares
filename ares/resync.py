"""Resync: live fares for up to 10 chosen destinations, run only when the admin asks."""
from __future__ import annotations

import json
import time

from ares.database import connect_database
from ares.fares import TripFares
from ares.live_search import LiveFlightSearcher, LiveSearchError
from ares.providers.fast_flights import RobotCheckError
from ares.watchlist import evaluate

MAX_DESTINATIONS = 10
STOP_AFTER_FAILURES = 2
RESYNC_STAGES = ("live_flights", "attractions", "scoring", "watchlist")


def build_resync_handlers(searcher: LiveFlightSearcher, pause_seconds: float = 3.0) -> dict:
    def live_flights(db_path, trip_id, progress, context=None):
        ids = (context or {}).get("destination_ids") or []
        c = connect_database(db_path)
        try:
            fares = TripFares(c, trip_id)
        finally:
            c.close()
        names = {item["id"]: item["canonical_name"] for item in fares.destinations}
        infants = json.loads(fares.trip.get("preferences_json") or "{}").get("infants") or {}
        found, problems, failures = 0, [], 0
        for index, destination_id in enumerate(ids):
            name = names.get(destination_id, destination_id)
            if failures >= STOP_AFTER_FAILURES:
                problems.append({"destination": name, "message": "Not tried, because the searches before it failed."})
                continue
            progress(f"Live fares: {name} ({index + 1} of {len(ids)})")
            if index:
                time.sleep(pause_seconds)
            try:
                result = searcher.search(trip_id, destination_id, travel_class=fares.travel_class, max_results=20,
                                         infants_in_seat=int(infants.get("in_seat") or 0),
                                         infants_on_lap=int(infants.get("on_lap") or 0), wait_seconds=60)
            except LiveSearchError as exc:
                failures += STOP_AFTER_FAILURES if isinstance(exc.__cause__, RobotCheckError) else exc.status == 502
                reason = f"Google Flights search failed: {exc.__cause__}"[:300] if exc.status == 502 else exc.detail
                problems.append({"destination": name, "message": reason})
                continue
            failures = 0
            if result["result_count"]:
                found += 1
            else:
                problems.append({"destination": name, "message": "Google Flights returned no priced options."})
        return {"destinations_requested": len(ids), "destinations_with_live_fares": found, "provider_warnings": problems}

    def watchlist(db_path, trip_id, progress, context=None):
        c = connect_database(db_path)
        try:
            checked = evaluate(c, TripFares(c, trip_id))
            c.commit()
        finally:
            c.close()
        return {"watchlist_items_checked": checked}

    return {"live_flights": live_flights, "watchlist": watchlist}
