"""Price-change alerts for saved destinations, comparing each fare source only with itself."""
from __future__ import annotations

import hashlib
import json
import secrets

from ares.fares import TripFares


def _snapshot(fares: TripFares, destination_id: str) -> dict:
    """Newest price per source. The kind stops a changed setting from looking like a changed price."""
    kind = f"{fares.travel_class}|{fares.stops_preference}"
    newest = {source: fares.newest(destination_id, source) for source in ("live", "cached")}
    return {source: {"price": fare["price"], "currency": fare["currency"], "found_at": fare["found_at"], "kind": kind}
            for source, fare in newest.items() if fare}


def _save(conn, item_id: str, state: dict) -> None:
    seen = max((entry["found_at"] for entry in state.values()), default=None)
    conn.execute("UPDATE watchlist_item SET last_fares_json=?,last_observed_at=? WHERE id=?",
                 (json.dumps(state), seen, item_id))


def set_baseline(conn, item_id: str, destination_id: str, fares: TripFares) -> None:
    _save(conn, item_id, _snapshot(fares, destination_id))


def evaluate(conn, fares: TripFares) -> int:
    """Record an alert for every changed price; repeating it adds nothing. Returns the items checked."""
    trip_id = fares.trip["id"]
    items = [dict(row) for row in conn.execute("""SELECT w.id,w.destination_id,w.last_fares_json,d.canonical_name
        FROM watchlist_item w JOIN destination d ON d.id=w.destination_id
        WHERE w.active=1 AND w.trip_search_id=?""", (trip_id,)).fetchall()]
    if fares.departed():
        return len(items)
    for item in items:
        state = json.loads(item["last_fares_json"] or "{}")
        for source, new in _snapshot(fares, item["destination_id"]).items():
            old = state.get(source)
            state[source] = new
            if not old or old["kind"] != new["kind"] or old["currency"] != new["currency"] or old["price"] == new["price"]:
                continue
            covers = "for the whole party" if source == "live" else "for one adult"
            change = "dropped" if new["price"] < old["price"] else "went up"
            message = (f'{item["canonical_name"]}: the {source} fare {covers} {change} from {old["currency"]} '
                       f'{old["price"]:,.0f} to {new["price"]:,.0f}.')
            fingerprints = [hashlib.sha256(json.dumps([source, entry], sort_keys=True).encode()).hexdigest()
                            for entry in (old, new)]
            conn.execute("""INSERT OR IGNORE INTO watchlist_alert(id,watchlist_item_id,trip_search_id,destination_id,
                alert_type,title,message,previous_fingerprint,current_fingerprint,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("alert_" + secrets.token_hex(10), item["id"], trip_id, item["destination_id"],
                 "fare_dropped" if change == "dropped" else "fare_rose", f"Fare {change}", message,
                 *fingerprints, fares.now.isoformat()))
        _save(conn, item["id"], state)
    return len(items)
