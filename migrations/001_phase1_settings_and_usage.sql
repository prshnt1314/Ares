-- ARES Phase 1 additive migration. Safe to apply repeatedly.
CREATE TABLE IF NOT EXISTS app_settings (
  id INTEGER PRIMARY KEY CHECK(id=1), home_airport TEXT NOT NULL DEFAULT 'BLR', domestic_budget_inr REAL, international_budget_inr REAL,
  domestic_duration_min_days INTEGER, domestic_duration_max_days INTEGER,
  international_duration_min_days INTEGER, international_duration_max_days INTEGER,
  travel_months_json TEXT NOT NULL DEFAULT '[]', date_flexibility_days INTEGER NOT NULL DEFAULT 0,
  nonstop_preference TEXT NOT NULL DEFAULT 'any', hotel_tier TEXT NOT NULL DEFAULT 'any',
  default_travel_class TEXT NOT NULL DEFAULT 'economy', passport_nationality TEXT,
  general_preferences_json TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS household_traveller_profile (
  id INTEGER PRIMARY KEY CHECK(id=1), adults INTEGER NOT NULL DEFAULT 2,
  children INTEGER NOT NULL DEFAULT 0, child_ages_json TEXT NOT NULL DEFAULT '[]',
  rooms INTEGER NOT NULL DEFAULT 1, preferred_occupancy TEXT NOT NULL DEFAULT 'unspecified', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_call_log (
  id TEXT PRIMARY KEY, provider TEXT NOT NULL, operation TEXT NOT NULL,
  trip_search_id TEXT, sync_job_id TEXT, requested_at TEXT NOT NULL,
  status TEXT NOT NULL, http_status INTEGER, estimated_units INTEGER NOT NULL DEFAULT 1,
  error_message TEXT, metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_api_call_log_provider_time ON api_call_log(provider,requested_at);
CREATE INDEX IF NOT EXISTS idx_api_call_log_trip_time ON api_call_log(trip_search_id,requested_at);
