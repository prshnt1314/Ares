# ARES API design — v1.6 / Phase 1 F4–F7

All routes are under `/api`. Existing share/read and sync routes remain unchanged.

## Household settings

- `GET/PUT /settings` — application travel preferences, budget caps, nationality, duration, months, date flexibility, nonstop preference, hotel tier and cabin.
- `GET/PUT /traveller-profile` — household adults, children, child ages, rooms and occupancy assumptions.

## Discovery, fare history and deals

- `GET /trips/{trip_id}/destinations` — destinations discovered for the trip.
- `GET /trips/{trip_id}/fare-history` — append-only fare observations and comparable trend groups.
- `GET /trips/{trip_id}/deals` — explainable airfare classification plus a separate trip-budget qualification signal. Historical-deal labels require at least five comparable observation dates. The budget signal uses the latest saved cost-estimate batch and matches by flight itinerary.

## F4 — trip cost estimates

- `POST /trips/{trip_id}/cost-estimates` — calculate and append a new cost-estimate snapshot batch.
- `GET /trips/{trip_id}/cost-estimates` — retrieve the latest saved batch.

The estimator uses only observations matching the trip's exact travel dates, party size and child ages, currency, and destination. It accepts only explicitly identified round-trip flight quote scopes. Accommodation must match stay dates and party, have a destination association confidence of at least 0.7, and not have a provider-reported occupancy mismatch.

The response distinguishes:
- `flight_and_stay` — both known components were found.
- `flight_only` — only an eligible flight quote was found.
- `stay_only` — only an eligible accommodation offer was found.

Each item includes `estimated_total`, component costs, source record IDs, confidence/occupancy/tax metadata, `estimate_completeness: partial`, and warnings. A hotel offer with unknown tax inclusion or unverified occupancy can be shown as a provisional component but is explicitly flagged. An offer with mismatched occupancy is excluded. Unspecified flight quote scope is excluded rather than assumed to be round-trip.

These are partial known-cost estimates, not all-in holiday budgets. Meals, local transport, activities, baggage add-ons, visa, insurance, shopping and other ancillary costs are not included. The `/deals` route joins the latest saved cost-estimate batch to the matching flight itinerary and separately compares a complete flight-and-stay estimate with the configured domestic or international budget. A budget result is `within_budget` or `over_budget` only when both cost components are present, the budget is configured, and the trip currency is INR. Missing estimates, flight-only/stay-only estimates, missing budgets, and non-INR currencies return `unknown` with a reason; no currency conversion is inferred. The estimate remains partial and excludes ancillary expenses.

Snapshots are append-only in `trip_cost_estimate`. Re-running the POST creates a new batch; GET returns the most recently created batch. No provider calls are made by these endpoints.

## F6 — usable vacation time

- `GET /trips/{trip_id}/usable-time` — assess saved itinerary journey burden and the destination stay window; optional `destination_id` filters the result.

The API reports provider-observed outbound and return journey durations separately, their known sum, and the elapsed destination window from outbound arrival to return departure. A complete destination window is returned only when both outbound arrival and return departure timestamps are present with explicit UTC offsets. Naive local timestamps are not timezone-converted. Missing return-leg data remains partial; no return schedule is fabricated.

The destination window is elapsed stay time, not sightseeing time. Flight durations are provider-reported and unverified. The current sync normalizer commonly persists only the outbound leg, so live results may remain partial until the provider response supplies and the ingestion path stores a corresponding return leg. Layovers, airport changes, stops and baggage status are included as supporting friction evidence when available.


## F6 — usable vacation time

- `GET /trips/{trip_id}/usable-time` — assess saved itinerary journey burden and destination stay window; optional `destination_id` filters the result.
- Returns provider-observed outbound and return journey durations separately, their known sum, and elapsed destination time from outbound arrival to return departure.
- A complete destination window requires both timestamps with explicit UTC offsets. Naive local times are not timezone-converted.
- Missing return-leg evidence remains partial; no return schedule is fabricated.
- The destination window is elapsed stay time, not sightseeing time. Provider durations are not independently verified.
- The current sync normalizer commonly persists only outbound legs, so real results may remain partial until return-leg ingestion is implemented and validated.

## Sync and provider usage

- `GET /trips/{trip_id}/sync-estimate` — administrator-authenticated sync scope and destination-count preflight.
- `POST /trips/{trip_id}/sync` — on-demand sync with optional stage scopes and explicit over-quota confirmation.
- `GET /usage/providers` and `GET /sync-status` — administrator-authenticated provider usage and sync status.

## Schema and migrations

The canonical `schema.sql` includes the trip-cost snapshot table. Apply `migrations/003_trip_cost_estimates.sql` to an existing v1.2 database. The migration is additive and safe to re-run because it uses `CREATE TABLE/INDEX IF NOT EXISTS`.

## F7 — passport-specific visa evidence

- `GET /trips/{trip_id}/visa` — returns the latest saved tourism visa evidence per discovered destination for the configured `passport_nationality`, or an explicit `passport_nationality` query override. If no nationality is configured, assessments remain unverified.
- `POST /trips/{trip_id}/visa` — administrator-authenticated append-only evidence snapshot. Requires a destination belonging to the trip, a three-letter passport nationality, a controlled visa status, source attribution for any non-unknown status, and an HTTP(S) source URL.

Supported statuses: `visa_free`, `evisa`, `visa_on_arrival`, `visa_required`, `transit_visa_may_apply`, and `unknown`. Snapshots preserve source authority, source URL/type, optional publication date, evidence checked time, validity end date, max stay, entry conditions, notes and confidence.

Freshness is labelled `fresh` only when the latest non-unknown evidence was checked within the requested freshness window (default 90 days) and has not passed its explicit `valid_until` date. Otherwise it is `stale`; absent or unknown evidence is `unverified`. The freshness window is a review heuristic, not a guarantee that immigration rules have not changed.

This is an evidence-management foundation, not an automated visa-policy lookup. ARES does not crawl government websites or verify submitted source content. Visa rules can depend on passport type, purpose, length of stay, transit, prior travel, residence permits and other individual circumstances. Users must confirm current requirements with the destination government's official immigration authority before booking or departure. No result is legal advice or an entry guarantee.

## Schema and migrations

The canonical `schema.sql` includes the append-only visa evidence table. Apply `migrations/005_visa_assessment_snapshots.sql` to an existing database; it is additive and safe to re-run.


## F4 / F18 — budget-aware deal explanation (incremental)

The deal response keeps airfare classification (`assessment.classification`) independent from `budget_qualification`. Each fare row may include the matching saved `cost_estimate`, `trip_cost_status`, and a `budget_qualification` object. The cost snapshot is matched using its flight itinerary ID from the latest saved batch. Domestic budget is selected for destination country code `IN`; otherwise the international budget is used. Qualification requires a saved `flight_and_stay` estimate in INR and a configured budget. Possible statuses are `within_budget`, `over_budget`, and `unknown`; `unknown` includes a reason such as no saved estimate, missing budget, partial cost components, or unsupported currency. This is not an all-in budget and does not alter the historical airfare deal label.


## F18 — source-based cost evidence freshness

Cost estimate snapshots now retain the original flight-search and accommodation-offer observation timestamps separately from the time the estimate was generated. Both source timestamps must be valid timezone-aware values to classify combined cost evidence as fresh. The oldest component controls the result. The default threshold is 72 hours and can be configured with `ARES_COST_FRESH_HOURS`. Missing or naive timestamps are `unverified`; older source observations are `stale`. The GET cost-estimate and deals responses expose component ages and the freshness reason. Snapshot generation time alone is never treated as evidence freshness. Existing rows created before migration 006 have no source timestamps and therefore remain unverified.


## F5 — baggage and journey-friction evidence API

Added `GET /api/trips/{trip_id}/journey-evidence`, optionally filtered by destination. It exposes provider-reported baggage status and raw evidence, connection layovers, airport changes, overnight-connection uncertainty, source observation IDs, and normalized leg/segment evidence. Summary counts distinguish reported baggage from unknown baggage and partial/limited friction evidence. Missing evidence remains unknown; no baggage allowance or overnight status is inferred. These provider fields are not independently verified.
