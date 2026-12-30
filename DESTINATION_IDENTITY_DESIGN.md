# ARES destination identity layer

## Purpose

A destination has multiple names and identifiers across providers. ARES therefore stores one internal canonical destination and retains source-specific identifiers and aliases separately.

## Resolution precedence

1. Exact `(provider, external_id)` mapping.
2. Exact IATA airport code already attached to a canonical destination.
3. Exact normalized alias + country match.
4. A single destination within 15 km and the same country (supporting evidence only).
5. Create a new canonical destination with a deterministic key.

If a rule yields multiple candidates, the resolver writes a `destination_identity_review` record and returns `destination_id=null`. Ingestion skips child records that require a destination FK until the ambiguity is resolved. It never guesses or merges on fuzzy string similarity.

## Tables

- `destination`: internal canonical record.
- `destination_external_id`: provider identifier crosswalk, unique per provider and external ID.
- `destination_alias`: display/search aliases with normalized form, country and provenance.
- `destination_identity_review`: unresolved candidate set and reason.

## Current limits

- IATA code is a city/airport association, not a universal city identity. Multi-airport metro areas need explicit airport-to-city grouping.
- Coordinates are used only when a unique nearby candidate exists; the 15 km threshold is a conservative heuristic, not a geographic truth.
- Alias normalization removes diacritics and punctuation but does not perform transliteration or language-aware synonym expansion.
- No external geocoding or airport database is bundled. Add a maintained reference dataset before broad global rollout.
- Manual review resolution workflow/UI is not included in this package; the review table is the integration contract.
