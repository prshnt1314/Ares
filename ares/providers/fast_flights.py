"""Google Flights live-search adapter built on the fast-flights package.

This provider is deliberately opt-in and on-demand. It does not replace the
Travelpayouts cached-fare ingestion path.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Callable


class FastFlightsProviderError(RuntimeError):
    """A live Google Flights lookup failed or returned unusable data."""


class RobotCheckError(FastFlightsProviderError):
    """Google asked for a robot check. Searching on would only prolong it, so callers stop."""


@dataclass(frozen=True)
class NormalizedFlightSegment:
    departure_airport: str
    arrival_airport: str
    departure_at: str
    arrival_at: str
    duration_minutes: int | None
    aircraft: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "departure_airport": self.departure_airport,
            "arrival_airport": self.arrival_airport,
            "departure_at": self.departure_at,
            "arrival_at": self.arrival_at,
            "duration_minutes": self.duration_minutes,
            "aircraft": self.aircraft,
        }


@dataclass(frozen=True)
class NormalizedFlightLeg:
    leg_type: str
    leg_order: int
    departure_airport: str
    arrival_airport: str
    departure_at: str
    arrival_at: str
    duration_minutes: int | None
    segments: list[dict[str, Any]]


@dataclass(frozen=True)
class LiveFlightOffer:
    provider_option_key: str
    quoted_total: float | None
    currency: str
    airlines: list[str]
    legs: list[NormalizedFlightLeg]
    stops: int | None
    total_duration_minutes: int | None
    # Google Flights quotes one price for the whole party and, on a round-trip
    # search, for both directions (checked live on BLR-BKK, 31 December 2026).
    quote_scope: str = "round_trip_total"
    price_confidence: str = "unverified"


class LiveFlightResults(list):
    """Priced offers, with counts of the provider results that were left out."""

    def __init__(self, offers=(), skipped_unpriced: int = 0, skipped_unreadable: int = 0):
        super().__init__(offers)
        self.skipped_unpriced = skipped_unpriced
        self.skipped_unreadable = skipped_unreadable


class FastFlightsClient:
    """Thin adapter around fast-flights 3.x, with an injectable library for tests."""

    PROVIDER = "fast_flights"
    PARSER_VERSION = "ares-google-flights-v2"

    def __init__(self, library=None, proxy: str | None = None):
        self._library = library
        self.proxy = proxy if proxy is not None else os.getenv("ARES_FAST_FLIGHTS_PROXY")

    def _lib(self):
        if self._library is None:
            try:
                import fast_flights
            except ImportError as exc:
                raise FastFlightsProviderError(
                    "fast-flights is not installed; install requirements.txt"
                ) from exc
            self._library = fast_flights
        return self._library

    @staticmethod
    def _page_facts(html: str, payload: Any = None) -> str:
        """Describe an unusable page, so a failed search shows why it failed."""
        from selectolax.lexbor import LexborHTMLParser

        title = LexborHTMLParser(html).css_first("title")
        facts = [f'page title "{title.text().strip()[:80]}"' if title else "page without a title",
                 f"{len(html) // 1024} KB"]
        if isinstance(payload, list):
            facts.append(f"{len(payload)} data parts")
        if "unusual traffic" in html:
            facts.append("Google reports unusual traffic from this server")
        if "consent.google.com" in html:
            facts.append("page mentions Google's cookie consent")
        return ", ".join(facts)

    @classmethod
    def _result_groups(cls, html: str) -> list[list]:
        """Return Google's two result lists: its top flights, then the others.

        fast-flights 3.1.0 reads only the second list, which leaves out most
        nonstop flights, and fails on the whole page when one result has no
        price. ARES therefore uses the package to build and send the search and
        reads the returned page itself.
        """
        from selectolax.lexbor import LexborHTMLParser

        page = LexborHTMLParser(html)
        script = page.css_first(r"script.ds\:1")
        if script is None:
            title = page.css_first("title")
            if "unusual traffic" in html or title and "verifying" in title.text().casefold():
                raise RobotCheckError("Google asked for a robot check; wait a few hours before searching again ("
                                      + cls._page_facts(html) + ")")
            raise FastFlightsProviderError(
                "Google returned a page without flight data; " + cls._page_facts(html)
            )
        try:
            data = script.text().split("data:", 1)[1].rsplit(",", 1)[0]
            payload = json.loads(data)
        except (IndexError, ValueError) as exc:
            raise FastFlightsProviderError("Google returned flight data ARES cannot read") from exc
        if not isinstance(payload, list) or len(payload) < 4:
            raise FastFlightsProviderError(
                "Google returned a page without flight results; "
                + cls._page_facts(html, payload)
            )
        return [
            group[0] if isinstance(group, list) and group and isinstance(group[0], list) else []
            for group in (payload[2], payload[3])
        ]

    @staticmethod
    def _price(item: Any) -> float | None:
        """Return the result's price, or None when Google supplied none."""
        try:
            price = item[1][0][1]
        except (IndexError, TypeError):
            return None
        if price is None:
            return None
        if isinstance(price, bool) or not isinstance(price, (int, float)) or price < 0:
            raise FastFlightsProviderError("Google returned an invalid price")
        return float(price)

    @classmethod
    def _raw_segment(cls, raw: Any) -> NormalizedFlightSegment:
        def clock(value):
            # Google omits zero components: [8] is 08:00 and [None, 31] is 00:31.
            padded = [*(value or []), None, None]
            return (padded[0] or 0, padded[1] or 0)

        try:
            return cls._segment(SimpleNamespace(
                from_airport=SimpleNamespace(code=raw[3]),
                to_airport=SimpleNamespace(code=raw[6]),
                departure=SimpleNamespace(date=raw[20], time=clock(raw[8])),
                arrival=SimpleNamespace(date=raw[21], time=clock(raw[10])),
                duration=raw[11], plane_type=raw[17],
            ))
        except (IndexError, TypeError) as exc:
            raise FastFlightsProviderError("Google returned an unreadable flight segment") from exc

    @staticmethod
    def _timestamp(value: Any) -> str:
        date = getattr(value, "date", None)
        clock = getattr(value, "time", None)
        if not isinstance(date, (tuple, list)) or len(date) != 3:
            raise FastFlightsProviderError("fast-flights returned an invalid flight date")
        if not isinstance(clock, (tuple, list)) or len(clock) != 2:
            raise FastFlightsProviderError("fast-flights returned an invalid flight time")
        try:
            # Google returns airport-local wall-clock time without a UTC offset.
            # Keep it naive; timezone conversion belongs to a separate, explicit
            # airport-timezone enrichment step.
            return datetime(
                int(date[0]), int(date[1]), int(date[2]),
                int(clock[0]), int(clock[1]),
            ).isoformat(timespec="minutes")
        except (TypeError, ValueError) as exc:
            raise FastFlightsProviderError("fast-flights returned an invalid flight timestamp") from exc

    @classmethod
    def _segment(cls, segment: Any) -> NormalizedFlightSegment:
        origin = getattr(getattr(segment, "from_airport", None), "code", None)
        destination = getattr(getattr(segment, "to_airport", None), "code", None)
        if not origin or not destination:
            raise FastFlightsProviderError("fast-flights returned a segment without airport codes")
        duration = getattr(segment, "duration", None)
        if duration is not None:
            try:
                duration = int(duration)
            except (TypeError, ValueError) as exc:
                raise FastFlightsProviderError("fast-flights returned an invalid segment duration") from exc
            if duration < 0:
                raise FastFlightsProviderError("fast-flights returned a negative segment duration")
        return NormalizedFlightSegment(
            departure_airport=str(origin).upper(),
            arrival_airport=str(destination).upper(),
            departure_at=cls._timestamp(getattr(segment, "departure", None)),
            arrival_at=cls._timestamp(getattr(segment, "arrival", None)),
            duration_minutes=duration,
            aircraft=getattr(segment, "plane_type", None),
        )

    @staticmethod
    def _group_legs(
        segments: list[NormalizedFlightSegment], origin: str, destination: str
    ) -> list[NormalizedFlightLeg]:
        grouped: dict[str, list[NormalizedFlightSegment]] = {
            "outbound": [], "return": []
        }
        direction = None
        for segment in segments:
            if segment.departure_airport == origin:
                direction = "outbound"
            elif segment.departure_airport == destination:
                direction = "return"
            if direction:
                grouped[direction].append(segment)

        legs = []
        for leg_type in ("outbound", "return"):
            parts = grouped[leg_type]
            if not parts:
                continue
            durations = [part.duration_minutes for part in parts]
            total_duration = (
                sum(durations) if all(value is not None for value in durations) else None
            )
            legs.append(NormalizedFlightLeg(
                leg_type=leg_type,
                leg_order=1,
                departure_airport=parts[0].departure_airport,
                arrival_airport=parts[-1].arrival_airport,
                departure_at=parts[0].departure_at,
                arrival_at=parts[-1].arrival_at,
                duration_minutes=total_duration,
                segments=[part.as_dict() for part in parts],
            ))
        return legs

    def search_round_trip(
        self,
        *,
        origin: str,
        destination: str,
        outbound_date: str,
        return_date: str,
        adults: int,
        children: int,
        infants_in_seat: int = 0,
        infants_on_lap: int = 0,
        currency: str = "INR",
        travel_class: str = "economy",
        max_results: int = 10,
    ) -> LiveFlightResults:
        origin = origin.strip().upper()
        destination = destination.strip().upper()
        if len(origin) != 3 or len(destination) != 3 or origin == destination:
            raise ValueError("origin and destination must be distinct three-letter IATA codes")
        passenger_counts = (adults, children, infants_in_seat, infants_on_lap)
        if any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in passenger_counts):
            raise ValueError("Passenger counts must be non-negative integers")
        if not 1 <= adults <= 9 or adults + children + infants_in_seat + infants_on_lap > 9:
            raise ValueError("fast-flights supports at most 9 total passengers and requires an adult")
        if infants_on_lap > adults:
            raise ValueError("There must be at least one adult per infant travelling on a lap")
        if travel_class not in ("economy", "premium_economy", "business", "first"):
            raise ValueError("Unsupported travel class")
        if not 1 <= max_results <= 20:
            raise ValueError("max_results must be between 1 and 20")
        try:
            out_date = datetime.strptime(outbound_date, "%Y-%m-%d").date()
            in_date = datetime.strptime(return_date, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError("Flight dates must use YYYY-MM-DD") from exc
        if in_date <= out_date:
            raise ValueError("return_date must be after outbound_date")

        lib = self._lib()
        query = lib.create_query(
            flights=[
                lib.FlightQuery(date=outbound_date, from_airport=origin, to_airport=destination),
                lib.FlightQuery(date=return_date, from_airport=destination, to_airport=origin),
            ],
            seat=travel_class.replace("_", "-"),
            trip="round-trip",
            passengers=lib.Passengers(
                adults=adults, children=children,
                infants_in_seat=infants_in_seat, infants_on_lap=infants_on_lap,
            ),
            language="en",
            # Sent in capitals, as in the searches checked against Google on 31 December 2026.
            currency=currency.upper(),
        )
        try:
            groups = self._result_groups(lib.fetch_flights_html(query, proxy=self.proxy))
            offers, seen = [], set()
            unpriced = unreadable = 0
            for item in (item for group in groups for item in group):
                try:
                    price = self._price(item)
                    if price is None:
                        unpriced += 1
                        continue
                    raw_segments = [self._raw_segment(raw) for raw in item[0][2]]
                    if not raw_segments:
                        raise FastFlightsProviderError("Google returned a result without flights")
                    airlines = [str(name) for name in (item[0][1] or [])]
                except (FastFlightsProviderError, IndexError, TypeError):
                    # One damaged result must not hide the readable ones.
                    unreadable += 1
                    continue
                legs = self._group_legs(raw_segments, origin, destination)
                durations = [leg.duration_minutes for leg in legs]
                fingerprint = {
                    "origin": origin, "destination": destination,
                    "price": price, "currency": currency.upper(),
                    "airlines": airlines,
                    "legs": [
                        {"type": leg.leg_type, "segments": leg.segments} for leg in legs
                    ],
                }
                key = hashlib.sha256(
                    json.dumps(fingerprint, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()
                if key in seen:
                    continue
                seen.add(key)
                offers.append(LiveFlightOffer(
                    provider_option_key=key,
                    quoted_total=price,
                    currency=currency.upper(),
                    airlines=airlines,
                    legs=legs,
                    stops=sum(max(0, len(leg.segments) - 1) for leg in legs) if legs else None,
                    total_duration_minutes=(
                        sum(durations) if durations and all(x is not None for x in durations) else None
                    ),
                ))
            if unreadable and not offers:
                raise FastFlightsProviderError("Google returned results, but ARES could not read any of them")
            offers.sort(key=lambda offer: offer.quoted_total)
            return LiveFlightResults(offers[:max_results], unpriced, unreadable)
        except FastFlightsProviderError:
            raise
        except Exception as exc:
            raise FastFlightsProviderError(
                f"Google Flights lookup failed ({type(exc).__name__}): {exc}"
            ) from exc
