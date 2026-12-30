# ARES — Project Checkpoint

**Checkpoint date:** 30 December 2026  
**Approved product baseline:** Personal Travel Fare Radar PRD v0.3 (29 December 2026)  
**Verified master baseline before this work:** `77904820b32e894e573f5f5d99478617fe234ca7` (PR #11 merge)  
**Current implementation branch:** `feature/phase1-fare-radar-mvp`  
**Current branch head at checkpoint:** `27e39516a079ebdb3596449ab2ae1a6267917526`.
**Pull request:** [#12 — feat: complete Phase 1 Fare Radar MVP](https://github.com/prshnt1314/ares/pull/12) (open; user review/merge pending).

## 1. Product and architecture

ARES is a personal, single-household travel discovery and fare-intelligence app.

- Home airport: BLR; display currency: INR.
- Household baseline for the Phase 0 test trip: 2 adults and 2 children (ages 8 and 2).
- Backend: Python/FastAPI, intended for Render.
- Primary database: Turso/libSQL; SQLite for local/reference development.
- Frontend: Next.js + TypeScript, intended for Cloudflare through OpenNext.
- Optional object storage: Cloudflare R2.
- External sync is on demand only. No scheduled fare scans.
- ARES is not a booking, payment or ticketing product.

## 2. Phase status — corrected against PRD v0.3

| Phase | Status | Notes |
|---|---|---|
| Phase 0 — data feasibility | **Completed 29 Dec 2026** | Provider behaviour, return-token flight flow, weather and FX tested. Hotel extraction/occupancy limitations remain documented follow-ups only. |
| Phase 1 — Fare Radar MVP | **Implementation complete; PR #12 open for review** | F1, F2, F3, basic F4, F17 and F18 are implemented with a Next.js frontend. Backend CI and Cloudflare frontend build pass. Live provider/Turso/staging validation remains a release gate. |
| Phase 2 — True Cost and Deal Intelligence | Partially implemented ahead of sequence | Initial F4–F7 components exist; full acceptance is not claimed. |
| Phase 3 — Personal Travel Intelligence | Not started | F8/F16. |
| Phase 4 — Trip Planning | Not started | F9/F10. |
| Phase 5 — Enrichment | Not started | F11–F15. |

Do not reopen Phase 0 because hotel extraction is inconsistent. Phase 0 completed with these caveats:

- Earlier live-flight provider validation covered 4/4 test routes; these live-search integrations have since been retired.
- Passenger comparison was tested.
- Open-Meteo historical weather was tested for four destinations; it is historical weather, not a 2027 forecast.
- Frankfurter reference FX was tested; historical date may shift to the prior business day.
- Hotel extraction was inconsistent (Goa 10/20, Jaipur 3/20, Bangkok 7/20, Kuala Lumpur 17/20); occupancy validation and extraction improvements remain follow-up work.
- Return-token `price` is the full round-trip fare; it must not be added to outbound price.

## 3. Merged implementation history

- v0.1–v0.8: data foundation, normalization, persistence, identity, enrichment, scoring and API.
- v0.9: durable on-demand sync orchestration.
- v1.0: Turso/libSQL support (not live-verified).
- v1.1: Earlier travel-search adapters; current active sources are cached Travelpayouts fares, Open-Meteo, Frankfurter and optional Overpass.
- v1.2: settings, household profile, fare history, deal assessment, scoped sync, quota preflight, sync status, append-only fare snapshots and migrations.
- PR #3: backend CI and cleanup.
- PR #4: initial partial F4 trip-cost estimates.
- PR #5/#6: F5 baggage and journey-friction evidence.
- PR #7: F6 usable vacation time API.
- PR #8: F7 passport-specific visa evidence.
- PR #9: budget-aware deal qualification.
- PR #10: cost-evidence freshness.
- PR #11: F5 journey evidence API. Merged to master at `77904820b32e894e573f5f5d99478617fe234ca7`.

## 4. Phase 1 branch work

### F1 — settings and household profile

- Existing GET/PUT settings and traveller-profile APIs retained.
- Private settings/profile reads and writes now require administrator authentication.
- Frontend form covers home airport, passport nationality, domestic/international budgets, duration ranges, preferred months, date flexibility, nonstop preference, hotel tier, default cabin class, general preferences, household composition, child ages, rooms and occupancy. Flight sync applies the configured cabin class.

### F2 — on-demand discovery and selected refresh

- Existing destination discovery and selected-destination flight/stay refresh handlers retained.
- Frontend can create/load a trip, run destination discovery separately, then select candidate destinations for scoped flight/stay refresh on the trip's date window.
- Provider progress is surfaced for destination, flight and hotel stages.
- Empty discovery/flight/hotel results and unmapped destination airport codes are surfaced as warnings, not fabricated prices.
- Phase 0 hotel extraction limitations remain explicit.

### F3 — append-only fare history

- Fixed missing `adults` and `children` columns in the fare-history query.
- Trend groups now separate destination and route, travel month, trip duration, party size, cabin class, quote scope, stops and currency. Deal-history comparisons also require matching cabin class.
- Percentiles use the lowest fare per distinct observation date; raw snapshot count and distinct-date count are both exposed.
- Added regression coverage for multiple same-day snapshots.

### F17 — sync control and status

- Existing durable scoped jobs, retries, task states, sync history and global status retained.
- Added persisted `sync_job.progress_message`; `ensure_job_schema` adds the field to existing databases and canonical `schema.sql` includes it.
- Progress callbacks now persist human-readable stage messages; sync-job and history APIs expose the message.
- Provider empty-result/mapping warnings are included in final sync outcomes.
- Frontend polls job state, shows percentage, current stage, progress message, task statuses and recent sync history.

### F18 — deal explanation and freshness

- Existing deal classification, budget qualification and freshness logic retained as separate signals.
- Deal API now exposes provider, source observation ID, fetch timestamp, quote scope, provider price-confidence marker and comparable observation-date count in an evidence object.
- Frontend shows explanation text, provider/source observation ID, fetch timestamp, freshness state, comparable date count and the initial partial flight-plus-stay estimate.
- Stale data remains visible and is not represented as live availability.

### Security and sharing

- Added Argon2id administrator password verification via `ARES_ADMIN_PASSWORD_HASH`.
- Added short-lived HTTP-only administrator session cookie, logout and a five-failed-attempts-per-15-minute per-IP in-memory limiter.
- Protected sync, provider usage, settings/profile, cost-estimate creation and share-code creation endpoints.
- Added CORS allow-list and configurable secure/SameSite cookie settings.
- Legacy Basic authentication remains only as a migration fallback when old environment variables are configured.
- Added read-only share view with latest fare, currency and fetch timestamp; frontend supports referral-code entry and share-code creation.
- Admin sessions and login throttling are in process memory. Keep one API instance/worker until a shared session store and distributed rate limiter are implemented.

## 5. Frontend

New `frontend/` Next.js app includes:
- Discover: destination cards, fare amounts, deal classification, explanation and freshness.
- Selected-destination refresh.
- Fare history: comparable trends by route/month/duration/party.
- Settings and household profile.
- Administrator login and logout.
- Sync progress, task outcomes and recent job history.
- Read-only referral-code view.

Cloudflare OpenNext config and frontend build workflow added. Local browser testing and production deployment have not yet been performed.

## 6. Validation and release gates

- GitHub Actions backend workflow runs compileall and unittest on Python 3.11 and 3.12.
- New tests cover fare-history route/date-level grouping, sync progress persistence and Argon2id admin-session lifecycle.
- New frontend workflow runs the OpenNext Cloudflare build.
- Backend CI run `52713485338`: compile and 74 unit tests passed on Python 3.11 and 3.12.
- Frontend CI run `52713453023`: Next.js 16.5.3 / OpenNext Cloudflare worker build passed.
- `npm audit` reports four moderate findings in the OpenNext build-tool dependency tree and no high/critical findings after the Next.js update; do not apply its suggested major downgrade without evaluating the impact.
- No live cached-fare coverage, live Turso verification, Cloudflare deployment or production browser E2E test has been performed by this branch.
- Verify Turso migration 007 and schema compatibility before production.
- Keep one backend worker/instance because sync executor and admin sessions are in process memory.
- Use exact CORS origins and HTTPS Secure cookies. A custom same-site frontend/API domain is preferable; cross-site cookies may be blocked by browser privacy controls.

## 7. Remaining work before declaring Phase 1 complete

1. Verify latest CI for this branch and fix all failures.
2. Confirm API and frontend builds work together; perform browser-level smoke tests against a disposable backend.
3. Verify live provider response handling with controlled quota and no unapproved paid calls.
4. Verify Turso schema/migration 007 and transaction behaviour in a real test database.
5. Configure deployment secrets, exact CORS origin, Argon2id admin hash and cookie settings.
6. Deploy to staging and validate create trip → scan → selected refresh → fare history → sync status → share-code flow.
7. Record live validation and deployment evidence before marking Phase 1 complete.

## 8. Next roadmap

- Phase 2: complete F4–F7 true-cost and deal intelligence, including return-leg ingestion and transparent cost assumptions.
- Phase 3: F8 watchlist/alerts and F16 feedback/memory.
- Phase 4: F9 long-weekend finder and F10 itinerary builder.
- Phase 5: F11 season score, F12 forex/cash, F13 reality check, F14 actual vs estimate and F15 trending destinations.

## 9. Product guardrails

- No scheduled fare monitoring.
- No booking, payment, ticket issuance or reservation.
- Never silently convert unknown cost, baggage, occupancy, visa or journey data to zero/confirmed.
- Distinguish personal historical deals, market deals and budget opportunities; confidence is separate from desirability.
- Show provider/source, fetch time, assumptions and stale/unverified status.
- Treat all provider prices as indicative observations, not guaranteed availability.

## 10. Repository workflow

- Repository: https://github.com/prshnt1314/ares
- Default integration branch: `master`.
- Continue feature branch + pull request. Do not push directly to master.
- User reviews and merges manually.
- Update this checkpoint as implementation and validation progress.
