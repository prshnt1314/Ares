#!/usr/bin/env python3
import argparse, json, sqlite3, hashlib
from datetime import datetime, timezone
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ares.scoring import build_phase0_scores, to_dict

p=argparse.ArgumentParser(description='Compute explainable ARES Phase 0 destination scores')
p.add_argument('--db', required=True); p.add_argument('--trip-id', default='trip_phase0_demo')
p.add_argument('--output', default='phase0_scores.json')
a=p.parse_args()
scores=build_phase0_scores(a.db,a.trip_id)
now=datetime.now(timezone.utc).isoformat(); version='0.2.0'
con=sqlite3.connect(a.db); con.execute('PRAGMA foreign_keys=ON')
con.executescript(Path(__file__).resolve().parents[1].joinpath('schema.sql').read_text())
for s in scores:
    sid='dsc_'+hashlib.sha256(f'{a.trip_id}|{s.destination_id}|{version}'.encode()).hexdigest()[:20]
    con.execute('''INSERT INTO destination_score VALUES (?,?,?,?,?,?,?,?,?,?,?)
      ON CONFLICT(trip_search_id,destination_id,score_version) DO UPDATE SET
      desirability_score=excluded.desirability_score,evidence_confidence=excluded.evidence_confidence,
      component_scores_json=excluded.component_scores_json,applied_weights_json=excluded.applied_weights_json,
      confidence_breakdown_json=excluded.confidence_breakdown_json,evidence_notes_json=excluded.evidence_notes_json,
      computed_at=excluded.computed_at''', (sid,a.trip_id,s.destination_id,version,s.desirability_score,s.evidence_confidence,
      json.dumps(s.component_scores),json.dumps(s.applied_weights),json.dumps(s.confidence_breakdown),json.dumps(s.evidence_notes),now))
con.commit(); con.close()
Path(a.output).write_text(json.dumps([to_dict(x) for x in scores],indent=2,ensure_ascii=False))
print(json.dumps({'destinations_scored':len(scores),'scored_with_evidence':sum(x.desirability_score is not None for x in scores),
 'output':a.output,'version':version},indent=2))
