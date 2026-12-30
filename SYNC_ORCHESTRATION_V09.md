# ARES v0.9 — On-demand sync orchestration

## Delivered

- `POST /api/trips/{trip_id}/sync` queues a durable job and returns HTTP 202.
- `GET /api/sync-jobs/{job_id}` returns job progress and per-stage status.
- `GET /api/trips/{trip_id}/sync-jobs` lists recent sync attempts.
- HTTP Basic authentication protects sync initiation and all sync-job status endpoints.
- Credentials are read from `ARES_SYNC_USERNAME` and `ARES_SYNC_PASSWORD`; no defaults are shipped. Sync is disabled (HTTP 503) until both are set.
- Password comparisons use constant-time comparisons.
- One active job per trip; duplicate active requests return HTTP 409.
- Five explicit stages: destination discovery, flights, stays, attractions and scoring.
- Handler retry with bounded attempts; failed and skipped stages remain visible.
- SQLite persists job/task state. Queued jobs are replayed on process restart; tasks interrupted while running are marked failed with an explanatory message.
- Built-in scoring refresh handler. Provider stages are injected handlers and are marked `skipped` when not configured.

## Job states

Job: `queued`, `running`, `completed`, `completed_with_warnings`, `completed_with_errors`, `failed`.

Task: `pending`, `running`, `retrying`, `completed`, `skipped`, `failed`.

`completed_with_warnings` means at least one stage was skipped because its provider adapter was not configured. It must not be presented as a full data refresh.

## Configure

```bash
export ARES_DB_PATH=ares.sqlite
export ARES_SYNC_USERNAME='choose-a-sync-user'
export ARES_SYNC_PASSWORD='use-a-long-random-secret'
export ARES_SYNC_WORKERS=1
```

Never commit credentials or expose them in frontend source code. The browser should request credentials when the user chooses Sync and send them over HTTPS using the `Authorization: Basic ...` header. Do not persist the password in local storage. A short-lived in-memory session is preferable.

Run:

```bash
python -m unittest discover -s tests -v
python -m ares.api
```

## Provider handler contract

`create_app(db_path, sync_handlers={...})` accepts stage handlers. Each handler has signature:

```python
handler(database_path: str, trip_id: str, progress_callback: Callable) -> dict
```

Supported keys: `destination_discovery`, `flights`, `stays`, `attractions`, `scoring`.

The scoring handler is built in. External provider adapters are intentionally not faked: if an adapter is absent, its stage is skipped with reason `provider_or_stage_handler_not_configured`. The current release uses the curated ARES catalogue and cached fare ingestion; live flight and hotel searches are not part of the sync workflow.

## Deployment boundaries / production hardening

- SQLite is the local reference store. The job tables are included in `schema.sql`; Turso/libSQL persistence still needs a compatible repository/queue adapter.
- The in-process thread pool is appropriate for local development or a single Render web instance. Run one API worker/instance for this release. Multiple processes do not share an executor and can race on queued work; production horizontal scaling should move dispatch to a durable external queue (e.g. Redis-backed worker) before adding replicas.
- A restart marks an interrupted running task failed; it does not resume a provider request mid-call. A user can initiate a fresh sync after the failed job is terminal.
- HTTPS is mandatory in production because HTTP Basic credentials are only encoded, not encrypted.
- Add edge-level rate limiting, secret rotation, and audit retention policy before public launch.
- Provider-specific throttling belongs inside each provider adapter. The Overpass adapter already enforces conservative request pacing and cache policy.
- No automatic scheduled sync is implemented. Jobs run only after an authenticated user action.
