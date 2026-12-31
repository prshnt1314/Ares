import unittest
from types import SimpleNamespace

from ares.providers.fast_flights import FastFlightsClient, FastFlightsProviderError


def airport(code):
    return SimpleNamespace(code=code, name=code)


def timestamp(year, month, day, hour, minute):
    return SimpleNamespace(date=(year, month, day), time=(hour, minute))


def segment(origin, destination, dep, arr, duration):
    return SimpleNamespace(
        from_airport=airport(origin), to_airport=airport(destination),
        departure=timestamp(*dep), arrival=timestamp(*arr),
        duration=duration, plane_type="Airbus A350",
    )


class FakeLibrary:
    FlightQuery = lambda self, **kwargs: SimpleNamespace(**kwargs)
    Passengers = lambda self, **kwargs: SimpleNamespace(**kwargs)

    def __init__(self, results):
        self.results = results
        self.query_args = None
        self.proxy_used = None

    def create_query(self, **kwargs):
        self.query_args = kwargs
        return kwargs

    def get_flights(self, query, proxy=None):
        self.proxy_used = proxy
        return self.results


class FastFlightsProviderTests(unittest.TestCase):
    def test_round_trip_query_normalizes_both_directions_and_connections(self):
        result = SimpleNamespace(
            price=32500,
            airlines=["Qatar Airways"],
            flights=[
                segment("BLR", "DOH", (2027, 4, 12, 3, 0), (2027, 4, 12, 5, 30), 240),
                segment("DOH", "BKK", (2027, 4, 12, 7, 0), (2027, 4, 12, 16, 0), 360),
                segment("BKK", "DOH", (2027, 4, 18, 20, 0), (2027, 4, 18, 23, 0), 300),
                segment("DOH", "BLR", (2027, 4, 19, 1, 0), (2027, 4, 19, 6, 0), 210),
            ],
        )
        library = FakeLibrary([result])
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
        self.assertEqual(library.query_args["trip"], "round-trip")
        self.assertEqual(len(library.query_args["flights"]), 2)
        self.assertEqual(library.query_args["flights"][0].date, "2027-04-12")
        self.assertEqual(library.query_args["flights"][1].date, "2027-04-18")
        self.assertEqual(library.query_args["seat"], "premium-economy")
        self.assertEqual(library.query_args["passengers"].adults, 2)
        self.assertEqual(library.query_args["passengers"].children, 1)
        self.assertEqual(library.proxy_used, "http://proxy.invalid")

    def test_missing_return_segments_are_not_fabricated(self):
        result = SimpleNamespace(
            price=12000, airlines=["Example Air"],
            flights=[segment("BLR", "BKK", (2027, 4, 12, 8, 0), (2027, 4, 12, 12, 0), 240)],
        )
        offer = FastFlightsClient(library=FakeLibrary([result])).search_round_trip(
            origin="BLR", destination="BKK", outbound_date="2027-04-12",
            return_date="2027-04-18", adults=1, children=0,
        )[0]
        self.assertEqual([leg.leg_type for leg in offer.legs], ["outbound"])

    def test_limits_invalid_passenger_count_and_dates(self):
        client = FastFlightsClient(library=FakeLibrary([]))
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
        library = FakeLibrary([])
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
