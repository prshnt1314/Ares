"""Frankfurter reference FX client. Rates are not card/bank conversion quotes."""
from __future__ import annotations
import json, urllib.parse, urllib.request
from datetime import date

class FrankfurterClient:
    def __init__(self, timeout=20, opener=None):
        self.timeout=max(5,min(int(timeout),90)); self.opener=opener or urllib.request.urlopen
    def rates(self, base="INR", symbols=None, on_date="latest"):
        base=base.upper(); symbols=[x.upper() for x in (symbols or ["USD","EUR","THB","MYR"])]
        if len(base)!=3 or any(len(x)!=3 for x in symbols): raise ValueError("Currencies must be three-letter ISO codes")
        if on_date != "latest": date.fromisoformat(on_date)
        path="latest" if on_date=="latest" else on_date
        url=f"https://api.frankfurter.dev/v1/{path}?"+urllib.parse.urlencode({"base":base,"symbols":",".join(symbols)})
        req=urllib.request.Request(url,headers={"User-Agent":"ARES-Destination-Intelligence/1.0","Accept":"application/json"})
        with self.opener(req,timeout=self.timeout) as r:
            if r.status != 200: raise RuntimeError(f"Frankfurter HTTP {r.status}")
            payload=json.loads(r.read().decode("utf-8"))
        if not isinstance(payload,dict) or not isinstance(payload.get("rates"),dict): raise ValueError("Frankfurter response missing rates")
        return payload
