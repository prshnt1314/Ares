import re, tempfile, unittest
from pathlib import Path
from ares.repositories.sqlite_repository import SQLiteRepository
from ares.storage.raw_store import LocalRawStore
ROOT=Path(__file__).resolve().parents[1]
class RepositoryTests(unittest.TestCase):
 def test_schema_and_weather_upsert(self):
  with tempfile.TemporaryDirectory() as td:
   r=SQLiteRepository(Path(td)/"x.db",ROOT/"schema.sql")
   row={"id":"w1","destination_id":"d1","observation_date":"2023-04-12","data_type":"historical","mean_temp_c":28.,"min_temp_c":24.,"max_temp_c":31.,"precipitation_mm":0.,"provider":"Open-Meteo","retrieved_at":"2026-12-29","source_observation_id":None}
   with r.transaction() as c:
    c.execute("INSERT INTO destination(id,canonical_name,created_at,updated_at) VALUES('d1','Goa','x','x')")
    r.upsert_weather(c,row)
   with r.transaction() as c:r.upsert_weather(c,row)
   self.assertEqual(r.counts()["weather_observation"],1)
 def test_local_raw_store(self):
  with tempfile.TemporaryDirectory() as td:
   s=LocalRawStore(td); a=s.put_json("stage/a.json",{"a":1}); b=s.put_json("stage/a.json",{"a":1})
   self.assertEqual(a["sha256"],b["sha256"]); self.assertTrue(Path(a["uri"]).exists())

 def test_search_destination_upsert_filters_normalizer_metadata_for_strict_driver(self):
  class StrictConnection:
   def execute(self, sql, params):
    expected=set(re.findall(r":([A-Za-z_][A-Za-z0-9_]*)",sql))
    self.asserted = expected
    if set(params) != expected:
     raise AssertionError(f"parameter mismatch: expected {sorted(expected)}, got {sorted(params)}")
  conn=StrictConnection()
  row={key:key for key in (
   "id","trip_search_id","destination_id","discovery_source","provider_destination_id",
   "discovered_start_date","discovered_end_date","discovery_rank","source_observation_id",
   "canonical_name","country_name","latitude","longitude","image_url","airport_code")}
  r=object.__new__(SQLiteRepository)
  r.upsert_search_destination(conn,row)
  self.assertEqual(len(conn.asserted),9)

 def test_offer_upsert_filters_provider_metadata_for_strict_driver(self):
  class StrictConnection:
   def execute(self, sql, params):
    expected=set(re.findall(r":([A-Za-z_][A-Za-z0-9_]*)",sql))
    self.asserted=expected
    if set(params) != expected:
     raise AssertionError(f"parameter mismatch: expected {sorted(expected)}, got {sorted(params)}")
  conn=StrictConnection()
  keys=("id","property_id","trip_search_id","party_id","check_in","check_out","adults","children",
        "child_ages_json","total_price","nightly_price","currency","tax_status","occupancy_status",
        "price_state","cancellation_status","provider_offer_name","source_observation_id","retrieved_at")
  row={key:key for key in keys}
  row.update({"provider_property_key":"provider-id","property_name":"Hotel name"})
  r=object.__new__(SQLiteRepository)
  r.upsert_offer(conn,row)
  self.assertEqual(len(conn.asserted),19)

if __name__=="__main__":unittest.main()
