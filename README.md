# ARES Data Foundation v1.2.0 — Phase 1 backend foundations

ARES is a personal, indicative travel opportunity discovery application for trips originating from Bengaluru (BLR). It is not a booking engine. Prices and availability are observations, not guarantees. External synchronization is on demand only; there are no scheduled scans.

This release continues the Python/FastAPI + SQLite/Turso-compatible backend foundation and adds the first Phase 1 APIs needed by the frontend.

## What's included

- Existing normalized destination, flight, accommodation, weather, FX, attraction and provenance models.
- SerpApi Google Travel Explore, Google Flights and Google Hotels provider handlers, with Open-Meteo, Frankfurter and optional Overpass enrichment.
- Durable on-demand sync jobs with stage-level progress, retry and partial-failure reporting.
- Editable application settings and household traveller profile APIs.
- Fare-history API with comparable trend groups, freshness labels and explainable flight-fare deal classification.
- Scoped sync requests, selected-destination refresh and SerpApi monthly-usage preflight/confirmation guardrail.
- Provider request usage ledger, including instrumented successful and failed calls.
- Existing share-code read endpoints and protected sync endpoints.

## Quick start — local SQLite

Python 3.10+ is recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -c "from ares.database import connect_database, execute_script; c=connect_database('ares.sqlite'); execute_script(c, open('schema.sql').read()); c.commit(); c.close()"
export ARES_DB_PATH=ares.sqlite
export ARES_SYNC_USERNAME=admin
export ARES_SYNC_PASSWORD='use-a-long-random-secret'
uvicorn ares.api.app:app --host 127.0.0.1 --port 8000
```

For Turso, install `requirements-turso.txt`, set `ARES_DATABASE_URL=libsql://...` and `TURSO_AUTH_TOKEN`. The API applies idempotent schema definitions at startup. Keep credentials in the deployment secret store.

## Main API additions

See `API_DESIGN_V12.md` for request/response details.

- `GET/PUT /api/settings`
- `GET/PUT /api/traveller-profile`
- `GET /api/trips/{trip_id}/fare-history`
- `GET /api/trips/{trip_id}/deals`
- `GET /api/trips/{trip_id}/sync-estimate`
- `POST /api/trips/{trip_id}/sync` with optional stage scopes
- `GET /api/usage/providers` (sync/admin credentials required)
- `GET /api/sync-status` (sync/admin credentials required)

Supported sync scopes: `destination_discovery`, `flights`, `stays`, `attractions`, `scoring`.

## Environment variables

See `.env.example`. Important values:

- `SERPAPI_KEY` enables destination, flight and hotel provider stages.
- `ARES_SYNC_USERNAME` and `ARES_SYNC_PASSWORD` enable the existing HTTP Basic sync gate.
- `SERPAPI_MONTHLY_LIMIT` configures the local usage guardrail (default 250; verify your actual account quota and terms).
- `ARES_DATABASE_URL` and `TURSO_AUTH_TOKEN` select remote Turso/libSQL; otherwise use `ARES_DB_PATH` for local SQLite.
- `ARES_OVERPASS_ENABLED=true` opts into Overpass enrichment; set a descriptive user agent.

## Tests

```bash
python -m compileall -q ares scripts tests
python -m unittest discover -s tests -v
```

## Important Phase 1 limitations

- Deal labels currently evaluate flight fares only. Full-trip cost and budget qualification, baggage, journey friction and visa checks are Phase 2.
- `trip_cost_status=not_calculated` is returned explicitly; do not interpret flight fare as all-in trip cost.
- Historical deal classification requires at least five comparable stored observation dates. Limited samples are labelled `limited_history_signal`; insufficient samples are `insufficient_history`.
- Fare comparisons filter on route, travel month, currency, approximate duration, party size, quote scope and stops. They are indicative and should not be treated as guaranteed availability.
- Provider usage is based on instrumented calls and may undercount any path not yet instrumented. The monthly limit is a guardrail, not a guarantee of provider terms.
- HTTP Basic remains an interim sync credential gate. The PRD's Argon2id-backed administrator session, secure cookie flow and referral-code viewer sessions are still pending.
- The in-process sync executor remains intended for a single API worker/instance. Move to a shared worker/queue before horizontal scaling.
- Live Turso and production provider credentials have not been verified in this build. No live provider calls or API credits are used by the automated tests.

## Roadmap

This release advances Phase 1 backend foundations. The next planned deliverable is the responsive Next.js/TypeScript frontend, starting with Discover, Fare History and Settings, then Phase 2 total-trip-cost and deal intelligence.
