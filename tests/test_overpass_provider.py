import json, sqlite3, tempfile, unittest
from pathlib import Path
from datetime import datetime,timezone
from ares.providers.overpass import build_query,OverpassClient
ROOT=Path(__file__).resolve().parents[1]
class Resp:
 status=200
 def __init__(self,p): self.p=p
 def read(self): return json.dumps(self.p).encode()
 def __enter__(self): return self
 def __exit__(self,*a): pass
class ProviderTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.NamedTemporaryFile(); self.c=sqlite3.connect(self.tmp.name); self.c.row_factory=sqlite3.Row; self.c.execute('PRAGMA foreign_keys=ON'); self.c.executescript((ROOT/'schema.sql').read_text())
  self.c.execute("INSERT INTO destination(id,canonical_name,latitude,longitude,created_at,updated_at) VALUES('d','Test City',12.0,77.0,'now','now')")
 def tearDown(self): self.c.close(); self.tmp.close()
 def test_query_validates_and_contains_attraction_selectors(self):
  q=build_query(12,77,12000); self.assertIn('tourism',q); self.assertIn('around:12000',q)
  with self.assertRaises(ValueError): build_query(120,77)
 def test_fetch_then_cache_hit_and_radius_association(self):
  calls=[]; payload={'elements':[{'type':'node','id':1,'lat':12.001,'lon':77.001,'tags':{'name':'Park','leisure':'park'}},{'type':'node','id':2,'lat':15,'lon':77,'tags':{'name':'Far Park','leisure':'park'}}]}
  def opener(req,timeout): calls.append(1); return Resp(payload)
  now=datetime(2026,1,1,tzinfo=timezone.utc)
  client=OverpassClient(opener=opener,clock=lambda:now,min_interval_seconds=0)
  a=client.fetch_destination(self.c,'d',12,77,15000); self.assertEqual(a.attraction_count,1); self.assertFalse(a.cache_hit)
  b=client.fetch_destination(self.c,'d',12,77,15000); self.assertTrue(b.cache_hit); self.assertEqual(len(calls),1)
  self.assertEqual(self.c.execute('select count(*) from attraction').fetchone()[0],1)
 def test_error_is_returned_and_short_negative_cache_written(self):
  def broken(req,timeout): raise OSError('offline')
  client=OverpassClient(opener=broken,min_interval_seconds=0)
  r=client.fetch_destination(self.c,'d',12,77); self.assertEqual(r.status,'error'); self.assertIn('offline',r.error)
  self.assertEqual(self.c.execute('select count(*) from enrichment_fetch_cache').fetchone()[0],1)
if __name__=='__main__': unittest.main()
