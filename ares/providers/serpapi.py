"""Small, bounded SerpApi client for the Google Travel engines used by ARES."""
from __future__ import annotations
import json, os, time, urllib.parse, urllib.request, urllib.error
from dataclasses import dataclass
from typing import Any, Callable

API_URL = "https://serpapi.com/search.json"

@dataclass
class ProviderResponse:
    status_code: int
    payload: dict[str, Any]
    elapsed_seconds: float

class SerpApiError(RuntimeError):
    pass

class SerpApiClient:
    def __init__(self, api_key: str | None = None, timeout: int = 90, opener=None, base_url: str = API_URL):
        self.api_key = (api_key if api_key is not None else os.getenv("SERPAPI_KEY", "")).strip()
        self.timeout = max(5, min(int(timeout), 180))
        self.opener = opener or urllib.request.urlopen
        self.base_url = base_url

    def search(self, params: dict[str, Any]) -> ProviderResponse:
        if not self.api_key:
            raise SerpApiError("SERPAPI_KEY is not configured")
        if params.get("engine") not in {"google_travel_explore", "google_flights", "google_hotels"}:
            raise ValueError("Unsupported SerpApi engine for ARES")
        query = dict(params); query["api_key"] = self.api_key
        url = self.base_url + "?" + urllib.parse.urlencode(query, doseq=True)
        req = urllib.request.Request(url, headers={"User-Agent":"ARES-Destination-Intelligence/1.0", "Accept":"application/json"})
        started = time.monotonic()
        try:
            with self.opener(req, timeout=self.timeout) as response:
                status = int(response.status)
                body = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            status = int(exc.code); body = exc.read().decode("utf-8", errors="replace")
        except Exception as exc:
            raise SerpApiError(f"SerpApi request failed: {type(exc).__name__}: {exc}") from exc
        elapsed = time.monotonic() - started
        try: payload = json.loads(body)
        except json.JSONDecodeError as exc: raise SerpApiError(f"SerpApi returned non-JSON response (HTTP {status})") from exc
        if not isinstance(payload, dict): raise SerpApiError("SerpApi response must be a JSON object")
        provider_error = payload.get("error")
        if status != 200 or provider_error:
            raise SerpApiError(f"SerpApi error (HTTP {status}): {provider_error or 'request failed'}")
        meta = payload.get("search_metadata") or {}
        if meta.get("status") == "Error": raise SerpApiError(str(payload.get("error") or "SerpApi reported Error status"))
        return ProviderResponse(status, payload, elapsed)
