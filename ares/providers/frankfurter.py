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
        # v2 covers every destination's currency; v1 has no rates for several of them.
        params={"base":base,"quotes":",".join(symbols)}
        if on_date != "latest": params["date"]=on_date
        url="https://api.frankfurter.dev/v2/rates?"+urllib.parse.urlencode(params)
        req=urllib.request.Request(url,headers={"User-Agent":"ARES-Destination-Intelligence/1.0","Accept":"application/json"})
        with self.opener(req,timeout=self.timeout) as r:
            if r.status != 200: raise RuntimeError(f"Frankfurter HTTP {r.status}")
            rows=json.loads(r.read().decode("utf-8"))
        if not isinstance(rows,list): raise ValueError("Frankfurter response is not a list of rates")
        rows=[row for row in rows if isinstance(row,dict) and row.get("base")==base and row.get("quote") and row.get("rate")]
        if not rows: raise ValueError("Frankfurter response has no rates")
        return {"base":base,"date":max(row["date"] for row in rows),
                "dates":{row["quote"]:row["date"] for row in rows},"rates":{row["quote"]:row["rate"] for row in rows}}
