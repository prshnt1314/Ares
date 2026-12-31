"""Curated guides: what a place is like for a family from India, with a source for every fact.

The ratings are an editorial judgement from those sources, not measurements or user reviews.
"""
from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from pathlib import Path

from ares.destination_catalog import load_destination_catalog
from ares.forex import CURRENCIES

GUIDES_PATH = Path(__file__).resolve().parents[1] / "data" / "guides" / "places_v1.json"
SECTIONS = ("ratings", "prices", "things", "photos", "warnings")


def _validate(guides: list[dict]) -> None:
    for guide in guides:
        place, sources = guide["place"], guide["sources"]
        if guide["currency"] not in CURRENCIES:
            raise ValueError(f"The guide for {place} has a currency without exchange rates")
        date.fromisoformat(guide["checked_at"])
        if any(not source["url"].startswith("https://") for source in sources.values()):
            raise ValueError(f"The guide for {place} needs HTTPS sources")
        cited = [item["sources"] for section in SECTIONS for item in guide[section]]
        cited += [guide["pace"]["sources"], guide["help_sources"]]
        if any(not keys or set(keys) - set(sources) for keys in cited):
            raise ValueError(f"The guide for {place} has a fact without a listed source")
        if any(rating["score"] not in range(1, 6) for rating in guide["ratings"]):
            raise ValueError(f"The guide for {place} has a rating outside 1 to 5")


@lru_cache(maxsize=1)
def load_guides() -> dict[int, dict]:
    """Guides by the place's position in the catalogue, so a renamed stored place still finds its guide."""
    guides = json.loads(GUIDES_PATH.read_text(encoding="utf-8"))["guides"]
    _validate(guides)
    position = {item["name"]: index for index, item in enumerate(load_destination_catalog(), 1)}
    return {position[guide["place"]]: guide for guide in guides if guide["place"] in position}
