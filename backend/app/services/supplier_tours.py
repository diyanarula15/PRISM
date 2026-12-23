"""Read-only tour comparisons. A snapshot observation is neither a seat count nor a booking."""
from collections import Counter, defaultdict
from heapq import nsmallest
from pathlib import Path

from app.lib.time import parse_date
from app.prism.normalize import fold_text
from app.prism.sightseeing_matches import match_preferences
from app.prism.supplier_tours import CITIES, DATES, SUPPLIERS
from app.repositories import supplier_tours as repo


DEFAULT_ARCHIVE = Path(__file__).resolve().parents[3] / "data" / "suppliers" / "hackathon_data.tar.gz"


def ensure_supplier_data(archive=DEFAULT_ARCHIVE):
    if repo.install(archive):
        print(f"Imported supplier sightseeing snapshots into {repo.location()}.", flush=True)
    else:
        print("Supplier sightseeing snapshots unchanged.", flush=True)


def _image(products):
    # The two feeds usually provide wide photographs and small thumbnails, respectively.
    return next((p["image"] for p in products if p["image"] and p["supplier"] == "SupplierA"),
                next((p["image"] for p in products if p["image"]), None))


def sightseeing_destinations(existing):
    entries = []
    current = {d["name"]: d for d in existing}
    for name, region in CITIES.items():
        city = repo.city(name)
        if not city:
            continue
        products = city.products.values()
        counts = current.get(name, {}).get("counts", {"canonical_hotels": 0})
        featured = sorted(products, key=lambda p: (p["priority"], not p["best_seller"]))
        entries.append({
            "name": name, "city_or_region": region, "image": _image(featured), "snapshot_dates": DATES,
            "recordings": sum(len(p["prices"]) for p in products),
            "counts": {**counts, "canonical_experiences": len({p["group_id"] for p in products}),
                       "active_offers": len(city.products)},
        })
    return entries + [d for d in existing if d["name"] not in {entry["name"] for entry in entries}]


def facets(city):
    products = city.products.values()
    languages = sorted({lang for p in products for lang in p["languages"]})
    return {
        "destination": city.name, "listings": len(city.products), "snapshot_dates": DATES,
        "attractions": len({p["group_id"] for p in products}), "suppliers": SUPPLIERS,
        "recordings": sum(len(p["prices"]) for p in products),
        "categories": sorted({cat for p in products for cat in p["categories"]}), "countries": [],
        "languages": [{"language": lang, "attractions": len({p["group_id"] for p in city.matches(language=lang)})}
                      for lang in languages],
        **{field: len({p["group_id"] for p in products if p[field] is True})
           for field in ("guided", "refundable", "meal", "transfer")},
        "free_cancellation": 0,
    }


def _affordable(product, day, limit):
    """Recorded on the day (or on any day), at or under the traveler's price limit."""
    prices = [product["prices"][d][0] for d in ([day] if day else DATES) if d in product["prices"]]
    return bool(prices) and (limit is None or min(prices) <= limit)


def _summary(products, day, max_price_inr=None):
    rows = [p for p in products if _affordable(p, day, max_price_inr)]
    return {"date": day, "listings": len(rows), "attractions": len({p["group_id"] for p in rows}),
            "min_price_inr": min((p["prices"][day][0] for p in rows), default=None),
            "fee_basis": None, "status": "available" if rows else "unknown"}


def _listing(p, day):
    observed = day or min(p["prices"], key=lambda d: (p["prices"][d][0], d))
    amount, currency, source = p["prices"][observed]
    return {key: p[key] for key in ("id", "supplier", "name", "guided", "meal", "transfer", "refundable",
                                     "languages", "duration_text", "access_tier", "group_mode")} | {
        "price_inr": amount, "currency": currency, "source_price": source, "observed": observed,
    }


def _comparison(products, day):
    """Prefer shared titles for the same date, with matching durations first. Never assume equivalent terms."""
    by_title = {}
    best = None
    for product in products:
        title = fold_text(product["name"])
        duration = product["duration_minutes"]
        exact = duration and "-" not in product["duration_text"].replace("–", "-").replace("—", "-")
        for date, (amount, _, _) in product["prices"].items():
            if day and day != date:
                continue
            for length in ([duration, None] if exact else [None]):
                key = title, date, length, product["supplier"]
                entry = amount, product["id"]
                if key in by_title and by_title[key] <= entry:
                    continue
                by_title[key] = entry
                other = SUPPLIERS[1] if product["supplier"] == SUPPLIERS[0] else SUPPLIERS[0]
                peer = by_title.get((title, date, length, other))
                if peer:
                    candidate = (length is None, amount + peer[0], date, *sorted([peer[1], product["id"]]))
                    best = min(best, candidate) if best else candidate
    if best:
        return {"date": best[2], "ids": best[3:], "same_duration": not best[0]}
    return None


def _group(products, day):
    listings = sorted((_listing(p, day) for p in products), key=lambda o: (o["price_inr"], o["id"]))
    first = products[0]
    categories = Counter(category for p in products for category in p["categories"])
    comparison = _comparison(products, day)
    if comparison:
        ids = comparison.pop("ids")
        comparison["offers"] = [_listing(p, comparison["date"]) for p in products if p["id"] in ids]
    return {"comparison": comparison, "id": first["group_id"], "name": first["group"], "image": _image(products),
            "offer_count": len(listings), "supplier_count": len({p["supplier"] for p in products}),
            "min_price_inr": listings[0]["price_inr"], "listings": listings,
            "category": categories.most_common(1)[0][0] if categories else "sightseeing"}


def _alternatives(city, date, filters, max_price_inr=None):
    requested = {k: v for k, v in filters.items() if v is not None}
    scope = {k: requested[k] for k in ("q", "group_id", "country") if k in requested}
    candidates = city.matches(**scope)
    if date:
        same_day = [p for p in candidates if date in p["prices"]]
        candidates = same_day or candidates
    distance = {day: abs((parse_date(day) - parse_date(date)).days) if date else 0 for day in DATES}
    ranked = []
    for rank, product in enumerate(candidates):
        prices = product["prices"]
        day = min(prices, key=lambda d: (distance[d], prices[d][0], d))
        adjusted, kept, changes = match_preferences(product, requested)
        if date:
            adjusted["date"] = day
            if date != day:
                changes.append(f"Recorded on {day}")
        if max_price_inr and prices[day][0] > max_price_inr:
            changes.append("Over your price limit")
        # Prefer verified refundability over unknown terms, then a known non-refundable offer.
        refund_rank = 0
        if requested.get("free_cancellation") or requested.get("refundable"):
            refund_rank = {True: 0, None: 1, False: 2}[product["refundable"]]
        score = (len(changes), refund_rank, distance[day])
        order = (rank if scope.get("q") else 0, prices[day][0], product["id"])
        ranked.append((score, order, product, day, adjusted, kept, changes))

    # Give different attractions a turn before repeating a group at the same score.
    first = {}
    for score, order, product, *_ in ranked:
        key = score, product["group_id"]
        first[key] = min(order, first.get(key, order))

    def priority(row):
        score, order, product = row[:3]
        return score, order != first[score, product["group_id"]], order

    return [{"item": _group([p], day), "filters": adjusted, "kept": kept, "changes": changes}
            for _, _, p, day, adjusted, kept, changes in nsmallest(3, ranked, key=priority)]


def browse(city, *, date, offset, limit, max_price_inr=None, sort=None, **filters):
    matches = city.matches(**filters)
    groups = defaultdict(list)
    for p in matches:
        if _affordable(p, date, max_price_inr):
            groups[p["group_id"]].append(p)
    ordered = list(groups.values())
    if sort == "price":
        ordered.sort(key=lambda g: min(price[0] for p in g for day, price in p["prices"].items() if day == (date or day)))
    elif (filters.get("q") or "").strip():
        # Keep the named attraction ahead of combination tickets for the same landmark.
        query = fold_text(filters["q"])
        ordered.sort(key=lambda g: not (g[0]["priority"] < 50 and query in fold_text(g[0]["group"])))
    else:
        ordered.sort(key=lambda group: (group[0]["priority"], -len({p["supplier"] for p in group}),
                                        -len(group), group[0]["group"].casefold()))
    return {"total": len(groups), "matching_offers": sum(map(len, ordered)), "limit": limit, "offset": offset,
            "alternatives": _alternatives(city, date, filters, max_price_inr) if not groups and not offset else [],
            "date_range": {"start": DATES[0], "end": DATES[-1]},
            "snapshots": [_summary(matches, day, max_price_inr) for day in DATES],
            "items": [_group(group, date) for group in ordered[offset:offset + limit]]}


def calendar(city, dates, max_price_inr=None, **filters):
    matches = city.matches(**filters)
    return {"days": [_summary(matches, day, max_price_inr) for day in dates]}


def listing_details(key):
    return repo.details(key)
