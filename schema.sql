PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS trip_search (
  id TEXT PRIMARY KEY,
  origin_airport TEXT NOT NULL,
  outbound_date TEXT NOT NULL,
  return_date TEXT NOT NULL,
  currency TEXT NOT NULL DEFAULT 'INR',
  created_at TEXT NOT NULL,
  preferences_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'draft'
);

CREATE TABLE IF NOT EXISTS travel_party (
  id TEXT PRIMARY KEY,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  adults INTEGER NOT NULL CHECK(adults >= 1),
  children INTEGER NOT NULL DEFAULT 0 CHECK(children >= 0),
  child_ages_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS destination (
  id TEXT PRIMARY KEY,
  canonical_name TEXT NOT NULL,
  country_name TEXT,
  country_code TEXT,
  latitude REAL,
  longitude REAL,
  airport_codes_json TEXT NOT NULL DEFAULT '[]',
  image_url TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS search_destination (
  id TEXT PRIMARY KEY,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id),
  discovery_source TEXT NOT NULL,
  provider_destination_id TEXT,
  discovered_start_date TEXT,
  discovered_end_date TEXT,
  discovery_rank INTEGER,
  source_observation_id TEXT,
  UNIQUE(trip_search_id, destination_id, discovery_source)
);

CREATE TABLE IF NOT EXISTS source_observation (
  id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  kind TEXT NOT NULL,
  request_key TEXT,
  http_status INTEGER,
  provider_status TEXT,
  retrieved_at TEXT NOT NULL,
  raw_payload_uri TEXT,
  raw_payload_sha256 TEXT,
  parser_version TEXT NOT NULL,
  error_message TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS flight_search (
  id TEXT PRIMARY KEY,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id),
  party_id TEXT REFERENCES travel_party(id),
  origin_airport TEXT NOT NULL,
  destination_airport TEXT NOT NULL,
  outbound_date TEXT NOT NULL,
  return_date TEXT NOT NULL,
  adults INTEGER NOT NULL,
  children INTEGER NOT NULL DEFAULT 0,
  child_ages_json TEXT NOT NULL DEFAULT '[]',
  travel_class TEXT,
  currency TEXT NOT NULL,
  provider TEXT NOT NULL,
  searched_at TEXT NOT NULL,
  source_observation_id TEXT REFERENCES source_observation(id)
);

CREATE TABLE IF NOT EXISTS flight_itinerary (
  id TEXT PRIMARY KEY,
  flight_search_id TEXT NOT NULL REFERENCES flight_search(id) ON DELETE CASCADE,
  provider_option_key TEXT NOT NULL,
  quoted_total REAL,
  currency TEXT NOT NULL,
  quote_scope TEXT NOT NULL DEFAULT 'provider_unspecified',
  stops INTEGER,
  total_duration_minutes INTEGER,
  airlines_json TEXT NOT NULL DEFAULT '[]',
  price_confidence TEXT NOT NULL DEFAULT 'unverified',
  baggage_status TEXT NOT NULL DEFAULT 'unknown',
  baggage_evidence_json TEXT NOT NULL DEFAULT '[]',
  friction_json TEXT NOT NULL DEFAULT '{}',
  source_observation_id TEXT REFERENCES source_observation(id),
  UNIQUE(flight_search_id, provider_option_key)
);

CREATE TABLE IF NOT EXISTS flight_leg (
  id TEXT PRIMARY KEY,
  itinerary_id TEXT NOT NULL REFERENCES flight_itinerary(id) ON DELETE CASCADE,
  leg_type TEXT NOT NULL CHECK(leg_type IN ('outbound','return','unknown')),
  leg_order INTEGER NOT NULL DEFAULT 1,
  departure_airport TEXT,
  arrival_airport TEXT,
  departure_at TEXT,
  arrival_at TEXT,
  duration_minutes INTEGER,
  segments_json TEXT NOT NULL DEFAULT '[]',
  source_observation_id TEXT REFERENCES source_observation(id)
);

CREATE TABLE IF NOT EXISTS accommodation_property (
  id TEXT PRIMARY KEY,
  canonical_name TEXT NOT NULL,
  property_type TEXT,
  latitude REAL,
  longitude REAL,
  address TEXT,
  rating REAL,
  image_url TEXT,
  provider_property_id TEXT,
  provider TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(provider, provider_property_id)
);

CREATE TABLE IF NOT EXISTS accommodation_offer (
  id TEXT PRIMARY KEY,
  property_id TEXT NOT NULL REFERENCES accommodation_property(id) ON DELETE CASCADE,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  party_id TEXT REFERENCES travel_party(id),
  check_in TEXT NOT NULL,
  check_out TEXT NOT NULL,
  adults INTEGER NOT NULL,
  children INTEGER NOT NULL DEFAULT 0,
  child_ages_json TEXT NOT NULL DEFAULT '[]',
  total_price REAL,
  nightly_price REAL,
  currency TEXT NOT NULL,
  tax_status TEXT NOT NULL DEFAULT 'unknown',
  occupancy_status TEXT NOT NULL DEFAULT 'unknown',
  price_state TEXT NOT NULL,
  cancellation_status TEXT,
  provider_offer_name TEXT,
  source_observation_id TEXT REFERENCES source_observation(id),
  retrieved_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS weather_observation (
  id TEXT PRIMARY KEY,
  destination_id TEXT NOT NULL REFERENCES destination(id),
  observation_date TEXT NOT NULL,
  data_type TEXT NOT NULL CHECK(data_type IN ('historical','forecast','climate_normal')),
  mean_temp_c REAL,
  min_temp_c REAL,
  max_temp_c REAL,
  precipitation_mm REAL,
  provider TEXT NOT NULL,
  retrieved_at TEXT NOT NULL,
  source_observation_id TEXT REFERENCES source_observation(id),
  UNIQUE(destination_id, observation_date, data_type, provider)
);

CREATE TABLE IF NOT EXISTS fx_rate (
  id TEXT PRIMARY KEY,
  base_currency TEXT NOT NULL,
  quote_currency TEXT NOT NULL,
  rate REAL NOT NULL,
  rate_date TEXT NOT NULL,
  retrieved_at TEXT NOT NULL,
  provider TEXT NOT NULL,
  source_observation_id TEXT REFERENCES source_observation(id),
  UNIQUE(base_currency, quote_currency, rate_date, provider)
);

CREATE INDEX IF NOT EXISTS idx_search_destination_trip ON search_destination(trip_search_id);
CREATE INDEX IF NOT EXISTS idx_flight_search_trip ON flight_search(trip_search_id);
CREATE INDEX IF NOT EXISTS idx_flight_itinerary_search ON flight_itinerary(flight_search_id);
CREATE INDEX IF NOT EXISTS idx_accommodation_offer_trip ON accommodation_offer(trip_search_id);
CREATE INDEX IF NOT EXISTS idx_weather_destination_date ON weather_observation(destination_id, observation_date);
CREATE INDEX IF NOT EXISTS idx_fx_rate_pair_date ON fx_rate(base_currency, quote_currency, rate_date);


-- Destination identity: provider identifiers and aliases are separate from display names.
CREATE TABLE IF NOT EXISTS destination_external_id (
  id TEXT PRIMARY KEY, destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  provider TEXT NOT NULL, external_id TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(provider, external_id)
);
CREATE TABLE IF NOT EXISTS destination_alias (
  id TEXT PRIMARY KEY, destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  alias TEXT NOT NULL, normalized_alias TEXT NOT NULL, country_name TEXT, source TEXT NOT NULL,
  created_at TEXT NOT NULL, UNIQUE(destination_id, normalized_alias, source)
);
CREATE INDEX IF NOT EXISTS idx_destination_alias_lookup ON destination_alias(normalized_alias, country_name);
CREATE TABLE IF NOT EXISTS destination_identity_review (
  id TEXT PRIMARY KEY, incoming_name TEXT NOT NULL, incoming_country TEXT, incoming_provider TEXT,
  incoming_external_id TEXT, incoming_airport_code TEXT, candidate_destination_ids_json TEXT NOT NULL,
  reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL
);

-- Explainable destination scoring snapshots; desirability and confidence are independent.
CREATE TABLE IF NOT EXISTS destination_score (
  id TEXT PRIMARY KEY,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  score_version TEXT NOT NULL,
  desirability_score REAL,
  evidence_confidence REAL NOT NULL,
  component_scores_json TEXT NOT NULL,
  applied_weights_json TEXT NOT NULL,
  confidence_breakdown_json TEXT NOT NULL,
  evidence_notes_json TEXT NOT NULL,
  computed_at TEXT NOT NULL,
  UNIQUE(trip_search_id, destination_id, score_version)
);
CREATE INDEX IF NOT EXISTS idx_destination_score_trip ON destination_score(trip_search_id, score_version, desirability_score);

-- Destination enrichment: attraction records and explicit destination associations.
CREATE TABLE IF NOT EXISTS attraction (
  id TEXT PRIMARY KEY, provider TEXT NOT NULL, provider_id TEXT NOT NULL,
  name TEXT NOT NULL, category TEXT NOT NULL, latitude REAL, longitude REAL,
  family_signals_json TEXT NOT NULL DEFAULT '{}', tags_json TEXT NOT NULL DEFAULT '{}', experience_json TEXT NOT NULL DEFAULT '{}',
  source_url TEXT, retrieved_at TEXT NOT NULL,
  source_observation_id TEXT REFERENCES source_observation(id),
  UNIQUE(provider,provider_id)
);
CREATE TABLE IF NOT EXISTS destination_attraction (
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  attraction_id TEXT NOT NULL REFERENCES attraction(id) ON DELETE CASCADE,
  association_method TEXT NOT NULL, confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
  created_at TEXT NOT NULL, PRIMARY KEY(destination_id,attraction_id)
);
CREATE INDEX IF NOT EXISTS idx_destination_attraction_dest ON destination_attraction(destination_id);


-- v0.6 provider fetch cache and auditable enrichment runs.
CREATE TABLE IF NOT EXISTS enrichment_fetch_cache (
  cache_key TEXT PRIMARY KEY, provider TEXT NOT NULL, request_json TEXT NOT NULL,
  payload_json TEXT, payload_sha256 TEXT, retrieved_at TEXT NOT NULL, expires_at TEXT NOT NULL,
  http_status INTEGER NOT NULL, error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_enrichment_cache_expiry ON enrichment_fetch_cache(expires_at);
CREATE TABLE IF NOT EXISTS destination_enrichment_run (
  id TEXT PRIMARY KEY, destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  provider TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
  cache_hit INTEGER NOT NULL DEFAULT 0, element_count INTEGER NOT NULL DEFAULT 0,
  attraction_count INTEGER NOT NULL DEFAULT 0, payload_sha256 TEXT, error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_enrichment_run_destination ON destination_enrichment_run(destination_id,started_at);


-- v0.7 experience classification and destination experience profiles.
CREATE TABLE IF NOT EXISTS destination_experience_profile (
  id TEXT PRIMARY KEY, destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  profile_version TEXT NOT NULL, profile_json TEXT NOT NULL, computed_at TEXT NOT NULL,
  UNIQUE(destination_id,profile_version)
);
CREATE INDEX IF NOT EXISTS idx_destination_experience_profile_dest ON destination_experience_profile(destination_id,profile_version);


-- v0.8 explicit accommodation-to-destination association. Existing offers remain
-- unassigned until a provider query or operator establishes a safe association.
CREATE TABLE IF NOT EXISTS accommodation_destination (
  property_id TEXT NOT NULL REFERENCES accommodation_property(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  association_method TEXT NOT NULL,
  confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
  created_at TEXT NOT NULL,
  PRIMARY KEY(property_id,destination_id)
);
CREATE INDEX IF NOT EXISTS idx_accommodation_destination_dest ON accommodation_destination(destination_id);


-- v0.9 durable on-demand sync orchestration.
CREATE TABLE IF NOT EXISTS sync_job (
  id TEXT PRIMARY KEY,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  status TEXT NOT NULL,
  requested_at TEXT NOT NULL,
  scope_json TEXT NOT NULL DEFAULT '[]',
  destination_ids_json TEXT NOT NULL DEFAULT '[]',
  started_at TEXT,
  finished_at TEXT,
  current_stage TEXT,
  progress_percent INTEGER NOT NULL DEFAULT 0,
  progress_message TEXT,
  attempt INTEGER NOT NULL DEFAULT 1,
  error_message TEXT,
  summary_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_sync_job_trip_requested ON sync_job(trip_search_id, requested_at DESC);
CREATE TABLE IF NOT EXISTS sync_job_task (
  id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES sync_job(id) ON DELETE CASCADE,
  stage TEXT NOT NULL,
  status TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  attempt INTEGER NOT NULL DEFAULT 0,
  error_message TEXT,
  result_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE(job_id, stage)
);
CREATE INDEX IF NOT EXISTS idx_sync_task_job ON sync_job_task(job_id);

-- v1.2 Phase 1 settings and household travel profile.
CREATE TABLE IF NOT EXISTS app_settings (
  id INTEGER PRIMARY KEY CHECK(id=1),
  home_airport TEXT NOT NULL DEFAULT 'BLR',
  domestic_budget_inr REAL,
  international_budget_inr REAL,
  domestic_duration_min_days INTEGER,
  domestic_duration_max_days INTEGER,
  international_duration_min_days INTEGER,
  international_duration_max_days INTEGER,
  travel_months_json TEXT NOT NULL DEFAULT '[]',
  date_flexibility_days INTEGER NOT NULL DEFAULT 0,
  nonstop_preference TEXT NOT NULL DEFAULT 'any',
  hotel_tier TEXT NOT NULL DEFAULT 'any',
  default_travel_class TEXT NOT NULL DEFAULT 'economy',
  passport_nationality TEXT,
  general_preferences_json TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS household_traveller_profile (
  id INTEGER PRIMARY KEY CHECK(id=1),
  adults INTEGER NOT NULL DEFAULT 2,
  children INTEGER NOT NULL DEFAULT 0,
  child_ages_json TEXT NOT NULL DEFAULT '[]',
  rooms INTEGER NOT NULL DEFAULT 1,
  preferred_occupancy TEXT NOT NULL DEFAULT 'unspecified',
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_call_log (
  id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  operation TEXT NOT NULL,
  trip_search_id TEXT,
  sync_job_id TEXT,
  requested_at TEXT NOT NULL,
  status TEXT NOT NULL,
  http_status INTEGER,
  estimated_units INTEGER NOT NULL DEFAULT 1,
  error_message TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_api_call_log_provider_time ON api_call_log(provider,requested_at);
CREATE INDEX IF NOT EXISTS idx_api_call_log_trip_time ON api_call_log(trip_search_id,requested_at);


-- v1.3 Phase 1 trip-cost estimate snapshots (append-only).
CREATE TABLE IF NOT EXISTS trip_cost_estimate (
  id TEXT PRIMARY KEY,
  batch_id TEXT NOT NULL,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  flight_itinerary_id TEXT REFERENCES flight_itinerary(id),
  accommodation_offer_id TEXT REFERENCES accommodation_offer(id),
  currency TEXT NOT NULL,
  flight_cost REAL,
  accommodation_cost REAL,
  estimated_total REAL NOT NULL,
  cost_status TEXT NOT NULL,
  assumptions_json TEXT NOT NULL DEFAULT '[]',
  flight_observed_at TEXT,
  accommodation_observed_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trip_cost_estimate_batch ON trip_cost_estimate(batch_id);
CREATE INDEX IF NOT EXISTS idx_trip_cost_estimate_trip_time ON trip_cost_estimate(trip_search_id,created_at DESC);

-- v1.6 append-only passport-specific visa evidence snapshots.
CREATE TABLE IF NOT EXISTS visa_assessment_snapshot (
  id TEXT PRIMARY KEY,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  passport_nationality TEXT NOT NULL,
  travel_purpose TEXT NOT NULL DEFAULT 'tourism',
  visa_status TEXT NOT NULL,
  max_stay_days INTEGER,
  entry_conditions_json TEXT NOT NULL DEFAULT '[]',
  source_authority TEXT,
  source_url TEXT,
  source_type TEXT NOT NULL DEFAULT 'other',
  source_published_at TEXT,
  evidence_checked_at TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  valid_until TEXT,
  notes TEXT,
  evidence_confidence TEXT NOT NULL DEFAULT 'unverified',
  CHECK (visa_status IN ('visa_free','evisa','visa_on_arrival','visa_required','transit_visa_may_apply','unknown')),
  CHECK (source_type IN ('government','embassy','airline','iata','other')),
  CHECK (evidence_confidence IN ('high','medium','low','unverified'))
);



-- v1.7 Phase 3: saved destinations and deduplicated in-app change alerts.
CREATE TABLE IF NOT EXISTS watchlist_item (
  id TEXT PRIMARY KEY,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  last_observation_fingerprint TEXT,
  last_observed_at TEXT,
  last_fares_json TEXT,
  UNIQUE(trip_search_id,destination_id)
);
CREATE INDEX IF NOT EXISTS idx_watchlist_trip_active ON watchlist_item(trip_search_id,active,created_at DESC);
CREATE TABLE IF NOT EXISTS watchlist_alert (
  id TEXT PRIMARY KEY,
  watchlist_item_id TEXT NOT NULL REFERENCES watchlist_item(id) ON DELETE CASCADE,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  alert_type TEXT NOT NULL,
  title TEXT NOT NULL,
  message TEXT NOT NULL,
  previous_fingerprint TEXT,
  current_fingerprint TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(watchlist_item_id,current_fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_watchlist_alert_trip_time ON watchlist_alert(trip_search_id,created_at DESC);

-- v1.7 structured trip feedback. Free text is retained as context only.
CREATE TABLE IF NOT EXISTS trip_feedback (
  id TEXT PRIMARY KEY,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  feedback_type TEXT NOT NULL CHECK(feedback_type IN ('interested','not_interested','visited','saved','dismissed')),
  reason_code TEXT,
  free_text TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trip_feedback_destination ON trip_feedback(destination_id,feedback_type,created_at DESC);


-- v1.8 Phase 4: user-edited draft itineraries and budget line items.
CREATE TABLE IF NOT EXISTS trip_itinerary (
  id TEXT PRIMARY KEY,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id),
  source_watchlist_item_id TEXT REFERENCES watchlist_item(id),
  title TEXT NOT NULL,
  start_date TEXT NOT NULL,
  end_date TEXT NOT NULL,
  currency TEXT NOT NULL DEFAULT 'INR',
  flight_cost_snapshot REAL,
  accommodation_cost_snapshot REAL,
  cost_status_snapshot TEXT NOT NULL DEFAULT 'unavailable',
  source_cost_observed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  flight_itinerary_id TEXT REFERENCES flight_itinerary(id) ON DELETE SET NULL,
  CHECK(end_date >= start_date)
);
CREATE INDEX IF NOT EXISTS idx_trip_itinerary_trip ON trip_itinerary(trip_search_id,updated_at DESC);
CREATE TABLE IF NOT EXISTS itinerary_day (
  id TEXT PRIMARY KEY,
  itinerary_id TEXT NOT NULL REFERENCES trip_itinerary(id) ON DELETE CASCADE,
  day_number INTEGER NOT NULL,
  travel_date TEXT NOT NULL,
  title TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(itinerary_id,day_number),
  UNIQUE(itinerary_id,travel_date)
);
CREATE TABLE IF NOT EXISTS itinerary_item (
  id TEXT PRIMARY KEY,
  itinerary_day_id TEXT NOT NULL REFERENCES itinerary_day(id) ON DELETE CASCADE,
  sort_order INTEGER NOT NULL DEFAULT 1,
  start_time TEXT,
  title TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT 'activity',
  estimated_cost REAL,
  currency TEXT NOT NULL DEFAULT 'INR',
  notes TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_itinerary_item_day ON itinerary_item(itinerary_day_id,sort_order);


-- v1.9 Phase 5: actual trip spend ledger. Estimates remain immutable snapshots.
CREATE TABLE IF NOT EXISTS itinerary_expense (
  id TEXT PRIMARY KEY,
  itinerary_id TEXT NOT NULL REFERENCES trip_itinerary(id) ON DELETE CASCADE,
  expense_date TEXT NOT NULL,
  category TEXT NOT NULL,
  description TEXT NOT NULL,
  amount REAL NOT NULL CHECK(amount >= 0),
  currency TEXT NOT NULL DEFAULT 'INR',
  source TEXT NOT NULL DEFAULT 'user_entered',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_itinerary_expense_itinerary ON itinerary_expense(itinerary_id,expense_date);


-- v1.10 release hardening: shared admin sessions and login throttling.
-- Store only a SHA-256 digest of the bearer cookie, never the cookie itself.
CREATE TABLE IF NOT EXISTS admin_session (
  session_hash TEXT PRIMARY KEY,
  expires_at INTEGER NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_admin_session_expiry ON admin_session(expires_at);
CREATE TABLE IF NOT EXISTS admin_login_attempt (
  id TEXT PRIMARY KEY,
  ip_hash TEXT NOT NULL,
  attempted_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_admin_login_attempt_window ON admin_login_attempt(ip_hash,attempted_at);


-- v1.10 reusable calendar dimension for trip-independent master-data hydration.
CREATE TABLE IF NOT EXISTS calendar_date (
  calendar_date TEXT PRIMARY KEY,
  calendar_year INTEGER NOT NULL,
  calendar_month INTEGER NOT NULL,
  day_of_month INTEGER NOT NULL,
  day_of_week INTEGER NOT NULL,
  day_name TEXT NOT NULL,
  month_name TEXT NOT NULL,
  quarter INTEGER NOT NULL,
  iso_week INTEGER NOT NULL,
  is_weekend INTEGER NOT NULL CHECK(is_weekend IN (0,1))
);
CREATE INDEX IF NOT EXISTS idx_calendar_date_year_month ON calendar_date(calendar_year,calendar_month,calendar_date);

-- v1.11 cached-only flight observations from Travelpayouts Data API.
-- This is separate from flight_search/flight_itinerary because these fares are
-- anonymous cached market observations, not party-specific live search results.
CREATE TABLE IF NOT EXISTS cached_fare_observation (
  id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  origin_airport TEXT NOT NULL,
  destination_airport TEXT NOT NULL,
  destination_id TEXT REFERENCES destination(id) ON DELETE SET NULL,
  depart_date TEXT NOT NULL,
  return_date TEXT,
  trip_duration_days INTEGER,
  trip_class INTEGER,
  price REAL NOT NULL CHECK(price > 0),
  currency TEXT NOT NULL,
  stops INTEGER,
  provider_agent TEXT,
  found_at TEXT NOT NULL,
  retrieved_at TEXT NOT NULL,
  actual INTEGER NOT NULL DEFAULT 0 CHECK(actual IN (0,1)),
  source_payload_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE(provider,origin_airport,destination_airport,depart_date,return_date,price,found_at)
);
CREATE INDEX IF NOT EXISTS idx_cached_fare_route_date
  ON cached_fare_observation(origin_airport,destination_airport,depart_date,found_at DESC);
CREATE INDEX IF NOT EXISTS idx_cached_fare_destination_found
  ON cached_fare_observation(destination_id,found_at DESC);

-- v1.12 trip-independent global fare refresh jobs.
-- Deliberately has no trip_search foreign key: the global BLR fare cache is
-- refreshed for the destination catalogue, not for an individual itinerary.
CREATE TABLE IF NOT EXISTS global_fare_refresh_job (
  id TEXT PRIMARY KEY,
  origin_airport TEXT NOT NULL DEFAULT 'BLR',
  status TEXT NOT NULL,
  requested_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  progress_message TEXT,
  summary_json TEXT NOT NULL DEFAULT '{}',
  error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_global_fare_refresh_requested
  ON global_fare_refresh_job(requested_at DESC);


-- v1.13 route-level cached-fare coverage. A successful empty response is
-- distinct from a route that has never been queried or a failed request.
CREATE TABLE IF NOT EXISTS fare_route_coverage (
  id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  origin_airport TEXT NOT NULL,
  destination_airport TEXT NOT NULL,
  request_signature TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('success_with_rows','success_empty','failed')),
  attempted_at TEXT NOT NULL,
  succeeded_at TEXT,
  provider_row_count INTEGER NOT NULL DEFAULT 0,
  observations_inserted INTEGER NOT NULL DEFAULT 0,
  error_message TEXT,
  request_params_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE(provider,origin_airport,destination_airport,request_signature)
);
CREATE INDEX IF NOT EXISTS idx_fare_route_coverage_freshness
  ON fare_route_coverage(origin_airport,status,attempted_at);


-- Cached fare observations are route-level facts and can apply to multiple
-- destination catalogue entries that intentionally share a gateway airport.
CREATE TABLE IF NOT EXISTS cached_fare_destination_map (
  fare_observation_id TEXT NOT NULL REFERENCES cached_fare_observation(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  PRIMARY KEY(fare_observation_id,destination_id)
);
CREATE INDEX IF NOT EXISTS idx_cached_fare_destination_map_destination
  ON cached_fare_destination_map(destination_id,fare_observation_id);


-- v1.14 Phase 2 F4: explicit ancillary full-party trip cost components.
-- Amounts are total trip amounts in the parent trip currency. Unknown values
-- are stored as NULL; not_applicable is an explicit zero-cost assertion.
CREATE TABLE IF NOT EXISTS trip_cost_component (
  id TEXT PRIMARY KEY,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  category TEXT NOT NULL CHECK(category IN (
    'meals','local_transport','transfers','activities','baggage',
    'visa','insurance','taxes_fees','forex_fees','other'
  )),
  scope TEXT NOT NULL CHECK(scope IN ('mandatory','discretionary')),
  label TEXT NOT NULL,
  amount REAL,
  currency TEXT NOT NULL,
  evidence_status TEXT NOT NULL CHECK(evidence_status IN (
    'user_estimate','provider_observed','official_source','unknown','not_applicable'
  )),
  source_name TEXT,
  source_url TEXT,
  observed_at TEXT,
  notes TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CHECK(amount IS NULL OR amount >= 0),
  CHECK((evidence_status='unknown' AND amount IS NULL) OR
        (evidence_status='not_applicable' AND amount=0) OR
        (evidence_status IN ('user_estimate','provider_observed','official_source') AND amount IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_trip_cost_component_trip_destination
  ON trip_cost_component(trip_search_id,destination_id,category,scope);


-- v1.15 Phase 2 F7: optional visa fee and processing evidence linked to an
-- immutable passport/destination assessment snapshot.
CREATE TABLE IF NOT EXISTS visa_assessment_detail (
  snapshot_id TEXT PRIMARY KEY REFERENCES visa_assessment_snapshot(id) ON DELETE CASCADE,
  visa_fee_amount REAL,
  visa_fee_currency TEXT,
  processing_days_min INTEGER,
  processing_days_max INTEGER,
  recommended_lead_days INTEGER,
  CHECK(visa_fee_amount IS NULL OR visa_fee_amount >= 0),
  CHECK(visa_fee_currency IS NULL OR length(visa_fee_currency) = 3),
  CHECK(processing_days_min IS NULL OR processing_days_min >= 0),
  CHECK(processing_days_max IS NULL OR processing_days_max >= 0),
  CHECK(recommended_lead_days IS NULL OR recommended_lead_days >= 0),
  CHECK(processing_days_min IS NULL OR processing_days_max IS NULL OR processing_days_min <= processing_days_max)
);


-- v1.16 Phase 2 F7: operator-triggered live captures from allowlisted official sources.
-- Captured page text is untrusted evidence and is never itself a visa assessment.
CREATE TABLE IF NOT EXISTS visa_source_observation (
  id TEXT PRIMARY KEY,
  registry_id TEXT REFERENCES visa_source_registry(id) ON DELETE SET NULL,
  trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  passport_nationality TEXT NOT NULL,
  source_url TEXT NOT NULL,
  source_host TEXT,
  retrieved_at TEXT NOT NULL,
  http_status INTEGER,
  content_type TEXT,
  page_title TEXT,
  extracted_text TEXT,
  content_sha256 TEXT,
  fetch_status TEXT NOT NULL CHECK(fetch_status IN ('success','failed')),
  error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_visa_source_observation_lookup
  ON visa_source_observation(trip_search_id,destination_id,passport_nationality,retrieved_at DESC);


-- v1.17 Phase 2 F7: maintained passport/destination official source registry.
-- Entries are operator-curated; no country policy or official domain is inferred.
CREATE TABLE IF NOT EXISTS visa_source_registry (
  id TEXT PRIMARY KEY,
  passport_nationality TEXT NOT NULL,
  destination_country_code TEXT NOT NULL,
  source_authority TEXT NOT NULL,
  source_type TEXT NOT NULL CHECK(source_type IN ('government','embassy')),
  source_url TEXT NOT NULL,
  source_host TEXT NOT NULL,
  check_interval_hours INTEGER NOT NULL DEFAULT 168 CHECK(check_interval_hours BETWEEN 1 AND 8760),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
  last_checked_at TEXT,
  last_fetch_status TEXT CHECK(last_fetch_status IS NULL OR last_fetch_status IN ('success','failed')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(passport_nationality,destination_country_code,source_url)
);
CREATE INDEX IF NOT EXISTS idx_visa_source_registry_due
  ON visa_source_registry(passport_nationality,destination_country_code,enabled,last_checked_at);

-- Usual weather per calendar day, averaged over past years. Not a forecast.
CREATE TABLE IF NOT EXISTS destination_climate (
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  month_day TEXT NOT NULL,
  mean_temp_c REAL NOT NULL,
  precipitation_mm REAL,
  years_observed INTEGER NOT NULL,
  last_year INTEGER NOT NULL,
  provider TEXT NOT NULL,
  retrieved_at TEXT NOT NULL,
  PRIMARY KEY(destination_id,month_day)
);
CREATE INDEX IF NOT EXISTS idx_destination_climate_day ON destination_climate(month_day);

-- The cheapest live round trip for one adult on a few sample dates per month.
-- Averaged into a usual fare per month; no price means Google listed none.
CREATE TABLE IF NOT EXISTS fare_sample (
  destination_id TEXT NOT NULL REFERENCES destination(id) ON DELETE CASCADE,
  origin_airport TEXT NOT NULL,
  depart_date TEXT NOT NULL,
  return_date TEXT NOT NULL,
  price REAL CHECK(price > 0),
  currency TEXT NOT NULL,
  stops INTEGER,
  provider TEXT NOT NULL,
  searched_at TEXT NOT NULL,
  PRIMARY KEY(destination_id,origin_airport,depart_date,return_date,currency)
);
