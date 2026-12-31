"""What a trip is known to cost for the whole party: flight, visa fees and typed costs. No hotels."""
from __future__ import annotations

from ares.budget import qualify_budget
from ares.cost_components import build_cost_rollup
from ares.forex import convert, latest_rates
from ares.visa_table import visa_answer


def visa_cost(visa: dict | None, travellers: int, currency: str, rates: dict) -> dict:
    """Fee for the whole party at the adult rate, or the reason it is missing."""
    if visa is None:
        return {"status": "missing", "reason": "no visa answer for this country"}
    if visa["status"] == "domestic":
        return {"status": "not_needed", "amount": 0.0}
    if visa.get("fee_amount") is None:
        return {"status": "missing", "reason": "the fee is not certain"}
    if visa["fee_amount"] == 0:
        return {"status": "not_needed" if visa["status"] == "visa_free" else "known", "amount": 0.0}
    each = convert(float(visa["fee_amount"]), visa["fee_currency"], currency, rates)
    if each is None:
        return {"status": "missing", "reason": f"no exchange rate for {visa['fee_currency']} yet"}
    return {"status": "known", "amount": round(each * travellers, 2), "per_person": round(each, 2),
            "travellers": travellers, "fee_text": visa.get("fee_text")}


def build_trip_costs(conn, fares, include_private: bool) -> dict[str, dict]:
    """Costs per destination. Typed costs and budgets appear only for the signed-in admin."""
    trip, currency = fares.trip, fares.trip["currency"]
    rates = latest_rates(conn, currency)
    typed: dict[str, list[dict]] = {}
    if include_private:
        for row in conn.execute("""SELECT id,destination_id,category,scope,label,amount,currency,evidence_status,
                source_name,source_url,observed_at,notes,created_at,updated_at FROM trip_cost_component
                WHERE trip_search_id=? ORDER BY scope,category,label,created_at""", (trip["id"],)).fetchall():
            typed.setdefault(row["destination_id"], []).append(dict(row))
    out = {}
    for destination in fares.destinations:
        did, home = destination["id"], destination["country_code"] == "IN"
        fare = fares.current(did)
        components = list(typed.get(did, []))
        visa = visa_cost(visa_answer(destination["country_code"], destination["country_name"],
                                     trip["outbound_date"], fares.today), fares.travellers, currency, rates)
        if any(row["category"] == "visa" for row in components):
            visa = {"status": "typed"}
        elif visa["status"] != "missing":
            components.append({"category": "visa", "scope": "mandatory", "amount": visa["amount"],
                               "evidence_status": "official_source"})
        if home and not any(row["category"] == "forex_fees" for row in components):
            components.append({"category": "forex_fees", "scope": "mandatory", "amount": 0,
                               "evidence_status": "not_applicable"})
        flight = fare.get("party_price")
        rollup = build_cost_rollup({"currency": currency, "flight_cost": flight}, components)
        anything = flight is not None or any(row["amount"] is not None for row in typed.get(did, []))
        known = rollup["all_in_known_subtotal"] if anything or visa.get("amount") else None
        out[did] = {"currency": currency, "known_total": known,
                    "flight": {"amount": flight, "status": fare["status"], "age_hours": fare.get("age_hours"),
                               "is_estimate": bool(fare.get("party_price_is_estimate"))},
                    "visa": visa, "missing": rollup["all_in_unknown_categories"], "hotels_included": False,
                    "rollup": rollup, "components": typed.get(did, [])}
        if include_private:
            budget = fares.settings.get("domestic_budget_inr" if home else "international_budget_inr")
            out[did]["budget"] = qualify_budget(known, flight is not None, budget, currency)
    return out
