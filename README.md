# ARES Personal Travel Fare Radar v1.9.0 — Phase 1 implementation

ARES is a personal, indicative travel opportunity discovery application for trips originating from Bengaluru (BLR). It is not a booking engine. Prices and availability are observations, not guarantees. External synchronization is on demand only; there are no scheduled scans.

This release advances the Python/FastAPI + SQLite/Turso-compatible backend and introduces the first Next.js frontend for the Phase 1 Fare Radar MVP.

## What's included

- Existing normalized destination, flight, accommodation, weather, FX, attraction and provenance models.
- SerpApi Google Travel Explore, Google Flights and Google Hotels provider handlers, with Open-Meteo, Frankfurter and optional Overpass enrichment.
- Durable on-demand sync jobs with persisted human-readable stage progress, retry and partial-failure reporting.
- Editable application settings and household traveller profile APIs.
- Fare-history API with comparable trend groups, freshness labels and explainable flight-fare deal classification.
- Initial F4 trip-cost estimates combining explicitly round-trip flight observations with date-, party- and destination-matched accommodation offers; append-only estimate snapshots.
- Initial F7 passport-specific visa evidence API: source-attributed, append-only assessments with explicit status, nationality, source URL, confidence and freshness; no visa status is inferred when evidence is missing.
- Initial F6 usable-time assessment API: reports known outbound/return journey durations and only calculates the destination stay window when both schedules include explicit UTC offsets; missing or naive schedule data remains partial/unknown.
- Initial F5 flight-friction normalization for provider-reported baggage evidence, layovers and airport changes; unknown baggage remains explicitly unknown.
- Scoped sync requests, selected-destination refresh and SerpApi monthly-usage preflight/confirmation guardrail.
- Provider request usage ledger, including instrumented successful and failed calls.
- Argon2id-backed administrator login with short-lived HTTP-only sessions, protected sync/settings/profile operations, and read-only referral-code resolution.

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

See `API_DESIGN_V15.md` for request/response details.

- `GET /api/trips/{trip_id}/usable-time` (evidence-based journey burden and destination-window assessment)

- `GET/PUT /api/settings`
- `GET/PUT /api/traveller-profile`
- `GET /api/trips/{trip_id}/fare-history`
- `GET /api/trips/{trip_id}/deals`
- `POST /api/trips/{trip_id}/cost-estimates` (calculate and persist a new partial estimate snapshot)
- `GET /api/trips/{trip_id}/cost-estimates` (retrieve latest saved snapshot)
- `GET /api/trips/{trip_id}/sync-estimate`
- `POST /api/trips/{trip_id}/sync` with optional stage scopes
- `GET /api/usage/providers` (sync/admin credentials required)
- `GET /api/sync-status` (sync/admin credentials required)

Supported sync scopes: `destination_discovery`, `flights`, `stays`, `attractions`, `scoring`.

## Environment variables

See `.env.example`. Important values:

- `SERPAPI_KEY` enables destination, flight and hotel provider stages.
- `ARES_ADMIN_USERNAME` and Argon2id `ARES_ADMIN_PASSWORD_HASH` enable the administrator session. Generate a hash with `python -c "from argon2 import PasswordHasher; print(PasswordHasher().hash('your-long-password'))"`. Set `ARES_COOKIE_SECURE=true` in production and `ARES_CORS_ORIGINS` to the exact frontend origin.
- `SERPAPI_MONTHLY_LIMIT` configures the local usage guardrail (default 250; verify your actual account quota and terms).
- `ARES_DATABASE_URL` and `TURSO_AUTH_TOKEN` select remote Turso/libSQL; otherwise use `ARES_DB_PATH` for local SQLite.
- `ARES_OVERPASS_ENABLED=true` opts into Overpass enrichment; set a descriptive user agent.

## Tests

```bash
python -m compileall -q ares scripts tests
python -m unittest discover -s tests -v
```

## Important Phase 1 limitations

- F4 currently estimates only matched flight and accommodation components. It excludes meals, local transport, activities, baggage add-ons, visa, insurance and other trip expenses; all outputs remain explicitly partial and are not all-in budgets.
- Only explicit round-trip flight quote scopes and matching party/date/currency records are eligible. Accommodation must have a high-confidence destination association and matching stay dates/party; occupancy and tax uncertainty are surfaced as warnings.
- Flight-only and stay-only estimates may be returned when the other component is unavailable; unknown quote scope and mismatched occupancy are not silently treated as valid complete costs.
- F5 is an initial evidence-capture layer: baggage is not inferred when provider extensions omit it; layover objects and airport changes are retained only when present in the provider segments. Overnight-connection classification remains unknown until reliable timezone-aware schedule evidence is available.
- Airfare deal classification remains a separate signal from trip-budget qualification. `/deals` now uses the latest saved cost-estimate snapshot matched to each flight itinerary and returns `within_budget`, `over_budget`, or `unknown` with a reason. Qualification requires both flight and accommodation components, a configured domestic/international budget, and INR currency; partial estimates and non-INR records remain unknown. This still excludes ancillary expenses and is not an all-in budget.
- Historical deal classification requires at least five comparable stored observation dates. Limited samples are labelled `limited_history_signal`; insufficient samples are `insufficient_history`.
- Fare comparisons filter on route, travel month, currency, approximate duration, party size, quote scope and stops. They are indicative and should not be treated as guaranteed availability.
- Provider usage is based on instrumented calls and may undercount any path not yet instrumented. The monthly limit is a guardrail, not a guarantee of provider terms.
- Legacy HTTP Basic remains available only when `ARES_SYNC_USERNAME` and `ARES_SYNC_PASSWORD` are configured; new deployments should use the Argon2id session. Admin sessions are held in process memory, so run one API worker/instance until a shared session store is introduced.
- The in-process sync executor remains intended for a single API worker/instance. Move to a shared worker/queue before horizontal scaling.
- Live Turso and production provider credentials have not been verified in this build. No live provider calls or API credits are used by the automated tests.

## Roadmap

Visa evidence is manually/source supplied; no automated government visa-policy feed or live policy verification is included. The 90-day freshness label is an operational review threshold, not proof that a policy remains valid. Next: F4–F7 acceptance refinement, secure admin/viewer sessions, provider/Turso verification, then frontend. The Phase 1 frontend lives in `frontend/`; configure its `NEXT_PUBLIC_ARES_API_URL` and deploy with the OpenNext Cloudflare adapter. Production deployment and live integration verification remain separate release gates.


### Trip-cost evidence freshness

Cost estimates preserve the source observation time for both flight and accommodation. Freshness uses the older component timestamp (default 72 hours, configurable with `ARES_COST_FRESH_HOURS`); missing or timezone-naive source timestamps remain unverified. Creating a new estimate snapshot does not make old provider observations fresh. Existing snapshots need to be regenerated after applying migration 006 to capture source timestamps.
