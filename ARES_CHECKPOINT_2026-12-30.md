# ARES — Project Checkpoint

**Checkpoint date:** 30 December 2026  
**Latest merged baseline:** ARES API v1.6.0 with PR #9 budget-aware deal qualification merged; F4 initial cost estimates, F5 friction evidence, F6 usable-time API and F7 visa evidence included  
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

## 2. Delivered baseline and current v1.6.0 work

### Merged v1.2.0 baseline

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

### v1.3.0 feature branch — F4 initial implementation

- Added `ares/costing.py` to combine exact-date, exact-party, exact-child-age, same-currency flight and accommodation observations.
- Only explicit round-trip flight quote scopes are accepted; ambiguous/provider-unspecified flight quotes are excluded.
- Accommodation requires a destination association confidence of at least 0.7, matching stay dates and party, and no provider-reported occupancy mismatch.
- Added partial estimate statuses: `flight_and_stay`, `flight_only`, and `stay_only`; warnings expose tax, occupancy, provider price and destination-association uncertainty.
- Added append-only `trip_cost_estimate` snapshots and migration `003_trip_cost_estimates.sql`.
- Added `POST/GET /api/trips/{trip_id}/cost-estimates` and regression tests for matching, persistence and exclusion of unspecified flight quote scope.
- Bumped API metadata to 1.3.0; added `API_DESIGN_V13.md` and `CHANGELOG_V13.md`.
- This is an initial F4 baseline, not a complete all-in trip budget or deal qualification feature.
- Hosted GitHub Actions on the feature branch passed compileall and all 46 unit tests on Python 3.11 and 3.12 (latest verified feature head before this checkpoint-only update).

### v1.4.0 F5 initial implementation — merged into master via PR #6

- Branch: `feature/f5-baggage-journey-friction`, based on the open F4 PR head so F5 remains sequential and does not modify master.
- Added normalized itinerary fields for baggage status, raw provider baggage text evidence, and journey-friction JSON.
- Baggage status is explicitly `unknown` unless provider segment extensions contain recognized baggage evidence; evidence text is retained for audit.
- Captures provider-supplied layover objects and airport changes when adjacent segment airport IDs differ.
- Overnight-connection classification deliberately remains `unknown`; reliable timezone-aware schedule evidence is not yet implemented.
- Added additive migration `004_flight_baggage_and_friction.sql` and mocked normalizer tests.
- F5 remains an initial evidence-capture layer: API exposure and broader live provider payload validation remain outstanding. PR #5 was merged to its stacked F4 branch; PR #6 subsequently integrated the F5 commits into master.

\n### v1.5.0 F6 usable vacation time — merged via PR #7\n\n- Added `ares/journey.py` to calculate provider-reported outbound and return journey duration totals.\n- Added `GET /api/trips/{trip_id}/usable-time`, with optional destination filtering and summary counts.\n- Destination stay window is calculated only from outbound arrival and return departure timestamps carrying explicit UTC offsets. Naive local timestamps are not converted.\n- Missing return-leg evidence is reported as partial; no return schedule or timezone is inferred.\n- Includes available F5 stops, layovers, airport changes and baggage status as supporting friction evidence.\n- Added unit and API tests for complete offset-aware windows, naive timestamps, missing return legs and no-leg unknown status.\n- Current sync ingestion generally persists outbound legs only, so real provider results may remain partial until return-leg ingestion is added and validated.\n\n
### v1.6.0 F7 passport-specific visa evidence — merged via PR #8

- PR #8 is merged to `master` at `c46ea5f2d3a42b04af23b8f10f73cce7aace78c0`; latest CI passed 57 tests on Python 3.11 and 3.12.

### F4/F18 cost-aware deal qualification — current feature branch

- Branch: `feature/f4-cost-aware-deal-qualification`, based on verified `master` after PR #8.
- Added `ares/budget.py` with conservative budget qualification: only matched flight-and-stay estimates in INR and a configured budget can be classified within/over budget; all partial, missing or non-INR evidence remains unknown with an explicit reason.
- `/api/trips/{trip_id}/deals` now joins the latest saved cost-estimate batch by flight itinerary ID and returns budget qualification separately from the airfare historical-deal assessment.
- Added unit tests for within-budget, over-budget, partial evidence, missing budget, unsupported currency and missing estimate, plus API coverage for saved cost-to-deal matching.
- No ancillary costs are inferred; this remains a partial estimate and is not an all-in holiday budget.

### v1.6.0 feature branch — F7 passport-specific visa evidence (initial implementation)

- Added append-only `visa_assessment_snapshot` table and additive migration `005_visa_assessment_snapshots.sql`.
- Added `GET /api/trips/{trip_id}/visa`, using configured passport nationality or an explicit three-letter nationality override.
- Added administrator-authenticated `POST /api/trips/{trip_id}/visa` to store source-attributed evidence snapshots.
- Supported statuses: `visa_free`, `evisa`, `visa_on_arrival`, `visa_required`, `transit_visa_may_apply`, and `unknown`.
- Captures source authority/URL/type, source publication date, checked date, optional validity end, maximum stay, entry conditions, notes and evidence confidence.
- Freshness is `fresh` only for non-unknown evidence checked within the requested window (default 90 days) and not past its explicit validity date; otherwise `stale`; missing/unknown is `unverified`.
- Tests cover nationality separation, source URL requirement, admin authentication, stale evidence and destination membership.
- This is manual/source-supplied evidence management, not an automated visa-policy feed. ARES does not crawl or verify official sources; official government confirmation remains necessary.
- No live provider calls, Turso verification or deployment.

## 3. Validation evidence and caveats

Last recorded local validation for v1.2.0:

- python -m compileall -q ares scripts tests — passed.
- python -m unittest discover -s tests -q — 44 tests passed.
- ZIP integrity check (unzip -t) — passed.
- Provider tests were mocked; no live SerpApi calls or paid API credits were used.
- No live Turso or R2 verification was performed.
- The v1.2.0 package was extracted and validated again on 30 December 2026: `python -m compileall -q ares scripts tests` passed and `python -m unittest discover -s tests -q` passed (44 tests, 4.392 seconds).
- SQLite `ResourceWarning` messages about unclosed connections still appear during the test run. The suite passes, but connection lifecycle cleanup remains a technical-debt item.
- A pytest run previously timed out after displaying test progress; it is not counted as a passing run.
- The local v1.2.0 source files were checked against the Git blob SHAs on GitHub `master`; all 61 tracked source/documentation files matched the packaged release exactly. This verifies the pushed source tree corresponds to the tested v1.2.0 package.
- A GitHub Actions workflow (`.github/workflows/backend-ci.yml`) has been added on the checkpoint PR branch. It runs compileall and the unittest suite on Python 3.11 and 3.12 for pushes and pull requests.
- The first hosted CI run compiled successfully on both versions but failed test discovery because test-only packages (`pytest` and `httpx2`) were not declared. `requirements-dev.txt` now declares these packages, and CI installs that file.
- The dependency-corrected hosted run passed all 44 tests on Python 3.12. Python 3.11 exposed a teardown race: the quota-guard test submitted an asynchronous sync job and removed its temporary SQLite directory before the worker had finished. Added an explicit `SyncManager.shutdown(wait=True)`, wired it to FastAPI shutdown, and updated the test to wait for the job to reach a terminal state and close the TestClient before cleaning its temporary database. The follow-up run fixed the Python 3.11 async-job teardown race, but then exposed a separate legacy-schema migration test failure on both Python versions. The test was corrected to explicitly close its SQLite setup/inspection connections (the SQLite connection context manager commits but does not close the connection). The subsequent hosted run passed compileall and all 44 unittest cases on both Python 3.11 and 3.12. The test-only dependencies are now declared separately from production requirements.
- Corrected the API and `/health` version metadata from `1.1.0` to `1.2.0`, with a regression assertion in `tests/test_api.py`.

**No production deployment has been performed.** Live provider credentials and a live Turso database have not been verified.

## 4. Remaining Phase 1 work — Phase 1 is not complete

### P0 functional gaps

1. **F2 — Destination and fare discovery:** controlled live SerpApi verification; validate response coverage, date windows, route mapping, destination selection, and failure handling.
2. **F4 — Basic trip-cost calculation:** initial partial flight-plus-stay estimator is implemented on the v1.3.0 feature branch. Remaining: broaden supported quote normalization, validate provider date/party matching against real responses, add currency conversion policy if required, incorporate ancillary cost assumptions, and integrate budget qualification only when the evidence supports it.
3. **F5 — Baggage and journey friction:** normalize baggage inclusion, stops, airport changes, layovers, and other supported friction signals.
4. **F6 — Usable vacation time:** derive journey burden and usable destination time from available schedules; show unknowns rather than inventing them.
5. **F7 — Visa:** passport-nationality-aware visa requirements with source and freshness metadata.
6. **F18 — Deal explanation and freshness:** airfare classification is now separate from F4 budget qualification; continue improving total-cost evidence strength, ancillary assumptions, and freshness.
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

- Confirmed repository: https://github.com/prshnt1314/ares (owner **prshnt1314**).
- The complete v1.2.0 source tree is now present on `master`, including the `ares/` package, provider adapters, migrations, scripts, tests, schema, and release documentation.
- GitHub tree comparison shows `master` is five commits ahead of `main`; 61 tracked source/documentation files were checked and their Git blob SHAs match the local v1.2.0 package.
- PR #1 (README and checkpoint) is merged. The owner subsequently pushed the complete source tree to `master`.
- `master` is protected by a repository rule requiring changes through a pull request. Continue using feature branches and PRs; do not push directly to `master`.

## 10. Immediate next actions

1. Source upload is complete and verified against the tested v1.2.0 package.
2. Keep the checkpoint synchronized with each implementation milestone and record exact validation evidence. The current follow-up CI run includes the Python 3.11 async-job teardown fix.
3. Close remaining Phase 1 gaps, prioritizing controlled live-provider/Turso verification, F4–F7, freshness, security, and sync operational safety.
4. Fix SQLite connection ResourceWarnings and add regression tests for each new acceptance criterion.
5. Start the Next.js frontend after backend acceptance; then proceed to Phase 2 true-cost/deal intelligence.
6. Do not deploy until live integrations, security, migrations, and end-to-end behavior are verified.

---

**Status summary:** F4 initial cost estimates, F5 friction evidence, F6 usable-time API and F7 visa evidence are merged to master. F4/F18 budget-aware deal qualification is in progress on `feature/f4-cost-aware-deal-qualification`; Phase 1 remains in progress; frontend and broader Phase 2 are not started; no live integrations verified; no production deployment.


### F18 cost evidence freshness — active feature branch

- Branch: `feature/f18-cost-evidence-freshness`, based on PR #9 merge commit `2fcc84092df4a4398458c8f145f990eb0ae7cd8e`.
- Preserve original flight-search and accommodation-offer observation timestamps in cost snapshots; do not use snapshot creation time as a proxy for source freshness.
- Added `ares/cost_freshness.py`: combined cost evidence is fresh only when both source timestamps are timezone-aware and within the configured threshold (default 72 hours); the oldest component controls. Missing/invalid/naive timestamps are unverified.
- Added migration `006_cost_evidence_freshness.sql`, schema fields, GET cost-estimate and deals response fields, and unit/API regression coverage.
- Existing snapshots without source timestamps remain unverified until regenerated. This is still partial flight-plus-stay evidence, not an all-in trip budget.
- Post-merge PR #9 CI passed compile and unit tests on Python 3.11 and 3.12.


### F5 baggage and journey-friction API — active feature branch

- Branch: `feature/f5-friction-evidence-api`, based on verified master after PR #10 merge commit `c0dcd8e4e3bd482becd1fc336f823dc18b735c0a`.
- Added `GET /api/trips/{trip_id}/journey-evidence` with optional destination filter.
- Exposes baggage status and raw provider evidence, layovers, airport changes, overnight-connection uncertainty, source observation IDs and leg/segment evidence.
- Summary distinguishes reported baggage from unknown baggage and partial/limited friction evidence.
- Does not infer baggage allowances or overnight status; provider-supplied evidence is not independently verified.
