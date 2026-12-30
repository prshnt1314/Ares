# ARES v1.3.0 — F4 trip-cost estimate foundation

## Added

- Conservative trip-cost estimator using exact trip dates, household party composition, child ages, trip currency and destination association.
- Only explicit round-trip flight quote scopes are included; unspecified/ambiguous quote scope is excluded.
- Accommodation offers are matched on dates and party, require destination association confidence >= 0.7, and exclude provider-reported occupancy mismatch.
- Partial estimate statuses: `flight_and_stay`, `flight_only`, and `stay_only`.
- Transparent warnings for unverified flight prices, accommodation tax inclusion, occupancy and destination association confidence.
- Append-only estimate batches persisted in `trip_cost_estimate`.
- API routes: `POST /api/trips/{trip_id}/cost-estimates` and `GET /api/trips/{trip_id}/cost-estimates`.
- Additive migration `migrations/003_trip_cost_estimates.sql`.

## Guardrails / limitations

- Estimates are explicitly partial; they are not all-in trip budgets.
- Meals, local transport, activities, baggage add-ons, visa, insurance, shopping and other ancillary costs are excluded.
- No currency conversion is attempted.
- Budget qualification and integration into deal classification remain outstanding.
- No provider calls are made by the estimator; it operates on stored observations.
- No live provider or Turso verification is implied by this release.
