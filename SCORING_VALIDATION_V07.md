# ARES v0.7 validation report

## Automated tests
- 21 unit tests passed.
- Includes experience classification, explicit duration override, unknown family-suitability handling, profile aggregation and idempotent profile persistence.
- Existing normalizer, identity, enrichment, repository and scoring tests also passed.

## Replay against Phase 0 archives
Replayed the uploaded Stage 1 and Stage 2 archives into a fresh SQLite database using the v0.7 schema:

| Table / metric | Result |
|---|---:|
| Source observations | 21 |
| Canonical destinations | 170 |
| Explore discovery rows | 189 |
| Flight searches | 9 |
| Flight itineraries | 62 |
| Flight legs | 62 |
| Hotel properties | 80 |
| Hotel offers | 80 |
| Weather observations | 28 |
| FX rows | 10 |
| Return candidates | 13 |
| Unresolved destination identities | 0 |

## Experience data availability
The Phase 0 archives contain no attraction records. Consequently, the v0.7 classifier processed 0 attractions and built 0 destination experience profiles. The new `experience_variety` and `family_fit` dimensions correctly remain unavailable in this replay rather than fabricating evidence. Four destinations retained scores from other available dimensions.

No live Overpass requests were made. v0.7 classifies and aggregates existing attraction records; live provider fetching remains the v0.6 adapter's separately opt-in operation.

## Score version
The scoring CLI records this scoring profile as `0.2.0` to distinguish it from the earlier five-dimension profile.
