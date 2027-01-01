"""Curated guides: what a place is like for a family from India, with a source for every fact.

One file per place in data/guides/places. The ratings are an editorial judgement from the listed
sources, not measurements or user reviews. A rating is null when no source was found for it.
"""
from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from pathlib import Path

from ares.destination_catalog import load_destination_catalog
from ares.forex import CURRENCIES

GUIDES_DIR = Path(__file__).resolve().parents[1] / "data" / "guides" / "places"
CHECK_AGAIN_AFTER_DAYS = 180
SECTIONS = ("ratings", "prices", "things", "photos", "warnings")


def _validate(guides: list[dict]) -> None:
    for guide in guides:
        place, sources = guide["place"], guide["sources"]
        if guide["currency"] not in CURRENCIES:
            raise ValueError(f"The guide for {place} has a currency without exchange rates")
        date.fromisoformat(guide["checked_at"])
        if any(not source["url"].startswith("https://") for source in sources.values()):
            raise ValueError(f"The guide for {place} needs HTTPS sources")
        rated = [rating for rating in guide["ratings"] if rating["score"] is not None]
        cited = [item["sources"] for item in rated]
        cited += [item["sources"] for section in SECTIONS if section != "ratings" for item in guide[section]]
        # A rating without a score may have no source, but any it names must be listed.
        if any(set(rating["sources"]) - set(sources) for rating in guide["ratings"]):
            raise ValueError(f"The guide for {place} has a fact without a listed source")
        cited += [guide["pace"]["sources"], guide["help_sources"]]
        if any(not keys or set(keys) - set(sources) for keys in cited):
            raise ValueError(f"The guide for {place} has a fact without a listed source")
        if any(rating["score"] not in range(1, 6) for rating in rated):
            raise ValueError(f"The guide for {place} has a rating outside 1 to 5")


@lru_cache(maxsize=1)
def load_guides() -> dict[int, dict]:
    """Guides by the place's position in the catalogue, so a renamed stored place still finds its guide."""
    guides = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(GUIDES_DIR.glob("*.json"))]
    _validate(guides)
    position = {item["name"]: index for index, item in enumerate(load_destination_catalog(), 1)}
    return {position[guide["place"]]: guide for guide in guides if guide["place"] in position}


def needs_check(guide: dict, today: date | None = None) -> bool:
    return ((today or date.today()) - date.fromisoformat(guide["checked_at"])).days > CHECK_AGAIN_AFTER_DAYS
