# ARES API v0.9 — sync endpoints

## Start a sync

`POST /api/trips/{trip_id}/sync` (HTTP 202; HTTP Basic required)

```http
Authorization: Basic <base64(username:password)>
```

Response:

```json
{
  "job_id": "sync_<id>",
  "trip_id": "trip_<id>",
  "status": "queued",
  "status_url": "/api/sync-jobs/sync_<id>"
}
```

An active sync for the same trip returns 409. Unknown trips return 404. If sync credentials are not configured, the endpoint returns 503 and sync remains disabled.

## Poll progress

`GET /api/sync-jobs/{job_id}` (HTTP Basic required)

Returns `status`, `progress_percent`, `current_stage`, timestamps, task attempts, stage results, and errors. Poll approximately every 2–5 seconds; do not poll continuously at high frequency.

`GET /api/trips/{trip_id}/sync-jobs?limit=10` returns recent job summaries (HTTP Basic required).

## Stage ordering

1. `destination_discovery`
2. `flights`
3. `stays`
4. `attractions`
5. `scoring`

The orchestration manager runs one stage at a time per job. Provider-specific adapters are passed to `create_app(..., sync_handlers={...})`. The default scoring handler is wired. Unconfigured stages are explicitly skipped. A job with skipped stages ends in `completed_with_warnings`, not `completed`.
