import unittest
from datetime import date

from ares.destination_catalog import load_destination_catalog
from ares.visa_table import _validate, load_visa_table, visa_answer

TODAY = date(2026, 12, 31)


class VisaTableTests(unittest.TestCase):
    def test_every_international_destination_has_an_answer(self):
        for item in load_destination_catalog():
            answer = visa_answer(item["country_code"], today=TODAY)
            self.assertIsNotNone(answer, item["name"])
            self.assertEqual(answer["status"] == "domestic", item["segment"] == "domestic", item["name"])

    def test_the_rule_on_the_travel_date_applies(self):
        before = visa_answer("MY", travel_date="2026-12-31", today=TODAY)
        after = visa_answer("MY", travel_date="2027-04-12", today=TODAY)
        self.assertEqual(before["status"], "visa_free")
        self.assertEqual(before["next_change"], {"effective_from": "2027-01-01", "status": "evisa"})
        self.assertEqual(after["status"], "evisa")
        self.assertIsNone(after["next_change"])

    def test_a_past_travel_date_uses_todays_rule(self):
        answer = visa_answer("MY", travel_date="2026-10-01", today=date(2027, 1, 5))
        self.assertEqual(answer["status"], "evisa")
        self.assertFalse(answer["too_late_to_apply"])

    def test_warns_when_the_trip_starts_before_the_visa_could_arrive(self):
        # Vietnam takes up to 5 working days, which is 7 calendar days.
        self.assertTrue(visa_answer("VN", travel_date="2027-01-06", today=TODAY)["too_late_to_apply"])
        self.assertFalse(visa_answer("VN", travel_date="2027-01-07", today=TODAY)["too_late_to_apply"])
        self.assertTrue(visa_answer("US", travel_date="2027-04-12", today=TODAY)["too_late_to_apply"])

    def test_asks_to_check_again_when_old_or_disputed(self):
        self.assertFalse(visa_answer("TH", today=date(2027, 3, 31))["check_again"])
        self.assertEqual(visa_answer("TH", today=date(2027, 4, 1))["check_again_reason"], "older_than_90_days")
        self.assertEqual(visa_answer("QA", today=TODAY)["check_again_reason"], "sources_disagree")

    def test_unknown_countries_stay_unknown(self):
        self.assertIsNone(visa_answer("ZZ", today=TODAY))
        self.assertIsNone(visa_answer(None, "Atlantis", today=TODAY))
        self.assertEqual(visa_answer(None, "Thailand", today=TODAY)["country_code"], "TH")

    def test_overlapping_rules_are_rejected(self):
        rule = load_visa_table()["TH"][0]
        with self.assertRaisesRegex(ValueError, "overlapping"):
            _validate([rule, {**rule, "effective_from": "2027-01-01"}])
