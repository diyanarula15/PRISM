"""Compare what a holiday pays with every supplier selling the same ticket or the same room.

Read-only. The traveler sees how many suppliers were compared, what the current choice saves, and the one
change that would save more. The change itself goes through the normal preview and apply."""
from app.engine.change import visit_item_id
from app.models import ADD_ATTRACTIONS, CHANGE_HOTEL, MAX_BATCH_ADDITIONS
from app.prism.holiday_hotels import is_supplier_room, with_city_rooms
from app.prism.holiday_offers import for_package, offers_for
from app.prism.supplier_choice import compare
from app.rules.common import Party
from app.services.alternatives import room_offers
from app.services.modifications import check_day


def _item(item_id, price, offers, held_id):
    """One line of the comparison, or None when fewer than two suppliers sell this product."""
    result = compare(offers)
    if result is None or result["suppliers"] < 2:
        return None
    dearest = result["price_inr"] + result["saving_inr"]
    better = result if result["price_inr"] < price and result["offer_id"] != held_id else None
    return {"item_id": item_id, "suppliers": result["suppliers"], "saved_inr": 0 if better else max(0, dearest - price),
            "better": better and {"offer_id": better["offer_id"], "supplier": better["supplier"],
                                  "price_inr": better["price_inr"], "saving_inr": price - better["price_inr"]}}


def compare_holiday(stored, catalog) -> dict:
    pkg = stored.package
    catalog = for_package(catalog, pkg)
    party = Party(pkg.adults, tuple(pkg.child_ages))
    items, switches, days = [], [], {}
    for visit in pkg.visits:
        if not visit.price:
            continue  # a free sight needs no ticket
        day = visit.start.date().isoformat()
        city = catalog.indexes.attractions_by_id[visit.attraction_id]["city"]
        if (city, day) not in days:
            days[(city, day)] = offers_for(catalog, city, day, party)
        tickets = days[(city, day)].get(visit.attraction_id, [])
        check_day(pkg, catalog, visit.attraction_id, day, tickets)
        held = (visit.offer_details or {}).get("offer_id")
        product = next((t["product"] for t in tickets if t["offer_id"] == held), None)
        if product is None:
            # A catalogue visit is plain admission: compare it with the cheapest standard admission on sale.
            standard = [t for t in tickets if t["standard_admission"] and not t["unavailable_reason"]]
            product = min(standard, key=lambda t: t["price_inr"])["product"] if standard and not held else None
        line = _item(visit_item_id(visit.attraction_id), visit.price, [t for t in tickets if t["product"] == product], held)
        if line:
            items.append(line)
            if line["better"]:
                switches.append({"attraction_id": visit.attraction_id, "date": day, "offer_id": line["better"]["offer_id"],
                                 "preferred_start": visit.start.strftime("%H:%M")})
    for stay, hotel in zip(pkg.plan.stays, pkg.hotels):
        if not is_supplier_room(hotel.room_id):
            continue
        rooms = with_city_rooms(catalog, stay.city, stay.check_in, stay.nights).indexes.rooms_by_hotel.get(hotel.hotel_id, [])
        offers = room_offers(rooms, pkg, stay)
        product = next((o["product"] for o in offers if o["offer_id"] == hotel.room_id), None)
        line = _item(hotel.stay_id, hotel.total_price, [o for o in offers if o["product"] == product], hotel.room_id)
        if line:
            if line["better"]:
                line["command"] = {"kind": CHANGE_HOTEL, "stay_id": stay.stay_id, "hotel_id": hotel.hotel_id,
                                   "room_id": line["better"]["offer_id"]}
            items.append(line)
    switches = switches[:MAX_BATCH_ADDITIONS]
    ids = {s["offer_id"] for s in switches}
    return {"package_id": stored.id, "version": stored.version, "items": items,
            "saving_inr": sum(i["better"]["saving_inr"] for i in items if i["better"] and i["better"]["offer_id"] in ids),
            "command": {"kind": ADD_ATTRACTIONS, "additions": switches} if switches else None}
