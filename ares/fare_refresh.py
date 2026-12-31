"""Durable, trip-independent orchestration for the global BLR cached-fare refresh."""
from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable

from ares.database import connect_database, execute_script, is_remote_database
from ares.providers.travelpayouts import TravelpayoutsClient
from scripts.refresh_global_fares import refresh_global_fares


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class GlobalFareRefreshManager:
    """Run one durable global fare-cache refresh without requiring a trip record."""

    def __init__(self, db_path: str, client=None, refresh_fn: Callable | None = None):
        self.db_path = str(db_path)
        self.client = client or TravelpayoutsClient()
        self.refresh_fn = refresh_fn or refresh_global_fares
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ares-global-fares")
        self._lock = threading.Lock()
        self._ensure_schema()
        self._recover_interrupted_jobs()

    def _connect(self):
        c = connect_database(self.db_path, timeout=30)
        if not is_remote_database(self.db_path):
            c.execute("PRAGMA foreign_keys=ON")
        return c

    def _ensure_schema(self):
        c = self._connect()
        try:
            execute_script(c, """
                CREATE TABLE IF NOT EXISTS global_fare_refresh_job (
                    id TEXT PRIMARY KEY,
                    origin_airport TEXT NOT NULL DEFAULT 'BLR',
                    status TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    progress_message TEXT,
                    summary_json TEXT NOT NULL DEFAULT '{}',
                    error_message TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_global_fare_refresh_requested
                    ON global_fare_refresh_job(requested_at DESC);
                CREATE TABLE IF NOT EXISTS fare_route_coverage (
                    id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    origin_airport TEXT NOT NULL,
                    destination_airport TEXT NOT NULL,
                    request_signature TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('success_with_rows','success_empty','failed')),
                    attempted_at TEXT NOT NULL,
                    succeeded_at TEXT,
                    provider_row_count INTEGER NOT NULL DEFAULT 0,
                    observations_inserted INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    request_params_json TEXT NOT NULL DEFAULT '{}',
                    UNIQUE(provider,origin_airport,destination_airport,request_signature)
                );
                CREATE INDEX IF NOT EXISTS idx_fare_route_coverage_freshness
                    ON fare_route_coverage(origin_airport,status,attempted_at);
                CREATE TABLE IF NOT EXISTS cached_fare_destination_map (
                    fare_observation_id TEXT NOT NULL REFERENCES cached_fare_observation(id) ON DELETE CASCADE,
                    destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
                    PRIMARY KEY(fare_observation_id,destination_id)
                );
                CREATE INDEX IF NOT EXISTS idx_cached_fare_destination_map_destination
                    ON cached_fare_destination_map(destination_id,fare_observation_id);
            """)
            c.commit()
        finally:
            c.close()

    def _recover_interrupted_jobs(self):
        c = self._connect()
        try:
            now = utcnow()
            c.execute("""UPDATE global_fare_refresh_job
                SET status='failed', finished_at=?, progress_message='Worker restarted',
                    error_message='Refresh interrupted by process restart; start a new refresh.'
                WHERE status IN ('queued','running')""", (now,))
            c.commit()
        finally:
            c.close()

    def enqueue(self) -> str:
        if not getattr(self.client, "token", None):
            raise RuntimeError("TRAVELPAYOUTS_TOKEN is not configured")
        with self._lock:
            c = self._connect()
            try:
                active = c.execute("""SELECT id FROM global_fare_refresh_job
                    WHERE status IN ('queued','running') ORDER BY requested_at DESC LIMIT 1""").fetchone()
                if active:
                    raise RuntimeError("global_fare_refresh_already_active:" + active["id"])
                job_id = "gfr_" + uuid.uuid4().hex[:20]
                c.execute("""INSERT INTO global_fare_refresh_job
                    (id,origin_airport,status,requested_at,progress_message)
                    VALUES(?,'BLR','queued',?,'Waiting for fare refresh worker')""", (job_id, utcnow()))
                c.commit()
            finally:
                c.close()
            self.pool.submit(self._run, job_id)
            return job_id

    def _update(self, job_id: str, **fields):
        allowed = {"status", "started_at", "finished_at", "progress_message", "summary_json", "error_message"}
        if not fields or any(key not in allowed for key in fields):
            raise ValueError("unsupported global fare job field")
        assignments = ",".join(key + "=?" for key in fields)
        c = self._connect()
        try:
            c.execute("UPDATE global_fare_refresh_job SET " + assignments + " WHERE id=?",
                      (*fields.values(), job_id))
            c.commit()
        finally:
            c.close()

    def _run(self, job_id: str):
        self._update(job_id, status="running", started_at=utcnow(),
                     progress_message="Starting global BLR fare refresh")
        def progress(message: str):
            self._update(job_id, progress_message=str(message)[:1000])
        try:
            summary = self.refresh_fn(self.db_path, self.client, origin="BLR", progress=progress)
            status = "completed_with_warnings" if summary.get("errors") or summary.get("destinations_without_airport") else "completed"
            self._update(job_id, status=status, finished_at=utcnow(),
                         progress_message="Global fare refresh finished",
                         summary_json=json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
        except Exception as exc:
            self._update(job_id, status="failed", finished_at=utcnow(),
                         progress_message="Global fare refresh failed",
                         error_message=f"{type(exc).__name__}: {exc}")

    @staticmethod
    def _decode(row):
        if not row:
            return None
        result = dict(row)
        try:
            result["summary"] = json.loads(result.pop("summary_json") or "{}")
        except (TypeError, ValueError):
            result["summary"] = {}
        return result

    def get(self, job_id: str):
        c = self._connect()
        try:
            row = c.execute("SELECT * FROM global_fare_refresh_job WHERE id=?", (job_id,)).fetchone()
            return self._decode(row)
        finally:
            c.close()

    def latest(self):
        c = self._connect()
        try:
            row = c.execute("SELECT * FROM global_fare_refresh_job ORDER BY requested_at DESC LIMIT 1").fetchone()
            return self._decode(row)
        finally:
            c.close()

    def shutdown(self, wait: bool = True):
        self.pool.shutdown(wait=wait, cancel_futures=False)
