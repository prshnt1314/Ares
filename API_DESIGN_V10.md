# ARES API / Persistence Notes v1.0

The public API contract remains compatible with v0.9. Sync endpoints and job status are unchanged. Database selection is now configuration-driven:

- `ARES_DATABASE_URL` + `TURSO_AUTH_TOKEN`: remote Turso/libSQL using `libsql-py`.
- `ARES_DB_PATH`: local SQLite fallback.

Initialize the schema with `python init_local_db.py` after setting the desired database environment. Do not point an uninitialized production API at a blank Turso database.

Provider modules expose transport clients and return parsed JSON plus HTTP status/elapsed time or payloads (Open-Meteo/Frankfurter). Sync-stage handlers still need to compose those clients with destination resolution, raw-payload storage, observation creation and normalized persistence. That composition is intentionally not represented as complete in v1.0.


## v1.1 provider sync behavior

The five-stage sync workflow now loads default handlers from `ares.sync_handlers`. The former paid-search-backed discovery, flights and stays adapters have been retired. Current discovery uses the curated catalogue; flight fares use cached Travelpayouts observations. The enrichment stage persists Open-Meteo forecast rows and Frankfurter reference rates; Overpass attraction collection is opt-in. Provider errors are included in `summary.provider_warnings` and yield `completed_with_warnings`. A stage with a fatal exception still follows the configured retry policy and may yield `completed_with_errors`. See `CHANGELOG_V11.md`.
