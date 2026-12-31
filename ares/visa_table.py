"""Curated visa answers for Indian passport holders, chosen by travel date.

The answers live in data/visa/indian_passport_v1.json. A country can have several
entries with different effective dates, so a trip gets the rule in force when it starts.
"""
from __future__ import annotations

import json
import math
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from ares.destination_catalog import country_code_for

TABLE_PATH = Path(__file__).resolve().parents[1] / "data" / "visa" / "indian_passport_v1.json"
PASSPORT = "IND"
STATUSES = {"visa_free", "visa_on_arrival", "eta", "evisa", "visa_required"}
EVIDENCE = {"official", "partly_official"}
CHECK_AGAIN_AFTER_DAYS = 90


def _validate(entries: list[dict]) -> None:
    ranges: dict[str, list[tuple[str, str]]] = {}
    for entry in entries:
        code = entry["country_code"]
        if entry["status"] not in STATUSES or entry["evidence"] not in EVIDENCE:
            raise ValueError(f"Visa table has an unknown status or evidence value for {code}")
        if not entry["sources"] or any(not s["url"].startswith("https://") for s in entry["sources"]):
            raise ValueError(f"Visa table needs HTTPS sources for {code}")
        date.fromisoformat(entry["checked_at"])
        span = (entry["effective_from"] or "0001-01-01", entry["effective_to"] or "9999-12-31")
        if span[0] > span[1] or any(span[0] <= end and start <= span[1] for start, end in ranges.get(code, [])):
            raise ValueError(f"Visa table has overlapping dates for {code}")
        ranges.setdefault(code, []).append(span)


@lru_cache(maxsize=1)
def load_visa_table() -> dict[str, list[dict]]:
    """Return entries by country code, oldest rule first."""
    entries = json.loads(TABLE_PATH.read_text(encoding="utf-8"))["entries"]
    _validate(entries)
    table: dict[str, list[dict]] = {}
    for entry in sorted(entries, key=lambda item: item["effective_from"] or ""):
        table.setdefault(entry["country_code"], []).append(entry)
    return table


def _wait_calendar_days(entry: dict) -> int | None:
    days = entry["wait_days_max"]
    if days is None:
        return None
    return math.ceil(days * 7 / 5) if entry["wait_in_working_days"] else days


def _parse_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "")[:10])
    except ValueError:
        return None


def visa_answer(country_code: str | None, country_name: str | None = None,
                travel_date: str | None = None, today: date | None = None) -> dict | None:
    """Return the Indian-passport answer for a trip, or None when the country is not covered.

    Without a travel date, or with one that has passed, today's rule applies.
    """
    code = (country_code or country_code_for(country_name) or "").upper()
    if code == "IN":
        return {"status": "domestic"}
    rules = load_visa_table().get(code)
    if not rules:
        return None
    today = today or date.today()
    departure = _parse_date(travel_date)
    if departure and departure < today:
        departure = None
    on = (departure or today).isoformat()
    entry = next((rule for rule in rules if (rule["effective_from"] or "") <= on
                  and on <= (rule["effective_to"] or "9999-12-31")), None)
    if not entry:
        return None
    upcoming = next((rule for rule in rules if (rule["effective_from"] or "") > on), None)

    stale = today - date.fromisoformat(entry["checked_at"]) > timedelta(days=CHECK_AGAIN_AFTER_DAYS)
    wait = _wait_calendar_days(entry)
    days_left = (departure - today).days if departure else None
    return {
        **entry,
        "applies_on": on,
        "check_again": stale or entry["sources_disagree"],
        "check_again_reason": "older_than_90_days" if stale
            else "sources_disagree" if entry["sources_disagree"] else None,
        "too_late_to_apply": bool(wait and days_left is not None and days_left < wait),
        "days_until_departure": days_left,
        "next_change": {"effective_from": upcoming["effective_from"], "status": upcoming["status"]}
            if upcoming else None,
    }
