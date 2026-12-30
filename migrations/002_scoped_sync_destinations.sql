-- ARES v1.2.1 additive sync-scope metadata migration.
ALTER TABLE sync_job ADD COLUMN scope_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE sync_job ADD COLUMN destination_ids_json TEXT NOT NULL DEFAULT '[]';
