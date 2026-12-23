"""Rooms sold by several suppliers, in the shape of catalogue hotels so every holiday rule applies to them.

A room is always read back from the supplier tables by its id, so no client or saved price is trusted.
Hotel ids are `PRISM-<property>` and room ids are `PRISM-<offer>`: one room id is one supplier's rate."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
import json
from statistics import mean

from app.lib.time import date_range
from app.prism.normalize import haversine_km

PREFIX = "PRISM-"
IMAGES = {"luxury": "LUXURY-1", "resort": "LUXURY-2", "family": "TWIN-1", "budget": "TWIN-2",
          "business": "BUSINESS-1", "mid_range": "BUSINESS-2", "apartment": "LUXURY-2", "boutique": "FAMILY-1"}


def is_supplier_room(room_id: str | None) -> bool:
    return bool(room_id) and room_id.startswith(PREFIX)


def _transfer_area(catalog, row, neighborhood) -> str | None:
    """The transfer zone a property belongs to: the one its neighbourhood names, else the nearest."""
    zones = defaultdict(list)
    for h in catalog.indexes.hotels_by_city.get(row["destination"], []):
        if h.get("area"):
            zones[h["area"]].append(h)
    named = [zone for zone in zones if zone.lower() in (neighborhood or "").lower()]
    if named:
        return max(named, key=len)
    centres = {zone: (mean(h["lat"] for h in hotels), mean(h["lng"] for h in hotels)) for zone, hotels in zones.items()
               if all(h.get("lat") is not None and h.get("lng") is not None for h in hotels)}
    if row["lat"] is None or not centres:
        return None
    # shortcut: straight-line distance to the middle of a zone's hotels, use real zone borders if transfers ever get them
    return min(centres, key=lambda zone: haversine_km((row["lat"], row["lng"]), centres[zone]))


def hotel_record(catalog, rows) -> dict:
    """One property from its supplier rows. Suppliers misspell names, so the spelling most of them use is shown."""
    row, products = rows[0], [json.loads(r["normalized_json"]) for r in rows]
    names = Counter(p["name"] for p in products if p.get("name"))
    product = products[0]
    return {"hotel_id": PREFIX + row["canonical_id"], "name": names.most_common(1)[0][0] if names else row["canonical_name"], "city": row["destination"],
            "area": _transfer_area(catalog, row, product.get("neighborhood")), "neighborhood": product.get("neighborhood"),
            "lat": row["lat"], "lng": row["lng"], "stars": row["star_category"],
            "rating": None if row["quality_rating"] is None else round(row["quality_rating"] * 2, 1),
            "check_in_from": row["check_in_time"], "check_out_until": row["check_out_time"], "family_friendly": None,
            "image": f"images/hotels/HOTEL-{IMAGES.get(row['property_type'], 'BUSINESS-1')}.jpg"}


def _room_record(row, prices) -> dict:
    product = json.loads(row["normalized_json"])
    average = round(sum(prices.values()) / len(prices))
    return {"room_id": PREFIX + row["offer_id"], "hotel_id": PREFIX + row["canonical_id"], "room_type": row["category"],
            "name": row["canonical_room_name"], "max_adults": row["max_adults"], "max_children": row["max_children"],
            "price_per_night": {"amount": average, "currency": "INR"}, "night_prices": prices,
            "refundable": {"refundable": True, "non_refundable": False}.get(row["refundable_status"]),
            "supplier": row["supplier"], "meal": row["meal_plan"], "cancellation": product.get("cancellation"),
            "free_cancellation": row["refundable_status"] == "refundable",
            "product": json.dumps([row["room_group_id"], row["meal_plan"]])}


def _overlay(catalog, offers, quotes):
    if not offers:
        return catalog
    ix = catalog.indexes
    hotels, rooms, left = dict(ix.hotels_by_id), dict(ix.rooms_by_id), dict(ix.availability_by_room_date)
    by_city, by_hotel = dict(ix.hotels_by_city), dict(ix.rooms_by_hotel)
    nights = defaultdict(dict)
    for q in quotes:
        nights[q["offer_id"]][q["stay_date"]] = q
    properties = defaultdict(list)
    for row in offers:
        properties[row["canonical_id"]].append(row)
    for row in offers:
        priced = nights.get(row["offer_id"])
        if not priced or PREFIX + row["offer_id"] in rooms:
            continue
        hotel_id = PREFIX + row["canonical_id"]
        if hotel_id not in hotels:
            hotels[hotel_id] = hotel_record(catalog, properties[row["canonical_id"]])
            by_city[row["destination"]] = [*by_city.get(row["destination"], []), hotels[hotel_id]]
        room = _room_record(row, {day: q["total_payable_amount"] for day, q in priced.items()})
        rooms[room["room_id"]] = room
        by_hotel[hotel_id] = [*by_hotel.get(hotel_id, []), room]
        for day, q in priced.items():
            left[(room["room_id"], day)] = q["available_inventory"]
    return replace(catalog, indexes=replace(ix, hotels_by_id=hotels, rooms_by_id=rooms, availability_by_room_date=left,
                                            hotels_by_city=by_city, rooms_by_hotel=by_hotel))


def with_rooms(catalog, room_ids, start, end):
    """Add these supplier rooms, priced for each night of the trip."""
    missing = sorted({r.removeprefix(PREFIX) for r in room_ids if is_supplier_room(r) and r not in catalog.indexes.rooms_by_id})
    if not missing:
        return catalog
    from app.repositories.prism_intelligence import holiday_hotel_rows
    return _overlay(catalog, *holiday_hotel_rows([d.isoformat() for d in date_range(start, (end - start).days)], offer_ids=missing))


def with_city_rooms(catalog, city, check_in, nights):
    """Add every supplier room in a city that can be booked for the whole stay."""
    from app.repositories.prism_intelligence import holiday_hotel_rows
    offers, quotes = holiday_hotel_rows([d.isoformat() for d in date_range(check_in, nights)], city=city)
    count = defaultdict(int)
    for q in quotes:
        count[q["offer_id"]] += 1
    offers = [o for o in offers if count[o["offer_id"]] == nights and o["minimum_stay"] <= nights <= o["maximum_stay"]]
    return _overlay(catalog, offers, quotes)
