import unittest

from ares.journey import assess_usable_time


class JourneyAssessmentTests(unittest.TestCase):
    def test_complete_window_includes_elapsed_and_connection_burden(self):
        result = assess_usable_time([
            {"leg_type":"outbound","leg_order":1,"departure_at":"2027-04-12T08:00:00+05:30",
             "arrival_at":"2027-04-12T16:00:00+07:00","duration_minutes":330},
            {"leg_type":"outbound","leg_order":2,"departure_at":"2027-04-12T18:00:00+07:00",
             "arrival_at":"2027-04-12T22:00:00+08:00","duration_minutes":180},
            {"leg_type":"return","leg_order":1,"departure_at":"2027-04-18T15:00:00+07:00",
             "arrival_at":"2027-04-18T20:00:00+05:30","duration_minutes":300}
        ], "2027-04-12", "2027-04-18")
        self.assertEqual(result["journey_time_status"], "complete")
        self.assertEqual(result["known_total_journey_minutes"], 810)
        self.assertEqual(result["outbound_elapsed_minutes"], 690)
        self.assertEqual(result["outbound_connection_minutes"], 180)
        self.assertEqual(result["return_elapsed_minutes"], 390)
        self.assertEqual(result["return_connection_minutes"], 90)
        self.assertEqual(result["usable_destination_window_hours"], 138.0)
        self.assertEqual(result["usable_destination_window_days"], 5.75)

    def test_naive_local_timestamps_are_not_converted(self):
        result = assess_usable_time([
            {"leg_type":"outbound","departure_at":"2027-04-12 08:00",
             "arrival_at":"2027-04-12 16:00","duration_minutes":300},
            {"leg_type":"return","departure_at":"2027-04-18 15:00",
             "arrival_at":"2027-04-18 20:00","duration_minutes":280}
        ])
        self.assertEqual(result["journey_time_status"], "partial")
        self.assertIsNone(result["usable_destination_window_hours"])
        self.assertIsNone(result["outbound_elapsed_minutes"])
        self.assertEqual(result["timezone_evidence"], "missing_or_naive")

    def test_missing_return_leg_stays_partial_and_warns(self):
        result = assess_usable_time([
            {"leg_type":"outbound","duration_minutes":300}
        ])
        self.assertEqual(result["journey_time_status"], "partial")
        self.assertEqual(result["outbound_journey_minutes"], 300)
        self.assertIsNone(result["return_journey_minutes"])
        self.assertIsNone(result["usable_destination_window_hours"])
        self.assertEqual(result["warnings"][0]["code"], "return_leg_missing")

    def test_missing_duration_on_any_leg_does_not_understate_journey(self):
        result = assess_usable_time([
            {"leg_type":"outbound","leg_order":1,"departure_at":"2027-04-12T08:00:00+05:30",
             "arrival_at":"2027-04-12T12:00:00+05:30","duration_minutes":180},
            {"leg_type":"outbound","leg_order":2,"departure_at":"2027-04-12T14:00:00+05:30",
             "arrival_at":"2027-04-12T18:00:00+05:30","duration_minutes":None},
        ])
        self.assertIsNone(result["outbound_journey_minutes"])
        self.assertEqual(result["outbound_elapsed_minutes"], 600)
        self.assertIsNone(result["outbound_connection_minutes"])

    def test_no_legs_is_unknown(self):
        result = assess_usable_time([])
        self.assertEqual(result["journey_time_status"], "unknown")
        self.assertIsNone(result["known_total_journey_minutes"])

    def test_late_night_timestamps_are_flagged_without_timezone_conversion(self):
        result = assess_usable_time([
            {"leg_type":"outbound","leg_order":1,
             "departure_at":"2027-04-12T23:45:00+05:30",
             "arrival_at":"2027-04-13T04:15:00+07:00","duration_minutes":240},
            {"leg_type":"return","leg_order":1,
             "departure_at":"2027-04-18T14:00:00+07:00",
             "arrival_at":"2027-04-18T19:00:00+05:30","duration_minutes":270}
        ])
        self.assertTrue(result["late_night_events"])
        self.assertIn("late_night_schedule", [x["code"] for x in result["warnings"]])

    def test_negative_connection_time_is_withheld(self):
        result = assess_usable_time([
            {"leg_type":"outbound","leg_order":1,
             "departure_at":"2027-04-12T08:00:00+05:30",
             "arrival_at":"2027-04-12T10:00:00+05:30","duration_minutes":180},
        ])
        self.assertIsNone(result["outbound_connection_minutes"])
        self.assertIn("duration_inconsistent", [x["code"] for x in result["warnings"]])


if __name__ == "__main__":
    unittest.main()
