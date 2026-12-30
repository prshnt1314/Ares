import unittest

from ares.budget import qualify_budget


class BudgetQualificationTests(unittest.TestCase):
    def test_within_budget_requires_flight_and_stay(self):
        result = qualify_budget({"cost_status": "flight_and_stay", "estimated_total": 85000}, 100000, "INR")
        self.assertEqual(result["status"], "within_budget")
        self.assertEqual(result["remaining_budget_inr"], 15000)

    def test_over_budget(self):
        result = qualify_budget({"cost_status": "flight_and_stay", "estimated_total": 120000}, 100000, "INR")
        self.assertEqual(result["status"], "over_budget")

    def test_partial_cost_is_unknown(self):
        result = qualify_budget({"cost_status": "flight_only", "estimated_total": 40000}, 100000, "INR")
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "partial_cost_components")

    def test_missing_budget_is_unknown(self):
        result = qualify_budget({"cost_status": "flight_and_stay", "estimated_total": 85000}, None, "INR")
        self.assertEqual(result["reason"], "budget_not_configured")

    def test_non_inr_is_unknown_without_fx(self):
        result = qualify_budget({"cost_status": "flight_and_stay", "estimated_total": 85000}, 100000, "USD")
        self.assertEqual(result["reason"], "currency_conversion_not_supported")

    def test_missing_estimate_is_unknown(self):
        self.assertEqual(qualify_budget(None, 100000, "INR")["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
