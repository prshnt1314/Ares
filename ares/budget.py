"""Budget qualification for saved partial trip-cost estimates.

This module deliberately never upgrades a partial estimate into a budget pass.
"""
from __future__ import annotations


def qualify_budget(cost_item: dict | None, budget_inr: float | None, currency: str) -> dict:
    if not cost_item:
        return {"status": "unknown", "reason": "no_saved_cost_estimate",
                "budget_inr": budget_inr, "estimated_total": None}
    if not budget_inr:
        return {"status": "unknown", "reason": "budget_not_configured",
                "budget_inr": None, "estimated_total": cost_item.get("estimated_total")}
    if (currency or "").upper() != "INR":
        return {"status": "unknown", "reason": "currency_conversion_not_supported",
                "budget_inr": budget_inr, "estimated_total": cost_item.get("estimated_total")}
    if cost_item.get("cost_status") != "flight_and_stay":
        return {"status": "unknown", "reason": "partial_cost_components",
                "budget_inr": budget_inr, "estimated_total": cost_item.get("estimated_total")}
    total = cost_item.get("estimated_total")
    if total is None:
        return {"status": "unknown", "reason": "estimated_total_missing",
                "budget_inr": budget_inr, "estimated_total": None}
    total = float(total)
    return {"status": "within_budget" if total <= float(budget_inr) else "over_budget",
            "reason": "matched_flight_and_stay_components",
            "budget_inr": float(budget_inr), "estimated_total": total,
            "remaining_budget_inr": round(float(budget_inr) - total, 2)}
