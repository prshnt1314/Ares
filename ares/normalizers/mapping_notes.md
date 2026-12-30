# Persistence mapping notes

- `normalize_explore()` emits a destination candidate plus a search-destination association. Upsert the destination by provider ID/airport alias before inserting the association.
- `normalize_flights()` emits itinerary rows and leg rows. For Stage 1 use `leg_type='outbound'`; for Stage 2 return-token payloads use `leg_type='return'`. Stage 2 outputs are separate candidate records. Pair them only with an explicit lineage record in a later integration layer; never sum the repeated price.
- `normalize_hotels()` emits property rows and offers. Upsert properties by `(provider, provider_property_id)` and insert offers using the returned `property_id`. Preserve `provider_property_key` for provider-specific deduplication where property_token is absent.
- `normalize_weather()` emits one row per daily observation.
- `normalize_fx()` emits one row per currency pair and provider rate date.
- Create `source_observation` first, then pass its ID into the normalizer. Store raw payloads in R2 and put the R2 URI in `source_observation.raw_payload_uri`.
