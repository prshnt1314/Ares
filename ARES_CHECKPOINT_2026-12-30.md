# ARES — Project Checkpoint

**Checkpoint date:** 31 December 2026  
**Product baseline:** Personal Travel Fare Radar PRD v0.3 (29 December 2026)  
**Repository:** https://github.com/prshnt1314/ares  
**Integration branch:** `master`  
**Latest merged change:** PR #37 — frontend-to-backend browser smoke coverage (`a09e3f74ae246dd9e577e53933ccccbcb1678c1b`).

## 1. Product and architecture

ARES is a personal travel discovery and fare-intelligence application, not a booking or payment product.

- Default home airport and global fare-radar origin: BLR; default display currency: INR.
- Backend: FastAPI/Python, intended for Render.
- Primary remote database: Turso Cloud using the official `turso_serverless` driver; SQLite is used for local development and disposable CI fixtures.
- Frontend: Next.js/TypeScript using OpenNext for Cloudflare.
- Fare source: cached Travelpayouts/Aviasales observations. These are not live searches and do not guarantee date-by-date coverage.
- External refresh is administrator-triggered/on demand; no scheduled fare monitoring is claimed.

## 2. Delivery status

| Area | Status | Notes |
|---|---|---|
| Phase 0 — data feasibility | Completed | Provider limitations, including hotel extraction/occupancy, remain documented; do not reopen Phase 0. |
| Phase 1 — Fare Radar MVP | Implementation and automated integration coverage delivered; release gates remain | Discover snapshot, route coverage, date-level fare calendar, admin refresh and frontend/backend browser smoke are merged. |
| Phase 2 — true-cost/deal intelligence | Partially implemented | F4–F7 have evidence-backed components; do not claim all-in trip cost or complete provider coverage. |
| Phases 3–5 | Existing feature work in repository | Feature completeness is separate from production release acceptance. |

The product sequence remains: close Phase 1 release gates first, then proceed to the next PRD phase. Validation already completed for Phase 0 must not be repeated.

## 3. Key merged implementation

- PR #28: sync discovery/attractions fix.
- PR #29: strict Turso named-parameter binding.
- PR #30: global BLR fare radar and destination-first Discover experience.
- PR #32: route-level fare coverage ledger, request signatures, freshness windows and shared gateway mapping.
- PR #33: date-level fare calendar API.
- PR #34: destination fare calendar UI.
- PR #35: request-signature-scoped calendar coverage metadata.
- PR #36: foreign-key enforcement for every Turso connection and opt-in live Turso transaction/FK test.
- PR #37: Playwright frontend-to-backend browser smoke test in frontend CI.

## 4. Fare-data semantics

- The global refresh scans the destination master and requests each unique primary mapped airport route.
- Coverage statuses are `success_with_rows`, `success_empty` and `failed`. Empty is a provider cache miss; failed is a request failure. Neither means no flights.
- Retry windows are request-signature-specific: 24 hours after rows, 6 hours after empty, 30 minutes after failure.
- Cached observations are append-only. Shared gateway observations are mapped to applicable catalogue destinations.
- The calendar displays the lowest qualifying stored fare per departure date. An `unobserved` day is not sold out, unavailable or confirmed as checked.
- Provider `actual` and source/fetch timestamps must remain visible and respected. Never synthesize prices or availability.

## 5. Database schema and migration model

The earlier checkpoint's instruction to “verify migration 007” was inaccurate for the current repository and is superseded here.

- `schema.sql` is the canonical, idempotent schema definition. It includes the current v1.13 fare coverage tables.
- `create_app` executes `schema.sql` on startup for an existing local database or a configured remote database. Selected additive compatibility helpers also handle older table/column shapes.
- `migrations/001` through `006` exist as historical SQL files. The current application startup does **not** run them through a numbered migration runner, and the repository has no migration-version ledger/runner establishing a required `007`.
- Therefore, do not create or apply a speculative `007`. For a production upgrade, first verify the target Turso schema against the canonical schema and the compatibility helpers, using a dedicated disposable database. A future formal migration framework should be a separately designed change with explicit version tracking and tested upgrade ordering.

Live Turso verification is intentionally operator-run. Use a dedicated disposable Turso database, never production, and keep credentials private. The test is documented in README:

```bash
python -m unittest discover -s tests -p 'test_turso_live.py' -v
```

Set `ARES_TURSO_TEST_DATABASE_URL` and `TURSO_AUTH_TOKEN` only in the operator's local environment. The test checks remote foreign-key enforcement and transaction commit/rollback. No credentials or database access are requested from the user.

## 6. Automated validation

- Backend CI runs compile checks and unit tests on Python 3.11 and 3.12.
- Frontend CI installs the frontend and backend test dependencies, seeds a disposable SQLite backend, starts FastAPI and Next.js, runs Playwright Chromium coverage of Discover → observed fare → fare calendar, then builds the Cloudflare worker.
- PR #37 is merged. The post-merge master workflow runs were still in progress at the time of this checkpoint; do not mark them green until GitHub reports success.
- CI uses disposable SQLite for browser integration. It is not a live Turso test, provider test, Cloudflare deployment or production browser validation.
- Provider tests are mocked; no paid provider calls are expected in CI.

## 7. Remaining Phase 1 release gates

1. Confirm post-merge master backend and frontend CI, including the Playwright browser smoke and Cloudflare build.
2. Run the opt-in live Turso test against a dedicated disposable database (operator-run; credentials remain private).
3. Verify live cached-fare response handling with controlled quota and no unapproved paid calls. A missing cached row is not evidence of no flight.
4. Configure production secrets and security settings: explicit Turso mode/URL/token, Travelpayouts token, Argon2id admin hash, exact CORS origin, HTTPS secure cookie and appropriate SameSite policy. Do not place secret values in this checkpoint.
5. Keep one backend worker/instance while sync execution and admin session/rate-limit state remain process-local.
6. Deploy staging and validate the real deployment flow: Discover → global refresh → fare calendar; then the legacy trip flow that remains supported (create trip → scan → selected refresh → fare history → sync status → share-code flow).
7. Record actual staging/live evidence before declaring Phase 1 production-ready.

## 8. Operating guardrails

- No scheduled fare monitoring, booking, payment or ticket issuance.
- Do not represent cached fare observations as live availability or guaranteed prices.
- Do not treat missing calendar dates or empty provider cache responses as no flights.
- Unknown costs, baggage, occupancy, visa or journey evidence must not be converted to zero or confirmed status.
- Keep one backend worker until sync execution and in-memory authentication state are externalized.
- Do not ask the user to share Turso credentials or grant database access; live Turso verification remains user-controlled.

## 9. Repository workflow

- Work in feature branches and open pull requests against `master`.
- Do not push directly to `master`.
- The user reviews and merges PRs manually; never merge on the user's behalf.
