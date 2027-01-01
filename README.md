# ARES Personal Travel Fare Radar v1.9.0

ARES is a destination discovery and airfare-intelligence application. Phase 1 uses Bengaluru (BLR) as its single global origin and INR as its default display currency. The primary Discover experience is a global snapshot and does not require creating a trip or entering travel dates. ARES is not a booking engine: prices and availability are indicative observations, not guarantees.

## Architecture

- Backend: Python + FastAPI, intended for Render.
- Database: Turso Cloud primary (official `turso_serverless` Python driver), SQLite local/reference.
- Frontend: Next.js + TypeScript, deployed through OpenNext to Cloudflare.
- Optional object storage: Cloudflare R2.
- Data sources: ARES curated destination catalogue, cached Travelpayouts/Aviasales fare observations, Open-Meteo, Frankfurter and optional Overpass.

## Phase 1 functionality

- Editable passport nationality, budgets, travel duration/months, date flexibility, stops, cabin class, general preferences and household traveller profile. Bengaluru is the only origin, so the home airport setting is hidden.
- Global destination discovery from the maintained ARES curated catalogue; the public /api/discover snapshot is independent of trip IDs and reports the lowest positive cached fare observed from BLR where available.
- Destinations without qualifying fare observations remain visible and are explicitly labelled; absence of a cached fare is not interpreted as absence of flights.
- Administrator-triggered global BLR fare refresh is queued and tracked independently of trip creation through the protected `/api/global-fare-refresh` job API.
- Cached flight fare observations are imported separately from the Travelpayouts/Aviasales Data API. A cache miss remains unavailable. Live fares are searched only by an administrator's Resync.
- The legacy trip-based planning and itinerary workflows are retained temporarily under /legacy while the product migration proceeds; they are not required for global destination discovery.
- Hotels are not part of ARES until a usable price API exists. Totals say "hotels not included".
- Append-only flight observations and route/month/duration/party-comparable fare history.
- Explainable airfare classification, evidence timestamps, source observation IDs and freshness.
- Known trip cost (flight, visa fees and costs you enter) with the missing items listed by name, never counted as zero.
- Durable sync jobs with stage progress, human-readable progress messages, retry outcomes, partial failures and sync history.
- Argon2id administrator session login and protected private settings/profile/sync operations.
- Read-only referral-code sharing with latest observed fare and fetch time.
- Responsive frontend screens: Discover, basic partial trip-cost estimates, Fare history, Settings, Shared view and sync activity.

## Discover page: Resync, fares, score and cost

Everything lives on the Discover page (`/`). After signing in, the administrator chooses dates and travellers (`PUT /api/discover/search`), ticks destinations and presses Resync. `GET /api/discover` then returns, for each destination, the fare, score, visa answer and known cost for those dates. No trip ID is shown.

Discover lists the places in `data/destinations/curated_fallback_v1.json`, most favoured by Indian travellers first. Buttons show all of them, only India or only abroad. A place taken out of the file disappears from Discover and from the fare searches, but its stored fares stay in the database. The file names the sources behind the order. The backend adds any missing place to its database at startup, and so does `scripts/daily_fares.py`.

The trip planner (`/legacy`) is hidden: it redirects to `/` unless the frontend is built with `NEXT_PUBLIC_ARES_PLANNER=true`.

- **Resync** (`POST /api/trips/{trip_id}/resync`, administrator only) searches Google Flights for 1 to 10 chosen destinations, then updates attractions, usual weather, exchange rates, scores and watchlist alerts. It needs `ARES_FAST_FLIGHTS_ENABLED=true` on the backend. It stops after two provider failures in a row, and the page shows each reason. "Refresh cached fares" loads Travelpayouts fares and never searches Google Flights.
- **Which fare is shown:** the newest live fare for the same dates and party, whatever its age, otherwise the newest cached fare for those dates, otherwise "No fare found yet". A live fare is the round-trip total for the whole party; a cached fare is for one adult. A cached fare never replaces a live one: once the live fare is over 24 hours old it is labelled "Last live fare", and a newer cached fare is added below it. The two are never compared with each other. Departed fares are hidden.
- **Score out of 100:** flight price 40, weather 20, visa ease 20, flight convenience 15, family things to do 5. A part without data is left out and named, and the other parts are reweighted. Without a fare there is no score. Interested / Not interested moves the score by up to 8 points.
- **Weather** comes from three past years of Open-Meteo data. It loads with a destination's first Resync; requests are paced to stay under the free limit.
- **Visa answers** for Indian passports are in the repository's visa table, with sources and check dates. Check the official source before booking.
- **Trip cost** adds the flight, visa fees and the costs you enter, and compares them with your budget. Typed costs and the budget are visible only to the administrator. Exchange rates come from Frankfurter, at most once a day.

## Backend local development

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
# Local development uses SQLite by default (ARES_DATABASE_MODE=local).
python -c "from ares.database import connect_database, execute_script; c=connect_database('ares.sqlite'); execute_script(c, open('schema.sql').read()); c.commit(); c.close()"
uvicorn ares.api.app:app --host 127.0.0.1 --port 8000
```

The runtime requirements include Turso's official Python remote driver (`turso_serverless`), so the same dependency install supports SQLite development and direct Turso Cloud access. To use Turso locally, set `ARES_DATABASE_MODE=turso`, `ARES_DATABASE_URL` and `TURSO_AUTH_TOKEN`. Keep all provider and database credentials in the backend deployment secret store.

### Production backend deployment (Render)

- Build/install command: `python -m pip install --upgrade pip && python -m pip install -r requirements.txt`.
- Start command: `uvicorn ares.api.app:app --host 0.0.0.0 --port $PORT`.
- Set `ARES_DATABASE_MODE=turso` explicitly; do not rely on automatic mode selection in production.
- Set `ARES_DATABASE_URL` to the Turso database URL and `TURSO_AUTH_TOKEN` to its secret token in Render Environment.
- Set administrator credentials, cookie/CORS settings and `TRAVELPAYOUTS_TOKEN` as Render environment secrets. Never commit a real `.env` file or credentials.
- Keep one backend worker while the sync executor is in-process. Persistent database sessions do not make sync execution horizontally scalable.
- Leave `ARES_DB_PATH` unset in production; it is only for local SQLite mode.

The backend validates the selected database mode and required Turso settings at startup. Production connects directly to Turso Cloud through the official `turso_serverless` Python DB-API driver over HTTPS; local development remains on Python's built-in SQLite driver. A small row adapter preserves ARES's existing named-column access without relying on `libsql-py`'s unimplemented `row_factory`.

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

See [frontend/README.md](frontend/README.md) for frontend setup and [DEPLOYMENT_RUNBOOK.md](DEPLOYMENT_RUNBOOK.md) for the controlled staging deployment and release-verification procedure.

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

- F4 is being completed in Phase 2. The protected `POST/GET /api/trips/{trip_id}/cost-components` endpoints record full-party ancillary estimates with mandatory/discretionary scope and explicit evidence states (`user_estimate`, `provider_observed`, `official_source`, `unknown`, `not_applicable`). Amounts must use the trip currency; unknown values remain null. The destination rollup exposes full-party flight cost, mandatory known subtotal/total, and all-in known subtotal/total. Mandatory and all-in headline totals remain null until their required categories are explicitly resolved; a known subtotal is never labelled all-in.
- F5 exposes stored baggage and connection-friction evidence in the legacy trip workspace; the panel distinguishes reported fields from unknowns. Current cached-fare refresh does not ingest complete itinerary-level baggage or connection data, so coverage remains dependent on itinerary records supplied by supported integrations. F6 usable-time outputs expose provider evidence and unknowns; current provider ingestion may still lack return-leg schedules.
- F7 records passport-specific visa status, official source attribution, freshness, maximum stay, fees/currency and processing/application lead times. Insufficient-time warnings are derived only from explicitly recorded lead-time evidence and trip departure date; ARES does not automatically infer visa eligibility or scrape/verify government policy.
- Admin sessions and login rate limiting are in process memory. Run one backend worker/instance; use a shared session store and distributed rate limiting before horizontal scaling.
- PR #37 adds a Playwright browser smoke test that starts a disposable SQLite FastAPI backend and exercises Discover → observed fare → fare calendar in Chromium before the Cloudflare worker build. This is CI integration coverage, not a live Turso/provider test or production deployment.
- When Google Travel Explore returns empty results, ARES displays suggestions from `data/destinations/curated_fallback_v1.json`. This catalog is maintained in-repository, origin-agnostic and not a live ranking; destination airport mappings are used only for a subsequent user-selected exact-date fare search.
- Referral-code resolution is read-only; codes should be treated as bearer links and shared only with intended viewers.



The legacy trip workspace now includes the F4 cost planner and F5 journey-evidence review at `/legacy` after an administrator signs in and loads a trip. The cost planner records full-party destination costs, evidence status and source metadata, and displays mandatory and all-in rollups separately. The journey panel surfaces stored itinerary baggage evidence, connection-friction fields, layovers, airport changes and leg schedules. Provider claims are not independently verified, and missing baggage/connection data remains unknown. F5 currently improves review and presentation of evidence already persisted in `flight_itinerary` and `flight_leg`; it does not create new provider coverage or infer missing self-transfer, baggage or overnight details.

## Phase 2 F6 — usable holiday time and journey burden

The legacy trip workspace now extends the F5 journey-evidence review with F6 usable-time metrics. The existing `GET /api/trips/{trip_id}/usable-time` endpoint reports outbound and return provider-reported leg duration separately, elapsed journey time when explicit-offset timestamps exist, derived connection time, and the elapsed destination window. It also surfaces late-night timestamp warnings for operator review. The destination window is elapsed time between outbound arrival and return departure; it is not sightseeing time.

Trusted provider adapters can persist the complete currently known leg set through the protected endpoint:

```http
PUT /api/trips/{trip_id}/itineraries/{itinerary_id}/legs
```

The request carries `legs[]` with `leg_type` (`outbound` or `return`), `leg_order`, airport codes, departure/arrival timestamps, provider-reported duration, optional segment details and optional `source_observation_id`. The endpoint replaces the itinerary's leg set atomically, verifies itinerary ownership, validates ISO-8601 timestamps and rejects duplicate direction/order pairs. Provider adapters must submit the complete currently known set rather than a partial patch. Source observation references preserve provenance when supplied.

F6 deliberately does not manufacture a return schedule from cached fare rows. A missing return leg remains missing, and a journey assessment remains partial. Naive local timestamps are retained but are not converted or used to calculate elapsed time; a complete elapsed journey and destination window require explicit UTC offsets. Connection time is calculated as elapsed journey time less provider-reported leg durations and is withheld if the arithmetic is inconsistent. Late-night flags use the displayed timestamp clock and are prompts to verify airport-local time, not timezone conversion or ground-transport availability.


## Phase 2 F7 — passport-specific visa and entry intelligence

The legacy trip workspace includes a visa evidence panel for each destination and the selected passport nationality. Operators can record visa-free, eVisa, visa-on-arrival, visa-required, transit-visa-may-apply or unknown status, maximum stay, entry conditions, source authority and URL, source type, confidence, publication/check dates and validity.

Optional fee amount/currency, processing-time range and recommended application lead time are stored in the append-only `visa_assessment_detail` record linked to the immutable visa snapshot. Amount and currency must be supplied together; processing ranges are validated. High-confidence assessments require a government or embassy source, and non-unknown statuses require an HTTPS source URL; source authority is captured when supplied. These checks validate record shape and provenance claims only. The protected live source-capture endpoint can retrieve a current page from an explicitly allowlisted official host, retain its extracted text and SHA-256 digest, and record retrieval time. It does not interpret the page or independently authenticate the authority.

The read endpoint reports evidence freshness (90 days by default, configurable up to 365) and derives an insufficient-application-time warning only when the recorded recommended lead time (or, if absent, recorded maximum processing time) exceeds the days remaining before the trip's outbound date. This is a prompt to verify urgent-processing options, not a guarantee that an application can or cannot be completed. Unknown, stale, or missing evidence is never interpreted as visa-free. Visa fees are recorded as published and are not automatically converted into the trip currency.

The API is:
- `GET /api/trips/{trip_id}/visa?passport_nationality=IND&freshness_days=90`
- `POST /api/trips/{trip_id}/visa` (administrator-authenticated; append-only snapshot)


### Live official visa-source capture (v1.16)

The administrator-facing F7 panel can fetch an official source page on demand using `POST /api/trips/{trip_id}/visa/source-observations`. Configure `ARES_VISA_OFFICIAL_HOSTS` on the backend as a comma-separated list of exact approved hostnames (for example, `immigration.example.gov,consular.example.gov`). Only exact configured hostnames are accepted; subdomains must be listed separately and no host is implicitly trusted. The endpoint is administrator-authenticated and requires the destination to belong to the trip.

ARES only retrieves HTTPS on port 443, rejects embedded URL credentials, resolves the host and rejects non-public IP addresses, pins the HTTPS connection to the validated public IP while retaining TLS hostname verification, and refuses redirects. Only HTML/plain-text responses up to 1 MB are captured; extracted text is limited to 30,000 characters. Captures are append-only records in `visa_source_observation` with URL, host, retrieval time, HTTP status, title, extracted text and SHA-256 of the original response bytes. Failed fetches are also recorded.

The fetch is live at the time the operator triggers it; it is not a continuously monitored feed and does not establish that the source is legally authoritative or current. Government websites may require JavaScript, block automated requests or return content that cannot be extracted. In those cases ARES records a failed capture and the operator must open the source manually. Captured page text is untrusted reference material: it never updates `visa_assessment_snapshot` or `visa_assessment_detail`, and it never changes a visa status, fee, processing time or confidence. The operator must review the page and separately save a passport-specific evidence snapshot. No IATA/Timatic integration or universal country-policy database is included in this increment.

Visa policy changes, nationality-specific exceptions, transit rules, passport validity, airline document checks and border decisions must be confirmed against the relevant official government/embassy authority before travel. The panel is a sourced evidence register, not legal advice or an entry guarantee.

## Product delivery status

The repository contains implementation work across the PRD phases, but feature presence is distinct from release acceptance. Phase 0 is complete. Phase 1 implementation and disposable-backend browser smoke coverage are merged; live Turso, controlled provider, production configuration and staging deployment gates remain. Phase 2 true-cost/deal capabilities retain documented evidence and provider limitations; do not interpret them as a complete all-in trip budget.

## Release readiness and operating constraints

- Administrator session tokens and failed-login throttling records are persisted in the configured database. Use Turso for persistence across Render restarts/instances; SQLite remains the local reference.
- Keep one API worker/instance while the sync executor remains in-process. Persistent sessions do not make sync execution horizontally scalable.
- Configure ARES_ADMIN_USERNAME, an Argon2id ARES_ADMIN_PASSWORD_HASH, ARES_COOKIE_SECURE=true, appropriate ARES_COOKIE_SAMESITE, exact ARES_CORS_ORIGINS, ARES_DATABASE_URL, and TURSO_AUTH_TOKEN.
- Legacy HTTP Basic authentication remains a compatibility fallback when ARES_SYNC_PASSWORD is configured; remove that variable after confirming all clients use cookie sessions.
- Provider integration tests are mocked. Live cached-fare coverage, live Turso behavior, Cloudflare deployment and end-to-end browser behavior require controlled environment verification.
- F4 is not an all-in budget: baggage add-ons, meals, local transport, attractions, insurance and taxes stay unknown until entered.
- F5/F6 expose evidence and unknowns where provider schedules do not support reliable friction or usable-time calculations. F7 visa evidence must be checked against official government sources.
- Season scoring is weather-only: usual weather from past years, not a forecast. Forex estimates use reference FX plus explicit assumptions, not a card issuer quote.


## Trip-independent master-data hydration

ARES keeps reference data separate from user trip searches. The initial master
CSV export contains the curated destination/airport catalogue and a calendar
date dimension; it does **not** contain flight fares. Those
prices depend on exact origin, destination, travel dates, party size, cabin and
provider availability, so they are fetched only after a user submits an exact
search.

Generate the full 2027 date dimension and destination master:

```bash
python scripts/export_master_data.py
```

This writes `data/master/destinations.csv` and
`data/master/calendar_dates.csv`. Validate the files, then load local SQLite:

```bash
python scripts/import_master_data.py --dry-run
python scripts/import_master_data.py --database ares.sqlite
```

Load the same CSVs into Turso (install `requirements.txt` first):

```bash
# PowerShell
$env:ARES_DATABASE_MODE = "turso"
$env:ARES_DATABASE_URL = "libsql://<your-database>.turso.io"
$env:TURSO_AUTH_TOKEN = "<your-token>"
python scripts/import_master_data.py
```

For a rolling 365-day refresh, regenerate the calendar file with an explicit
start date; for example:

```bash
python scripts/export_master_data.py --start-date 2028-01-01 --days 365
python scripts/import_master_data.py
```

The importer is idempotent: destination identity is resolved through the same
resolver used by live discovery (IATA codes are stable keys), and calendar rows
are upserted by date. Re-running the importer updates the calendar without
creating duplicate destination records. No external fare searches are made by either
script. The curated catalogue is the current repository master, not a claim
that all global destinations are covered.

## Schema initialization and upgrade model

`schema.sql` is the canonical idempotent schema definition and is applied by the application at startup to an existing local or remote database. Some additive compatibility helpers also handle older table/column shapes. When a column is added to an existing table, also list it in `ADDITIVE_COLUMNS` in `ares/database.py` so that existing databases receive it at startup. The numbered files in `migrations/` (001–006) are historical SQL files; the current startup path does not execute them through a numbered migration runner, and there is no migration ledger or required migration 007. Do not apply or invent a numbered migration based on the old checkpoint. Before a production upgrade, compare the target database with the canonical schema and verify the startup compatibility path using a dedicated disposable Turso database.

## Database mode

Set `ARES_DATABASE_MODE=local` to use SQLite at `ARES_DB_PATH`. Set `ARES_DATABASE_MODE=turso` to use the remote database at `ARES_DATABASE_URL` with `TURSO_AUTH_TOKEN`. If the mode is omitted, legacy auto-selection remains: a configured remote URL selects Turso; otherwise ARES uses local SQLite.

## Global cached fare refresh (Travelpayouts)

ARES performs a trip-independent global refresh from the maintained destination master. It requests each unique primary mapped airport route from the BLR origin and records route coverage independently of fare rows. It is not limited to the historical 50-destination shortlist.

Configure `TRAVELPAYOUTS_TOKEN` only in the backend environment or local `.env`; never commit the token. The provider endpoint returns cached Aviasales observations, not live flight searches. Empty results are cache misses, and missing dates are unobserved—not proof that flights are unavailable. See the route-level coverage and fare-calendar sections below for the status semantics and freshness model.

## Daily live fares from your own computer

Google does not give flight results to the Render server, but fast-flights works from a home computer. `scripts/daily_fares.py` searches there the places you marked "Interested" on Discover, or the 10 most favoured if you marked none, for the dates and travellers saved on Discover, and saves the fares straight to the live database.

1. Install once: `python -m pip install -r requirements.txt`.
2. Create `.env` in the repository folder (Git ignores it) with the two values Render has: `ARES_DATABASE_URL=...` and `TURSO_AUTH_TOKEN=...`. The token can change the live database, so keep it private.
3. On Discover, sign in, choose dates and travellers, and press "Save dates only".
4. Try two destinations with `python scripts/daily_fares.py --limit 2`, then run it without `--limit`. A run of 10 places takes about 5 minutes. `--limit 49` allows more places.

With `--samples 20` a run also takes 20 samples for the **usual fare per month**: the cheapest economy round trip for one adult, once per destination and month, leaving on a random day and returning 3 to 10 days later. All places and months would need about 540 searches, more than Google is likely to allow, so this is off by default. Discover shows the average of a month's samples from the last 90 days, multiplied by the number of travellers.

Searches are 30 seconds apart. The script stops after two failures in a row, or at once when Google shows its "Verifying..." robot check, which can also happen on a home computer. Wait a few hours then. Fares are saved one by one, so running it again continues where it stopped. To run it every day at 9 AM:

- **Windows** (from the repository folder, in Command Prompt): `schtasks /create /tn "Ares daily fares" /sc daily /st 09:00 /tr "cmd /c cd /d \"%cd%\" && python scripts\daily_fares.py > daily_fares.log 2>&1"`
- **macOS or Linux** (add with `crontab -e`): `0 9 * * * cd /path/to/ares && python3 scripts/daily_fares.py > daily_fares.log 2>&1`

The computer must be on and awake at that time. If you installed the packages in a virtual environment, use its Python in place of `python`.

## Place guides

`data/guides/places/` holds one file per place: ratings from 1 to 5 (adults, kids, stroller, Indian or vegetarian food, hassle, photos), everyday prices, things to do, photo spots and warnings. Every fact names its source. The ratings are an editorial judgement from those sources, and a rating without a source is shown as "Not rated". `GET /api/destinations/{id}/guide` adds the exchange rate, and Discover opens the guide in a popup from the place's name or its "Place guide" button. The guides do not affect the ranking yet.

To resync the guides, run `python scripts/check_guides.py --links` to see which are oldest, which have gaps and which sources no longer open. Read those sources again, correct the place's file and set its `checked_at` to today. A guide that was checked more than 180 days ago says so in the popup. The server refuses to load a fact without a listed source.

## On-demand live flight search (fast-flights)

ARES includes an optional Google Flights search adapter using the MIT-licensed `fast-flights==3.1.0` package. It is separate from Travelpayouts: Travelpayouts remains the cached global fare radar, while fast-flights performs an explicit, trip-specific round-trip search.

Enable it only when you intend to use live scraping:

```bash
ARES_FAST_FLIGHTS_ENABLED=true
```

An optional outbound proxy can be configured with `ARES_FAST_FLIGHTS_PROXY`. Keep proxy credentials in the backend's secret environment; never put them in frontend variables or commit them. The provider is disabled by default and is not part of scheduled/global fare refresh.

The protected endpoint searches one destination at a time using the trip's saved origin, dates, party and currency:

```http
POST /api/trips/{trip_id}/live-flights
Content-Type: application/json

{
  "destination_id": "destination-id",
  "travel_class": "economy",
  "max_results": 10
}
```

The caller must have an administrator session. A destination must belong to the trip and have a mapped primary airport. The package supports at most nine passengers; ARES rejects larger parties rather than silently changing the passenger mix. For travellers under age 2, the operator must explicitly classify each infant as travelling in their own seat or on an adult's lap; ARES never guesses this from age alone. A destination can be searched once per minute, and only one live Google Flights request is allowed at a time per backend process. Search calls and failures are recorded in `api_call_log`; successful responses are retained in `source_observation`, `flight_search`, `flight_itinerary` and `flight_leg`.

Important data limitations:
- This is scraped Google Flights data, not an official Google or airline API. Requests can be blocked, challenged, rate-limited or broken by upstream page changes. A provider error is not evidence that no flights exist.
- A successful empty result means only that this provider returned no options for that request; it is not a universal availability conclusion.
- The package returns airport-local date/time values without UTC offsets. ARES works out elapsed time from each airport's time zone when the airport is known.
- Each price is stored as the round-trip total for the whole party (`round_trip_total`), so F4 flight cost can use it. This was checked live on one route (BLR-BKK, 31 December 2026): the price for four travellers was exactly four times the one-adult price. Prices stay `unverified`, because the airline's checkout price can differ. Searches saved before this change keep `provider_unspecified` and are not used for F4.
- ARES reads both of Google's result lists, because fast-flights 3.1.0 reads only the second and so misses most nonstop flights. Results without a price are left out and counted in `skipped_unpriced`; unreadable ones are counted in `skipped_unreadable`.
- Google can block cloud servers. ARES then reports a provider error, never an empty result.
- Baggage allowance, self-transfer status, terminal changes and overnight-connection status are not inferred from the search result. They remain unknown unless separately evidenced.
- Round-trip searches currently return outbound flights only. Return-leg segments are stored only when the provider actually returns them. A missing return leg is not synthesized.
- This endpoint is an on-demand operator action, not a background refresh. Review airline booking conditions and the final checkout price before purchase.

A mock-based test suite covers query construction, segment grouping, validation, persistence, disabled mode, empty results and request throttling. CI does not make live Google requests. For a controlled live smoke test, enable the setting on a non-production deployment and submit one request for a destination with a known airport mapping.

## Route-level fare coverage (v1.13)

Global fare refresh now scans the full destination master rather than the fixed 50-card shortlist. It requests each destination's primary mapped airport route and persists request coverage in `fare_route_coverage`, independently of fare rows.

Coverage distinguishes:
- `success_with_rows`: provider request succeeded and returned cached fare rows.
- `success_empty`: provider request succeeded but its cache returned no rows. This is a cache miss, not evidence that flights are unavailable.
- `failed`: the provider request failed. This is not a cache miss and is not evidence of unavailability.

Refreshes skip recently checked routes for the same request signature. Default retry windows are 24 hours after a response with rows, 6 hours after an empty response, and 30 minutes after a failed request. Request signature includes currency, market, trip duration, cabin class and the provider's yearly/round-trip query shape. These are operational retry windows, not claims about provider cache retention or fare validity.

The coverage ledger is route-level and records provider row counts, inserted observation counts, attempt/success timestamps, request parameters and errors. It does not synthesize missing dates or create a daily fare matrix. Existing cached fare observations remain append-only. When multiple catalogue destinations share a primary gateway airport, one provider response is stored once and associated to each destination through `cached_fare_destination_map`; the global Discover read model resolves those shared observations.


## Date-level fare calendar read model

The destination fare calendar endpoint, `GET /api/destinations/{destination_id}/fare-calendar`, groups stored BLR cached fare observations by departure date. It supports a date range (up to 366 days), currency, cabin class and trip duration filters. The default calendar spans 91 days from today.

Days with qualifying stored observations are marked `observed` and show the lowest stored fare for that date and the associated return date. Days without a qualifying observation are marked `unobserved`, not sold out or unavailable. The provider's yearly cached-data response is sparse and does not certify that every date was checked, so ARES does not create synthetic daily prices or treat gaps as negative availability evidence.


## Turso release verification

Use a **dedicated disposable Turso database**, never the production database, for the opt-in remote-driver checks. Configure `ARES_TURSO_TEST_DATABASE_URL` and `TURSO_AUTH_TOKEN`, then run:

```bash
python -m unittest discover -s tests -p 'test_turso_live.py' -v
```

The test verifies that each remote connection enables foreign-key enforcement and that multi-statement transactions commit and roll back as expected. It creates uniquely named temporary tables and drops them on completion. The normal CI suite skips this test when the dedicated test URL is not configured; a passing mocked-driver test is not a substitute for this live check.


### Maintained visa source registry and due rechecks (v1.17)

F7 now supports an operator-curated registry of official source URLs keyed by passport nationality (ISO alpha-3) and destination country (ISO alpha-2). Add a registry entry from the legacy visa panel after independently verifying the issuing authority and exact official hostname. The host must be present in the backend-only `ARES_VISA_OFFICIAL_HOSTS` allowlist. Registry entries store source authority/type, URL, hostname, enabled state, recheck interval (1–8,760 hours), and last retrieval outcome. ARES does not seed or guess government URLs, nationality-specific policy, or country mappings.

The protected `POST /api/trips/{trip_id}/visa/source-observations/recheck-due` endpoint checks registered entries matching the trip's destination country and requested passport nationality whose interval has elapsed. It fetches the registered URL without requiring the operator to re-enter it, records an immutable source observation linked to its registry entry, and updates the last-check timestamp/status even on failure. A second call before the interval expires returns no due sources. The panel exposes this as **Recheck due registered sources**. The endpoint is operator-triggered; it is not a background scheduler or automatic legal-policy update. The default interval is seven days and can be configured per entry.

Registry and capture APIs are administrator-protected. Captured source text remains untrusted evidence and does not update visa assessments. Operators must review source changes and separately save passport-specific policy snapshots. A fetch success only confirms that a page was retrieved; it does not prove the page's legal authority, applicability or correctness.
