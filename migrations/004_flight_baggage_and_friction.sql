-- v1.4 F5 baggage and journey-friction evidence fields.
-- Apply once to databases created before the v1.4 schema.
ALTER TABLE flight_itinerary ADD COLUMN baggage_status TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE flight_itinerary ADD COLUMN baggage_evidence_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE flight_itinerary ADD COLUMN friction_json TEXT NOT NULL DEFAULT '{}';
