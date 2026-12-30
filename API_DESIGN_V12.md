# ARES API additions — v1.2 / Phase 1 foundation

All routes are under `/api`. The existing share/read endpoints remain unchanged.

## Household profile and settings

- `GET /settings` — retrieve application travel preferences; initializes defaults when absent.
- `PUT /settings` — partial update of nationality, domestic/international budget caps, duration ranges, preferred travel months, date flexibility, nonstop preference, hotel tier, cabin and general preferences.
- `GET /traveller-profile` — retrieve household party and room assumptions.
- `PUT /traveller-profile` — update adults, children, child ages, rooms and occupancy. One age per child is required.

## Fare history and deal assessment

- `GET /trips/{trip_id}/fare-history?destination_id=&month=&limit=` — append-only flight quote observations across stored trips from the same origin (each provider refresh creates a new snapshot), plus trend groups by travel month, trip duration, party size, quote scope, stops and currency. The response retains provider quote scope and itinerary metadata; clients must not compare unlike quote scopes or party sizes.
- `GET /trips/{trip_id}/deals` — explainable Phase 1 fare classification. Comparisons use origin/destination, travel month, currency, approximate trip duration, party composition, quote scope and stops. Historical deal classification requires at least five comparable stored observation dates. Confidence remains separate from desirability.

Important limitation: this is flight-fare deal intelligence, not the full trip-cost engine. Until Phase 2, the response explicitly marks `trip_cost_status=not_calculated`; it must not imply the flight quote is the complete trip cost or that a budget cap is satisfied.

## Scoped sync and provider usage

- `GET /trips/{trip_id}/sync-estimate?scopes=destination_discovery,flights,stays` — administrator-authenticated preflight estimate for SerpApi calls.
- `POST /trips/{trip_id}/sync` — accepts optional JSON `{"scopes":[...],"destination_ids":[...],"confirm_over_quota":false}`. Omitted body retains the all-stage behavior. Supported scopes: `destination_discovery`, `flights`, `stays`, `attractions`, `scoring`. Selected destination refresh is supported for flights, stays, enrichment and scoring; destination discovery remains a full scan and cannot be combined with a selected-destination list.
- If estimated SerpApi usage would exceed `SERPAPI_MONTHLY_LIMIT` (default 250), the API returns 409 unless `confirm_over_quota=true` is supplied.
- `GET /usage/providers?month=YYYY-MM` — administrator-authenticated provider request usage, split into successful and failed requests.
- `GET /sync-status?trip_id=` — administrator-authenticated global or trip-scoped current job, latest job, last successful sync and latest failure for the global sync indicator.

Provider calls are logged to `api_call_log` for usage reporting. Quota counts are estimates: sources or provider paths not yet instrumented may be undercounted. The configured monthly limit is an operational guardrail, not a guarantee of provider free-tier terms.

## Schema

The additive tables are in `schema.sql`; apply `migrations/001_phase1_settings_and_usage.sql` to a v1.1 database and `migrations/002_scoped_sync_destinations.sql` for scoped sync metadata. Startup applies idempotent `CREATE TABLE/INDEX IF NOT EXISTS` statements. Production deployment should still run and record migrations explicitly as part of release management.
