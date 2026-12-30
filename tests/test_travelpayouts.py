import json
import unittest
from unittest.mock import patch

from ares.providers.travelpayouts import TravelpayoutsClient, TravelpayoutsError
from scripts.refresh_cached_fares import select_destinations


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
    def test_refresh_selection_includes_every_destination(self):
        destinations = [
            {"id": str(i), "country_name": "India" if i < 9 else "Japan"}
            for i in range(18)
        ]
        selected = select_destinations(destinations)
        self.assertEqual([d["id"] for d in selected], [str(i) for i in range(18)])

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
