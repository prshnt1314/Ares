# ARES v0.8 — Destination Intelligence API

## Scope

FastAPI read/API boundary over the existing SQLite-compatible ARES schema. It exposes trip creation, destination discovery, destination profiles, flight quotes, explicitly associated accommodation offers, score breakdowns and six-character share codes.

This is an integration-ready reference API, not a production deployment. The implementation uses SQLite as the local reference backend. A Turso/libSQL repository adapter, background sync worker, sync authentication, request throttling, production CORS policy, observability and deployment configuration remain deployment tasks.

## Run locally

```bash
python -m pip install -r requirements.txt
# Initialize the schema (or replay the Phase 0 archives first)
python init_local_db.py
ARES_DB_PATH=ares.sqlite python -m ares.api
```

Default: `http://127.0.0.1:8000`. OpenAPI docs: `/docs`.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | API/database health |
| POST | `/api/trips` | Create trip and party |
| GET | `/api/trips/{trip_id}` | Trip and party details |
| GET | `/api/trips/{trip_id}/destinations` | Paginated destination results; sort by desirability, confidence or discovery order |
| GET | `/api/destinations/{destination_id}` | Destination, experience profile, attractions and latest enrichment run |
| GET | `/api/destinations/{destination_id}/flights` | Flight quote observations; optional `trip_id` filter |
| GET | `/api/destinations/{destination_id}/stays` | Hotel offers with explicit destination association only |
| GET | `/api/trips/{trip_id}/scores` | Score components, weights and confidence breakdown |
| POST | `/api/trips/{trip_id}/share` | Create a six-character alphanumeric share code |
| GET | `/api/share/{code}` | Resolve read-only shared trip summary |

### Create trip example

```json
{
  "origin_airport": "BLR",
  "outbound_date": "2027-04-12",
  "return_date": "2027-04-18",
  "currency": "INR",
  "adults": 2,
  "children": 2,
  "child_ages": [8, 2],
  "preferences": {"holiday_style": "relaxed_family"}
}
```

## Data semantics

- Prices remain indicative observations with provider quote scope and currency preserved.
- Outbound and return candidate prices are never added together.
- Hotel tax and occupancy uncertainty remain explicit.
- Hotel offers are returned only when `accommodation_destination` contains an explicit association. v0.7 replay data does not yet populate this crosswalk, so a valid response can contain an empty list.
- Scores may be null when evidence is insufficient. Desirability and evidence confidence are separate.
- Share codes provide read-only access to a trip summary; they do not expose credentials or sync controls.

## Security / production checklist

1. Put API behind TLS and configure trusted CORS origins at the deployment layer.
2. Add rate limiting to trip creation and share-code creation/resolution.
3. Add owner authorization for trip mutation and share-code revocation. This reference has no user-login system by product decision.
4. Protect any future sync trigger with the separate sync username/password gate; never expose provider credentials to the browser.
5. Run provider sync in a background job queue and expose job status separately; do not hold HTTP requests open during Overpass/SerpApi calls.
6. Add expiry/revocation management and a sufficiently long random token if public sharing needs stronger abuse resistance. Six-character codes are convenient, not a high-entropy secret.
7. Implement the same repository contract using Turso/libSQL before Render production deployment; current API SQL is SQLite reference code.
8. Add structured logs, metrics, health/readiness probes, backups and migration versioning.

## Deliberately not included

- `POST /sync`: no live sync worker or authentication contract is configured yet.
- Scheduled sync: product decision remains on-demand only.
- User accounts/login.
- Live Turso connectivity or Cloudflare R2 upload.
- Destination hotel matching by fuzzy text. Ambiguous hotel-to-destination mappings must not leak offers into the wrong city.
