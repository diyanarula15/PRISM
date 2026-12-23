"""Present canonical attractions, inclusion variants and comparable supplier listings."""

from __future__ import annotations

import json
from itertools import groupby

from app.db import connect
from app.lib.time import date_range
from app.repositories import prism_intelligence as intel
from app.prism import heritage
from app.prism.sightseeing_matches import match_preferences
from app.prism.sightseeing_parser import parse_sightseeing_offer
from app.prism.supplier_choice import compare
from app.repositories.prism_intelligence import experience_filter_facets, sightseeing_calendar_rows, sightseeing_rows
from app.repositories.supplier_tours import city, recorded_quote
from app.services import supplier_tours
from app.services.photos import sightseeing_photo_credit, sightseeing_photo_url


class SightseeingConflict(Exception):
    """The traveller needs to refresh their choice before confirming."""


def _receipt(row):
    return {key: row[key] for key in (
        "reference", "name", "destination", "date", "supplier", "price_inr", "source", "confirmed_at", "travelers",
    )}


def book_sightseeing(request):
    """Save demo tickets for the party. Replays return the receipt even if the source catalogue changed."""
    intel.ensure_schema()
    with connect(immediate=True) as conn:
        previous = intel.previous_sightseeing_booking(conn, request.request_id)
        if previous:
            if previous["price_inr"] != request.expected_price_inr or any(
                previous[key] != getattr(request, key) for key in ("source", "destination", "offer_id", "date", "travelers")
            ):
                raise SightseeingConflict("That request ID was already used for another selection.")
            return _receipt(previous)

        args = (request.destination, request.offer_id, request.date)
        quote = recorded_quote(*args) if request.source == "snapshot" else intel.sightseeing_booking_quote(conn, *args, request.travelers)
        if quote is None or quote[2] != request.expected_price_inr:
            raise SightseeingConflict("The tour or price changed. Refresh the listing and choose a date again.")
        return _receipt(intel.insert_sightseeing_booking(conn, request, quote))


def sightseeing_receipt(reference):
    row = intel.get_sightseeing_booking(reference.strip().upper())
    return _receipt(row) if row else None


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
        variant["best"] = compare(variant["offers"])
    site = heritage.catalogue()[2].get(first["offer_id"]) if first["dataset_profile"] == heritage.PROFILE else None
    cheapest = next(iter(variants.values()))["offers"][0]
    image = None if site else sightseeing_photo_url(first["name"])
    image_credit = None if site or not image else sightseeing_photo_credit(first["name"])
    return {
        "id": first["id"], "name": first["name"], "site": site, "category": first["category"], "quality": first["quality"],
        "image": image, "image_credit": image_credit,
        "offer_count": len(rows), "supplier_count": len({r["supplier"] for r in rows}),
        "variant_count": len(variants), "min_price_inr": cheapest["price_inr"], "fee_basis": cheapest["fee_basis"],
        "variants": list(variants.values()),
    }


def sightseeing_facets(destination, catalogue_only=False):
    snapshot = None if catalogue_only else city(destination)
    return supplier_tours.facets(snapshot) if snapshot else experience_filter_facets(destination)


def known_search_words(destination, words, snapshot=False):
    """The words that name a tour in the inventory on screen. A stray word would match nothing and empty the list."""
    recorded = city(destination) if snapshot else None
    return recorded.search.known(words) if recorded else intel.known_sightseeing_words(destination, words)


def destination_with(words, destinations):
    """The first other destination that lists all of these words, so "Burj Khalifa" asked in Singapore can point to Dubai."""
    return next((name for name in destinations if len(known_search_words(name, words, snapshot=True)) == len(words)), None)


def _alternative(row, filters):
    """Explain one ranked offer without borrowing inclusions from its siblings."""
    requested = {k: v for k, v in filters.items() if k != "destination" and v is not None}
    item = _attraction([row])
    variant = item["variants"][0]
    offer = variant["offers"][0]
    facts = {**variant, "categories": [item["category"]], "supplier": offer["supplier"]}
    adjusted, kept, changes = match_preferences(facts, requested)
    return {"item": item, "kept": kept, "changes": changes, "filters": adjusted}


def browse_sightseeing(*, limit, offset, refundable=None, supplier=None, meal_type=None, catalogue_only=False, **filters):
    snapshot = None if catalogue_only else city(filters["destination"])
    if snapshot:
        return supplier_tours.browse(snapshot, limit=limit, offset=offset, refundable=refundable, supplier=supplier, meal_type=meal_type,
                                     **{k: v for k, v in filters.items() if k != "destination"})
    filters["meal_type"] = meal_type
    span, total, count, rows = sightseeing_rows(limit=limit, offset=offset, **filters)
    result = {
        "date_range": span, "total": total, "matching_offers": count, "limit": limit, "offset": offset,
        "items": [_attraction(list(group)) for _, group in groupby(rows, key=lambda row: row["id"])],
    }
    filters.pop("sort", None)
    preferences = ("category", "free_cancellation", "guided", "transfer", "language", "meal", "meal_type",
                   "max_duration_minutes")
    if not total and not offset and any(filters.get(key) is not None for key in preferences):
        _, _, _, nearby = sightseeing_rows(limit=3, offset=0, closest=True, **filters)
        result["alternatives"] = [_alternative(row, filters) for row in nearby if row["misses"]]
    return result


def sightseeing_calendar(*, start, days, refundable=None, supplier=None, meal_type=None, catalogue_only=False, **filters):
    dates = [day.isoformat() for day in date_range(start, days)]
    snapshot = None if catalogue_only else city(filters["destination"])
    if snapshot:
        return supplier_tours.calendar(snapshot, dates, refundable=refundable, supplier=supplier, meal_type=meal_type,
                                       **{k: v for k, v in filters.items() if k not in ("destination", "sort")})
    filters.pop("sort", None)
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
