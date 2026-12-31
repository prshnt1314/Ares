"""Durable SQLite-backed on-demand sync job orchestration for ARES.

Provider integrations are injected as handlers. A handler receives (db_path, trip_id,
progress_callback) and returns a JSON-serializable summary. Missing handlers are marked
skipped, never reported as successful. Jobs and task transitions are persisted.
"""
from __future__ import annotations
import json, sqlite3, threading, time, uuid, inspect
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from ares.database import connect_database, execute_script, is_remote_database
from typing import Callable, Any

STAGES = ("destination_discovery", "flights", "attractions", "scoring")
# Accepted only when asked for by name: live searches never run as part of a default sync.
ON_REQUEST_STAGES = ("live_flights", "watchlist")

def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()

def ensure_job_schema(db_path: str) -> None:
    c = connect_database(db_path, timeout=30)
    try:
        if not is_remote_database(db_path): c.execute("PRAGMA foreign_keys=ON")
        execute_script(c, """
        CREATE TABLE IF NOT EXISTS sync_job (
          id TEXT PRIMARY KEY, trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
          status TEXT NOT NULL, requested_at TEXT NOT NULL, scope_json TEXT NOT NULL DEFAULT '[]',
          destination_ids_json TEXT NOT NULL DEFAULT '[]', started_at TEXT, finished_at TEXT,
          current_stage TEXT, progress_percent INTEGER NOT NULL DEFAULT 0, progress_message TEXT,
          attempt INTEGER NOT NULL DEFAULT 1, error_message TEXT, summary_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_sync_job_trip_requested ON sync_job(trip_search_id, requested_at DESC);
        CREATE TABLE IF NOT EXISTS sync_job_task (
          id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES sync_job(id) ON DELETE CASCADE,
          stage TEXT NOT NULL, status TEXT NOT NULL, started_at TEXT, finished_at TEXT,
          attempt INTEGER NOT NULL DEFAULT 0, error_message TEXT, result_json TEXT NOT NULL DEFAULT '{}',
          UNIQUE(job_id, stage)
        );
        CREATE INDEX IF NOT EXISTS idx_sync_task_job ON sync_job_task(job_id);
        """)
        # Additive upgrade for databases created by earlier releases.
        columns = {row["name"] for row in c.execute("PRAGMA table_info(sync_job)").fetchall()}
        for column, definition in (("scope_json", "TEXT NOT NULL DEFAULT '[]'"), ("destination_ids_json", "TEXT NOT NULL DEFAULT '[]'"), ("progress_message", "TEXT")):
            if column not in columns: c.execute(f"ALTER TABLE sync_job ADD COLUMN {column} {definition}")
        c.commit()
    finally:
        c.close()

@contextmanager
def _connect(db_path: str):
    c = connect_database(db_path, timeout=30)
    if not is_remote_database(db_path): c.execute("PRAGMA foreign_keys=ON")
    try:
        yield c
    finally:
        c.close()

class SyncManager:
    def __init__(self, db_path: str, handlers: dict[str, Callable] | None = None,
                 max_workers: int = 1, max_attempts: int = 2, retry_backoff_seconds: float = 0.05):
        self.db_path = str(db_path)
        self.handlers = handlers or {}
        self.max_attempts = max(1, max_attempts)
        self.retry_backoff_seconds = max(0, retry_backoff_seconds)
        self.pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ares-sync")
        self._lock = threading.Lock()
        # A crashed process never reaches shutdown(), so recovery must run at startup.
        if is_remote_database(self.db_path) or Path(self.db_path).exists():
            ensure_job_schema(self.db_path)
            self._recover_interrupted_jobs()

    def shutdown(self, wait: bool = True) -> None:
        """Stop accepting sync work and wait for submitted jobs to finish."""
        self.pool.shutdown(wait=wait, cancel_futures=False)

    def _recover_interrupted_jobs(self):
        # A process restart cannot safely resume a provider call mid-flight.
        # Queued jobs are replayed; running jobs are marked failed for explicit retry.
        with _connect(self.db_path) as c:
            c.execute("UPDATE sync_job_task SET status='failed',finished_at=?,error_message='Worker restarted during task' WHERE status IN ('running','retrying')", (utcnow(),))
            c.execute("UPDATE sync_job SET status='failed',finished_at=?,current_stage=NULL,error_message='Worker restarted; start a new sync to retry' WHERE status='running'", (utcnow(),))
            queued = c.execute("SELECT id,trip_search_id FROM sync_job WHERE status='queued'").fetchall()
            c.commit()
        for row in queued:
            self.pool.submit(self._run, row['id'], row['trip_search_id'])

    def enqueue(self, trip_id: str, scopes: list[str] | None = None, destination_ids: list[str] | None = None) -> str:
        ensure_job_schema(self.db_path)
        selected = tuple(scopes or STAGES)
        if not selected or len(set(selected)) != len(selected) or any(x not in STAGES + ON_REQUEST_STAGES for x in selected):
            raise ValueError("invalid_sync_scope")
        selected_destinations = list(dict.fromkeys(destination_ids or []))
        job_id = "sync_" + uuid.uuid4().hex[:20]
        now = utcnow()
        with self._lock, _connect(self.db_path) as c:
            if not c.execute("SELECT 1 FROM trip_search WHERE id=?", (trip_id,)).fetchone():
                raise KeyError("trip_not_found")
            if selected_destinations:
                placeholders = ",".join("?" for _ in selected_destinations)
                found = c.execute(f"SELECT COUNT(DISTINCT destination_id) FROM search_destination WHERE trip_search_id=? AND destination_id IN ({placeholders})", (trip_id,*selected_destinations)).fetchone()[0]
                if found != len(selected_destinations): raise ValueError("destination_ids must belong to this trip")
            active = c.execute("SELECT id FROM sync_job WHERE trip_search_id=? AND status IN ('queued','running') ORDER BY requested_at DESC LIMIT 1", (trip_id,)).fetchone()
            if active:
                raise RuntimeError("sync_already_active:" + active["id"])
            c.execute("INSERT INTO sync_job(id,trip_search_id,status,requested_at,scope_json,destination_ids_json) VALUES(?,?,?,?,?,?)",
                      (job_id,trip_id,"queued",now,json.dumps(selected),json.dumps(selected_destinations)))
            for stage in selected:
                c.execute("INSERT INTO sync_job_task(id,job_id,stage,status) VALUES(?,?,?,?)", ("task_"+uuid.uuid4().hex[:20],job_id,stage,"pending"))
            c.commit()
        self.pool.submit(self._run, job_id, trip_id)
        return job_id

    def _update_job(self, job_id: str, **fields):
        if not fields: return
        allowed = {"status","started_at","finished_at","current_stage","progress_percent","progress_message","error_message","summary_json"}
        fields = {k:v for k,v in fields.items() if k in allowed}
        with _connect(self.db_path) as c:
            c.execute("UPDATE sync_job SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=?", (*fields.values(),job_id))
            c.commit()

    def _task(self, job_id: str, stage: str, status: str, **fields):
        allowed={"started_at","finished_at","attempt","error_message","result_json"}
        fields={k:v for k,v in fields.items() if k in allowed}
        with _connect(self.db_path) as c:
            c.execute("UPDATE sync_job_task SET status=?," + ",".join(f"{k}=?" for k in fields) + " WHERE job_id=? AND stage=?", (status,*fields.values(),job_id,stage))
            c.commit()

    def _run(self, job_id: str, trip_id: str):
        # Claim the job so a replayed queue entry can never run twice.
        with _connect(self.db_path) as c:
            claimed=c.execute("UPDATE sync_job SET status='running',started_at=?,progress_percent=0 WHERE id=? AND status='queued'",(utcnow(),job_id)).rowcount
            c.commit()
        if not claimed: return
        results={}; failures=[]; provider_warnings=[]
        with _connect(self.db_path) as c:
            selected_stages = [r["stage"] for r in c.execute("SELECT stage FROM sync_job_task WHERE job_id=? ORDER BY rowid", (job_id,)).fetchall()]
            job_config = c.execute("SELECT scope_json,destination_ids_json FROM sync_job WHERE id=?", (job_id,)).fetchone()
        selected_stages = selected_stages or list(STAGES)
        context = {"job_id":job_id,"scopes":_loads(job_config["scope_json"],list(STAGES)) if job_config else list(STAGES),
                   "destination_ids":_loads(job_config["destination_ids_json"],[]) if job_config else []}
        try:
            for idx, stage in enumerate(selected_stages):
                self._update_job(job_id,current_stage=stage,progress_percent=int(idx*100/len(selected_stages)),progress_message=f"Starting {stage.replace('_',' ')}")
                handler=self.handlers.get(stage)
                if handler is None:
                    self._task(job_id,stage,"skipped",finished_at=utcnow(),result_json=json.dumps({"reason":"provider_or_stage_handler_not_configured"}))
                    results[stage]={"status":"skipped","reason":"provider_or_stage_handler_not_configured"}
                    continue
                last_error=None
                for attempt in range(1,self.max_attempts+1):
                    self._task(job_id,stage,"running",started_at=utcnow(),attempt=attempt,error_message=None)
                    try:
                        progress_callback = lambda message: self._update_job(job_id,current_stage=stage,progress_message=str(message)[:500],error_message=None)
                        parameters = inspect.signature(handler).parameters
                        if "context" in parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
                            value=handler(self.db_path,trip_id,progress_callback,context=context)
                        else:
                            value=handler(self.db_path,trip_id,progress_callback)
                        value=value if isinstance(value,dict) else {"result":value}
                        self._task(job_id,stage,"completed",finished_at=utcnow(),attempt=attempt,result_json=json.dumps(value,default=str),error_message=None)
                        results[stage]={"status":"completed",**value}
                        for warning in (value.get("provider_errors") or []) + (value.get("provider_warnings") or []):
                            detail = warning if isinstance(warning, dict) else {"message": str(warning)}
                            provider_warnings.append({"stage":stage,**detail})
                        last_error=None; break
                    except Exception as exc: # bounded retry; failure remains visible
                        last_error=f"{type(exc).__name__}: {exc}"
                        self._task(job_id,stage,"retrying" if attempt<self.max_attempts else "failed",finished_at=utcnow() if attempt==self.max_attempts else None,attempt=attempt,error_message=last_error)
                        if attempt<self.max_attempts: time.sleep(self.retry_backoff_seconds * attempt)
                if last_error:
                    failures.append({"stage":stage,"error":last_error})
                    results[stage]={"status":"failed","error":last_error}
                self._update_job(job_id,progress_percent=int((idx+1)*100/len(selected_stages)),progress_message=f"Finished {stage.replace('_',' ')}")
            skipped=[name for name,value in results.items() if value.get("status")=="skipped"]
            final="completed_with_errors" if failures else ("completed_with_warnings" if skipped or provider_warnings else "completed")
            self._update_job(job_id,status=final,finished_at=utcnow(),current_stage=None,progress_percent=100,progress_message="Sync finished",
                error_message=json.dumps(failures or provider_warnings) if (failures or provider_warnings) else None,
                summary_json=json.dumps({"stages":results,"failures":failures,"provider_warnings":provider_warnings,"skipped_stages":skipped},default=str))
        except Exception as exc:
            self._update_job(job_id,status="failed",finished_at=utcnow(),current_stage=None,error_message=f"{type(exc).__name__}: {exc}",summary_json=json.dumps({"stages":results},default=str))

    def get(self, job_id: str):
        with _connect(self.db_path) as c:
            job=c.execute("SELECT * FROM sync_job WHERE id=?",(job_id,)).fetchone()
            if not job: return None
            out=dict(job); out["summary"]=_loads(out.pop("summary_json"),{})
            out["scopes"]=_loads(out.pop("scope_json", None), list(STAGES))
            out["destination_ids"]=_loads(out.pop("destination_ids_json", None), [])
            tasks=[dict(x) for x in c.execute("SELECT * FROM sync_job_task WHERE job_id=? ORDER BY rowid",(job_id,)).fetchall()]
            for t in tasks: t["result"]=_loads(t.pop("result_json"),{})
            out["tasks"]=tasks
            return out

def _loads(v, fallback):
    try: return json.loads(v) if v else fallback
    except (ValueError,TypeError): return fallback
