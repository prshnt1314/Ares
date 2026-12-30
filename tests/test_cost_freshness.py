import unittest
from datetime import datetime, timezone
from ares.cost_freshness import assess_cost_freshness

class CostFreshnessTests(unittest.TestCase):
    def test_both_recent_observations_are_fresh(self):
        now=datetime(2026,12,30,12,tzinfo=timezone.utc)
        result=assess_cost_freshness("2026-12-30T10:00:00Z","2026-12-30T09:00:00+00:00",now)
        self.assertEqual(result["status"],"fresh")
        self.assertEqual(result["flight_age_hours"],2.0)

    def test_oldest_component_controls_freshness(self):
        now=datetime(2026,12,30,12,tzinfo=timezone.utc)
        result=assess_cost_freshness("2026-12-30T10:00:00Z","2026-12-20T09:00:00Z",now)
        self.assertEqual(result["status"],"stale")

    def test_missing_or_naive_timestamp_is_unverified(self):
        now=datetime(2026,12,30,12,tzinfo=timezone.utc)
        result=assess_cost_freshness("2026-12-30T10:00:00Z","2026-12-30T09:00:00",now)
        self.assertEqual(result["status"],"unverified")

if __name__=="__main__": unittest.main()
