import io, json, urllib.error
import pytest
from ares.providers.serpapi import SerpApiClient, SerpApiError
from ares.providers.open_meteo import OpenMeteoClient
from ares.providers.frankfurter import FrankfurterClient
from ares.database import is_remote_database

class Response:
    status=200
    def __init__(self,payload): self.body=json.dumps(payload).encode()
    def read(self): return self.body
    def __enter__(self): return self
    def __exit__(self,*args): pass

def test_serpapi_adds_key_and_returns_payload():
    seen={}
    def opener(req,timeout):
        from urllib.parse import urlparse,parse_qs
        seen.update(parse_qs(urlparse(req.full_url).query)); return Response({"search_metadata":{"status":"Success"},"destinations":[]})
    result=SerpApiClient("secret",opener=opener).search({"engine":"google_travel_explore"})
    assert result.status_code==200 and result.payload["destinations"]==[]
    assert seen["api_key"]==["secret"]

def test_serpapi_requires_key_and_rejects_unsupported_engine():
    with pytest.raises(SerpApiError): SerpApiClient("").search({"engine":"google_flights"})
    with pytest.raises(ValueError): SerpApiClient("x").search({"engine":"google_maps"})

def test_open_meteo_validates_date_range():
    with pytest.raises(ValueError): OpenMeteoClient().archive(1,2,"2027-04-13","2027-04-12")

def test_frankfurter_validates_currency():
    with pytest.raises(ValueError): FrankfurterClient().rates(base="INDIA")

def test_remote_database_url_detection():
    assert is_remote_database("libsql://example.turso.io")
    assert not is_remote_database("ares.sqlite")
