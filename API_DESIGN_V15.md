# ARES API design — v1.5 / Phase 1 F4–F6

All routes are under `/api`. Existing share/read and sync routes remain unchanged.

## Household settings

- `GET/PUT /settings` — application travel preferences, budget caps, nationality, duration, months, date flexibility, nonstop preference, hotel tier and cabin.
- `GET/PUT /traveller-profile` — household adults, children, child ages, rooms and occupancy assumptions.

## Discovery, fare history and deals

- `GET /trips/{trip_id}/destinations` — destinations discovered for the trip.
- `GET /trips/{trip_id}/fare-history` — append-only fare observations and comparable trend groups.
- `GET /trips/{trip_id}/deals` — explainable fare-only deal assessment. Historical-deal labels require at least five comparable observation dates. This route does not yet use F4 cost snapshots for budget qualification.

## F4 — trip cost estimates

- `POST /trips/{trip_id}/cost-estimates` — calculate and append a new cost-estimate snapshot batch.
- `GET /trips/{trip_id}/cost-estimates` — retrieve the latest saved batch.

The estimator uses only observations matching the trip's exact travel dates, party size and child ages, currency, and destination. It accepts only explicitly identified round-trip flight quote scopes. Accommodation must match stay dates and party, have a destination association confidence of at least 0.7, and not have a provider-reported occupancy mismatch.

The response distinguishes:
- `flight_and_stay` — both known components were found.
- `flight_only` — only an eligible flight quote was found.
- `stay_only` — only an eligible accommodation offer was found.

Each item includes `estimated_total`, component costs, source record IDs, confidence/occupancy/tax metadata, `estimate_completeness: partial`, and warnings. A hotel offer with unknown tax inclusion or unverified occupancy can be shown as a provisional component but is explicitly flagged. An offer with mismatched occupancy is excluded. Unspecified flight quote scope is excluded rather than assumed to be round-trip.

These are partial known-cost estimates, not all-in holiday budgets. Meals, local transport, activities, baggage add-ons, visa, insurance, shopping and other ancillary costs are not included. The current API does not qualify an estimate against the household budget and does not label a destination as within budget. Currency conversion is not attempted; flight and stay records must already match the trip currency.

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
