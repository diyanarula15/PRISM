"""Multi-itinerary searches: an in-memory store of the options one search returned, the option
summaries the frontend shows, and the save of the one option the traveler chooses.

Nothing is saved by a search. A search keeps its packages here (30 minutes, at most 100 searches);
only select() writes one of them to the packages table, as a normal PLANNED package.
"""

import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass

from app.engine.options import (
    BEST_RATED,
    CHEAPEST,
    FASTEST,
    FASTEST_IN_BUDGET,
    OptionSet,
    avg_stars_per_night,
    travel_minutes,
    weighted_stars,
)
from app.engine.personalization import personalization_settings
from app.export.to_trip import to_trip_json
from app.lib.catalog_identity import catalog_fingerprint
from app.lib.time import fmt_dt
from app.repositories import packages as repo
from app.rules.common import INITIAL
from app.services.itinerary import budget_summary, build_day_timeline, price_breakdown
from app.validate.validate_trip import validate_trip

TTL_SECONDS = 30 * 60
MAX_SEARCHES = 100
LABEL_ORDER = (CHEAPEST, FASTEST, FASTEST_IN_BUDGET, BEST_RATED)
MAIN_LABELS = (CHEAPEST, FASTEST, BEST_RATED)  # the three the problem statement asks for
# why a card won its label; every label shown is proven (an unproven label is never shown)
WHY = {
    CHEAPEST: "Lowest verified total price of any complete valid holiday for your request.",
    FASTEST: "Least combined time on the arrival flight, the return flight and the transfers "
    "between cities of any complete valid holiday.",
    FASTEST_IN_BUDGET: "Least flight and between-city transfer time of any complete valid holiday "
    "within your budget.",
    BEST_RATED: "Highest hotel stars per night (weighted by nights) of any complete valid holiday "
    "within your budget.",
}

_lock = threading.Lock()
_searches: "OrderedDict[str, dict]" = OrderedDict()


class SearchExpired(LookupError):
    pass


class OptionNotFound(LookupError):
    pass


class OverBudgetNotAccepted(Exception):
    """The option costs more than the budget and the traveler has not accepted that price."""


class PlanInvalid(Exception):
    def __init__(self, violations):
        super().__init__("planned package breaks a rule")
        self.violations = violations


# ------------------------------------------------------------------ store


def _prune(now: float) -> None:
    """Drop expired searches, then the oldest beyond MAX_SEARCHES. Caller holds _lock."""
    for sid in [k for k, v in _searches.items() if now - v["created"] > TTL_SECONDS]:
        del _searches[sid]
    while len(_searches) > MAX_SEARCHES:
        _searches.popitem(last=False)


def _get(search_id: str, now: float) -> dict:
    _prune(now)
    entry = _searches.get(search_id)
    if entry is None:
        raise SearchExpired(search_id)
    return entry


# ------------------------------------------------------------------ summaries


def _differences(opt: dict, first: dict) -> list[str]:
    """What is different from options[0], each only when true (see the contract)."""
    out = []
    if opt["total_inr"] < first["total_inr"]:
        out.append("Lower price")
    cities, first_cities = opt["cities"], first["cities"]
    seq = [(c["city"], c["nights"]) for c in opt["city_nights"]]
    first_seq = [(c["city"], c["nights"]) for c in first["city_nights"]]
    if set(cities) != set(first_cities):
        out.append("Different city mix")
    elif seq != first_seq:
        out.append("Different night split")
    if opt["stats"]["city_changes"] != first["stats"]["city_changes"]:
        out.append(
            "Fewer city changes"
            if opt["stats"]["city_changes"] < first["stats"]["city_changes"]
            else "More city changes"
        )
    if opt["_hotel_ids"] != first["_hotel_ids"]:
        out.append("Different hotel choice")
    if opt["_avg_stars"] != first["_avg_stars"]:
        out.append(
            "Higher-rated stays" if opt["_avg_stars"] > first["_avg_stars"] else "Simpler stays"
        )
    if opt["stats"]["travel_minutes"] < first["stats"]["travel_minutes"]:
        out.append("Less time travelling")
    if opt["_flight_ids"] != first["_flight_ids"]:
        out.append("Different flights")
    return out


def _summary(pkg, catalog, rank: int, labels: tuple[str, ...], arrival_pickup_scope: str = 'all_valid') -> dict:
    ix = catalog.indexes
    plan = pkg.plan
    n = len(plan.stays)
    hotels, names = [], []
    for stay, h in zip(plan.stays, pkg.hotels):
        hotel = ix.hotels_by_id.get(h.hotel_id) or {}
        room = ix.rooms_by_id.get(h.room_id) or {}
        hotels.append(
            {
                "city": stay.city,
                "name": hotel.get("name") or h.hotel_id,
                "stars": hotel.get("stars"),
                "nights": stay.nights,
                "room": room.get("name") or h.room_id,
                "rooms": h.rooms,
            }
        )
    visits = sorted(pkg.visits, key=lambda v: (v.start, v.attraction_id))
    names = [
        (ix.attractions_by_id.get(v.attraction_id) or {}).get("name") or v.attraction_id
        for v in visits
    ]
    avg = avg_stars_per_night(pkg, catalog)  # weighted by nights (G4 best rated); display only
    exact = weighted_stars(pkg, catalog)
    minutes = travel_minutes(pkg, catalog)
    shown = [label for label in LABEL_ORDER if label in labels]
    hotel_parts = [
        f"{h['stars']:g}★ {h['name']} ({h['city']})"
        if h["stars"] is not None
        else f"{h['name']} ({h['city']})"
        for h in hotels
    ]

    def flight(f):
        rec = ix.flights_by_id.get(f.flight_id) or {}
        return {
            "flight_number": rec.get("flight_number") or f.flight_id,
            "airline": rec.get("airline"),
            "from": f.from_airport,
            "to": f.to_airport,
            "depart": fmt_dt(f.departure),
            "arrive": fmt_dt(f.arrival),
        }

    arr, ret = pkg.arrival_flight, pkg.return_flight
    city_changes = n - 1
    plan_nights = sum(stay.nights for stay in plan.stays)
    return {
        "option_id": f"opt-{rank}",
        "rank": rank,
        "recommended": rank == 1,
        "labels": shown,
        "why": [{"label": label, "text": WHY[label] if arrival_pickup_scope == 'all_valid' else
                 WHY[label].replace('of any complete valid holiday', 'among compared complete valid holidays')
                 + ' Comparison prefers same-day airport pickup where available for each compatible flight pair.'}
                for label in shown],
        "proven_minimum": CHEAPEST in labels and arrival_pickup_scope == 'all_valid',
        "proven_minimum_within_scope": CHEAPEST in labels,
        "arrival_pickup_scope": arrival_pickup_scope,
        "over_budget": pkg.total > pkg.budget,
        "total_inr": pkg.total,
        "budget_inr": pkg.budget,
        "budget_remaining_inr": pkg.budget - pkg.total,
        "country": pkg.country_name,
        "start_date": plan.start_date.isoformat(),
        "end_date": plan.end_date.isoformat(),
        "nights": (plan.end_date - plan.start_date).days,
        "travelers": {"adults": pkg.adults, "child_ages": list(pkg.child_ages)},
        "cities": list(plan.cities),
        "city_nights": [{"city": s.city, "nights": s.nights} for s in plan.stays],
        "flights": {
            "summary": f"{arr.from_airport} → {arr.to_airport} · return {ret.from_airport} → {ret.to_airport}",
            "arrival": flight(arr),
            "return": flight(ret),
        },
        "hotels": hotels,
        "hotel_summary": " · ".join(hotel_parts),
        "attractions": names,
        "experience_summary": (
            f"{len(names)} visits incl. {', '.join(names[:3])}" if names else "No planned visits"
        ),
        "stats": {
            "cities": len(plan.cities),
            "city_changes": city_changes,
            "transfers": 2 + city_changes,
            "attractions": len(visits),
            "avg_stars": None if avg is None else round(avg, 1),
            "travel_minutes": minutes,
        },
        # the exact values the labels were chosen by (stats are rounded for display)
        "metrics": {
            "total_inr": pkg.total,
            "travel_minutes": minutes,
            "weighted_hotel_stars": avg,
            "star_nights": None if exact is None else exact.numerator * plan_nights // exact.denominator,
            "hotel_nights": plan_nights,
        },
        "badges": [],
        "differences": [],
        "preview": {
            "days": build_day_timeline(pkg, catalog),
            "pricing": price_breakdown(pkg),
            "budget": budget_summary(pkg),
        },
        # comparison helpers, removed before the response is sent
        "_hotel_ids": tuple(h.hotel_id for h in pkg.hotels),
        "_avg_stars": avg,
        "_flight_ids": (arr.flight_id, ret.flight_id),
    }


def _response(search_id: str, original: dict, objective: str, found: OptionSet, catalog,
              preferences=None) -> dict:
    arrival_scope = found.arrival_pickup_scope
    labels = found.labels or tuple(() for _ in found.packages)
    summaries = [
        _summary(p, catalog, i + 1, tuple(lb), arrival_scope)
        for i, (p, lb) in enumerate(zip(found.packages, labels))
    ]
    first = summaries[0]
    for s in summaries:
        s["differences"] = [] if s is first else _differences(s, first)
        s["badges"] = list(s["labels"])
    count = len(summaries)
    shown = {label for s in summaries for label in s["labels"]}
    headline = {
        4: "Cheapest, fastest and best rated: four holidays for your trip",
        3: "Cheapest, fastest and best rated: three holidays for your trip",
        2: "Two holidays for your trip",
        1: "One holiday for your trip",
    }[min(count, 4)]
    notes = []
    if arrival_scope != 'all_valid':
        notes.append('These comparisons prefer same-day airport pickup where available for each compatible flight pair. '
                     'An unrestricted minimum-cost search can include a cheaper next-day pickup.')
    if any(len(s["labels"]) > 1 for s in summaries):
        notes.append(
            "One holiday wins more than one of cheapest, fastest and best rated, so it "
            "carries more than one label."
        )
    if any(s["over_budget"] for s in summaries):
        notes.append(
            "The fastest holiday costs more than your budget; the fastest one within your budget "
            "is shown too."
            if FASTEST_IN_BUDGET in shown
            else "The fastest holiday costs more than your budget."
        )
    unproven = [label.lower() for label in found.unproven if label in MAIN_LABELS]
    missing = unproven or [label.lower() for label in MAIN_LABELS if label not in shown]
    if missing and not preferences:
        notes.append(
            f"We could not prove which holiday is the {' or '.join(missing)}, so that label "
            "is not shown."
        )
    if preferences:
        headline = "Your personalized trip" if count == 1 else f"{count} trips that fit your choices"
        if not found.complete:
            notes.append("These trips fit your choices, but the search stopped before comparing every route.")
        for s in summaries:
            s["badges"] = [f"{len(s['cities'])} {'city' if len(s['cities']) == 1 else 'cities'}"]
            if preferences.must_visit_id:
                s["badges"].append(catalog.indexes.attractions_by_id[preferences.must_visit_id]["name"])
    for s in summaries:
        for key in ("_hotel_ids", "_avg_stars", "_flight_ids"):
            s.pop(key)
    return {
        "status": "OPTIONS",
        "search_id": search_id,
        "objective": objective,
        "arrival_pickup_scope": arrival_scope,
        "count": count,
        "headline": headline,
        "subline": ("Within your budget, ordered by your preferred pace." if preferences
                    else "Choose the one you like best"),
        "note": " ".join(notes) or None,
        "request": original,
        "options": summaries,
    }


def open_search(trip, original: dict, objective: str, found: OptionSet, catalog, preferences=None) -> dict:
    """Remember the options of one search and return the OPTIONS response. Saves nothing."""
    search_id = uuid.uuid4().hex
    response = _response(search_id, original, objective, found, catalog, preferences)
    response["personalization"] = personalization_settings(trip, catalog, preferences)
    identity = catalog_fingerprint(catalog)
    with _lock:
        now = time.monotonic()
        _searches[search_id] = {
            "created": now,
            "catalog_fingerprint": identity,
            "trip": trip,
            "original": original,
            "objective": objective,
            "primary": found.primary,
            "complete": found.complete,
            "packages": {f"opt-{i + 1}": p for i, p in enumerate(found.packages)},
            "chosen": {},
        }
        _prune(now)
    return response


def choose(
    search_id: str, option_id: str, catalog, accept_over_budget: bool = False
) -> tuple[str, bool]:
    """Save one option as a PLANNED package. Returns (package_id, created). Choosing the same option
    of the same search again returns the package saved the first time. An option above the budget
    is saved only when the traveler accepted its price (accept_over_budget)."""
    identity = catalog_fingerprint(catalog)
    with _lock:
        entry = _get(search_id, time.monotonic())
        package = entry["packages"].get(option_id)
        if package is None:
            raise OptionNotFound(option_id)
        existing = entry["chosen"].get(option_id)
        if existing is not None:
            return existing, False
        if entry["catalog_fingerprint"] != identity:
            raise SearchExpired(search_id)
        if package.total > package.budget and not accept_over_budget:
            raise OverBudgetNotAccepted(option_id)
        violations = validate_trip(to_trip_json(package, catalog), catalog, INITIAL)
        if violations:
            raise PlanInvalid(violations)
        package_id = repo.save_package(package, request=entry["original"], catalog=catalog)
        entry["chosen"][option_id] = package_id
        return package_id, True
