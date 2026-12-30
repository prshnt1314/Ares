# ARES v0.5 — Destination Enrichment & Family Suitability

## Scope
This release adds a provider-neutral attraction ingestion layer and an explainable, deliberately conservative family-fit proxy. It does not scrape the web or call Overpass. The caller fetches/caches provider data and supplies an Overpass JSON export to the importer.

## Data flow
1. Obtain a licensed/attributed destination-area export from OpenStreetMap Overpass or another provider.
2. Keep the raw response in the existing raw store and register its source observation.
3. Normalize supported attraction tags into a small taxonomy.
4. Persist provider-scoped attraction IDs, raw tags, explicit family signals and source URL.
5. Associate attractions with a canonical ARES destination. v0.5 importer requires the caller to provide the destination ID; no unsafe geo-boundary inference is performed.
6. Recompute the family-fit component when scoring.

## Supported taxonomy
Parks/gardens, beaches, zoos/aquariums, museums/galleries, theme parks/attractions, water activities, viewpoints, playgrounds and marketplaces. Unclassified amenities are ignored rather than guessed.

## Family signals
Only explicit tags are represented as positive/negative evidence: wheelchair access (used only as a limited proxy for stroller accessibility), indoor status, fee status and opening-hours presence. Age suitability and family verification remain unknown/false unless a future trusted source explicitly supplies them. Wheelchair access is not equivalent to stroller suitability.

## Family-fit score
The initial proxy rewards mapped attraction volume and category variety, with saturation to reduce over-weighting large cities. It is not a child-suitability rating and must be labelled as a mapped-attraction proxy in UI. The scorer applies low source/validation quality so this component does not masquerade as verified family research.

## Provenance and refresh
Each attraction stores provider, provider ID, source URL, retrieved timestamp, raw tags and optional source_observation_id. Provider attribution/licence obligations must be displayed where required. Use provider-specific cache windows and respect rate limits. Do not treat missing hours, fees or accessibility tags as negative evidence.

## Next integration work
- Add a provider fetch adapter with bounded Overpass queries, retry/backoff, cache and user-agent/contact details.
- Add a geospatial destination boundary/airport-city mapping source before automatic destination association.
- Add verified child age bands, stroller-specific access, indoor/outdoor classification, visit duration, seasonal availability and source-quality review.
- Add an editorial review path for high-impact attractions and conflicting provider records.
