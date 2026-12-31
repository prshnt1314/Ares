import json
import unittest
from types import SimpleNamespace

from ares.providers.fast_flights import FastFlightsClient, FastFlightsProviderError, RobotCheckError


def airport(code):
    return SimpleNamespace(code=code, name=code)


def timestamp(year, month, day, hour, minute):
    return SimpleNamespace(date=(year, month, day), time=(hour, minute))


def raw_segment(origin, destination, dep, arr, duration):
    """One flight in the positional layout Google Flights uses."""
    raw = [None] * 22
    raw[3], raw[6] = origin, destination
    raw[8], raw[10] = list(dep[3:]), list(arr[3:])
    raw[11], raw[17] = duration, "Airbus A350"
    raw[20], raw[21] = list(dep[:3]), list(arr[:3])
    return raw


def result(price, airlines, flights):
    return [["type", airlines, flights], [[None, price]] if price is not None else [[]]]


def page(top=(), other=()):
    payload = [None, None, [list(top)], [list(other)]]
    return ('<script class="ds:1">AF_initDataCallback({key: \'ds:1\', data:'
            + json.dumps(payload) + ', sideChannel: {}});</script>')


def nonstop(price, airline="THAI", hour=8):
    return result(price, [airline], [
        raw_segment("BLR", "BKK", (2027, 4, 12, hour, 0), (2027, 4, 12, hour + 4, 0), 240)])


class FakeLibrary:
    FlightQuery = lambda self, **kwargs: SimpleNamespace(**kwargs)
    Passengers = lambda self, **kwargs: SimpleNamespace(**kwargs)

    def __init__(self, html):
        self.html = html
        self.query_args = None
        self.proxy_used = None

    def create_query(self, **kwargs):
        self.query_args = kwargs
        return kwargs

    def fetch_flights_html(self, query, proxy=None):
        self.proxy_used = proxy
        return self.html


def search(html, **overrides):
    args = dict(origin="BLR", destination="BKK", outbound_date="2027-04-12",
                return_date="2027-04-18", adults=1, children=0)
    return FastFlightsClient(library=FakeLibrary(html)).search_round_trip(**{**args, **overrides})


class FastFlightsProviderTests(unittest.TestCase):
    def test_round_trip_query_normalizes_both_directions_and_connections(self):
        itinerary = result(32500, ["Qatar Airways"], [
                raw_segment("BLR", "DOH", (2027, 4, 12, 3, 0), (2027, 4, 12, 5, 30), 240),
                raw_segment("DOH", "BKK", (2027, 4, 12, 7, 0), (2027, 4, 12, 16, 0), 360),
                raw_segment("BKK", "DOH", (2027, 4, 18, 20, 0), (2027, 4, 18, 23, 0), 300),
                raw_segment("DOH", "BLR", (2027, 4, 19, 1, 0), (2027, 4, 19, 6, 0), 210),
        ])
        library = FakeLibrary(page(other=[itinerary]))
        client = FastFlightsClient(library=library, proxy="http://proxy.invalid")
        offers = client.search_round_trip(
            origin="blr", destination="bkk", outbound_date="2027-04-12",
            return_date="2027-04-18", adults=2, children=1, currency="INR",
            travel_class="premium_economy", max_results=5,
        )

        self.assertEqual(len(offers), 1)
        offer = offers[0]
        self.assertEqual(offer.quoted_total, 32500.0)
        self.assertEqual(offer.currency, "INR")
        self.assertEqual(offer.stops, 2)
        self.assertEqual(offer.total_duration_minutes, 1110)
        self.assertEqual([x.leg_type for x in offer.legs], ["outbound", "return"])
        self.assertEqual(offer.legs[0].departure_airport, "BLR")
        self.assertEqual(offer.legs[0].arrival_airport, "BKK")
        self.assertEqual(offer.legs[0].duration_minutes, 600)
        self.assertEqual(offer.legs[1].departure_airport, "BKK")
        self.assertEqual(offer.legs[1].arrival_airport, "BLR")
        self.assertEqual(offer.legs[1].duration_minutes, 510)
        self.assertEqual(offer.legs[0].departure_at, "2027-04-12T03:00")
        self.assertIsNone(getattr(offer.legs[0], "timezone_offset", None))
        self.assertEqual(library.query_args["currency"], "INR")
        self.assertEqual(library.query_args["trip"], "round-trip")
        self.assertEqual(len(library.query_args["flights"]), 2)
        self.assertEqual(library.query_args["flights"][0].date, "2027-04-12")
        self.assertEqual(library.query_args["flights"][1].date, "2027-04-18")
        self.assertEqual(library.query_args["seat"], "premium-economy")
        self.assertEqual(library.query_args["passengers"].adults, 2)
        self.assertEqual(library.query_args["passengers"].children, 1)
        self.assertEqual(library.proxy_used, "http://proxy.invalid")

    def test_missing_return_segments_are_not_fabricated(self):
        offer = search(page(top=[nonstop(12000)]))[0]
        self.assertEqual([leg.leg_type for leg in offer.legs], ["outbound"])

    def test_both_result_lists_are_read_cheapest_first(self):
        offers = search(page(top=[nonstop(31942, "Air India Express"), nonstop(29946)],
                             other=[nonstop(31447, "Singapore Airlines")]), max_results=2)
        self.assertEqual([x.quoted_total for x in offers], [29946.0, 31447.0])
        self.assertEqual({x.quote_scope for x in offers}, {"round_trip_total"})

    def test_result_without_price_does_not_hide_the_others(self):
        offers = search(page(top=[nonstop(127768)], other=[nonstop(None), nonstop(125788, hour=9)]))
        self.assertEqual([x.quoted_total for x in offers], [125788.0, 127768.0])
        self.assertEqual(offers.skipped_unpriced, 1)

    def test_unreadable_result_is_counted_and_fails_only_when_nothing_is_left(self):
        broken = result(100, ["X"], [["too short"]])
        offers = search(page(top=[broken, nonstop(12000)]))
        self.assertEqual((len(offers), offers.skipped_unreadable), (1, 1))
        with self.assertRaises(FastFlightsProviderError):
            search(page(top=[broken]))

    def test_repeated_result_is_stored_once(self):
        self.assertEqual(len(search(page(top=[nonstop(12000)], other=[nonstop(12000)]))), 1)

    def test_google_times_with_omitted_zeroes(self):
        item = nonstop(12000)
        item[0][2][0][8], item[0][2][0][10] = [None, 31], [8]
        leg = search(page(top=[item]))[0].legs[0]
        self.assertEqual((leg.departure_at, leg.arrival_at), ("2027-04-12T00:31", "2027-04-12T08:00"))

    def test_blocked_pages_are_errors_not_empty_results(self):
        limited = '<script class="ds:1">AF_initDataCallback({data:[[null],[[8]]], sideChannel: {}});</script>'
        for html in ("<html>unusual traffic</html>", limited):
            with self.assertRaises(FastFlightsProviderError):
                search(html)
        for html in ("<title>Sorry</title>unusual traffic", "<title>Verifying...</title>"):
            with self.assertRaisesRegex(RobotCheckError, "robot check.*page title"):
                search(html)
        with self.assertRaisesRegex(FastFlightsProviderError, "without flight data"):
            search("<title>Other</title>")
        with self.assertRaisesRegex(FastFlightsProviderError, r"without flight results; .*\d data parts"):
            search(limited)
        self.assertEqual(list(search(page())), [])

    def test_limits_invalid_passenger_count_and_dates(self):
        client = FastFlightsClient(library=FakeLibrary(page()))
        with self.assertRaises(ValueError):
            client.search_round_trip(
                origin="BLR", destination="BKK", outbound_date="2027-04-12",
                return_date="2027-04-18", adults=9, children=1,
            )
        with self.assertRaises(ValueError):
            client.search_round_trip(
                origin="BLR", destination="BKK", outbound_date="2027-04-18",
                return_date="2027-04-12", adults=1, children=0,
            )

    def test_infant_seat_and_lap_counts_are_passed_to_provider(self):
        library = FakeLibrary(page())
        FastFlightsClient(library=library).search_round_trip(
            origin="BLR", destination="BKK", outbound_date="2027-04-12",
            return_date="2027-04-18", adults=1, children=0,
            infants_in_seat=1, infants_on_lap=0,
        )
        self.assertEqual(library.query_args["passengers"].infants_in_seat, 1)
        self.assertEqual(library.query_args["passengers"].infants_on_lap, 0)
        with self.assertRaises(ValueError):
            FastFlightsClient(library=library).search_round_trip(
                origin="BLR", destination="BKK", outbound_date="2027-04-12",
                return_date="2027-04-18", adults=1, children=0,
                infants_on_lap=2,
            )

    def test_invalid_provider_timestamp_is_rejected(self):
        broken = SimpleNamespace(
            from_airport=airport("BLR"), to_airport=airport("BKK"),
            departure=SimpleNamespace(date=(2027, 2, 30), time=(8, 0)),
            arrival=timestamp(2027, 3, 1, 12, 0), duration=240, plane_type=None,
        )
        with self.assertRaises(FastFlightsProviderError):
            FastFlightsClient._segment(broken)


if __name__ == "__main__":
    unittest.main()
