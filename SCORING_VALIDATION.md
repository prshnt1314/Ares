# ARES Scoring Engine – Phase 0 Validation

- Test suite: 12 passed.
- Destinations in score snapshot: 170 (169 Explore canonical destinations plus Kuala Lumpur, which is represented in flight searches).
- Destinations with enough evidence to calculate a desirability score: 4.
- Other 166 destinations: no desirability score; their evidence coverage is insufficient. They are not assigned zero.
- Profile weights: flight affordability 25%, stay affordability 20%, weather comfort 25%, travel convenience 15%, family fit 15%.
- Family fit: not scored for any destination because Phase 0 does not contain structured family attraction/amenity evidence.
- Historical weather: 12–18 April 2023 baseline only; not a 2027 forecast.
- Flight prices: provider-reported round-trip-labelled quote, unverified. Stage 2 return candidates are not added to Stage 1 prices.
- Hotel prices: displayed total; occupancy and tax caveats retained.
- Affordability components are relative to the four-destination pilot sample, not absolute value-for-money benchmarks.

## Indicative pilot scores

| Destination | Desirability | Evidence confidence |
|---|---:|---:|
| Goa | 73.0 | 71.6 |
| Jaipur | 61.8 | 71.6 |
| Bangkok | 52.7 | 71.6 |
| Kuala Lumpur | 30.0 | 71.6 |

These values validate the mechanics and explainability, not the final product ranking. In particular, missing family-fit evidence and a tiny relative-price sample mean these scores should not be used as a final recommendation to book a destination.
