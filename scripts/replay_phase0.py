import argparse,json,sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ares.ingestion import replay
p=argparse.ArgumentParser(description="Replay ARES Phase 0 Stage 1/2 ZIPs into local SQLite")
p.add_argument("--stage1",required=True); p.add_argument("--stage2",required=True)
p.add_argument("--db",default="ares_phase0.sqlite"); p.add_argument("--raw-dir",default="ares_raw")
a=p.parse_args(); print(json.dumps(replay(a.stage1,a.stage2,a.db,a.raw_dir),indent=2))
