# ARES Destination Scoring Engine v0.1

## Purpose
Provide a transparent, explainable destination desirability score and a separate evidence-confidence score. Confidence is never multiplied into desirability and is never used to silently demote a destination.

## Initial family-trip profile weights
| Dimension | Weight | Evidence expected |
|---|---:|---|
| Flight affordability | 25% | Comparable provider quote for the requested party and dates |
| Stay affordability | 20% | Total stay price for the requested dates; occupancy/tax caveats retained |
| Weather comfort | 25% | Prefer 15–22°C; precipitation reduces comfort |
| Travel convenience | 15% | Stops and total duration from observed flight option |
| Family fit | 15% | Curated attraction/amenity data or explicit user-reviewed assessment |

These are an initial configurable profile, not a universal truth. Missing dimensions are excluded and the remaining weights are renormalized. A destination with no usable evidence receives no desirability score, rather than an invented zero.

## Component scoring
- Flight/stay affordability: relative 0–100 score against the currently compared candidate set. This is a within-search comparison, not an absolute affordability judgement or market benchmark.
- Weather: 15–22°C mean temperature is the preferred band. Temperature outside the band and precipitation reduce the component score.
- Travel convenience: direct flights score higher than connections; additional stops and longer observed duration reduce the score.
- Family fit: intentionally unscored until an auditable family-attraction/amenity dataset or human assessment is supplied.

## Evidence confidence
A separate 0–100 composite:
- 30% evidence coverage (based on configured feature weights available)
- 25% freshness
- 25% validation quality
- 20% source quality

Historical weather is explicitly treated as a baseline with a freshness factor of 0.35; it is not presented as a forecast for April 2027. Provider-reported flight quotes are unverified. Hotel occupancy and tax status remain explicit caveats.

## Important Phase 0 limitations
1. The sample has only four destinations with detailed flight/hotel/weather calls; broad Explore discoveries will have low evidence coverage.
2. Hotel offer linking in the Phase 0 replay uses the source payload filename's airport suffix. Production ingestion should persist destination_id directly on each hotel observation/offer.
3. The flight quote is the provider's round-trip-labelled amount; outbound and return token responses are separate observations and are never added together.
4. Current Stage 2 weather is historical 12–18 April 2023, not a 2027 forecast.
5. The sample does not yet provide curated attractions, stroller/accessibility, child-friendly venue, medical access, or pace/relaxation evidence. Family fit remains null, not guessed.
6. Price scores are relative to the small current candidate sample. Expand the candidate set and normalize by currency/party/duration before interpreting as broader value.

## Persisted output
`destination_score` stores versioned snapshots, component scores, applied (renormalized) weights, confidence breakdown, and explanation notes. Re-running the same version updates the snapshot idempotently.
