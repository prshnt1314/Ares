# ARES Personal Travel Fare Radar v1.9.0

ARES is a personal, single-household travel discovery and fare-intelligence application. The default origin is Bengaluru (BLR), and the default display currency is INR. It is not a booking engine: prices and availability are indicative observations, not guarantees. Data refresh is on demand only; there are no scheduled scans.

## Architecture

- Backend: Python + FastAPI, intended for Render.
- Database: Turso/libSQL primary, SQLite local/reference.
- Frontend: Next.js + TypeScript, deployed through OpenNext to Cloudflare.
- Optional object storage: Cloudflare R2.
- Provider adapters: SerpApi Google Travel Explore / Google Flights / Google Hotels, Open-Meteo, Frankfurter and optional Overpass.

## Phase 1 functionality

- Editable home airport, nationality, budgets, travel duration/months, date flexibility, nonstop preference, hotel tier, default cabin class, general preferences and household traveller profile.
- On-demand destination discovery followed by scoped flight/stay refresh of selected destinations; flight searches use the configured default cabin.
- Append-only flight observations and route/month/duration/party-comparable fare history.
- Explainable airfare classification, evidence timestamps, source observation IDs and freshness.
- Partial flight-plus-accommodation estimates and budget qualification remain clearly labelled; they are not all-in trip budgets.
- Durable sync jobs with stage progress, human-readable progress messages, retry outcomes, partial failures and sync history.
- Argon2id administrator session login and protected private settings/profile/sync operations.
- Read-only referral-code sharing with latest observed fare and fetch time.
- Responsive frontend screens: Discover, basic partial trip-cost estimates, Fare history, Settings, Shared view and sync activity.

## Backend local development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python -c "from ares.database import connect_database, execute_script; c=connect_database('ares.sqlite'); execute_script(c, open('schema.sql').read()); c.commit(); c.close()"
uvicorn ares.api.app:app --host 127.0.0.1 --port 8000
```

For Turso, install `requirements-turso.txt`, configure `ARES_DATABASE_URL` and `TURSO_AUTH_TOKEN`. Keep all provider and database credentials in the backend deployment secret store.

Generate an Argon2id admin password hash:

```bash
python -c "from argon2 import PasswordHasher; print(PasswordHasher().hash('use-a-long-unique-password'))"
```

Configure `ARES_ADMIN_USERNAME`, `ARES_ADMIN_PASSWORD_HASH`, `ARES_COOKIE_SECURE=true`, `ARES_COOKIE_SAMESITE=none` when frontend/API are cross-site, and `ARES_CORS_ORIGINS` with the exact frontend origin. Prefer a custom same-site frontend/API domain. Legacy Basic authentication is retained only as a temporary migration fallback.

## Frontend

```bash
cd frontend
cp .dev.vars.example .env.local
npm install
npm run dev
```

Set `NEXT_PUBLIC_ARES_API_URL` to the FastAPI origin. The backend must allow the exact frontend origin in `ARES_CORS_ORIGINS`. For local development, set `ARES_COOKIE_SECURE=false`.

Cloudflare preview/deploy:

```bash
npm run preview
npm run deploy
```

See [frontend/README.md](frontend/README.md) for deployment details.

## API documentation

- `API_DESIGN_V17.md`: current Phase 1 API, session, sync progress, fare-history and share-view details.
- `API_DESIGN_V16.md`: prior budget-aware deal contract.

## Validation

```bash
python -m compileall -q ares scripts tests
python -m unittest discover -s tests -v
```

GitHub Actions validates Python 3.11/3.12 and builds the frontend. Automated provider tests are mocked; no paid provider calls are expected.

## Important limitations and release gates

- Hotel price extraction remains inconsistent across destinations and occupancy can be provider-unspecified. Phase 0 is complete; these are documented provider limitations/follow-ups, not a reason to repeat Phase 0.
- F4 remains partial flight-plus-stay evidence. Meals, local transport, attractions, baggage add-ons, visa, insurance, taxes and other costs are not a complete all-in estimate.
- F5 baggage/friction and F6 usable-time outputs expose provider evidence and unknowns; current provider ingestion may still lack return-leg schedules.
- F7 visa evidence is manually/source supplied and must be checked against official government sources.
- Admin sessions and login rate limiting are in process memory. Run one backend worker/instance; use a shared session store and distributed rate limiting before horizontal scaling.
- Live SerpApi verification, live Turso migration/transaction checks, Cloudflare deployment and end-to-end browser testing are not claimed by CI. No production deployment is included.
- Referral-code resolution is read-only; codes should be treated as bearer links and shared only with intended viewers.

## Roadmap

Phase 0 — data feasibility: completed 29 December 2026.

Phase 1 — Fare Radar MVP: implementation complete on the feature branch; backend CI (74 tests on Python 3.11/3.12) and Cloudflare frontend build pass. PR #12 is open for review. Live provider/Turso validation, deployment configuration and browser end-to-end verification remain release gates.

Phase 2 — complete true-cost and deal intelligence (F4–F7).

Phase 3 — watchlist and feedback (F8/F16).

Phase 4 — long-weekend finder and trip planning (F9/F10).

Phase 5 — enrichment (F11–F15).
