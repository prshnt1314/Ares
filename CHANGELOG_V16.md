# ARES v1.6.0 — F7 passport-specific visa evidence

## Added
- Append-only `visa_assessment_snapshot` evidence records, keyed by trip, destination, passport nationality and travel purpose.
- `GET /api/trips/{trip_id}/visa` returns latest tourism assessment per destination for configured or explicitly supplied passport nationality.
- Administrator-authenticated `POST /api/trips/{trip_id}/visa` records a source-attributed assessment snapshot.
- Controlled statuses: visa-free, eVisa, visa on arrival, visa required, transit visa may apply, and unknown.
- Source authority, URL/type, publication and checked timestamps, optional validity date, maximum stay, entry conditions, notes and confidence.
- Freshness labels: fresh, stale or unverified; default review window is 90 days.
- Migration `005_visa_assessment_snapshots.sql` and API tests for nationality isolation, auth, source attribution, freshness and trip/destination scoping.

## Limitations and safety
- This is manual/source-supplied evidence management, not an automated government visa-policy feed.
- ARES does not verify submitted sources or guarantee entry. Rules can depend on personal circumstances; official government confirmation remains necessary.
- The 90-day freshness window is a review heuristic, not proof that policy is current.
- No live provider calls, paid API credits, Turso verification or deployment were performed.
