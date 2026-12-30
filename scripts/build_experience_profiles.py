#!/usr/bin/env python3
import argparse, json, sqlite3, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ares.experience import enrich_attraction_experiences,persist_destination_profiles
p=argparse.ArgumentParser(description='Classify mapped attractions and build destination experience profiles')
p.add_argument('--db',required=True); a=p.parse_args()
c=sqlite3.connect(a.db); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON')
# Apply the v0.7 column migration safely to existing v0.6 databases.
cols={r[1] for r in c.execute('PRAGMA table_info(attraction)')}
if 'experience_json' not in cols: c.execute("ALTER TABLE attraction ADD COLUMN experience_json TEXT NOT NULL DEFAULT '{}'")
c.executescript(Path(__file__).resolve().parents[1].joinpath('schema.sql').read_text())
classified=enrich_attraction_experiences(c); profiles=persist_destination_profiles(c); c.commit()
print(json.dumps({**classified,'destination_profiles_built':profiles},indent=2)); c.close()
