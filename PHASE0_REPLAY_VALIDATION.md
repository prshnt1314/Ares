# ARES Phase 0 replay validation — v0.3

Input archives: Stage 1 `output.zip` and Stage 2 `output(1).zip`.

## Automated checks

- 8 unit tests passed, including provider-ID/IATA/alias convergence and ambiguous-alias queue behavior.
- Replayed both archives twice into the same SQLite database. All table counts were identical after the second replay (idempotency verified).
- No network calls or provider API credits used.

## Replay counts

| Table / metric | Count |
|---|---:|
| Source observations | 21 |
| Canonical destinations | 170 |
| Explore discovery rows | 189 |
| Destination provider external IDs | 169 |
| Destination aliases | 193 |
| Identity review records | 0 |
| Flight searches | 9 |
| Flight itineraries | 62 |
| Flight legs | 62 |
| Hotel properties / offers | 80 / 80 |
| Historical weather rows | 28 |
| FX rows | 10 |
| Stage 2 return candidates | 13 |

The 189 Explore rows resolve to 170 canonical destinations in this sample. The 169 provider external IDs reflect one Explore row without a provider destination ID. Zero review records means no ambiguous match occurred in these sample inputs; it does not establish that global identity is complete.

## Important integration behavior

`DestinationResolver.resolve(...)` returns a canonical `destination_id` for resolved records. For an ambiguous match it returns `destination_id=null` plus a `review_id` and candidate IDs. Ingestion skips dependent records requiring a destination foreign key and increments `identity_unresolved`. A production API should expose these unresolved cases to an operational review workflow.

## Not validated

- Live Turso/libSQL connection or transaction behavior.
- Live Cloudflare R2 bucket credentials/connectivity.
- Global multi-airport metro resolution or authoritative airport/city reference data.
- Manual identity review UI or merge/reassignment workflow.
