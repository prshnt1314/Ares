-- ARES v1.6 additive migration: append-only, source-attributed visa evidence.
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
CREATE INDEX IF NOT EXISTS idx_visa_snapshot_trip_dest_nationality
  ON visa_assessment_snapshot(trip_search_id,destination_id,passport_nationality,recorded_at DESC);
