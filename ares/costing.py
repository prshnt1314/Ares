"""Conservative Phase 1 trip-cost estimates from matched flight and stay observations.

Only explicit round-trip flight quotes and accommodation offers matching the trip
dates, party and destination association are combined. Estimates remain partial:
ancillary spend, visa, baggage, insurance and local transport are not priced here.
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone

ROUND_TRIP_SCOPES = {"round_trip", "provider_round_trip_label", "round_trip_total"}
VALID_HOTEL_STATES = {"observed", "occupancy_unverified"}


def _json(value, fallback):
    try:
        return json.loads(value) if value else fallback
    except (TypeError, ValueError):
        return fallback


def _same_ages(raw, ages):
    return _json(raw, []) == ages


def build_trip_cost_estimates(conn, trip_id: str) -> dict:
    trip_row = conn.execute("SELECT * FROM trip_search WHERE id=?", (trip_id,)).fetchone()
    if not trip_row:
        raise KeyError("trip_not_found")
    trip = dict(trip_row)
    party_row = conn.execute(
        "SELECT * FROM travel_party WHERE trip_search_id=? ORDER BY created_at LIMIT 1", (trip_id,)
    ).fetchone()
    if not party_row:
        return {"trip_id": trip_id, "currency": trip["currency"], "items": [],
                "unpriced_destinations": [], "note": "No traveller party is saved for this trip."}
    party = dict(party_row)
    ages = _json(party.get("child_ages_json"), [])

    destinations = conn.execute(
        """SELECT d.id AS destination_id,d.canonical_name,d.country_name,d.country_code
           FROM search_destination sd JOIN destination d ON d.id=sd.destination_id
           WHERE sd.trip_search_id=? ORDER BY sd.discovery_rank,d.canonical_name""", (trip_id,)
    ).fetchall()

    items, unpriced = [], []
    for destination_row in destinations:
        destination = dict(destination_row)
        did = destination["destination_id"]
        flight_rows = conn.execute(
            """SELECT fs.id AS flight_search_id,fs.destination_airport,fs.searched_at,
                      fi.id AS flight_itinerary_id,fi.quoted_total,fi.currency,fi.quote_scope,
                      fi.price_confidence,fi.stops,fi.total_duration_minutes
               FROM flight_search fs JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
               WHERE fs.trip_search_id=? AND fs.destination_id=?
                 AND fs.outbound_date=? AND fs.return_date=?
                 AND fs.adults=? AND fs.children=? AND fs.child_ages_json=?
                 AND fi.quoted_total IS NOT NULL AND fi.quoted_total>0
               ORDER BY fs.destination_airport,fs.searched_at DESC,fi.quoted_total ASC""",
            (trip_id, did, trip["outbound_date"], trip["return_date"],
             party["adults"], party["children"], json.dumps(ages))
        ).fetchall()

        # Append-only observations are retained, but a current estimate uses only
        # the latest search snapshot for each destination airport.
        latest_search = {}
        for row in flight_rows:
            airport = row["destination_airport"]
            latest_search.setdefault(airport, row["flight_search_id"])
        flights = [dict(row) for row in flight_rows
                   if latest_search.get(row["destination_airport"]) == row["flight_search_id"]
                   and row["quote_scope"] in ROUND_TRIP_SCOPES
                   and row["currency"] == trip["currency"]]

        hotel_rows = conn.execute(
            """SELECT ao.id AS accommodation_offer_id,ao.total_price,ao.currency,ao.tax_status,
                      ao.occupancy_status,ao.price_state,ao.retrieved_at,ap.canonical_name AS property_name,
                      ad.confidence AS destination_match_confidence,ad.association_method
               FROM accommodation_offer ao
               JOIN accommodation_property ap ON ap.id=ao.property_id
               JOIN accommodation_destination ad ON ad.property_id=ap.id
               WHERE ao.trip_search_id=? AND ad.destination_id=?
                 AND ad.confidence>=0.7
                 AND ao.check_in=? AND ao.check_out=?
                 AND ao.adults=? AND ao.children=? AND ao.child_ages_json=?
                 AND ao.total_price IS NOT NULL AND ao.total_price>0
                 AND ao.currency=?
                 AND ao.occupancy_status<>'mismatch'
                 AND ao.price_state IN ('observed','occupancy_unverified')
               ORDER BY CASE WHEN ao.occupancy_status='confirmed' THEN 0 ELSE 1 END,
                        CASE WHEN ao.tax_status='included' THEN 0 ELSE 1 END,
                        ao.total_price ASC,ao.retrieved_at DESC""",
            (trip_id, did, trip["outbound_date"], trip["return_date"],
             party["adults"], party["children"], json.dumps(ages), trip["currency"])
        ).fetchall()
        hotel = dict(hotel_rows[0]) if hotel_rows else None

        if not flights and not hotel:
            unpriced.append({"destination_id": did, "destination": destination["canonical_name"],
                             "reason": "No matching explicit round-trip flight quote or eligible stay offer was found in the saved observations."})
            continue

        candidates = flights or [None]
        for flight in candidates:
            warnings = [
                "Estimate includes only the observed flight and accommodation components.",
                "Meals, local transport, activities, baggage add-ons, visa, insurance and other trip expenses are excluded.",
                "This is an indicative saved observation, not a live price or booking guarantee."
            ]
            flight_cost = float(flight["quoted_total"]) if flight else None
            hotel_cost = float(hotel["total_price"]) if hotel else None
            if hotel and hotel["tax_status"] != "included":
                warnings.append("Accommodation tax inclusion is not confirmed.")
            if hotel and hotel["occupancy_status"] != "confirmed":
                warnings.append("Accommodation occupancy for the full party is not confirmed by the provider.")
            if hotel and hotel["destination_match_confidence"] < 0.9:
                warnings.append("Accommodation-to-destination association is not high-confidence.")
            if flight and flight["price_confidence"] != "provider_verified":
                warnings.append("Flight price is provider-reported and has not been independently verified.")
            if flight and not hotel:
                warnings.append("No accommodation offer passed the exact-date, party, currency, occupancy and destination-association checks.")
            if hotel and not flight:
                warnings.append("No explicitly round-trip flight quote passed the date, party and currency checks.")
            known = [v for v in (flight_cost, hotel_cost) if v is not None]
            if flight and hotel:
                cost_status = "flight_and_stay"
            elif flight:
                cost_status = "flight_only"
            else:
                cost_status = "stay_only"
            items.append({
                "destination_id": did,
                "destination": destination["canonical_name"],
                "country": destination["country_name"],
                "currency": trip["currency"],
                "flight_itinerary_id": flight["flight_itinerary_id"] if flight else None,
                "flight_search_id": flight["flight_search_id"] if flight else None,
                "flight_observed_at": flight["searched_at"] if flight else None,
                "flight_cost": flight_cost,
                "flight_quote_scope": flight["quote_scope"] if flight else None,
                "flight_price_confidence": flight["price_confidence"] if flight else None,
                "stops": flight["stops"] if flight else None,
                "flight_duration_minutes": flight["total_duration_minutes"] if flight else None,
                "accommodation_offer_id": hotel["accommodation_offer_id"] if hotel else None,
                "accommodation_observed_at": hotel["retrieved_at"] if hotel else None,
                "accommodation_name": hotel["property_name"] if hotel else None,
                "accommodation_cost": hotel_cost,
                "accommodation_tax_status": hotel["tax_status"] if hotel else None,
                "accommodation_occupancy_status": hotel["occupancy_status"] if hotel else None,
                "accommodation_match_confidence": hotel["destination_match_confidence"] if hotel else None,
                "estimated_total": round(sum(known), 2),
                "cost_status": cost_status,
                "estimate_completeness": "partial",
                "warnings": warnings
            })

    items.sort(key=lambda x: (x["destination"].casefold(), x["estimated_total"]))
    return {
        "trip_id": trip_id,
        "origin_airport": trip["origin_airport"],
        "outbound_date": trip["outbound_date"],
        "return_date": trip["return_date"],
        "adults": party["adults"],
        "children": party["children"],
        "child_ages": ages,
        "currency": trip["currency"],
        "items": items,
        "unpriced_destinations": unpriced,
        "note": "All estimates are partial known-cost estimates. They are not all-in trip budgets and must not be treated as budget-qualified deals."
    }


def snapshot_rows(result: dict, created_at: str | None = None) -> tuple[str, list[dict]]:
    batch_id = "cost_" + secrets.token_hex(10)
    now = created_at or datetime.now(timezone.utc).isoformat()
    rows = []
    for item in result["items"]:
        rows.append({
            "id": "costitem_" + secrets.token_hex(10),
            "batch_id": batch_id,
            "trip_search_id": result["trip_id"],
            "destination_id": item["destination_id"],
            "flight_itinerary_id": item["flight_itinerary_id"],
            "accommodation_offer_id": item["accommodation_offer_id"],
            "currency": item["currency"],
            "flight_cost": item["flight_cost"],
            "accommodation_cost": item["accommodation_cost"],
            "estimated_total": item["estimated_total"],
            "cost_status": item["cost_status"],
            "assumptions_json": json.dumps(item["warnings"]),
            "flight_observed_at": item.get("flight_observed_at"),
            "accommodation_observed_at": item.get("accommodation_observed_at"),
            "created_at": now
        })
    return batch_id, rows
