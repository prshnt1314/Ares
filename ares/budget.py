"""Compares what is known about a trip's cost with the saved budget, before hotels."""
from __future__ import annotations


def qualify_budget(known_total: float | None, flight_known: bool, budget: float | None, currency: str) -> dict:
    """Never says a trip fits the budget, because hotels are not counted."""
    result = {"budget_inr": budget, "known_total": known_total, "hotels_included": False}
    if not budget:
        return {**result, "status": "budget_not_set"}
    if (currency or "").upper() != "INR":
        return {**result, "status": "currency_not_supported"}
    if known_total is not None and known_total > budget:
        return {**result, "status": "over_budget", "over_by_inr": round(known_total - budget, 2)}
    if not flight_known or known_total is None:
        return {**result, "status": "no_fare_yet"}
    return {**result, "status": "left_before_hotels", "left_inr": round(budget - known_total, 2)}
