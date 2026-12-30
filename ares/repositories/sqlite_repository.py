"""Transactional local reference repository using the ARES Turso-compatible schema."""
from pathlib import Path
import sqlite3
from ares.database import connect_database, execute_script
from contextlib import contextmanager

class SQLiteRepository:
    def __init__(self, database_path, schema_path):
        self.database_path = str(database_path)
        self.schema_path = Path(schema_path)
        conn = self._connect()
        try:
            execute_script(conn, self.schema_path.read_text(encoding="utf-8"))
            conn.commit()
        finally:
            conn.close()

    def _connect(self):
        return connect_database(self.database_path)

    @contextmanager
    def transaction(self):
        conn = self._connect()
        try:
            conn.execute("BEGIN")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def insert_observation(self, c, r):
        c.execute("""INSERT INTO source_observation
        (id,provider,kind,request_key,http_status,provider_status,retrieved_at,raw_payload_uri,
         raw_payload_sha256,parser_version,error_message,metadata_json)
        VALUES (:id,:provider,:kind,:request_key,:http_status,:provider_status,:retrieved_at,:raw_payload_uri,
         :raw_payload_sha256,:parser_version,:error_message,:metadata_json)
        ON CONFLICT(id) DO UPDATE SET raw_payload_uri=excluded.raw_payload_uri,
         raw_payload_sha256=excluded.raw_payload_sha256""", r)

    def upsert_destination(self, c, r):
        c.execute("""INSERT INTO destination
        (id,canonical_name,country_name,country_code,latitude,longitude,airport_codes_json,image_url,created_at,updated_at)
        VALUES (:id,:canonical_name,:country_name,:country_code,:latitude,:longitude,:airport_codes_json,:image_url,:created_at,:updated_at)
        ON CONFLICT(id) DO UPDATE SET canonical_name=excluded.canonical_name,
        country_name=COALESCE(excluded.country_name,destination.country_name),
        latitude=COALESCE(excluded.latitude,destination.latitude),longitude=COALESCE(excluded.longitude,destination.longitude),
        image_url=COALESCE(excluded.image_url,destination.image_url),updated_at=excluded.updated_at""", r)

    def upsert_search_destination(self, c, r):
        # Normalizers may attach enrichment-only fields. Bind only the columns
        # owned by search_destination; strict DB-API drivers reject extra keys.
        params = {key: r[key] for key in (
            "id", "trip_search_id", "destination_id", "discovery_source",
            "provider_destination_id", "discovered_start_date", "discovered_end_date",
            "discovery_rank", "source_observation_id",
        )}
        c.execute("""INSERT INTO search_destination
        (id,trip_search_id,destination_id,discovery_source,provider_destination_id,discovered_start_date,
         discovered_end_date,discovery_rank,source_observation_id)
        VALUES (:id,:trip_search_id,:destination_id,:discovery_source,:provider_destination_id,
         :discovered_start_date,:discovered_end_date,:discovery_rank,:source_observation_id)
        ON CONFLICT(trip_search_id,destination_id,discovery_source) DO UPDATE SET
        provider_destination_id=excluded.provider_destination_id,discovered_start_date=excluded.discovered_start_date,
        discovered_end_date=excluded.discovered_end_date,discovery_rank=excluded.discovery_rank,
        source_observation_id=excluded.source_observation_id""", params)

    def insert_flight_search(self, c, r):
        c.execute("""INSERT INTO flight_search
        (id,trip_search_id,destination_id,party_id,origin_airport,destination_airport,outbound_date,return_date,
         adults,children,child_ages_json,travel_class,currency,provider,searched_at,source_observation_id)
        VALUES (:id,:trip_search_id,:destination_id,:party_id,:origin_airport,:destination_airport,:outbound_date,
         :return_date,:adults,:children,:child_ages_json,:travel_class,:currency,:provider,:searched_at,:source_observation_id)
        ON CONFLICT(id) DO UPDATE SET source_observation_id=excluded.source_observation_id""", r)

    def insert_flight_results(self, c, normalized):
        for r in normalized["itineraries"]:
            c.execute("""INSERT INTO flight_itinerary
            (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,stops,total_duration_minutes,
             airlines_json,price_confidence,baggage_status,baggage_evidence_json,friction_json,source_observation_id)
            VALUES (:id,:flight_search_id,:provider_option_key,:quoted_total,:currency,:quote_scope,:stops,
             :total_duration_minutes,:airlines_json,:price_confidence,:baggage_status,:baggage_evidence_json,
             :friction_json,:source_observation_id)
            ON CONFLICT(flight_search_id,provider_option_key) DO UPDATE SET quoted_total=excluded.quoted_total,
             currency=excluded.currency,quote_scope=excluded.quote_scope,stops=excluded.stops,
             total_duration_minutes=excluded.total_duration_minutes,airlines_json=excluded.airlines_json,
             price_confidence=excluded.price_confidence,source_observation_id=excluded.source_observation_id""", r)
            it = c.execute("SELECT id FROM flight_itinerary WHERE flight_search_id=? AND provider_option_key=?",
                           (r["flight_search_id"], r["provider_option_key"])).fetchone()
            c.execute("DELETE FROM flight_leg WHERE itinerary_id=?", (it["id"],))
            r["_persisted_itinerary_id"] = it["id"]
        itinerary_ids = {r["id"]: r.get("_persisted_itinerary_id", r["id"]) for r in normalized["itineraries"]}
        for r in normalized["legs"]:
            r["itinerary_id"] = itinerary_ids.get(r["itinerary_id"], r["itinerary_id"])
            c.execute("""INSERT INTO flight_leg
            (id,itinerary_id,leg_type,leg_order,departure_airport,arrival_airport,departure_at,arrival_at,
             duration_minutes,segments_json,source_observation_id)
            VALUES (:id,:itinerary_id,:leg_type,:leg_order,:departure_airport,:arrival_airport,:departure_at,
             :arrival_at,:duration_minutes,:segments_json,:source_observation_id)""", r)

    def upsert_property(self, c, r):
        c.execute("""INSERT INTO accommodation_property
        (id,canonical_name,property_type,latitude,longitude,address,rating,image_url,provider_property_id,provider,created_at,updated_at)
        VALUES (:id,:canonical_name,:property_type,:latitude,:longitude,:address,:rating,:image_url,
         :provider_property_id,:provider,:created_at,:updated_at)
        ON CONFLICT(provider,provider_property_id) DO UPDATE SET canonical_name=excluded.canonical_name,
        property_type=excluded.property_type,latitude=COALESCE(excluded.latitude,accommodation_property.latitude),
        longitude=COALESCE(excluded.longitude,accommodation_property.longitude),rating=COALESCE(excluded.rating,accommodation_property.rating),
        image_url=COALESCE(excluded.image_url,accommodation_property.image_url),updated_at=excluded.updated_at""", r)
        return c.execute("SELECT id FROM accommodation_property WHERE provider=? AND provider_property_id=?",
                         (r["provider"], r["provider_property_id"])).fetchone()["id"]

    def upsert_offer(self, c, r):
        # Hotel normalization also carries provider metadata not stored in this
        # table (for example provider_property_key and property_name).
        params = {key: r[key] for key in (
            "id", "property_id", "trip_search_id", "party_id", "check_in", "check_out",
            "adults", "children", "child_ages_json", "total_price", "nightly_price",
            "currency", "tax_status", "occupancy_status", "price_state",
            "cancellation_status", "provider_offer_name", "source_observation_id", "retrieved_at",
        )}
        c.execute("""INSERT INTO accommodation_offer
        (id,property_id,trip_search_id,party_id,check_in,check_out,adults,children,child_ages_json,total_price,
         nightly_price,currency,tax_status,occupancy_status,price_state,cancellation_status,provider_offer_name,
         source_observation_id,retrieved_at)
        VALUES (:id,:property_id,:trip_search_id,:party_id,:check_in,:check_out,:adults,:children,:child_ages_json,
         :total_price,:nightly_price,:currency,:tax_status,:occupancy_status,:price_state,:cancellation_status,
         :provider_offer_name,:source_observation_id,:retrieved_at)
        ON CONFLICT(id) DO UPDATE SET total_price=excluded.total_price,nightly_price=excluded.nightly_price,
        tax_status=excluded.tax_status,occupancy_status=excluded.occupancy_status,price_state=excluded.price_state,
        cancellation_status=excluded.cancellation_status,provider_offer_name=excluded.provider_offer_name,
        source_observation_id=excluded.source_observation_id,retrieved_at=excluded.retrieved_at""", params)

    def upsert_weather(self, c, r):
        c.execute("""INSERT INTO weather_observation
        (id,destination_id,observation_date,data_type,mean_temp_c,min_temp_c,max_temp_c,precipitation_mm,provider,retrieved_at,source_observation_id)
        VALUES (:id,:destination_id,:observation_date,:data_type,:mean_temp_c,:min_temp_c,:max_temp_c,:precipitation_mm,:provider,:retrieved_at,:source_observation_id)
        ON CONFLICT(destination_id,observation_date,data_type,provider) DO UPDATE SET mean_temp_c=excluded.mean_temp_c,
        min_temp_c=excluded.min_temp_c,max_temp_c=excluded.max_temp_c,precipitation_mm=excluded.precipitation_mm,
        retrieved_at=excluded.retrieved_at,source_observation_id=excluded.source_observation_id""", r)

    def upsert_fx(self, c, r):
        c.execute("""INSERT INTO fx_rate
        (id,base_currency,quote_currency,rate,rate_date,retrieved_at,provider,source_observation_id)
        VALUES (:id,:base_currency,:quote_currency,:rate,:rate_date,:retrieved_at,:provider,:source_observation_id)
        ON CONFLICT(base_currency,quote_currency,rate_date,provider) DO UPDATE SET rate=excluded.rate,
        retrieved_at=excluded.retrieved_at,source_observation_id=excluded.source_observation_id""", r)

    def counts(self):
        tables = ["source_observation","destination","search_destination","flight_search","flight_itinerary","flight_leg",
                  "accommodation_property","accommodation_offer","weather_observation","fx_rate",
                  "destination_external_id","destination_alias","destination_identity_review",
                  "attraction","destination_attraction","enrichment_fetch_cache","destination_enrichment_run"]
        with self._connect() as c:
            return {t:c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
