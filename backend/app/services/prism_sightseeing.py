"""Present canonical attractions, inclusion variants and comparable supplier listings."""

from __future__ import annotations

import json
from itertools import groupby

from app.lib.time import date_range
from app.prism import heritage
from app.prism.sightseeing_matches import match_preferences
from app.prism.sightseeing_parser import parse_sightseeing_offer
from app.repositories.prism_intelligence import experience_filter_facets, sightseeing_calendar_rows, sightseeing_rows
from app.repositories.supplier_tours import city
from app.services import supplier_tours


def _flag(value):
    return None if value is None else bool(value)


def _attraction(rows):
    # Rows are already ordered by the matching price. Commercial terms are compared *within*
    # an inclusion variant, so a non-refundable option never hides a flexible alternative.
    first = rows[0]
    variants = {}
    for row in rows:
        product = json.loads(row["normalized_json"])
        parsed = parse_sightseeing_offer(product)
        # The persisted variant fingerprint covers access, duration, transfers, guide, meals,
        # equipment and covered sites. Free text can further distinguish slots, shows and bundles.
        guide_mode = "self_guided" if row["guided"] == 0 else row["guide_mode"]
        transfer_status = "excluded" if row["transfer_included"] == 0 else parsed.transfer_status
        key = (row["variant_id"] or row["offer_id"], row["guided"], row["transfer_included"],
               row["meal_included"], row["meals_json"], row["access_tier"], guide_mode,
               row["group_mode"], parsed.time_slot_tier, transfer_status, parsed.show_addons,
               parsed.combo_attractions)
        if key not in variants:
            variants[key] = {
                "access": product.get("access"), "access_tier": row["access_tier"],
                "duration_minutes": row["duration_minutes"], "transfer": _flag(row["transfer_included"]),
                "guided": _flag(row["guided"]), "guide_mode": guide_mode, "group_mode": row["group_mode"],
                "meal": _flag(row["meal_included"]), "meals": json.loads(row["meals_json"]),
                "equipment": product.get("equipment") or [], "included_attractions": product.get("included_attractions") or [],
                "time_slot": parsed.time_slot_tier, "shows": list(parsed.show_addons),
                "transfer_status": transfer_status, "combos": list(parsed.combo_attractions),
                "offers": [],
            }
        variants[key]["offers"].append({
            "id": row["offer_id"], "name": product.get("name"), "supplier": row["supplier"],
            "price_inr": row["price_inr"], "fee_basis": row["unit"] or product.get("pricing_unit") or product.get("fee_basis"),
            "cancellation": product.get("cancellation"), "free_cancellation": _flag(row["free_cancellation"]),
            "languages": json.loads(row["languages_json"]), "source": row["source_type"],
            "available_spots": row["available_spots"],
        })

    for variant in variants.values():
        flags = {offer["free_cancellation"] for offer in variant["offers"]}
        variant["free_cancellation"] = True if True in flags else False if flags == {False} else None
        variant["languages"] = sorted({lang for offer in variant["offers"] for lang in offer["languages"]})
    site = heritage.catalogue()[2].get(first["offer_id"]) if first["dataset_profile"] == heritage.PROFILE else None
    cheapest = next(iter(variants.values()))["offers"][0]
    return {
        "id": first["id"], "name": first["name"], "site": site, "category": first["category"], "quality": first["quality"],
        "offer_count": len(rows), "supplier_count": len({r["supplier"] for r in rows}),
        "variant_count": len(variants), "min_price_inr": cheapest["price_inr"], "fee_basis": cheapest["fee_basis"],
        "variants": list(variants.values()),
    }


def sightseeing_facets(destination):
    snapshot = city(destination)
    return supplier_tours.facets(snapshot) if snapshot else experience_filter_facets(destination)


def _alternative(row, filters):
    """Explain one ranked offer without borrowing inclusions from its siblings."""
    requested = {k: v for k, v in filters.items() if k != "destination" and v is not None}
    item = _attraction([row])
    variant = item["variants"][0]
    offer = variant["offers"][0]
    facts = {**variant, "categories": [item["category"]], "supplier": offer["supplier"]}
    adjusted, kept, changes = match_preferences(facts, requested)
    return {"item": item, "kept": kept, "changes": changes, "filters": adjusted}


def browse_sightseeing(*, limit, offset, refundable=None, supplier=None, meal_type=None, **filters):
    snapshot = city(filters["destination"])
    if snapshot:
        return supplier_tours.browse(snapshot, limit=limit, offset=offset, refundable=refundable, supplier=supplier, meal_type=meal_type,
                                     **{k: v for k, v in filters.items() if k != "destination"})
    filters["meal_type"] = meal_type
    span, total, count, rows = sightseeing_rows(limit=limit, offset=offset, **filters)
    result = {
        "date_range": span, "total": total, "matching_offers": count, "limit": limit, "offset": offset,
        "items": [_attraction(list(group)) for _, group in groupby(rows, key=lambda row: row["id"])],
    }
    preferences = ("category", "free_cancellation", "guided", "transfer", "language", "meal", "meal_type",
                   "max_duration_minutes")
    if not total and not offset and any(filters.get(key) is not None for key in preferences):
        _, _, _, nearby = sightseeing_rows(limit=3, offset=0, closest=True, **filters)
        result["alternatives"] = [_alternative(row, filters) for row in nearby if row["misses"]]
    return result


def sightseeing_calendar(*, start, days, refundable=None, supplier=None, meal_type=None, **filters):
    dates = [day.isoformat() for day in date_range(start, days)]
    snapshot = city(filters["destination"])
    if snapshot:
        return supplier_tours.calendar(snapshot, dates, refundable=refundable, supplier=supplier, meal_type=meal_type,
                                       **{k: v for k, v in filters.items() if k != "destination"})
    rows = sightseeing_calendar_rows(dates=dates, meal_type=meal_type, **filters)
    by_date = {row["date"]: row for row in rows}
    calendar = []
    for date in dates:
        row = by_date.get(date)
        status = "unknown"
        if row and row["listings"]:
            status = "available"
        elif row and row["blocked"] == row["candidates"]:
            status = "unavailable"
        comparable = row and row["min_unit"] == row["max_unit"]
        calendar.append({
            "date": date, "status": status,
            "attractions": row["attractions"] if row else 0,
            "listings": row["listings"] if row else 0,
            "min_price_inr": row["min_price_inr"] if comparable else None,
            "fee_basis": row["min_unit"] if comparable else None,
        })
    return {"days": calendar}
