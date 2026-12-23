"""Resolve holiday tickets against dated sightseeing inventory, never client prices."""
from collections import defaultdict
from dataclasses import replace
import json

from app.lib.catalog_identity import canonical_json
from app.prism.holiday_hotels import with_rooms
from app.prism.holiday_landmarks import LANDMARKS
from app.lib.time import minutes_of_day, parse_date, weekday_code
from app.prism.normalize import is_whole
from app.prism.sightseeing_parser import parse_sightseeing_offer
from app.prism.static_facts import extract_static_facts


def _ticket(row, product, record, day, party):
    facts = extract_static_facts(product, data_mode=row["data_mode"], dataset_profile=row["dataset_profile"])
    duration = facts["duration_minutes"]
    start, end = product.get("start_minute"), product.get("end_minute")
    if row["local_start_minute"] is not None:
        start, end = row["local_start_minute"], row["local_end_minute"]
    if not duration or not all(type(t) is int and 0 <= t <= 1440 for t in (start, end)):
        return None

    def clock(minutes):
        return f"{minutes // 60:02}:{minutes % 60:02}"

    opens = max(record["open_from"], clock(start))
    closes = min(record["open_until"], clock(end))
    if row["data_mode"] == "synthetic" and minutes_of_day(closes) - minutes_of_day(opens) < duration:
        # Generated evening tours share one 16:00-19:30 slot, which some venues only open after.
        opens, closes = record["open_from"], record["open_until"]
    unit, price = row["pricing_unit"], row["total_payable_amount"]
    child = None
    if row["quote_version"] is None:
        total = None
    elif unit == "per_person":
        # The child base replaces the adult base. Mandatory charges remain payable.
        if row["child_amount"] is not None and row["base_amount"] is not None:
            child = row["child_amount"] + price - row["base_amount"]
        else:
            child = price
        total = party.adults * price + party.children * child
    elif unit == "per_group":
        total = price
    else:
        return None
    if total is not None and (not is_whole(total) or (child is not None and child < 0)):
        return None
    reason = None
    meta = product.get("variant_meta") or {}
    if total is None:
        reason = "No confirmed price or availability for this date."
    elif any(age < (meta.get("minimum_age") or 0) for age in party.child_ages):
        reason = "A child in your party is below the minimum age."
    elif party.travelers < (meta.get("group_size_min") or 1) or party.travelers > (meta.get("group_size_max") or party.travelers):
        reason = "Your party is outside the supplier’s group size range."
    elif row["available_spots"] < party.travelers:
        reason = "Too few places for your party."
    elif minutes_of_day(closes) - minutes_of_day(opens) < duration:
        reason = "This tour falls outside visiting hours."
    parts = [product["access"]] if product.get("access") else []
    if facts["guided"] is not None:
        guide = {"private_guide": "Private guide", "group_guide": "Group guide"}.get(meta.get("guide_type"), "Guided")
        parts.append(guide if facts["guided"] else "Self-guided")
    if facts["languages"]:
        parts.append(", ".join(facts["languages"]))
    if facts["transfer_included"] is not None:
        parts.append("Transfers included" if facts["transfer_included"] else "No transfers")
    if facts["meal_included"] is not None:
        parts.append(", ".join(facts["meals"]).title() or ("Meal included" if facts["meal_included"] else "No meal"))
    parts.extend(product.get("equipment") or [])
    return dict(offer_id=row["offer_id"], supplier=row["supplier"], name=product["name"],
                date=day, quote_version=row["quote_version"], duration_minutes=duration,
                open_from=opens, open_until=closes, pricing_unit=unit, unit_price_inr=price,
                child_price_inr=child, price_inr=total, inclusions=parts,
                cancellation=product.get("cancellation"), unavailable_reason=reason)


def _landmarks(records):
    names = {}
    for rec in records:
        names[rec["name"]] = rec
        if rec["attraction_id"] in LANDMARKS:
            names[LANDMARKS[rec["attraction_id"]]] = rec
    return names


def tour_record(aid, ticket):
    """A dated supplier product is open only on its quoted weekday and window."""
    return dict(attraction_id=aid, name=ticket["landmark"], city=ticket["city"],
                category=ticket["category"], open_days=[weekday_code(parse_date(ticket["date"]))],
                open_from=ticket["open_from"], open_until=ticket["open_until"],
                visit_minutes=ticket["duration_minutes"])


def _choices(catalog, rows, day, party, extra=None):
    names = {}
    result = defaultdict(list)
    for row in rows:
        city = row["destination"]
        if city not in names:
            names[city] = _landmarks(catalog.indexes.attractions_by_city.get(city, []))
        product = json.loads(row["normalized_json"])
        rec = names[city].get(product.get("attraction")) or names[city].get(row["canonical_name"])
        if product.get("catalog_id"):
            rec = catalog.indexes.attractions_by_id.get(product["catalog_id"])
            if not rec or rec["city"] != city:
                continue
        # Only catalogue venues have a basic admission option. Other experiences
        # derive their entire schedule and price from a specific supplier quote.
        ticket = _ticket(row, product, rec or {"open_from": "00:00", "open_until": "24:00"}, day, party)
        if not ticket:
            continue
        if rec:
            aid = rec["attraction_id"]
        else:
            aid = "PRISM-" + row["experience_group_id"]
            ticket.update(landmark=row["canonical_name"], city=city, category=row["experience_category"])
        result[aid].append(ticket)
        if extra is not None:
            facts, parsed = extract_static_facts(product, data_mode=row["data_mode"], dataset_profile=row["dataset_profile"]), parse_sightseeing_offer(product)
            extra[ticket["offer_id"]] = {
                "free_cancellation": facts["free_cancellation"], "transfer": facts["transfer_included"], "guided": facts["guided"],
                "meals": facts["meals"], "meal": facts["meal_included"], "standard_admission": product.get("access") == "Standard admission" and not facts["guided"],
                "product": canonical_json([row["variant_id"] or row["offer_id"], product.get("access"), facts["guided"], facts["transfer_included"],
                                           facts["meals"], facts["guide_mode"], facts["group_mode"], parsed.time_slot_tier,
                                           list(parsed.show_addons), list(parsed.combo_attractions)])}
    for tickets in result.values():
        tickets.sort(key=lambda t: (bool(t["unavailable_reason"]), t["price_inr"] is None,
                                    t["price_inr"], t["supplier"], t["offer_id"]))
    return result


def offers_for(catalog, city, day, party):
    """Every ticket for a day with display facts. `resolve` leaves these out, because a held ticket is compared field by field."""
    from app.repositories.prism_intelligence import holiday_offer_rows
    extra = {}
    choices = _choices(catalog, holiday_offer_rows(day, city=city), day, party, extra)
    for tickets in choices.values():
        for ticket in tickets:
            ticket.update(extra[ticket["offer_id"]])
    return choices


def with_offers(catalog, tickets):
    """Override only the selected visits in a request-local index."""
    if not tickets:
        return catalog
    attractions = catalog.indexes.attractions_by_id.copy()
    for aid, ticket in tickets.items():
        base = tour_record(aid, ticket) if aid.startswith("PRISM-") else attractions[aid]
        attractions[aid] = dict(base, supplier_offer=ticket, visit_minutes=ticket["duration_minutes"],
                                open_from=ticket["open_from"], open_until=ticket["open_until"])
    return replace(catalog, indexes=replace(catalog.indexes, attractions_by_id=attractions))


def flight_record(offer):
    """A TBO fare in the shape of a catalogue flight, so the same rules and repairs apply to it."""
    first, last = offer["legs"][0], offer["legs"][-1]
    return {"flight_id": offer["id"], "airline": " + ".join(offer["airlines"]), "flight_number": offer["flight_number"],
            "from": first["from"]["code"], "to": last["to"]["code"], "departure_local": offer["depart"],
            "arrival_local": offer["arrive"], "stops": offer["stops"], "duration_minutes": offer["duration_minutes"],
            "seats_left": offer["seats_left"], "cabin": (offer["cabin"] or "").upper() or None, "live_offer": offer}


def with_flights(catalog, offers):
    """Add only these TBO fares to a request-local index."""
    ix = catalog.indexes
    records = [flight_record(o) for o in offers if o["id"] not in ix.flights_by_id]
    if not records:
        return catalog
    by_id, arrivals, departures = ix.flights_by_id.copy(), ix.flights_by_arrival_date.copy(), ix.flights_by_departure_date.copy()
    for rec in records:
        by_id[rec["flight_id"]] = rec
        for index, day in ((arrivals, rec["arrival_local"][:10]), (departures, rec["departure_local"][:10])):
            index[day] = [*index.get(day, []), rec]
    return replace(catalog, indexes=replace(ix, flights_by_id=by_id, flights_by_arrival_date=arrivals,
                                            flights_by_departure_date=departures))


def for_package(catalog, *packages):
    """Overlay the supplier tickets, supplier rooms and TBO fares these packages hold. A ticket already chosen for this change wins."""
    packages = [p for p in packages if p is not None]
    chosen = catalog.indexes.attractions_by_id
    catalog = with_flights(catalog, [f.offer_details for p in packages for f in (p.arrival_flight, p.return_flight) if f.live_offer])
    for p in packages:
        catalog = with_rooms(catalog, [h.room_id for h in p.hotels], p.plan.start_date, p.plan.end_date)
    return with_offers(catalog, {v.attraction_id: v.offer_details for p in packages for v in p.visits
                                 if v.supplier_offer and not chosen.get(v.attraction_id, {}).get("supplier_offer")})


def resolve(catalog, party, requests):
    """Rebuild identities from indexed supplier rows, including on exported-trip validation."""
    from app.repositories.prism_intelligence import holiday_offer_rows
    by_day = defaultdict(list)
    for aid, day, oid, terms in requests:
        if not isinstance(oid, str) or not oid:
            return None
        by_day[day].append((aid, oid, terms))
    selected = {}
    for day, entries in by_day.items():
        rows = holiday_offer_rows(day, offer_ids=[oid for _, oid, _ in entries])
        options = _choices(catalog, rows, day, party)
        for aid, oid, terms in entries:
            ticket = next((t for t in options[aid] if t["offer_id"] == oid), None)
            if not ticket or ticket["unavailable_reason"] or aid in selected:
                return None
            if terms is not None and canonical_json(terms) != canonical_json(ticket):
                return None
            selected[aid] = ticket
    return with_offers(catalog, selected)
