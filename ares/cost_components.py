"""Explicit full-party ancillary cost components and conservative F4 rollups.

Amounts are trip-total values in the trip currency. Unknown and not-applicable
components are represented explicitly; missing categories never become zero.
"""
from __future__ import annotations

MANDATORY_CATEGORIES = (
    "meals", "local_transport", "transfers", "baggage", "visa",
    "insurance", "taxes_fees", "forex_fees",
)
ALL_IN_CATEGORIES = MANDATORY_CATEGORIES + ("activities",)


def build_cost_rollup(base: dict, components: list[dict]) -> dict:
    """Build headline totals without presenting incomplete known subtotals as totals."""
    flight = base.get("flight_cost")
    stay = base.get("accommodation_cost")
    flight_total = float(flight) if flight is not None else None
    base_known = sum(float(v) for v in (flight, stay) if v is not None)

    grouped: dict[str, list[dict]] = {}
    for component in components:
        grouped.setdefault(component["category"], []).append(component)

    def category_resolved(category: str, required_scope: str | None = None) -> bool:
        rows = grouped.get(category, [])
        if required_scope is not None:
            rows = [row for row in rows if row["scope"] == required_scope]
        return bool(rows) and all(row["evidence_status"] != "unknown" for row in rows)

    def component_sum(scope: str) -> float:
        return sum(float(row["amount"]) for row in components
                   if row["scope"] == scope and row["amount"] is not None)

    mandatory_complete_categories = [
        category for category in MANDATORY_CATEGORIES if category_resolved(category, "mandatory")
    ]
    mandatory_unknown = [
        category for category in MANDATORY_CATEGORIES if not category_resolved(category, "mandatory")
    ]
    mandatory_unknown.extend(
        row["category"] for row in components
        if row["scope"] == "mandatory" and row["evidence_status"] == "unknown"
    )
    if flight_total is None:
        mandatory_unknown.append("flight")
    if stay is None:
        mandatory_unknown.append("accommodation")
    mandatory_unknown = sorted(set(mandatory_unknown))
    mandatory_complete = not mandatory_unknown
    mandatory_known = base_known + component_sum("mandatory")

    discretionary_unknown = [
        row["category"] for row in components
        if row["scope"] == "discretionary" and row["evidence_status"] == "unknown"
    ]
    activities_resolved = category_resolved("activities", "discretionary")
    all_in_complete = mandatory_complete and activities_resolved and not discretionary_unknown
    all_in_known = mandatory_known + component_sum("discretionary")

    return {
        "currency": base.get("currency"),
        "flight_full_party_total": flight_total,
        "flight_cost_status": "observed" if flight_total is not None else "unknown",
        "mandatory_trip_total": round(mandatory_known, 2) if mandatory_complete else None,
        "mandatory_known_subtotal": round(mandatory_known, 2),
        "mandatory_cost_status": "complete" if mandatory_complete else "partial",
        "mandatory_unknown_categories": mandatory_unknown,
        "mandatory_resolved_categories": mandatory_complete_categories,
        "all_in_trip_total": round(all_in_known, 2) if all_in_complete else None,
        "all_in_known_subtotal": round(all_in_known, 2),
        "all_in_cost_status": "complete" if all_in_complete else "partial",
        "all_in_unknown_categories": sorted(set(mandatory_unknown + (
            [] if activities_resolved else ["activities"]
        ) + discretionary_unknown)),
        "component_count": len(components),
        "total_semantics": "Totals are full-party trip amounts. A null headline total means required cost evidence is incomplete; known_subtotal is not an all-in total.",
    }
