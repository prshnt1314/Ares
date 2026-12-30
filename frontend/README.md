# ARES Fare Radar frontend

Next.js App Router frontend for Phase 1: trip creation/loading, destination discovery, fare explanations, comparable fare history, settings, administrator login and visible sync progress.

## Local development

Start the FastAPI backend, copy `.env.local.example` to `.env.local`, and set `NEXT_PUBLIC_ARES_API_URL`; copy `.dev.vars.example` to `.dev.vars` for the Cloudflare local runtime. Then run `npm install` and `npm run dev`. Set backend `ARES_CORS_ORIGINS=http://localhost:3000` and `ARES_COOKIE_SECURE=false` locally.

## Cloudflare

Set `NEXT_PUBLIC_ARES_API_URL` at build time and configure the exact deployed frontend origin in backend `ARES_CORS_ORIGINS`. Generate an Argon2id hash for `ARES_ADMIN_PASSWORD_HASH`; never put provider credentials or the admin password in frontend variables. Run `npm run preview` before `npm run deploy`.

The backend currently stores admin sessions in process memory. Run one API worker/instance until a shared session store is introduced.
