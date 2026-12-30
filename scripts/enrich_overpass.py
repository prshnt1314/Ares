#!/usr/bin/env python3
"""Fetch/cache OSM attraction data for ARES destinations, one destination at a time."""
import argparse, json, sqlite3, sys, time, uuid
from datetime import datetime, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from ares.providers.overpass import OverpassClient

def main():
 p=argparse.ArgumentParser(); p.add_argument('--db',required=True); p.add_argument('--destination-id'); p.add_argument('--radius-km',type=float,default=15)
 p.add_argument('--limit',type=int,default=10); p.add_argument('--force',action='store_true'); p.add_argument('--dry-run',action='store_true')
 p.add_argument('--endpoint',default='https://overpass-api.de/api/interpreter'); p.add_argument('--user-agent',default='ARES-Destination-Enrichment/0.6 (replace-with-contact-email)')
 p.add_argument('--pause-seconds',type=float,default=12); args=p.parse_args()
 if not 1 <= args.radius_km <= 50: p.error('--radius-km must be 1..50')
 if args.pause_seconds < 10: p.error('Public Overpass endpoint requires a conservative pause of at least 10 seconds')
 c=sqlite3.connect(args.db); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON')
 sql='SELECT id,canonical_name,latitude,longitude FROM destination WHERE latitude IS NOT NULL AND longitude IS NOT NULL'
 params=[]
 if args.destination_id: sql+=' AND id=?'; params.append(args.destination_id)
 sql+=' ORDER BY canonical_name LIMIT ?'; params.append(args.limit)
 rows=c.execute(sql,params).fetchall()
 if not rows: print('No eligible destinations with coordinates.'); return 0
 print(f'{len(rows)} destinations selected; radius={args.radius_km:g}km; endpoint={args.endpoint}')
 if args.dry_run:
  for r in rows: print(f"{r['id']} | {r['canonical_name']} | {r['latitude']},{r['longitude']}")
  return 0
 client=OverpassClient(endpoint=args.endpoint,user_agent=args.user_agent,min_interval_seconds=args.pause_seconds)
 results=[]
 for r in rows:
  started=datetime.now(timezone.utc).isoformat()
  result=client.fetch_destination(c,r['id'],r['latitude'],r['longitude'],int(args.radius_km*1000),args.force)
  c.execute('INSERT INTO destination_enrichment_run(id,destination_id,provider,started_at,finished_at,status,cache_hit,element_count,attraction_count,payload_sha256,error_message) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
   (str(uuid.uuid4()),r['id'],'openstreetmap_overpass',started,datetime.now(timezone.utc).isoformat(),result.status,int(result.cache_hit),result.element_count,result.attraction_count,result.payload_sha256,result.error))
  c.commit(); results.append(result.__dict__)
  print(json.dumps(result.__dict__,ensure_ascii=False))
 print(json.dumps({'summary':{'selected':len(rows),'success':sum(x['status']=='success' for x in results),'errors':sum(x['status']=='error' for x in results),'cache_hits':sum(x['cache_hit'] for x in results)}},indent=2))
 return 0
if __name__=='__main__': raise SystemExit(main())
