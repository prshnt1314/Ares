-- ARES v1.3 additive migration: append-only trip cost estimate snapshots.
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
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trip_cost_estimate_batch ON trip_cost_estimate(batch_id);
CREATE INDEX IF NOT EXISTS idx_trip_cost_estimate_trip_time ON trip_cost_estimate(trip_search_id,created_at DESC);
