#!/usr/bin/env python3
"""Show which place guides need a new check, and which of their sources no longer open.

Reads data/guides/places only and changes nothing. Run it before a resync of the guides:
    python scripts/check_guides.py               # every guide, oldest check first
    python scripts/check_guides.py --links Goa   # also open every source of one place
"""
from __future__ import annotations

import argparse
import sys
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ares.destination_catalog import load_destination_catalog  # noqa: E402
from ares.place_guides import load_guides, needs_check  # noqa: E402


def report(guides: list[dict], places: list[str], today: date) -> list[str]:
    """One line per guide, oldest check first, then the places without a guide."""
    lines = []
    for guide in sorted(guides, key=lambda item: (item["checked_at"], item["place"])):
        gaps = [rating["label"] for rating in guide["ratings"] if rating["score"] is None]
        lines.append(f"{guide['checked_at']}  {guide['place']}"
                     + ("  CHECK AGAIN" if needs_check(guide, today) else "")
                     + (f"  not rated: {', '.join(gaps)}" if gaps else ""))
    written = {guide["place"] for guide in guides}
    return lines + [f"no guide    {place}" for place in places if place not in written]


def _status(url: str) -> int:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=15) as reply:
            return reply.status
    except urllib.error.HTTPError as error:
        return error.code


def dead_links(guide: dict, get=None) -> list[str]:
    """Sources that no longer open. A site that refuses scripts (403 or 429) is not counted as gone."""
    get = get or _status
    dead = []
    for source in guide["sources"].values():
        try:
            status = get(source["url"])
        except OSError as error:
            dead.append(f"{source['url']} (no connection: {type(error).__name__})")
            continue
        if status >= 400 and status not in (401, 403, 429):
            dead.append(f"{source['url']} ({status})")
    return dead


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("places", nargs="*", help="places to look at (default: all)")
    parser.add_argument("--links", action="store_true", help="also open every source")
    args = parser.parse_args()
    names = [item["name"] for item in load_destination_catalog()]
    unknown = set(args.places) - set(names)
    if unknown:
        parser.error("not in the list: " + ", ".join(sorted(unknown)))
    wanted = args.places or names
    guides = [guide for guide in load_guides().values() if guide["place"] in wanted]
    print("\n".join(report(guides, wanted, date.today())))
    if args.links:
        for guide in guides:
            for link in dead_links(guide):
                print(f"{guide['place']}: does not open: {link}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
