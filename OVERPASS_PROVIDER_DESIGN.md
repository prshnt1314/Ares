# ARES v0.6 — Live destination enrichment provider

## Scope
Adds an OpenStreetMap Overpass HTTP adapter, deterministic query cache, radius-safe destination association, auditable run records and a serial CLI. It enriches attractions; it does not certify child suitability.

## Query and coverage
For each destination with a centroid, request mapped parks/gardens, beaches, zoos/aquariums, museums/galleries, theme parks, water parks, viewpoints, playgrounds and marketplaces within a configurable 1–50 km radius (default 15 km). Node, way and relation elements are requested; way/relation centers are retained. Elements without coordinates or names/category are not associated.

## Cache and service etiquette
- Cache key hashes endpoint + exact query. Successful payload TTL defaults to 7 days.
- Failed requests receive a 15-minute negative cache to avoid hammering an unavailable service.
- Requests are serial; default minimum interval 12 seconds. No concurrency, retries storm, or background scheduler.
- Set a descriptive User-Agent with a real contact address. Public Overpass instances are community infrastructure; for production traffic use a managed/private instance and follow its usage policy.
- `--force` bypasses a successful cache. It should be used sparingly.

## Association policy
Only features with coordinates within the requested radius are attached. Association is recorded as `overpass_radius` with confidence 0.85 (heuristic, not a provider confidence). This uses a circular radius around the stored destination centroid, not an administrative boundary. A city centroid may be poor; inspect coverage and adjust radius before interpreting counts.

## Commands
```bash
python -m unittest discover -s tests -v
python scripts/enrich_overpass.py --db ares.sqlite --dry-run --limit 5
python scripts/enrich_overpass.py --db ares.sqlite --destination-id <id> --radius-km 15 --user-agent 'ARES/0.6 (contact: you@example.com)'
```

## Limitations
- This release has not been run against the public Overpass endpoint as part of packaging; tests use mocked HTTP responses.
- OSM coverage varies by destination and does not imply completeness.
- OSM tags rarely establish toddler suitability, stroller access, cleanliness, safety, current opening hours or ticket prices. Unknown stays unknown.
- No Google Places, Wikidata or commercial enrichment is included.
- The radius method can include nearby towns or exclude distant attractions; destination boundaries and transport-time catchments are future work.
- CLI defaults to at most 10 destinations per run. Increase `--limit` deliberately and keep serial pacing.
