import unittest

from ares.budget import qualify_budget


class BudgetTests(unittest.TestCase):
    def test_shows_what_is_left_before_hotels(self):
        result = qualify_budget(85000, True, 100000, "INR")
        self.assertEqual((result["status"], result["left_inr"]), ("left_before_hotels", 15000))
        self.assertFalse(result["hotels_included"])

    def test_over_budget_even_without_a_fare(self):
        self.assertEqual(qualify_budget(120000, False, 100000, "INR")["over_by_inr"], 20000)

    def test_needs_a_fare_a_budget_and_rupees(self):
        self.assertEqual(qualify_budget(5000, False, 100000, "INR")["status"], "no_fare_yet")
        self.assertEqual(qualify_budget(5000, True, None, "INR")["status"], "budget_not_set")
        self.assertEqual(qualify_budget(5000, True, 100000, "USD")["status"], "currency_not_supported")


if __name__ == "__main__":
    unittest.main()
