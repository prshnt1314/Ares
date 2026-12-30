# ARES v1.0.0

- Added a database connection factory for local SQLite and optional remote Turso/libSQL via `libsql-py`.
- Updated repository, scoring, sync-job persistence and API database access to use the connection factory.
- Added a schema initializer that can target either SQLite or a configured Turso database.
- Added bounded legacy travel-search, Open-Meteo archive/forecast and Frankfurter reference FX clients. The legacy travel-search client has since been retired.
- Added optional Turso dependency and environment configuration examples.
- Kept the v0.9 on-demand sync API, Basic authentication, retry policy and visible skipped-stage semantics.
- Added provider/database tests; 35 tests pass locally.

## Explicit limitations

- Provider clients are not yet wired into the five sync stages; absent handlers still show as skipped.
- Turso connection and schema initialization require the user's database URL/token and were not live-tested here.
- No provider API calls or credits were consumed by tests.
- The in-process sync executor still requires a single API process/instance.
