# ARES Data Foundation v0.8

v0.8 adds a FastAPI destination intelligence API on top of the v0.7 foundation.

## Quick start

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python init_local_db.py
ARES_DB_PATH=ares.sqlite python -m ares.api
```

Browse `/docs` for the OpenAPI contract. See `API_DESIGN_V08.md` for endpoint semantics, example requests and production-readiness boundaries.

## Important integration notes

- The API is a local SQLite reference implementation. It is not yet connected to Turso.
- No live provider sync endpoint is exposed. A future sync trigger must be protected by the separate sync credential gate and enqueue background work.
- Six-character share codes are convenience identifiers, not strong authentication credentials. Add rate limiting and revocation/expiry management before public exposure.
- Hotel offers require an explicit `accommodation_destination` mapping. The Stage 1/2 archive replay does not populate that association, so hotel endpoint results can legitimately be empty until a deterministic association is available.
- Scores must be generated/persisted with `scripts/score_phase0.py`; the API does not silently invent or recompute scores during reads.

## Phase 0 validation

The Stage 1 and Stage 2 archives replay into the v0.8 schema. The scoring CLI then persists 170 score snapshots, of which four have sufficient evidence for a numeric desirability score. API smoke checks cover trip read, destination list, score list and flight quote retrieval.
