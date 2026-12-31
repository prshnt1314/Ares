"""Reference exchange rates for every destination's currency."""
from __future__ import annotations

from datetime import datetime, timezone

CURRENCY_BY_COUNTRY = {
    "AE": "AED", "AU": "AUD", "AZ": "AZN", "CA": "CAD", "CN": "CNY", "DE": "EUR", "FI": "EUR", "FR": "EUR",
    "GB": "GBP", "GE": "GEL", "ID": "IDR", "IN": "INR", "JP": "JPY", "KR": "KRW", "KZ": "KZT", "LK": "LKR",
    "MU": "MUR", "MV": "MVR", "MY": "MYR", "NZ": "NZD", "OM": "OMR", "QA": "QAR",
    "SE": "SEK", "SG": "SGD", "TH": "THB", "TR": "TRY", "US": "USD", "VN": "VND",
}
CURRENCIES = tuple(sorted(set(CURRENCY_BY_COUNTRY.values())))
REFRESH_AFTER_HOURS = 24


def latest_rates(conn, base: str) -> dict[str, dict]:
    """Newest stored rate per currency: how much of it one unit of the base buys."""
    rates: dict[str, dict] = {}
    for row in conn.execute("""SELECT quote_currency,rate,rate_date,retrieved_at,provider FROM fx_rate
            WHERE base_currency=? ORDER BY rate_date DESC,retrieved_at DESC LIMIT 500""", (base,)).fetchall():
        rates.setdefault(row["quote_currency"], dict(row))
    return rates


def convert(amount: float, currency: str, base: str, rates: dict[str, dict]) -> float | None:
    if currency == base:
        return amount
    rate = rates.get(currency)
    return amount / float(rate["rate"]) if rate and rate["rate"] else None


def is_old(rate: dict | None, now: datetime | None = None) -> bool:
    if not rate:
        return True
    try:
        fetched = datetime.fromisoformat(str(rate["retrieved_at"]).replace("Z", "+00:00"))
    except ValueError:
        return True
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - fetched).total_seconds() > REFRESH_AFTER_HOURS * 3600
