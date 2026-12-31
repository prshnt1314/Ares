# ARES Fare Radar frontend

Next.js App Router frontend for the global BLR-first destination discovery experience.

## Global Discover

The home page calls GET /api/discover and renders the shared destination catalogue with the lowest qualifying cached fare observed from BLR, when available. Trip creation, trip IDs, travel dates and passenger details are not required to browse destinations. Destinations without a cached fare remain visible and are labelled accordingly.

The previous trip-centric interface is retained temporarily at /legacy during the product migration. It is not the primary discovery experience.

Administrators can sign in on the Discover page using the configured Argon2id-backed admin session and trigger the protected global fare refresh. Job progress and summary are polled from the trip-independent refresh job API. Browser requests include credentials; configure the exact frontend origin in backend ARES_CORS_ORIGINS.

## Local development

Start the FastAPI backend, copy .env.local.example to .env.local, and set NEXT_PUBLIC_ARES_API_URL; copy .dev.vars.example to .dev.vars for the Cloudflare local runtime. Then run npm install and npm run dev. Set backend ARES_CORS_ORIGINS=http://localhost:3000 locally.

## Cloudflare Workers Builds (Git-connected deployment)

The project uses the OpenNext Cloudflare adapter. Cloudflare must generate the OpenNext Worker bundle before running the deploy command. Configure the Worker in **Workers & Pages → your Worker → Settings → Build** as follows:

| Setting | Value |
|---|---|
| Root directory | `frontend` |
| Build command | `npx @opennextjs/cloudflare build` |
| Deploy command | `npx @opennextjs/cloudflare deploy` |

Do **not** use `npm run build` as the Cloudflare Build command: that only runs `next build` and does not create `.open-next/worker.js`. Do **not** use plain `wrangler deploy` as the Deploy command. OpenNext's deploy command expects the output from its own build step.

Set `NEXT_PUBLIC_ARES_API_URL` as a build environment variable to the Render backend HTTPS origin (no trailing path). Provider credentials remain backend-only. The backend must allow the exact deployed frontend origin in `ARES_CORS_ORIGINS`.

For a local manual deployment from `frontend/`, install dependencies and run `npm run deploy`; the script runs the OpenNext build followed by the OpenNext deploy command.
