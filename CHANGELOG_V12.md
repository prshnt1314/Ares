# ARES v1.2.0 — Phase 1 backend foundations

## Added
- Editable application settings API for home airport, passport nationality, domestic/international budget caps, duration preferences, travel months, date flexibility, nonstop preference, hotel tier, default cabin and general preferences.
- Editable household traveller profile API for adults, children/ages, room count and occupancy.
- Fare-history endpoint exposing stored quote observations plus trend groups by travel month, trip duration, party size, quote scope, stops and currency. Each refresh now appends a new flight and hotel offer snapshot instead of overwriting the prior observation.
- Explainable fare deal assessment endpoint with historical percentile/median comparisons, sample-size confidence, explicit `insufficient_history` classification and freshness state.
- Scoped sync jobs: request only destination discovery, flights, stays, enrichment or scoring stages; optionally restrict flight/stay/enrichment/scoring stages to selected destinations.
- Global sync status endpoint for current job, latest job, last successful sync and latest failure.
- Sync preflight estimate for SerpApi calls, configurable monthly limit and explicit confirmation when projected usage exceeds the limit.
- Provider request usage ledger for successful and failed provider calls; monthly usage endpoint.
- Additive schema and migration for settings, household profile and provider usage.

## Semantics and limitations
- Deal classification in this release evaluates flight quotes only. Full-trip costs, budget qualification, baggage and visa costs remain Phase 2 work. API response explicitly marks trip cost as not calculated.
- Historical comparison uses distinct stored observation dates and filters by route, travel month, currency, approximate duration, party size, quote scope and stops. The five-observation threshold is an initial policy and may be tuned after real history accrues.
- Provider usage is estimated from instrumented calls. Provider paths not yet instrumented may be undercounted; the configured limit is a guardrail, not a provider guarantee.
- Existing sync authentication remains HTTP Basic as an interim mechanism. The PRD's Argon2id-backed admin session and secure cookie flow are still pending.
- Settings and profile endpoints are currently part of the single-household app model and are not protected by the final referral/admin session implementation yet.

## Validation
- Full test suite: 42 tests passed.
- Python compileall passed.
- Mocked provider persistence tests cover successful request logging; no live provider calls or paid credits are used by the test suite.
