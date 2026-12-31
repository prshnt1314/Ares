import json
import unittest
from unittest.mock import patch

from ares.providers.travelpayouts import TravelpayoutsClient, TravelpayoutsError
from ares.destination_catalog import load_destination_catalog
from scripts.refresh_cached_fares import normalize_cached_fare_row, select_destinations


class FakeResponse:
    status = 200
    def __init__(self, payload):
        self.payload = payload
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self):
        return json.dumps(self.payload).encode()


class TravelpayoutsClientTests(unittest.TestCase):
    def test_refresh_selection_uses_fixed_top_50_in_catalogue_order(self):
        destinations = [
            {"id": item["name"], "canonical_name": item["name"]}
            for item in reversed(load_destination_catalog())
        ]
        selected = select_destinations(destinations)
        self.assertEqual(len(selected), len(load_destination_catalog()))
        self.assertEqual(selected[0]["canonical_name"], load_destination_catalog()[0]["name"])
        self.assertEqual(selected[-1]["canonical_name"], load_destination_catalog()[-1]["name"])

    def test_normalizes_provider_field_variants(self):
        normalized, reason = normalize_cached_fare_row({
            "departure_date": "2027-04-12T09:00:00+05:30",
            "return_departure_at": "2027-04-19T10:00:00+05:30",
            "price": "4200",
            "created_at": "2026-12-30T10:00:00Z",
            "transfers": "1",
            "airline_name": "Example Air",
            "actual": "true",
            "currency": "inr",
        }, currency="inr", trip_class=0, retrieved_at="2026-12-30T10:05:00+00:00")
        self.assertIsNone(reason)
        self.assertEqual(normalized["depart_date"], "2027-04-12")
        self.assertEqual(normalized["return_date"], "2027-04-19")
        self.assertEqual(normalized["price"], 4200.0)
        self.assertEqual(normalized["stops"], 1)
        self.assertEqual(normalized["provider_agent"], "Example Air")
        self.assertEqual(normalized["actual"], 1)

    def test_rejects_rows_without_required_observation_metadata(self):
        normalized, reason = normalize_cached_fare_row(
            {"value": 4200, "depart_date": "2027-04-12"},
            currency="inr", trip_class=0, retrieved_at="2026-12-30T10:05:00+00:00")
        self.assertIsNone(normalized)
        self.assertEqual(reason, "missing_or_invalid_found_at")

    def test_cached_latest_prices_request_and_rows(self):
        captured = {}
        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["token"] = request.get_header("X-access-token")
            return FakeResponse({"success": True, "data": [{"origin": "BLR", "destination": "GOI", "value": 4200}]})
        client = TravelpayoutsClient(token="test-token", opener=opener)
        result = client.latest_prices("blr", "goi")
        self.assertEqual(captured["token"], "test-token")
        self.assertIn("trip_duration=7", captured["url"])
        self.assertIn("market=in", captured["url"])
        self.assertEqual(result.rows[0]["value"], 4200)

    def test_missing_token_fails_closed(self):
        with patch.dict("os.environ", {"TRAVELPAYOUTS_TOKEN": ""}):
            with self.assertRaisesRegex(TravelpayoutsError, "TRAVELPAYOUTS_TOKEN"):
                TravelpayoutsClient().latest_prices("BLR", "GOI")

    def test_provider_error_fails(self):
        client = TravelpayoutsClient(token="x", opener=lambda *a, **k: FakeResponse({"success": False, "error": "denied"}))
        with self.assertRaisesRegex(TravelpayoutsError, "denied"):
            client.latest_prices("BLR", "GOI")

    def test_rejects_invalid_airport_code(self):
        client = TravelpayoutsClient(token="x")
        with self.assertRaises(ValueError):
            client.latest_prices("BANGALORE", "GOI")


if __name__ == "__main__":
    unittest.main()
