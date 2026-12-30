import unittest
import json, sqlite3, tempfile
from pathlib import Path
from ares.sync_handlers import ProviderSyncHandlers
from ares.database import connect_database

ROOT=Path(__file__).resolve().parents[1]
class Result:
    elapsed_seconds=0.01
    def __init__(self,payload): self.payload=payload
class FakeSerp:
    def __init__(self): self.calls=[]
    def search(self,params):
        self.calls.append(params)
        engine=params['engine']
        if engine=='google_travel_explore':
            return Result({'destinations':[{'name':'Goa','country':'India','destination_id':'goa-id','gps_coordinates':{'latitude':15.49,'longitude':73.82},'destination_airport':{'code':'GOI'}}]})
        if engine=='google_flights':
            return Result({'search_parameters':{'currency':'INR'},'best_flights':[{'price':10000,'flights':[{'airline':'Test Air','departure_airport':{'id':'BLR','time':'2027-04-12 08:00'},'arrival_airport':{'id':'GOI','time':'2027-04-12 10:00'},'duration':120}]}]})
        if engine=='google_hotels':
            return Result({'search_parameters':{'adults':2,'children':0,'check_in_date':'2027-04-12','check_out_date':'2027-04-18','currency':'INR'},'properties':[{'name':'Test Hotel','property_token':'hotel-1','total_rate':{'extracted_display_price':12000},'gps_coordinates':{'latitude':15.5,'longitude':73.8}}]})
        raise AssertionError(engine)
class FakeWeather:
    def forecast(self,*args): return {'daily':{'time':['2027-04-12'],'temperature_2m_mean':[25],'temperature_2m_min':[22],'temperature_2m_max':[30],'precipitation_sum':[1]}}
class FakeFx:
    def rates(self,*args): return {'base':'INR','date':'2026-12-29','rates':{'USD':0.011}}

def db_with_trip(tmp):
    db=str(Path(tmp)/'sync.sqlite'); c=sqlite3.connect(db); c.executescript((ROOT/'schema.sql').read_text())
    c.execute("INSERT INTO trip_search VALUES(?,?,?,?,?,?,?,?)",('t1','BLR','2027-04-12','2027-04-18','INR','now','{}','draft'))
    c.execute("INSERT INTO travel_party VALUES(?,?,?,?,?,?)",('p1','t1',2,0,'[]','now')); c.commit(); c.close(); return db

def test_discovery_flights_and_hotels_append_observations_and_upsert_identity():
    with tempfile.TemporaryDirectory() as tmp:
        db=db_with_trip(tmp); serp=FakeSerp(); h=ProviderSyncHandlers(serpapi=serp)
        h.destination_discovery(db,'t1',lambda _:None)
        h.flights(db,'t1',lambda _:None)
        h.stays(db,'t1',lambda _:None)
        # Repeat searches: stable natural keys update rather than multiply core records.
        h.flights(db,'t1',lambda _:None); h.stays(db,'t1',lambda _:None)
        c=connect_database(db)
        try:
            assert c.execute('select count(*) from destination').fetchone()[0]==1
            assert c.execute('select count(*) from search_destination').fetchone()[0]==1
            # Every provider retrieval is a new immutable observation snapshot.
            assert c.execute('select count(*) from flight_search').fetchone()[0]==2
            assert c.execute('select count(*) from flight_itinerary').fetchone()[0]==2
            assert c.execute('select count(*) from accommodation_property').fetchone()[0]==1
            assert c.execute('select count(*) from accommodation_offer').fetchone()[0]==2
            assert c.execute('select count(*) from source_observation').fetchone()[0]>=4
            assert c.execute('select count(*) from api_call_log where status="success"').fetchone()[0]>=4
        finally: c.close()

def test_attractions_stage_persists_weather_and_fx_without_overpass():
    with tempfile.TemporaryDirectory() as tmp:
        db=db_with_trip(tmp); serp=FakeSerp(); h=ProviderSyncHandlers(serpapi=serp,open_meteo=FakeWeather(),frankfurter=FakeFx())
        h.destination_discovery(db,'t1',lambda _:None)
        result=h.attractions(db,'t1',lambda _:None)
        assert result['weather_forecast_rows']==1
        assert result['provider_errors']==[]
        c=connect_database(db)
        try:
            assert c.execute("select count(*) from weather_observation where data_type='forecast'").fetchone()[0]==1
            assert c.execute('select count(*) from fx_rate').fetchone()[0]==1
        finally: c.close()


class ProviderCallLoggingTests(unittest.TestCase):

    def test_each_refresh_appends_flight_and_hotel_price_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=db_with_trip(tmp); h=ProviderSyncHandlers(serpapi=FakeSerp())
            h.destination_discovery(db,'t1',lambda _:None)
            h.flights(db,'t1',lambda _:None); h.flights(db,'t1',lambda _:None)
            h.stays(db,'t1',lambda _:None); h.stays(db,'t1',lambda _:None)
            c=connect_database(db)
            try:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM flight_search").fetchone()[0],2)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM accommodation_offer").fetchone()[0],2)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM accommodation_property").fetchone()[0],1)
            finally: c.close()

    def test_flights_handler_uses_configured_default_travel_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=db_with_trip(tmp); serp=FakeSerp(); h=ProviderSyncHandlers(serpapi=serp)
            with sqlite3.connect(db) as c:
                c.execute("INSERT INTO app_settings(id,default_travel_class,updated_at) VALUES(1,'business','now')")
            h.destination_discovery(db,'t1',lambda _:None)
            h.flights(db,'t1',lambda _:None)
            flight_call=next(x for x in serp.calls if x["engine"]=="google_flights")
            self.assertEqual(flight_call["travel_class"],3)
            with sqlite3.connect(db) as c:
                self.assertEqual(c.execute("SELECT travel_class FROM flight_search LIMIT 1").fetchone()[0],"business")

    def test_flights_handler_respects_selected_destination_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=db_with_trip(tmp); serp=FakeSerp(); h=ProviderSyncHandlers(serpapi=serp)
            h.destination_discovery(db,'t1',lambda _:None)
            c=connect_database(db)
            try:
                c.execute("INSERT INTO destination(id,canonical_name,airport_codes_json,created_at,updated_at) VALUES('d2','Jaipur','[\"JAI\"]','now','now')")
                c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source,discovery_rank) VALUES('sd2','t1','d2','test',2)")
                c.commit()
                d1=c.execute("SELECT destination_id FROM search_destination WHERE trip_search_id='t1' AND destination_id<>'d2'").fetchone()[0]
            finally: c.close()
            h.flights(db,'t1',lambda _:None,context={"destination_ids":[d1]})
            c=connect_database(db)
            try: self.assertEqual(c.execute("SELECT COUNT(*) FROM flight_search WHERE trip_search_id='t1'").fetchone()[0],1)
            finally: c.close()
    def test_tracked_call_logs_failed_provider_request(self):
        import sqlite3, tempfile
        from pathlib import Path
        from ares.sync_handlers import _tracked_call
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            db=str(Path(tmp)/"tracked.sqlite")
            c=sqlite3.connect(db); c.executescript((root/"schema.sql").read_text()); c.close()
            def fail(): raise RuntimeError("provider unavailable")
            with self.assertRaises(RuntimeError): _tracked_call(db,"trip1","SerpApi","google_flights",fail)
            with sqlite3.connect(db) as c:
                row=c.execute("SELECT provider,operation,status,error_message FROM api_call_log").fetchone()
            self.assertEqual(row[0:3], ("SerpApi","google_flights","failed"))
            self.assertIn("provider unavailable", row[3])


class EmptyExploreSerp(FakeSerp):
    def __init__(self, error=True):
        super().__init__()
        self.error=error
    def search(self,params):
        if params["engine"]=="google_travel_explore":
            self.calls.append(params)
            if self.error:
                from ares.providers.serpapi import SerpApiError
                raise SerpApiError('SerpApi error (HTTP 200): Empty results for departure_id: "BLR".')
            return Result({"search_parameters":params,"destinations":[]})
        return super().search(params)


def test_empty_explore_error_uses_curated_catalog_without_failing_discovery():
    with tempfile.TemporaryDirectory() as tmp:
        db=db_with_trip(tmp); serp=EmptyExploreSerp(error=True)
        h=ProviderSyncHandlers(serpapi=serp)
        result=h.destination_discovery(db,"t1",lambda _:None)
        assert result["fallback_used"] is True
        assert result["destinations_linked"] == 18
        assert result["discovery_source"] == "ares_curated_catalog_v1"
        assert result["provider_warnings"][0]["code"] == "curated_fallback_used"
        c=connect_database(db)
        try:
            assert c.execute("SELECT COUNT(*) FROM search_destination WHERE trip_search_id='t1'").fetchone()[0] == 18
            assert c.execute("SELECT COUNT(*) FROM source_observation WHERE provider='ARES Curated Destination Catalog'").fetchone()[0] == 1
            failed=c.execute("SELECT status,error_message FROM api_call_log WHERE operation='google_travel_explore'").fetchone()
            assert failed["status"] == "failed"
            assert "Empty results" in failed["error_message"]
        finally: c.close()


def test_curated_suggestions_are_searched_automatically_with_eight_destination_cap():
    with tempfile.TemporaryDirectory() as tmp:
        db=db_with_trip(tmp); serp=EmptyExploreSerp(error=True)
        h=ProviderSyncHandlers(serpapi=serp)
        h.destination_discovery(db,"t1",lambda _:None)
        h.flights(db,"t1",lambda _:None)
        h.stays(db,"t1",lambda _:None)
        flights=[x for x in serp.calls if x["engine"]=="google_flights"]
        hotels=[x for x in serp.calls if x["engine"]=="google_hotels"]
        assert len(flights)==8
        assert len(hotels)==8
        with sqlite3.connect(db) as c:
            searched=[r[0] for r in c.execute("SELECT destination_airport FROM flight_search WHERE trip_search_id='t1'")]
        assert len(searched)==8
        assert len(set(searched))==8
        assert len(set(searched) & {"GOI","DEL","BOM","JAI","COK","HYD","MAA","CCU","IXZ"})==3


def test_empty_explore_payload_uses_same_curated_fallback():
    with tempfile.TemporaryDirectory() as tmp:
        db=db_with_trip(tmp); h=ProviderSyncHandlers(serpapi=EmptyExploreSerp(error=False))
        result=h.destination_discovery(db,"t1",lambda _:None)
        assert result["fallback_used"] is True
        assert result["destinations_linked"] == 18


def test_non_empty_explore_payload_does_not_use_curated_fallback():
    with tempfile.TemporaryDirectory() as tmp:
        db=db_with_trip(tmp); h=ProviderSyncHandlers(serpapi=FakeSerp())
        result=h.destination_discovery(db,"t1",lambda _:None)
        assert result["fallback_used"] is False
        assert result["destinations_linked"] == 1
