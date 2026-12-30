# ARES v1.5.0 — F6 usable vacation time

## Added
- Evidence-based journey assessment from persisted flight-leg records.
- `GET /api/trips/{trip_id}/usable-time`, optionally filtered by destination.
- Separate outbound/return journey duration reporting and a known total journey burden.
- Destination stay-window calculation only when outbound arrival and return departure timestamps both carry explicit UTC offsets.
- F5 friction evidence (stops, layovers, airport changes and baggage status) alongside the time assessment.
- Unit and API regression tests for complete, partial and unknown evidence.

## Guardrails and limitations
- Naive provider-local timestamps are not converted without airport timezone evidence.
- Missing return-leg data is not synthesized. Current ingestion often stores outbound legs only, so live assessments can remain partial.
- Destination window means elapsed time between arrival and return departure, not sightseeing time.
- Provider-reported durations are not independently verified.
- No live provider requests, paid API credits, Turso verification or deployment were performed for this change.

Validation is performed by the repository's Python 3.11/3.12 GitHub Actions workflow; the run for the final PR head is the release gate.
