import unittest
from datetime import datetime, timezone, timedelta
from ares.scoring import FeatureEvidence, score_destination

class ScoringTests(unittest.TestCase):
    def test_missing_dimensions_are_renormalized(self):
        s=score_destination('d1','Test',{'flight_affordability':FeatureEvidence(80,temporal_class='user_input')},
            now=datetime(2026,1,1,tzinfo=timezone.utc))
        self.assertEqual(s.desirability_score,80.0)
        self.assertAlmostEqual(sum(s.applied_weights.values()),1.0)
        self.assertEqual(s.component_scores['family_fit'],None)

    def test_confidence_is_not_desirability_multiplier(self):
        now=datetime(2026,1,1,tzinfo=timezone.utc)
        fresh=score_destination('d','D',{'flight_affordability':FeatureEvidence(90,now.isoformat(),1,1)},now=now)
        stale=score_destination('d','D',{'flight_affordability':FeatureEvidence(90,'2020-01-01T00:00:00+00:00',.5,.5)},now=now)
        self.assertEqual(fresh.desirability_score,stale.desirability_score)
        self.assertGreater(fresh.evidence_confidence,stale.evidence_confidence)

    def test_weight_validation(self):
        with self.assertRaises(ValueError): score_destination('d','D',{},weights={'x':0})

    def test_clamps_component(self):
        s=score_destination('d','D',{'flight_affordability':FeatureEvidence(140,temporal_class='user_input')})
        self.assertEqual(s.desirability_score,100.0)

if __name__=='__main__': unittest.main()
