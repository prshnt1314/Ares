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

    def test_flight_baggage_and_journey_friction_are_evidence_based(self):
        payload = {"search_parameters":{"currency":"INR"},
            "best_flights":[{"price":50000,"type":"Round trip","flights":[
                {"departure_airport":{"id":"BLR","time":"2027-04-12 08:00"},
                 "arrival_airport":{"id":"DEL","time":"2027-04-12 10:30"},
                 "duration":150,"extensions":["1 carry-on bag included","Checked baggage included"]},
                {"departure_airport":{"id":"DEL","time":"2027-04-12 12:00"},
                 "arrival_airport":{"id":"BKK","time":"2027-04-12 17:00"},
                 "duration":240,"layover":{"duration":90,"name":"New Delhi"}}]}]}
        result = normalize_flights(payload,"fs2","obs2")
        itinerary = result["itineraries"][0]
        self.assertEqual(itinerary["baggage_status"],"provider_reported_included")
        self.assertIn("Checked baggage included",json.loads(itinerary["baggage_evidence_json"]))
        friction = json.loads(itinerary["friction_json"])
        self.assertEqual(friction["stops"],1)
        self.assertEqual(friction["layovers"][0]["duration"],90)
        self.assertEqual(friction["airport_changes"],[])
        self.assertEqual(friction["overnight_connection"],"unknown")

    def test_flight_baggage_defaults_to_unknown_without_evidence(self):
        result = normalize_flights({"best_flights":[{"flights":[
            {"departure_airport":{"id":"BLR"},"arrival_airport":{"id":"DXB"}}]}]},"fs3","obs3")
        self.assertEqual(result["itineraries"][0]["baggage_status"],"unknown")
        self.assertEqual(json.loads(result["itineraries"][0]["baggage_evidence_json"]),[])

    def test_baggage_exclusion_is_not_misread_as_included(self):
        result = normalize_flights({"best_flights":[{"flights":[
            {"extensions":["Checked baggage not included; fee applies"]}]}]},"fs4","obs4")
        self.assertEqual(result["itineraries"][0]["baggage_status"],"provider_reported_extra_or_excluded")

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
