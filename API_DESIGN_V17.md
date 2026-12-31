# ARES API Design v1.9.0 — Phase 1 Fare Radar MVP

## Scope

This document records the API surface and security/progress changes delivered on the Phase 1 feature branch. The approved PRD v0.3 remains authoritative.

## Administrator session

- `POST /api/admin/session`: verifies username and an Argon2id password hash configured through `ARES_ADMIN_USERNAME` and `ARES_ADMIN_PASSWORD_HASH`; returns a short-lived session and sets an HTTP-only cookie.
- `GET /api/admin/session`: reports whether the current cookie maps to a live in-process session.
- `DELETE /api/admin/session`: revokes the in-process session and clears the cookie.
- Session TTL is configurable through `ARES_ADMIN_SESSION_TTL_SECONDS` (default 1800 seconds; bounded to 5 minutes–12 hours).
- Failed logins are limited to five attempts per client IP per 15 minutes. This limiter and session store are in process memory.
- Cookie controls: `ARES_COOKIE_SECURE`, `ARES_COOKIE_SAMESITE`; production should use Secure cookies and exact CORS origins.
- CORS origins are configured through comma-separated `ARES_CORS_ORIGINS`.
- Legacy Basic auth remains as a migration fallback only when `ARES_SYNC_USERNAME` and `ARES_SYNC_PASSWORD` are configured. New deployments should use the Argon2id session.
- Private settings, traveller profile, cost-estimate creation, share-code creation and sync/provider-usage endpoints require administrator authentication. Referral-code resolution remains read-only.

## Fare history

`GET /api/trips/{trip_id}/fare-history` returns observations and trend groups. Trend groups now separate destination/route, travel month, duration, party composition, cabin, quote scope, stops and currency. Deal-history comparisons also keep cabin class comparable. The SQL explicitly selects adults and children, fixing the previous missing-column defect.

Trend statistics use the lowest quote per distinct observation date. Responses distinguish:
- `sample_count` / `snapshot_count`: raw quote snapshots;
- `distinct_observation_dates`: unique dates on which fares were observed;
- `comparable_sample_count`: date-level observations used for percentiles.

Repeated same-day retrievals no longer inflate percentile samples. The historical rows remain append-only.

## Deal evidence

`GET /api/trips/{trip_id}/deals` includes the provider, source observation ID, fetch timestamp, quote scope, provider price-confidence marker and comparable observation-date count in an `evidence` object. Airfare classification, trip-budget qualification and cost-evidence freshness remain distinct signals.

## Sync progress and outcomes

- `POST /api/trips/{trip_id}/sync`: starts a scoped on-demand sync and returns a job ID.
- `GET /api/sync-jobs/{job_id}`: returns durable job/task state, stage-level progress percentage, human-readable `progress_message`, warnings and failures.
- `GET /api/trips/{trip_id}/sync-jobs`: lists latest sync jobs, including progress messages.
- `GET /api/sync-status`: global/current sync status, last successful sync and latest failure.

The progress message is persisted in `sync_job.progress_message`; `ensure_job_schema` adds the column to existing databases when the sync manager initializes a job. The canonical `schema.sql` includes the field. Provider handlers report destination/flight/hotel progress. Empty provider results and destination/airport mapping gaps are surfaced as warnings; they are not converted into prices.

## Read-only share view

`GET /api/share/{code}` returns the shared trip and destination list with the latest observed fare, currency and fetch timestamp where available. It is read-only and does not expose administrator settings or credentials.

## Frontend

The Next.js app under `frontend/` provides trip create/load, Discover, selected-destination refresh, basic partial flight-plus-stay cost estimate creation/display, Fare History, Settings and household profile editing, administrator session login, sync progress/history, and referral-code read-only viewing. It is configured for OpenNext on Cloudflare.

## Operational caveats

- Session state and login rate limits are in process memory. Run one API instance/worker; a shared session store and distributed rate limiter are needed before horizontal scaling.
- Cross-origin cookies require exact CORS origins and browser-compatible cookie settings. A custom same-site domain for frontend/API is recommended.
- Provider integrations and Turso have not been live-verified in this change. Automated tests must remain mocked and must not spend provider credits.
- No production deployment is included.


## Global BLR destination snapshot (v1.10 direction)

GET /api/discover?limit=500&offset=0&sort=price is the primary trip-independent discovery read model.

- Origin is fixed to BLR for Phase 1; clients cannot override it.
- Returns the global destination catalogue, including destinations with no qualifying fare observation.
- For each destination, returns the lowest positive cached fare observed from BLR, the departure/return dates attached to that observation, provider, observation count and latest import timestamp.
- Supports sort=price|name|freshness and pagination.
- Response summary includes destination counts and the latest fare import timestamp.
- A missing fare remains null and is explicitly not interpreted as flight unavailability.
- Prices are cached observations, not live quotes or guaranteed availability. The lowest observed fare remains tied to its recorded departure/return dates.

The global endpoint does not accept or require a trip ID. Existing trip-linked APIs remain temporarily for the legacy planning experience and are not part of the new Discover entry point.


## Global fare refresh jobs (v1.12 direction)

- `POST /api/global-fare-refresh` queues an administrator-authenticated BLR refresh. It does not create or require a trip.
- `GET /api/global-fare-refresh/{job_id}` returns persisted status, progress, summary and any error.
- `GET /api/global-fare-refresh/latest` returns the most recently requested global refresh.
- Only one global fare refresh may be queued or running in a process at a time. A second request receives HTTP 409 and the active job ID in `X-Active-Fare-Refresh-Job`.
- The refresh manager stores its lifecycle in `global_fare_refresh_job`, which intentionally has no foreign key to `trip_search`.
- Refresh uses the cached Travelpayouts/Aviasales Data API only; it does not perform live flight searches. Provider token is required.
- Interrupted queued/running jobs are marked failed on process startup; they are not silently reported as completed.


## Global fare coverage ledger (v1.13)

The global refresh reads the complete destination master and tracks route request outcomes in `fare_route_coverage`. The coverage key is provider + origin + destination airport + request signature. Request signature captures currency, market, trip duration, cabin class and the yearly round-trip request shape.

Statuses:
- `success_with_rows`: successful provider response containing cached fare rows.
- `success_empty`: successful response with zero cached rows.
- `failed`: provider request failed.

Default retry windows are 24 hours for successful responses with rows, 6 hours for successful empty responses, and 30 minutes for failures. Fresh coverage is skipped, reducing duplicate provider requests while allowing empty and failed routes to be retried sooner. Coverage records are not fare observations and do not imply a flight is available or unavailable. No missing date is fabricated and no daily matrix is inferred from this ledger.


Shared gateway routes are stored once in `cached_fare_observation` and associated with all applicable destination records through `cached_fare_destination_map`; `/api/discover` resolves the mapping rather than duplicating the provider observation.


## Date-level fare calendar read model

`GET /api/destinations/{destination_id}/fare-calendar` returns a bounded date grid for one destination using cached BLR fare observations. Optional parameters are `from_date`, `to_date`, `trip_duration`, `trip_class` and `currency`; the default window is 91 calendar days beginning today, and the maximum range is 366 inclusive days.

Each calendar day is explicitly `observed` when at least one qualifying cached fare observation exists, otherwise `unobserved`. Observed days include the lowest stored price for the selected currency/class/duration, its associated return date and carrier/stops metadata, observation count, provider-found timestamp and latest local retrieval timestamp. Route-level coverage metadata is returned separately.

An `unobserved` day is not evidence that the provider checked that departure date, that no flights operate, or that a fare is unavailable. The current provider endpoint returns cached market observations over a yearly query shape, not a guaranteed exhaustive date-by-date inventory. The calendar therefore renders only actual observations and leaves all other dates unknown; it does not interpolate or synthesize prices.
