import json
import unittest
from ares.normalizers.core import normalize_flights, normalize_hotels, normalize_weather, normalize_fx

class NormalizerTests(unittest.TestCase):
    def test_flight_round_trip_quote_not_duplicated(self):
        payload = {
            "search_parameters":{"currency":"INR"},
            "best_flights":[{"price":122612,"type":"Round trip","total_duration":235,
                "flights":[{"departure_airport":{"id":"BLR","time":"2027-04-12 10:00"},
                            "arrival_airport":{"id":"BKK","time":"2027-04-12 15:00"},
                            "duration":300,"airline":"Thai"}]}]}
        result = normalize_flights(payload,"fs1","obs1")
        self.assertEqual(result["itineraries"][0]["quoted_total"],122612)
        self.assertEqual(result["itineraries"][0]["quote_scope"],"provider_round_trip_label")
        self.assertEqual(result["legs"][0]["leg_type"],"outbound")

    def test_hotel_unknown_occupancy_not_assumed(self):
        payload={"search_parameters":{"adults":2,"children":2,"children_ages":"8,2",
            "check_in_date":"2027-04-12","check_out_date":"2027-04-18","currency":"INR"},
            "properties":[{"name":"Test Stay","property_token":"abc",
                "total_rate":{"display_price":"₹20,000","extracted_display_price":20000},
                "prices":[{"source":"Example"}]}]}
        result=normalize_hotels(payload,"trip1","dest1","party1","obs1")
        self.assertEqual(result["offers"][0]["occupancy_status"],"provider_unspecified")
        self.assertEqual(result["offers"][0]["price_state"],"occupancy_unverified")

    def test_weather_daily_arrays(self):
        payload={"daily":{"time":["2023-04-12"],"temperature_2m_mean":[28.5],
            "temperature_2m_min":[24.8],"temperature_2m_max":[31.6],"precipitation_sum":[0]}}
        rows=normalize_weather(payload,"dest1","obs1")
        self.assertEqual(rows[0]["mean_temp_c"],28.5)

    def test_fx_rates(self):
        rows=normalize_fx({"base":"INR","date":"2026-12-29","rates":{"THB":0.36}},"obs1")
        self.assertEqual(rows[0]["quote_currency"],"THB")
        self.assertEqual(rows[0]["rate"],0.36)

if __name__ == "__main__":
    unittest.main()
