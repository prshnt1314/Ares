#!/usr/bin/env python3
"""Import an Overpass JSON export. No network requests are made by this script."""
import argparse, json, sqlite3, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from ares.enrichment import normalize_overpass,persist_attractions
p=argparse.ArgumentParser(); p.add_argument('--db',required=True); p.add_argument('--input',required=True); p.add_argument('--destination-id',required=True); a=p.parse_args()
payload=json.loads(Path(a.input).read_text(encoding='utf-8'))
items=normalize_overpass(payload,a.destination_id)
with sqlite3.connect(a.db) as c:
 c.execute('PRAGMA foreign_keys=ON'); n=persist_attractions(c,items)
print(json.dumps({'normalized':len(items),'upserted':n,'destination_id':a.destination_id},indent=2))
