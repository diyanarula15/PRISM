#!/usr/bin/env python3
"""Regenerate synthetic matching evidence and local, in-process measurements.

From the project root: PYTHONPATH=backend:backend/tests .venv/bin/python scripts/audit_algorithms.py
"""

import argparse
from copy import deepcopy
from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN
import json
from math import acos, ceil, cos, radians, sin
import os
from pathlib import Path
import platform
import re
from statistics import median
import sys
from time import perf_counter
from types import SimpleNamespace

from app.catalog.load import load_catalog
from app.engine.build import MINIMUM_COST, build_package
from app.prism.inventory import load_inventory
from app.prism.matching import classify_experiences, compare_hotels, experience_groups, hotel_groups, room_compatible
from app.prism.planning import MAX_SEARCH_PLANS, _Planner, discover, ripple
from synth import request, simple_world

ROOT = Path(__file__).resolve().parents[1]
PREFS = {"days": 4, "start_date": "2027-04-10", "adults": 2, "budget": 65000,
         "interests": ["nature", "culture", "relaxation"], "pace": "balanced"}
DEMO_PROPERTY_PINS = {"teak-ubud-direct-flex": (-8.5221, 115.262),
                      "fern-ubud-maple-saver": (-8.48005, 115.2749)}


def matching_cases():
    hotel = {"name": "Cèdar Boutique Hotel", "supplier": "Direct", "supplier_property_id": "p1",
             "address": "Jalan Pantai No. 8, Ubud, Bali", "city": "Ubud", "lat": -8.51, "lng": 115.26}
    reseller = {**hotel, "supplier": "Reseller", "supplier_property_id": "r5"}
    room = {"room": {"name": "Deluxe Garden King", "category": "Deluxe Garden", "bed": "King bed",
                     "occupancy": 2, "size_sqm": 32}, "refundable": True}
    visit = {"name": "Rainforest gate ticket", "attraction": "Rainforest Reserve", "lat": -8.51,
             "lng": 115.26, "duration_minutes": 90, "start_minute": 540, "end_minute": 1020,
             "access": "General admission", "guide": False, "transfers": False, "equipment": [],
             "meal": None, "interests": ["nature"], "included_attractions": ["Rainforest Reserve"],
             "refundable": True, "cancellation": "Refund until 24 hours before visit"}

    def room_case(**changes):
        return {**room, "room": {**room["room"], **changes}}

    # Labels state the assumed entity identities or inclusions in these constructed
    # pairs. The classifiers are only called after labels have been recorded.
    return {
        "hotel_property_identity": (hotel, [
            ("accent/case/punctuation", True, {**reseller, "name": "CEDAR—BOUTIQUE HOTEL"}),
            ("different title with explicit alias", True,
             {**reseller, "name": "Cedar Heritage", "aliases": ["Cedar Boutique Hotel"]}),
            ("same numbered address with abbreviations", True,
             {**reseller, "address": "Jl. Pantai 8, Ubud, Bali", "lat": None, "lng": None}),
            ("same property with malformed pin and full address", True, {**reseller, "lat": 100}),
            ("minor spelling variation with matching address and pin", True,
             {**reseller, "name": "Cedar Boutiqe Hotel"}),
            ("same physical property after a rebrand with no alias", True,
             {**reseller, "name": "Orchard Rooms and Suites"}),
            ("same property with a plausible but wrong pin", True, {**reseller, "lat": -8.53}),
            ("similar neighboring property at another street number", False,
             {**reseller, "name": "Cedar Garden Boutique Hotel", "address": "Jalan Pantai No. 9, Ubud, Bali"}),
            ("same brand, another city, with matching abbreviated street", False,
             {**reseller, "address": "Jalan Pantai No. 8, Ubud, Bali", "city": "Sanur", "lat": None}),
            ("separate registries and no location evidence", False,
             {**reseller, "address": None, "lat": None, "lng": None}),
            ("same supplier with separate property IDs", False, {**hotel, "supplier_property_id": "p9"}),
            ("other property with similar name and near pins", False,
             {**reseller, "name": "Cedar Bay Boutique Hotel", "address": None}),
        ]),
        "room_type_compatibility_within_one_property": (room, [
            ("supplier display name changes, structured fields agree", True,
             room_case(name="Garden View King Special")),
            ("category formatting, bed count synonym, modest size discrepancy", True,
             room_case(category="DELUXE-GARDEN", bed="1 King", size_sqm=34)),
            ("refundable and prepaid nonrefundable rates for same room", True,
             {**room, "refundable": False, "payment": "Prepay"}),
            ("size missing, other structured room fields agree", True, room_case(size_sqm=None)),
            ("same category uses supplier-specific structured category text", True,
             room_case(category="Garden Deluxe")),
            ("distinct category", False, room_case(category="Superior Garden")),
            ("king versus twin", False, room_case(bed="2 Twin beds")),
            ("different allowed occupancy", False, room_case(occupancy=3)),
            ("different floor area", False, room_case(size_sqm=51)),
            ("same-looking room with unverified occupancy", False, room_case(occupancy=None)),
        ]),
        "sightseeing_inclusion_equivalence": (visit, [
            ("supplier display title changes", "equivalent", {**visit, "name": "Reserve admission voucher"}),
            ("same inclusions with different refund policy", "equivalent",
             {**visit, "refundable": False, "cancellation": "No refund"}),
            ("same access with another booking window", "equivalent", {**visit, "start_minute": 600}),
            ("same inclusion in ground truth, guide field unavailable", "equivalent", {**visit, "guide": None}),
            ("same inclusion in ground truth, location unverified", "equivalent", {**visit, "lat": None}),
            ("guided visit", "different_inclusions", {**visit, "guide": True}),
            ("transfer bundle", "different_inclusions", {**visit, "transfers": True}),
            ("different duration", "different_inclusions", {**visit, "duration_minutes": 120}),
            ("different access", "different_inclusions", {**visit, "access": "Research canopy access"}),
            ("extra admission", "different_inclusions",
             {**visit, "included_attractions": ["Rainforest Reserve", "Waterfall Deck"]}),
            ("meal inclusion", "different_inclusions", {**visit, "meal": "Lunch"}),
            ("equipment inclusion", "different_inclusions", {**visit, "equipment": ["Binoculars"]}),
            ("related walk sharing an attraction", "related", {**visit, "attraction": "Waterfall Deck"}),
            ("distant namesake", "different", {**visit, "lat": -8.59}),
            ("unrelated product", "different", {**visit, "attraction": "Clay Studio", "lat": -8.65,
                                                 "included_attractions": ["Clay Studio"], "interests": ["culture"]}),
        ]),
    }


def matching_evaluation():
    classifiers = {
        "hotel_property_identity": lambda a, b: compare_hotels(a, b)["merge"],
        "room_type_compatibility_within_one_property": room_compatible,
        "sightseeing_inclusion_equivalence": lambda a, b: classify_experiences(a, b)["classification"],
    }
    report = {"scope": "Hand-labeled synthetic challenge pairs with shared anchors. No operational generalization.",
              "tasks": {}}
    for task, (anchor, cases) in matching_cases().items():
        counts = dict.fromkeys(("true_positive", "false_positive", "false_negative", "true_negative"), 0)
        rows = []
        for description, label, second in cases:
            prediction = classifiers[task](anchor, second)
            expected = label is True or label == "equivalent"
            actual = prediction is True or prediction == "equivalent"
            category = ("true" if expected == actual else "false") + ("_positive" if actual else "_negative")
            counts[category] += 1
            rows.append({"pair": description, "other_offer": second, "expected": label, "observed": prediction,
                         "confusion_matrix_category": category})
        tp, fp, fn, tn = counts.values()
        precision = tp / (tp + fp)
        recall = tp / (tp + fn)
        report["tasks"][task] = {"anchor": anchor, "pairs": rows, "count": sum(counts.values()),
                                 "counts": counts, "precision": precision, "recall": recall,
                                 "f1": 2 * precision * recall / (precision + recall)}
    return report


def scaled_inventory(original, replicas):
    inventory = {"hotels": [], "experiences": []}
    for replica in range(replicas):
        segment = chr(ord("A") + replica)
        for kind, offers in original.items():
            for offer in offers:
                cloned = deepcopy(offer)
                if replica:
                    cloned["id"] += f"-{segment}"
                    cloned["name"] += f" District {segment}"
                    if cloned.get("lat") is not None:
                        cloned["lat"] += 0.035 * replica
                    for key in ("supplier_property_id", "supplier_product_id", "catalog_id"):
                        if cloned.get(key):
                            cloned[key] += f"-{segment}"
                    if kind == "hotels":
                        cloned["address"] = f"District {segment} {cloned['address']}"
                        cloned["aliases"] = [f"{name} District {segment}" for name in cloned["aliases"]]
                    else:
                        cloned["attraction"] += f" District {segment}"
                        cloned["included_attractions"] = [f"{name} District {segment}"
                                                         for name in cloned["included_attractions"]]
                inventory[kind].append(cloned)
    return inventory


def measure(work, repeats):
    samples = []
    for _ in range(repeats):
        start = perf_counter()
        result = work()
        samples.append(round((perf_counter() - start) * 1000, 3))
    return result, {"median_ms": round(median(samples), 3), "samples_ms": samples}


def verify_demo_cost(plan, prefs):
    def total(offer):
        return sum(Decimal(offer[key]) for key in ("base_price", "taxes", "mandatory_fees"))

    hotel = plan["hotel"]
    occupancy = hotel["room"]["occupancy"]
    rooms = (prefs["adults"] + occupancy - 1) // occupancy
    accommodation = rooms * (prefs["days"] - 1) * total(hotel)
    activities = prefs["adults"] * sum(map(total, plan["experiences"]))
    hotel_lat, hotel_lng = map(radians, DEMO_PROPERTY_PINS[hotel["id"]])
    expected_routes = {}
    for offer in plan["experiences"]:
        lat, lng = map(radians, (offer["lat"], offer["lng"]))
        cosine = sin(hotel_lat) * sin(lat) + cos(hotel_lat) * cos(lat) * cos(hotel_lng - lng)
        road_km = 6371 * acos(min(1, max(-1, cosine))) * 1.25
        fare = Decimal(0) if offer["transfers"] else Decimal(str(52 * road_km)).quantize(
            Decimal(1), rounding=ROUND_HALF_EVEN
        )
        expected_routes[offer["id"]] = fare, 2 * ceil(2 * road_km)
    transport = sum(fare for fare, _ in expected_routes.values())
    assert sum(minutes for _, minutes in expected_routes.values()) == plan["metrics"]["travel_minutes"]
    events = {event["offer_id"]: (event["transport_cost"], event["travel_minutes"])
              for day in plan["schedule"] for event in day["events"]}
    assert events == expected_routes
    assert (accommodation, activities, transport, accommodation + activities + transport) == tuple(
        Decimal(plan["metrics"][key]) for key in ("accommodation", "activities", "transport", "total")
    )


def synthetic_original(repeats):
    rows = []
    for size in (16, 64, 256):
        world = simple_world()
        for index in range(1, size):
            world.hotel(f"indexed-hotel-{index}", "X")
            world.room(f"indexed-room-{index}", f"indexed-hotel-{index}", 600 + index)
        world.airport_transfer("alternate-taxi", "AX", "X", 130)
        world.flight("alternate-arrival", "HOM", "AX", "2027-04-09T21:00:00", "2027-04-10T08:00:00", 1100)
        world.flight("alternate-return", "AX", "HOM", "2027-04-13T17:00:00", "2027-04-13T22:00:00", 1100)
        catalog = world.loaded()
        result, timing = measure(lambda: build_package(request(), catalog, MINIMUM_COST), repeats)
        assert result.status == "FOUND" and result.cheapest_total == 5760
        rows.append({"hotels": size, "room_types": size, "airport_transfer_services": 2,
                     "date_eligible_flights_each_direction": 2, "attractions": 3,
                     "total": result.cheapest_total, "stats_last_run": vars(result.stats), **timing})
    return rows


def measurements(repeats):
    original = load_inventory()
    baseline = discover(PREFS, original)["recommended"]
    verify_demo_cost(baseline, PREFS)
    change = {"preferences": PREFS, "selection": baseline["selection"], "change_kind": "hotel",
              "offer_id": "fern-ubud-maple-saver"}
    report = {
        "environment": {"python": sys.version.splitlines()[0], "platform": platform.platform(),
                        "architecture": platform.machine(), "os_reported_logical_cpus": os.cpu_count()},
        "method": "Single process, sequential perf_counter timings of in-memory calls with warm Python imports; "
                  "fixture loading, HTTP, UI, SQL and serialization are excluded. Ranking reuses prebuilt groups. "
                  "Replica districts retain supplier variations but use separate names and shifted pins.",
        "runs_per_operation": repeats,
        "prism": [],
    }
    for replicas in (1, 2, 4):
        sample = scaled_inventory(original, replicas)
        planner = _Planner(PREFS, sample)
        grouped, matching_ms = measure(lambda: (hotel_groups(sample), experience_groups(sample)), repeats)
        _, ranking_ms = measure(lambda: (planner.ranked_groups(grouped[0], hotels=True),
                                         planner.ranked_groups(grouped[1])), repeats)
        found, discovery_ms = measure(lambda: discover(PREFS, sample), repeats)
        impact, ripple_ms = measure(lambda: ripple(change, sample), repeats)
        if replicas == 1:
            verify_demo_cost(impact["after"], PREFS)
            report["bali_hotel_switch"] = {"before": impact["before"]["metrics"],
                                           "after": impact["after"]["metrics"], "delta": impact["delta"]}
            switch = {"preferences": PREFS, "selection": impact["after"]["selection"], "change_kind": "experience",
                      "offer_id": "monkey-forest-private", "replace_offer_id": "monkey-forest-gate"}
            switched = ripple(switch, sample)
            assert switched["before"]["metrics"] == impact["after"]["metrics"]
            assert switched["after"]["feasible"]
            verify_demo_cost(switched["after"], PREFS)
            report["bali_experience_switch"] = {key: switched[key]["metrics"] for key in ("before", "after")}
            report["bali_experience_switch"]["delta"] = switched["delta"]
        diagnostic = found["diagnostics"][0]
        evaluated = int(re.search(r"Evaluated ([\d,]+)", diagnostic).group(1).replace(",", ""))
        report["prism"].append({"hotels": len(sample["hotels"]), "experiences": len(sample["experiences"]),
                                "hotel_groups": len(grouped[0]), "experience_groups": len(grouped[1]),
                                "plans_evaluated": evaluated, "cap": MAX_SEARCH_PLANS,
                                "truncated": "cap was reached" in diagnostic,
                                "matching": matching_ms, "offer_ranking_without_matching": ranking_ms,
                                "discovery": discovery_ms, "hotel_ripple": ripple_ms})

    catalog = load_catalog()
    original_request = SimpleNamespace(departure_airport="BLR", destination_country="JP", start_date=date(2027, 4, 10),
                                       nights=6, adults=2, children_ages=[6], budget=350000)
    result, planner_ms = measure(lambda: build_package(original_request, catalog, MINIMUM_COST), repeats)
    report["original_loaded_catalog"] = {
        "catalog_sizes": {key: len(getattr(catalog.catalog, key)) for key in
                          ("airports", "flights", "hotels", "rooms", "availability", "transfers", "attractions")},
        "request": {**vars(original_request), "start_date": original_request.start_date.isoformat()},
        "minimum_cost": {"status": result.status, "search_complete": result.search_complete,
                         "total": result.cheapest_total, "stats_last_run": vars(result.stats), **planner_ms},
    }
    report["original_synthetic_catalogs"] = synthetic_original(repeats)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    for name, data in (("matching_evaluation", matching_evaluation()),
                       ("algorithm_measurements", measurements(args.repeats))):
        out = ROOT / "audit" / f"{name}.json"
        out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(out.relative_to(ROOT))


if __name__ == "__main__":
    main()
