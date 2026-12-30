# ARES v1.1.0 — Provider-to-database sync handlers

## What changed
- Wired SerpApi Google Travel Explore, Google Flights and Google Hotels to the existing five-stage sync pipeline when `SERPAPI_KEY` is configured.
- Added a provider sync handler module that resolves destinations, stores source observations, normalizes and persists flights/hotel offers, and preserves unknown tax/occupancy states.
- Added Open-Meteo forecast and Frankfurter reference FX persistence to destination enrichment.
- Added opt-in Overpass attraction enrichment (`ARES_OVERPASS_ENABLED=true`) with cache/rate limiting inherited from the existing client.
- Added provider-level warnings to sync job summaries. Partial provider errors now produce `completed_with_warnings`, not a misleading full-success status.
- Added mocked integration tests for discovery, flight, hotel, weather and FX persistence/idempotency.

## Configuration
- `SERPAPI_KEY`: enables destination discovery, flights and hotel stages. No key means those stages are visibly skipped.
- `ARES_OVERPASS_ENABLED`: defaults to false; enable only after setting a descriptive `ARES_OVERPASS_USER_AGENT` and considering public service capacity.
- `ARES_OVERPASS_USER_AGENT`: identify the application and provide a real contact address.
- `ARES_DATABASE_URL` + `TURSO_AUTH_TOKEN`: optional Turso/libSQL backend from v1.0.
- `ARES_SYNC_USERNAME` + `ARES_SYNC_PASSWORD`: required to enable protected on-demand sync.

## Data semantics and caveats
- Flights and hotel prices are provider observations, not guaranteed bookable quotes. Flight quote scope remains the provider's label; outbound/return prices are not added together.
- Hotel tax inclusion and occupancy remain unknown unless explicitly confirmed by the provider response.
- Open-Meteo forecasts are only available within its forecast horizon; dates outside it are reported as provider warnings rather than fabricated or silently backfilled with historical weather.
- Frankfurter values are reference FX rates, not bank/card rates.
- Overpass data is community-mapped attraction evidence, not a verified family-suitability or opening-hours guarantee.
- Raw provider payload bodies are not copied to object storage by these handlers; source observations retain payload hashes and metadata. Existing raw-store adapters remain separate.
- No real provider requests or paid API credits are used by the automated tests.

## Operational constraints
- The sync executor remains in-process. Run one API worker/instance until the queue is moved to a shared worker system.
- Turso and live provider credentials/endpoints were not available for end-to-end production verification in this build.
