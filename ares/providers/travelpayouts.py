"""Travelpayouts Aviasales Data API client (cached observations only)."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

API_URL = "https://api.travelpayouts.com/aviasales/v3/get_latest_prices"


@dataclass
class CachedFareResponse:
    rows: list[dict[str, Any]]
    elapsed_seconds: float
    raw_payload: dict[str, Any]


class TravelpayoutsError(RuntimeError):
    pass


class TravelpayoutsClient:
    """Fetches only Aviasales' cached Data API results; never performs live searches."""

    def __init__(self, token: str | None = None, timeout: int = 30, opener=None,
                 base_url: str = API_URL):
        self.token = (token if token is not None else os.getenv("TRAVELPAYOUTS_TOKEN", "")).strip()
        self.timeout = max(5, min(int(timeout), 90))
        self.opener = opener or urllib.request.urlopen
        self.base_url = base_url

    def latest_prices(self, origin: str, destination: str, *, currency: str = "inr",
                      market: str = "in", trip_duration: int = 7,
                      trip_class: int = 0, limit: int = 1000) -> CachedFareResponse:
        if not self.token:
            raise TravelpayoutsError("TRAVELPAYOUTS_TOKEN is not configured")
        origin = origin.strip().upper()
        destination = destination.strip().upper()
        if not (2 <= len(origin) <= 3 and 2 <= len(destination) <= 3):
            raise ValueError("origin and destination must be IATA city/airport codes")
        if trip_duration < 1 or trip_duration > 30:
            raise ValueError("trip_duration must be between 1 and 30 days")
        if trip_class not in (0, 1, 2):
            raise ValueError("trip_class must be 0 (economy), 1 (business), or 2 (first)")
        params = {
            "origin": origin, "destination": destination, "period_type": "year",
            "one_way": "false", "sorting": "price", "trip_class": trip_class,
            "trip_duration": trip_duration, "currency": currency.lower(),
            "market": market.lower(), "show_to_affiliates": "true",
            "limit": min(max(int(limit), 1), 1000), "page": 1,
        }
        url = self.base_url + "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={
            "X-Access-Token": self.token,
            "Accept": "application/json",
            "User-Agent": "ARES-Destination-Intelligence/1.0",
        })
        started = time.monotonic()
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status = int(response.status)
                body = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise TravelpayoutsError(f"Travelpayouts HTTP {exc.code}: {detail[:500]}") from exc
        except Exception as exc:
            raise TravelpayoutsError(f"Travelpayouts request failed: {type(exc).__name__}: {exc}") from exc
        if status != 200:
            raise TravelpayoutsError(f"Travelpayouts HTTP {status}")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise TravelpayoutsError("Travelpayouts returned non-JSON data") from exc
        if not isinstance(payload, dict):
            raise TravelpayoutsError("Travelpayouts response must be a JSON object")
        if payload.get("success") is False or payload.get("error"):
            raise TravelpayoutsError(str(payload.get("error") or "Travelpayouts reported an unsuccessful response"))
        rows = payload.get("data") or []
        if isinstance(rows, dict):
            rows = rows.get("prices") or rows.get("tickets") or []
        if not isinstance(rows, list):
            raise TravelpayoutsError("Travelpayouts data field is not a list")
        return CachedFareResponse(
            rows=[row for row in rows if isinstance(row, dict)],
            elapsed_seconds=time.monotonic() - started,
            raw_payload=payload,
        )
