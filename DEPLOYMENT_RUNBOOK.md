# ARES staging deployment and release runbook

This runbook is for a controlled staging deployment. Do not use production credentials or the production Turso database for the first deployment verification. Keep all secret values in the hosting providers' secret stores; never paste them into GitHub issues, pull requests, chat, or this file.

## 1. Preconditions

- Use a dedicated staging Turso database and its own auth token.
- Use a staging backend service and staging frontend hostname.
- Keep provider quota controlled. Do not trigger global fare refresh until the provider token/quota and intended request volume have been reviewed.
- Use one backend instance and one Uvicorn worker. Sync and global fare refresh execution are in-process; do not horizontally scale this service.
- Confirm the target branch's backend and frontend CI are green before deploying.

## 2. Backend service (Render)

Create a Python web service from the repository root.

**Build command**

```bash
python -m pip install --upgrade pip && python -m pip install -r requirements.txt
```

**Start command**

```bash
uvicorn ares.api.app:app --host 0.0.0.0 --port $PORT --workers 1
```

Set these environment variables in the Render service's environment/secret configuration:

| Variable | Staging value / guidance |
|---|---|
| `ARES_DATABASE_MODE` | `turso` (explicitly set; do not rely on auto-selection) |
| `ARES_DATABASE_URL` | Dedicated staging Turso URL |
| `TURSO_AUTH_TOKEN` | Staging Turso token; secret |
| `ARES_ADMIN_USERNAME` | Non-default staging admin username |
| `ARES_ADMIN_PASSWORD_HASH` | Argon2id hash generated locally; secret |
| `ARES_ADMIN_SESSION_TTL_SECONDS` | `1800` (or approved value) |
| `ARES_COOKIE_SECURE` | `true` |
| `ARES_COOKIE_SAMESITE` | `none` when frontend/API are cross-site; prefer same-site custom domains and `lax` where the deployment topology permits |
| `ARES_CORS_ORIGINS` | Exact staging frontend origin only, e.g. `https://staging.example.com`; no wildcard |
| `TRAVELPAYOUTS_TOKEN` | Provider token only if controlled provider verification is approved; otherwise leave unset |
| `ARES_OVERPASS_ENABLED` | `false` unless separately approved |

Do not set `ARES_SYNC_PASSWORD` or `ARES_SYNC_USERNAME` for a new deployment; those are legacy Basic-auth compatibility settings. Do not set `ARES_DB_PATH` in Turso mode. Keep `ARES_SYNC_WORKERS=1` unless concurrency has been explicitly load-tested.

Generate the Argon2id hash locally, without sharing the plaintext password or hash:

```bash
python -c "from argon2 import PasswordHasher; print(PasswordHasher().hash('YOUR-UNIQUE-PASSWORD'))"
```

### Schema initialization

On startup, ARES executes the canonical idempotent `schema.sql` against the configured existing database. The historical `migrations/001`–`006` files are not run by a numbered migration runner; do not manually apply a speculative migration 007. Before pointing the service at any valuable database, verify startup and the opt-in live Turso test using a dedicated disposable database:

```bash
python -m unittest discover -s tests -p 'test_turso_live.py' -v
```

The live test requires `ARES_TURSO_TEST_DATABASE_URL` and `TURSO_AUTH_TOKEN` in the operator's local environment. It creates uniquely named temporary tables and drops them. Do not run it against production.

## 3. Frontend service (Cloudflare)

Deploy as a **Cloudflare Worker using Workers Builds**, not as a static Pages build. In Cloudflare dashboard → Workers & Pages → Worker → Settings → Build, configure:

| Setting | Value |
|---|---|
| Root directory | `frontend` |
| Build command | `npx @opennextjs/cloudflare build` |
| Deploy command | `npx @opennextjs/cloudflare deploy` |

Do not use `npm run build` as the Workers Build command (it only runs `next build`, not the OpenNext adapter build), and do not use plain `wrangler deploy` as the Deploy command. The OpenNext build generates `.open-next/worker.js`, which the deployment expects.

- Set `NEXT_PUBLIC_ARES_API_URL` at build time to the staging backend HTTPS origin (no trailing path).
- Use the existing `frontend/wrangler.jsonc` and `frontend/open-next.config.ts`.
- Do not put provider tokens or Turso credentials in frontend build variables or Cloudflare browser-visible bindings.
- Set the exact deployed frontend origin in backend `ARES_CORS_ORIGINS`.
- Deploy the backend first, verify its health endpoint, then build/deploy the frontend. If the frontend hostname changes, update CORS and redeploy/restart the backend.

### F7 live visa-source capture (optional)

If operators will use the Phase 2 F7 live source capture control, set
`ARES_VISA_OFFICIAL_HOSTS` on the Render backend to a comma-separated list of
exact official hostnames independently confirmed by the operator. Do not add
generic domains or wildcard public suffixes. The application accepts only exact
configured hostnames; subdomains must be listed separately. No host is trusted by default.
This setting is backend-only; it is not a frontend build variable.

The fetch is operator-triggered and stores an immutable page capture. It does
not update visa assessments. Confirm the host's official ownership and review
captured content before recording a passport-specific visa rule.

## 4. Smoke verification

Replace the example hostnames below with staging hostnames.

1. Backend health (also checks database connectivity):

```bash
curl --fail https://STAGING-API-HOST/health
```

Expected: HTTP 200 and JSON `status: ok`. `sync_auth_configured` should be true when Argon2id username/hash are configured.

2. Public destination snapshot:

```bash
curl --fail https://STAGING-API-HOST/api/discover
```

Confirm destination catalogue rows render. Fare absence is a valid cache-miss state; it is not proof that no flights operate.

3. Frontend:
- Open the staging Discover page and confirm it loads without browser console/API errors.
- Open a destination's fare calendar. Confirm observed fares show their return date/source details and dates without observations are labelled unobserved.
- Confirm the UI does not represent unobserved dates as sold out or unavailable.

4. Admin session:
- Sign in through the frontend with the staging admin credentials.
- Confirm `GET /api/admin/session` reports authenticated through the browser session.
- Sign out and confirm protected admin actions are no longer available.
- Do not put credentials into shell history or screenshots.

5. Provider refresh (only after quota approval):
- Trigger one staging global refresh from the admin UI.
- Poll its job status to terminal state.
- Review route counts, success/empty/failed outcomes and provider usage. Empty is a cache miss; failure is not an empty result.
- Do not repeatedly trigger refresh to force date coverage. This provider returns sparse cached observations, not a daily availability matrix.

6. Legacy trip flow, if it remains in staging acceptance scope:
- Create a test trip, run discovery, refresh selected destinations, inspect fare history, sync status and share-code view.
- Use synthetic/test data and revoke/delete test share links after verification.

## 5. Rollback and incident handling

- If backend health fails after deployment, inspect Render logs first. A database connectivity failure returns HTTP 503; check the staging database URL/token and network/service status without exposing secrets.
- If frontend requests fail with CORS errors, compare the browser's exact origin with `ARES_CORS_ORIGINS`; do not use wildcard CORS with credentialed cookies.
- If login fails, verify username, Argon2id hash, cookie Secure/SameSite settings and exact CORS origin. Use HTTPS for secure cookies.
- If the new release causes errors, roll back the backend and frontend to the previous known-good deployment pair. Avoid changing schema manually during rollback.
- Keep the staging database isolated. Do not point an older app version at a schema it cannot read without first checking compatibility.

## 6. Release evidence to record

Record the deployment commit SHA, backend/frontend deployment identifiers, deployment timestamps, health response, browser smoke result, admin login/logout result, fare refresh job summary (if run), and any known provider/cache gaps. Do not record secret values, session cookies, tokens, or passwords.

Phase 1 is not production-release complete until the required live Turso, controlled provider, security configuration and staging checks have actually been performed and their evidence recorded.


### F7 visa source registry (optional)

The F7 visa panel can maintain a passport-nationality/destination-country registry of operator-verified official source URLs. Configure each exact hostname in `ARES_VISA_OFFICIAL_HOSTS` on Render. Add only URLs whose official ownership you have independently verified. Registry entries default to a seven-day recheck interval; the operator can choose another interval from 1 hour to 1 year. The **Recheck due registered sources** action fetches only matching entries whose interval has elapsed and stores an immutable capture. This is operator-triggered, not a scheduled background task. Source captures never modify visa assessments automatically.
