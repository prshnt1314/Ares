import tempfile,unittest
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
if __name__=="__main__":unittest.main()
