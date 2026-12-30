# v0.9 release notes

- Added SQLite-persisted `sync_job` and `sync_job_task` state.
- Added authenticated on-demand sync initiation and progress APIs.
- Added background execution, stage-level retries, progress tracking and duplicate-active-job protection.
- Added process restart handling: queued jobs are resubmitted; interrupted running tasks are marked failed for transparent recovery.
- Wired the scoring refresh as a built-in stage; external provider stages remain pluggable and visibly skipped until configured.
- Added configuration and deployment guidance for single-process operation, HTTPS and future shared queue migration.
- 30 automated tests pass; compileall passes; API enqueue/poll smoke test reaches 100% progress.
