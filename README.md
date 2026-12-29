# ARES — Personal Travel Fare Radar

ARES is a personal travel discovery and fare intelligence application.

## Current baseline

Backend data foundation v1.2.0. See [the project checkpoint](ARES_CHECKPOINT_2026-12-30.md) for delivered capabilities, validation evidence, outstanding Phase 1 work, security/operational gaps, and the next development sequence.

## Architecture

- Backend: Python + FastAPI
- Database: Turso/libSQL (SQLite for local development)
- Frontend: Next.js + TypeScript (planned)
- Hosting targets: Render (API) and Cloudflare (frontend)
- Sync model: on-demand only; no scheduled fare scans

## Status

Phase 1 is in progress, not complete. Live provider and Turso verification, remaining P0 functionality, frontend implementation, security hardening, and production deployment remain outstanding. No production deployment has been performed.
