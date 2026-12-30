# ARES v0.7 — Destination Experience Intelligence

## Purpose
Turn mapped attraction records into transparent, provider-neutral experience classifications and destination-level summaries. This release does not claim to verify child suitability or recommend an itinerary.

## Attraction classification
Each attraction receives:
- one or more experience types: relaxed, outdoor, family, cultural, indoor, adventure, sightseeing, shopping, urban;
- indoor/outdoor classification, with explicit `indoor`/`building` tags taking precedence over category heuristics;
- an estimated visit-duration band by attraction category;
- explicit provider duration tags override the category estimate when they match supported formats;
- age suitability only when an explicit provider tag exists; `family_verified` remains false absent a separate verification workflow.

Duration bands are planning heuristics, not facts about the attraction. The output includes `duration_evidence` so downstream consumers can distinguish explicit tags from heuristics.

## Destination profiles
Profiles aggregate mapped attraction count, category diversity, experience-type diversity, indoor/outdoor counts, duration estimate totals, stroller-access observations, age-suitability observations, association confidence and evidence coverage. They deliberately do not infer stroller suitability from a missing wheelchair tag or child suitability from an attraction category.

`experience_variety_score` is a capped diversity proxy (20 points per experience type plus 8 per attraction category, capped at 100). It is not a quality rating, itinerary score, or guarantee of sufficient things to do. The attraction volume and mapped-data coverage must be shown alongside it.

## Scoring integration
The scoring profile now includes `experience_variety` at 10%. Weights are: flight affordability 23%, stay affordability 18%, weather comfort 22%, travel convenience 12%, family fit 15%, experience variety 10%. Missing dimensions are omitted and the remaining weights renormalized. Evidence confidence remains an independent output and is never multiplied into desirability.

The existing family-fit proxy remains a mapped attraction count/category proxy, not a child-suitability assessment. Experience variety is separately scored to avoid conflating activity breadth with verified family accessibility.

## Run

```bash
python -m unittest discover -s tests -v
python scripts/build_experience_profiles.py --db ares.sqlite
python scripts/score_phase0.py --db ares.sqlite --trip-id trip_phase0_demo --output phase0_scores_v07.json
```

The profile builder safely adds `attraction.experience_json` to an existing v0.6 database before applying the remaining schema. No network calls are made by this step; it processes attraction records already in the database.

## Known limitations
- No verified family reviews, age ratings, stroller routes, toilets, changing facilities, child menus or accessibility audits.
- Duration estimates are generic category bands unless explicit duration tags are present.
- Indoor/outdoor classification may be heuristic; evidence source is retained.
- Nightlife is not inferred from current attraction taxonomy; the boolean remains false until a dedicated provider taxonomy is integrated.
- Profiles represent the mapped attractions supplied to ARES, not a complete inventory of a destination.
- This package does not fetch fresh attraction data; it classifies and aggregates existing v0.6 enrichment records.
