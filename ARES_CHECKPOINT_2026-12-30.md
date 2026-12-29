# ARES — Project Checkpoint

**Checkpoint date:** 30 December 2026  
**Latest packaged baseline:** ARES Data Foundation v1.2.0  
**Approved product baseline:** Personal Travel Fare Radar PRD v0.3 (29 December 2026)

## 1. Current state

ARES is a personal, single-household travel discovery and fare intelligence application.

- **Backend:** Python + FastAPI, intended for Render.
- **Primary database:** Turso/libSQL; SQLite remains the local development/reference option.
- **Frontend:** Next.js + TypeScript, intended for Cloudflare.
- **Optional object storage:** Cloudflare R2.
- **Operating model:** on-demand sync only; no scheduled fare scans.
- **Default origin:** BLR. Currency: INR.
- **Household baseline:** 2 adults and 2 children (ages 8 and 2).

The approved PRD v0.3 remains the source of truth. The Phase 0 planning example is 12–18 April 2027, six nights.

## 2. Delivered through v1.2.0

The latest packaged backend baseline is ARES Data Foundation v1.2.0.

- Data normalization, persistence, destination identity/enrichment, experience scoring, and API foundations.
- Sync orchestration and provider handlers for SerpApi Google Travel Explore / Google Flights / Google Hotels.
- Open-Meteo forecast, Frankfurter reference FX, and optional Overpass enrichment integrations.
- Turso/libSQL connection support and migration foundations.
- Settings APIs: GET/PUT /api/settings.
- Household traveller profile APIs: GET/PUT /api/traveller-profile.
- Fare history API: GET /api/trips/{trip_id}/fare-history.
- Flight-fare deal assessment API: GET /api/trips/{trip_id}/deals.
- Scoped sync for destination discovery, flights, stays, attractions, and scoring; selected-destination refresh for supported scopes.
- Sync estimate and provider usage endpoints: GET /api/trips/{trip_id}/sync-estimate and GET /api/usage/providers.
- Global sync status endpoint: GET /api/sync-status.
- Append-only flight and hotel price snapshots across provider observations.
- Additive migrations for settings, household profile, usage logging, and scoped sync metadata.

## 3. Validation evidence and caveats

Last recorded local validation for v1.2.0:

- python -m compileall -q ares scripts tests — passed.
- python -m unittest discover -s tests -q — 44 tests passed.
- ZIP integrity check (unzip -t) — passed.
- Provider tests were mocked; no live SerpApi calls or paid API credits were used.
- No live Turso or R2 verification was performed.
- A pytest run timed out after displaying test progress; do not treat it as a passing run.
- SQLite ResourceWarnings about unclosed connections appeared during unittest execution and should be cleaned up.

**No production deployment has been performed.** Live provider credentials and a live Turso database have not been verified.

## 4. Remaining Phase 1 work — Phase 1 is not complete

### P0 functional gaps

1. **F2 — Destination and fare discovery:** controlled live SerpApi verification; validate response coverage, date windows, route mapping, destination selection, and failure handling.
2. **F4 — Basic trip-cost calculation:** calculate and persist comparable trip-level costs, not just flight-fare signals; include accommodation assumptions and label estimates.
3. **F5 — Baggage and journey friction:** normalize baggage inclusion, stops, airport changes, layovers, and other supported friction signals.
4. **F6 — Usable vacation time:** derive journey burden and usable destination time from available schedules; show unknowns rather than inventing them.
5. **F7 — Visa:** passport-nationality-aware visa requirements with source and freshness metadata.
6. **F18 — Deal explanation and freshness:** extend beyond flight-only evidence to total-cost qualification, evidence strength, and freshness.
7. Add explicit freshness rules for hotels, visa, weather, and FX; v1.2.0 freshness labels currently cover flight quotes only.
8. Audit provider usage instrumentation for complete success/failure coverage.

### P0 security and operations

- Replace interim HTTP Basic sync protection with Argon2id admin sessions, secure HTTP-only cookies, and rate limiting.
- Implement secure viewer/referral sessions and correctly scoped read-only access.
- Protect settings/profile and privileged APIs under the final authorization model.
- Sync execution is in-process. Keep to one API worker/instance until a shared queue/worker design exists.
- Verify Turso migrations, transactions, concurrency, and recovery against a real database.
- Verify R2 behavior if enabled.

## 5. Frontend after Phase 1 backend acceptance

Build Next.js + TypeScript screens against the API contract:

- Discover: destinations, fare cards, filters, deal explanation, freshness, and cost assumptions.
- Travel calendar and date-window discovery.
- Fare history and trends.
- Watchlist / My trips according to PRD priority.
- Settings: home airport, traveller profile, budget, duration, preferences, nationality.
- Sync status: queued/running/completed/failed progress, last success, latest error, provider usage/quota.
- Referral-code viewer flow and admin sync controls.

Do not imply a sync completed until the backend reports completion.

## 6. Phase 2 — true-cost and deal intelligence

Implement estimated total trip cost and budget qualification; comparable airfare percentile and historical-deal classification; distinguish historical deal, market deal, and budget opportunity; keep confidence separate from desirability; handle small samples and insufficient history explicitly; incorporate accommodation, baggage, journey friction, usable vacation time, visa, and freshness where supported.

## 7. P1 / P2 roadmap

**P1:** F8 Watchlist and alerts; F9 Long-weekend finder; F10 itinerary builder within PRD scope (not AI-written day plans); F16 feedback and memory.

**P2:** F11 Season score; F12 Forex and cash; F13 Reality check; F14 Actual versus estimate; F15 Trending destinations.

## 8. Product guardrails

- Personal, single-household use; not a booking or ticketing product.
- No booking, payments, ticketing, social features, scheduled fare monitoring, or AI-written day plans.
- On-demand sync only.
- Stale indicative data must be visibly labelled with freshness and confidence.
- Never label a fare as a deal without sufficient comparable evidence and transparent qualification.
- INR default display currency and BLR default origin unless changed in settings.

## 9. Repository and release workflow

- Confirmed target repository: https://github.com/prshnt1314/Ares (connected GitHub account resolves the owner as **prshnt1314**).
- Feature branch created: chore/ares-v1.2.0-checkpoint, based on main.
- master is protected by a repository rule requiring changes through a pull request.
- The repository's GitHub connector supports UTF-8 text file writes, but the v1.2.0 ZIP is a binary archive and has not yet been committed as a source tree. The packaged ZIP remains available separately as the release artifact.
- The PR should target master. Do not push directly to master.

## 10. Immediate next actions

1. Add the complete v1.2.0 source tree (not merely a base64 text dump) to the feature branch and include this checkpoint.
2. Open a pull request targeting master.
3. Close remaining Phase 1 gaps, prioritizing live-provider/Turso verification, F4–F7, freshness, security, and sync operational safety.
4. Re-run the full test suite and add tests for each new acceptance criterion.
5. Start the Next.js frontend after backend acceptance.
6. Do not deploy until live integrations, security, migrations, and end-to-end behavior are verified.

---

**Status summary:** Backend foundation v1.2.0 delivered and locally validated; Phase 1 remains in progress; frontend and Phase 2 not started; no live integrations verified; no production deployment.
