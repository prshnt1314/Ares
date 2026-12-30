"""Validated fixed ARES destination shortlist and stable display order."""
from __future__ import annotations
import json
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
    return entries
