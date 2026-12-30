"""Open-Meteo archive and forecast client; no API key required for public endpoints."""
from __future__ import annotations
import json, urllib.parse, urllib.request
from datetime import date

class OpenMeteoClient:
    def __init__(self, timeout=30, opener=None):
        self.timeout=max(5,min(int(timeout),120)); self.opener=opener or urllib.request.urlopen
    def _get(self, endpoint, params):
        url=endpoint+"?"+urllib.parse.urlencode(params)
        req=urllib.request.Request(url,headers={"User-Agent":"ARES-Destination-Intelligence/1.0","Accept":"application/json"})
        with self.opener(req,timeout=self.timeout) as r:
            if r.status != 200: raise RuntimeError(f"Open-Meteo HTTP {r.status}")
            payload=json.loads(r.read().decode("utf-8"))
        if not isinstance(payload,dict): raise ValueError("Open-Meteo response is not an object")
        return payload
    def archive(self, latitude, longitude, start_date, end_date):
        date.fromisoformat(start_date); date.fromisoformat(end_date)
        if end_date < start_date: raise ValueError("end_date must not precede start_date")
        return self._get("https://archive-api.open-meteo.com/v1/archive",{
            "latitude":latitude,"longitude":longitude,"start_date":start_date,"end_date":end_date,
            "daily":"temperature_2m_mean,temperature_2m_min,temperature_2m_max,precipitation_sum","timezone":"auto"})
    def forecast(self, latitude, longitude, start_date=None, end_date=None):
        params={"latitude":latitude,"longitude":longitude,"daily":"temperature_2m_mean,temperature_2m_min,temperature_2m_max,precipitation_sum","timezone":"auto"}
        if start_date: params["start_date"]=start_date
        if end_date: params["end_date"]=end_date
        return self._get("https://api.open-meteo.com/v1/forecast",params)
