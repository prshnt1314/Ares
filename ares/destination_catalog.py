"""Validated fixed ARES destination shortlist and stable display order."""
from __future__ import annotations
import json
from functools import lru_cache
import re
from pathlib import Path

CATALOG_PATH = Path(__file__).resolve().parents[1] / "data" / "destinations" / "curated_fallback_v1.json"


def load_destination_catalog() -> list[dict]:
    payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    entries = payload["destinations"]
    if len(entries) != 50:
        raise ValueError(f"ARES catalogue must contain 50 destinations; found {len(entries)}")
    names = [item["name"].casefold() for item in entries]
    if len(set(names)) != 50:
        raise ValueError("ARES catalogue contains duplicate destination names")
    for segment in ("domestic", "international"):
        ranks = [item["popularity_rank"] for item in entries if item["segment"] == segment]
        if sorted(ranks) != list(range(1, 26)):
            raise ValueError(f"ARES {segment} ranks must be 1 through 25")
    codes: dict[str, str] = {}
    for item in entries:
        code = item.get("country_code") or ""
        if not re.fullmatch(r"[A-Z]{2}", code) or codes.setdefault(item["country"], code) != code:
            raise ValueError(f"ARES catalogue has an invalid country code for {item['name']}")
    return entries


@lru_cache(maxsize=1)
def _country_codes() -> dict[str, str]:
    return {item["country"].casefold(): item["country_code"] for item in load_destination_catalog()}


def country_code_for(country_name: str | None) -> str | None:
    """Return the ISO alpha-2 code for a catalogue country; unknown countries stay unknown."""
    return _country_codes().get((country_name or "").strip().casefold())


def backfill_country_codes(conn) -> None:
    """Fill codes missing from destinations saved before the catalogue carried them."""
    rows = conn.execute(
        "SELECT DISTINCT country_name FROM destination WHERE country_code IS NULL AND country_name IS NOT NULL"
    ).fetchall()
    for row in rows:
        code = country_code_for(row["country_name"])
        if code:
            conn.execute("UPDATE destination SET country_code=? WHERE country_code IS NULL AND country_name=?",
                         (code, row["country_name"]))
