"""Phase 1 fare comparison and explainable deal qualification."""
from __future__ import annotations
from statistics import quantiles
from datetime import date


def percentile(values: list[float], p: float) -> float | None:
    values = sorted(float(v) for v in values if v is not None)
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    # Linear interpolation, stable for small samples and independent of optional deps.
    pos = (len(values) - 1) * p
    lo = int(pos); hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (pos - lo)


def duration_days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def evaluate_fare(current: float | None, history: list[float], budget_cap: float | None = None,
                  estimated_total: float | None = None) -> dict:
    distinct = len(history)
    p20 = percentile(history, .20)
    median = percentile(history, .50)
    reasons = []
    if current is None:
        classification = "unverified"
        reasons.append("No numeric fare observation is available.")
    elif distinct >= 5 and p20 is not None and current <= p20:
        classification = "historical_deal"
        reasons.append("Fare is at or below the 20th percentile of comparable stored observations.")
    elif distinct < 5:
        if median is not None and current is not None and current <= median:
            classification = "limited_history_signal"
            reasons.append("Fare is at or below the median of a limited personal sample; this is not yet a historical or provider-market deal.")
        elif budget_cap is not None and current is not None and current <= budget_cap:
            classification = "budget_opportunity"
            reasons.append("Available fare figure is within the configured budget cap, but personal fare history is insufficient.")
        else:
            classification = "insufficient_history"
            reasons.append("Personal fare history is insufficient to determine whether this is a deal.")
    else:
        classification = "market_deal" if median is not None and current <= median else "not_a_deal"
        if median is not None and current <= median:
            reasons.append("Fare is at or below the median of comparable stored observations.")
    if budget_cap is not None:
        amount = estimated_total if estimated_total is not None else current
        if amount is not None and amount <= budget_cap:
            reasons.append("Available cost figure is within the configured budget cap.")
        elif amount is not None:
            reasons.append("Available cost figure exceeds the configured budget cap.")
    if distinct < 5:
        confidence = "low"
        confidence_reason = f"Only {distinct} comparable stored observations are available; at least 5 are required for a historical-deal classification."
    elif distinct < 20:
        confidence = "medium"
        confidence_reason = f"{distinct} comparable observations are available, but historical coverage is still limited."
    else:
        confidence = "high"
        confidence_reason = f"{distinct} comparable observations are available."
    return {"classification": classification, "confidence": confidence, "confidence_reason": confidence_reason,
            "comparable_observation_count": distinct, "historical_p20": p20, "historical_median": median,
            "current_fare": current, "budget_cap": budget_cap, "estimated_total": estimated_total,
            "reasons": reasons}
