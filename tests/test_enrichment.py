import json, sqlite3, tempfile, unittest
from pathlib import Path
from ares.enrichment import normalize_overpass,persist_attractions,family_fit_evidence
ROOT=Path(__file__).resolve().parents[1]
class EnrichmentTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.NamedTemporaryFile(suffix='.db'); self.c=sqlite3.connect(self.tmp.name)
  self.c.execute('PRAGMA foreign_keys=ON'); self.c.executescript((ROOT/'schema.sql').read_text())
  self.c.execute("INSERT INTO destination(id,canonical_name,created_at,updated_at) VALUES('d1','Goa','now','now')")
 def tearDown(self): self.c.close(); self.tmp.close()
 def test_normalize_filters_unclassified_and_keeps_unknowns_unknown(self):
  p={'elements':[{'type':'node','id':1,'lat':15.4,'lon':73.8,'tags':{'name':'City Park','leisure':'park','wheelchair':'yes'}},{'type':'node','id':2,'tags':{'name':'Cafe','amenity':'cafe'}},{'type':'way','id':3,'center':{'lat':15.5,'lon':73.9},'tags':{'name':'Museum','tourism':'museum'}}]}
  x=normalize_overpass(p,'d1'); self.assertEqual(len(x),2); self.assertTrue(x[0].family_signals['stroller_access']); self.assertIsNone(x[1].family_signals['stroller_access'])
 def test_persist_idempotent_and_fit_is_explainable(self):
  x=normalize_overpass({'elements':[{'type':'node','id':1,'tags':{'name':'Park','leisure':'park'}},{'type':'node','id':2,'tags':{'name':'Zoo','tourism':'zoo'}}]},'d1')
  self.assertEqual(persist_attractions(self.c,x),2); self.assertEqual(persist_attractions(self.c,x),2)
  f=family_fit_evidence(self.c,'d1'); self.assertEqual(f['attraction_count'],2); self.assertFalse(f['note']=='')
 def test_no_evidence_returns_none(self): self.assertIsNone(family_fit_evidence(self.c,'d1'))
if __name__=='__main__': unittest.main()
