import json,sqlite3,tempfile,unittest
from pathlib import Path
from ares.experience import classify_attraction,enrich_attraction_experiences,build_destination_experience_profile,persist_destination_profiles
ROOT=Path(__file__).resolve().parents[1]
class ExperienceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.NamedTemporaryFile(suffix='.db'); self.c=sqlite3.connect(self.tmp.name); self.c.execute('PRAGMA foreign_keys=ON'); self.c.executescript((ROOT/'schema.sql').read_text())
  self.c.execute("INSERT INTO destination(id,canonical_name,created_at,updated_at) VALUES('d','Test City','now','now')")
 def tearDown(self): self.c.close(); self.tmp.close()
 def test_category_heuristic_and_explicit_environment(self):
  p=classify_attraction('museum_culture',{'indoor':'yes','duration':'2h'})
  self.assertEqual(p['environment'],'indoor'); self.assertEqual(p['estimated_visit_minutes_min'],120); self.assertEqual(p['duration_evidence'],'explicit_provider_tag')
 def test_unknown_family_suitability_stays_unknown(self):
  p=classify_attraction('park_garden',{})
  self.assertIsNone(p['age_suitability']); self.assertFalse(p['family_verified'])
 def test_profile_and_persistence_idempotent(self):
  for i,cat in enumerate(['park_garden','museum_culture','zoo_aquarium']):
   self.c.execute("INSERT INTO attraction(id,provider,provider_id,name,category,experience_json,family_signals_json,tags_json,retrieved_at) VALUES(?,?,?,?,?,'{}','{}','{}','now')",(f'a{i}','test',str(i),cat,cat))
   self.c.execute("INSERT INTO destination_attraction VALUES('d',?,'test',0.8,'now')",(f'a{i}',))
  enrich_attraction_experiences(self.c); p=build_destination_experience_profile(self.c,'d')
  self.assertEqual(p['attraction_count'],3); self.assertGreaterEqual(p['experience_type_count'],3)
  self.assertEqual(persist_destination_profiles(self.c),1); self.assertEqual(persist_destination_profiles(self.c),1)
  self.assertEqual(self.c.execute('SELECT COUNT(*) FROM destination_experience_profile').fetchone()[0],1)
if __name__=='__main__':unittest.main()
