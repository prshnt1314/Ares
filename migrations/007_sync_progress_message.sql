-- Add human-readable stage progress to durable sync jobs.
ALTER TABLE sync_job ADD COLUMN progress_message TEXT;
