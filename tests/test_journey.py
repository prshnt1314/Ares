import unittest

from ares.journey import assess_usable_time


class JourneyAssessmentTests(unittest.TestCase):
    def test_complete_window_requires_explicit_offsets_and_both_legs(self):
        result = assess_usable_time([
            {"leg_type":"outbound","leg_order":1,"departure_at":"2027-04-12T08:00:00+05:30",
             "arrival_at":"2027-04-12T16:00:00+07:00","duration_minutes":330},
            {"leg_type":"return","leg_order":1,"departure_at":"2027-04-18T15:00:00+07:00",
             "arrival_at":"2027-04-18T20:00:00+05:30","duration_minutes":300}
        ], "2027-04-12", "2027-04-18")
        self.assertEqual(result["journey_time_status"], "complete")
        self.assertEqual(result["known_total_journey_minutes"], 630)
        self.assertEqual(result["usable_destination_window_hours"], 143.0)

    def test_naive_local_timestamps_are_not_converted(self):
        result = assess_usable_time([
            {"leg_type":"outbound","departure_at":"2027-04-12 08:00",
             "arrival_at":"2027-04-12 16:00","duration_minutes":300},
            {"leg_type":"return","departure_at":"2027-04-18 15:00",
             "arrival_at":"2027-04-18 20:00","duration_minutes":280}
        ])
        self.assertEqual(result["journey_time_status"], "partial")
        self.assertIsNone(result["usable_destination_window_hours"])
        self.assertEqual(result["timezone_evidence"], "missing_or_naive")

    def test_missing_return_leg_stays_partial(self):
        result = assess_usable_time([
            {"leg_type":"outbound","duration_minutes":300}
        ])
        self.assertEqual(result["journey_time_status"], "partial")
        self.assertEqual(result["outbound_journey_minutes"], 300)
        self.assertIsNone(result["return_journey_minutes"])
        self.assertIsNone(result["usable_destination_window_hours"])

    def test_no_legs_is_unknown(self):
        result = assess_usable_time([])
        self.assertEqual(result["journey_time_status"], "unknown")
        self.assertIsNone(result["known_total_journey_minutes"])


if __name__ == "__main__":
    unittest.main()
