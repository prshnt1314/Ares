-- v1.7 additive source-observation timestamps for cost freshness.
ALTER TABLE trip_cost_estimate ADD COLUMN flight_observed_at TEXT;
ALTER TABLE trip_cost_estimate ADD COLUMN accommodation_observed_at TEXT;
