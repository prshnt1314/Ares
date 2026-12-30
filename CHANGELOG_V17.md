# Changelog — ARES Phase 1 Fare Radar MVP (v1.9.0)

- Fixed fare-history trend query to select party-size columns and group by destination/route as well as month, duration, party, quote scope, stops and currency.
- Use one lowest quote per observation date for comparable percentile statistics; expose raw snapshot and distinct-date counts separately. Cabin class is part of both trend grouping and deal comparability. Flight sync now applies the configured default cabin class.
- Persist human-readable sync progress messages and expose them through job and history APIs.
- Add destination, flight and hotel progress messages and warnings for empty provider responses or unmapped destination airports.
- Include provider and source-observation metadata in deal evidence.
- Add Argon2id administrator password verification, short-lived HTTP-only sessions, logout, in-memory login throttling, CORS configuration and protected settings/profile/privileged mutation endpoints.
- Add Next.js frontend for separate destination discovery and selected-destination refresh, basic partial cost estimate display, fare history, settings/household profile, sync progress/history, administrator login and read-only referral-code view.
- Add Cloudflare OpenNext configuration and frontend build CI.
- No live provider calls, Turso validation or production deployment performed by this change.
