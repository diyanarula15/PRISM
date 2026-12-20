"""Controlled regressions and exhaustive checks for the implementation audit."""

from datetime import date, datetime, timedelta
from itertools import permutations, product
from random import Random

import pytest

from app.engine import build as original_build
from app.engine.build import FOUND, INFEASIBLE, MINIMUM_COST, OVER_BUDGET, WITHIN_BUDGET, build_package
from app.export.to_trip import to_trip_json
from app.prism import planning
from app.prism.matching import compare_hotels, hotel_groups
from app.validate.validate_trip import validate_trip
from synth import World, oracle_minimum, request, simple_world
from test_prism_planning import activity, hotel, preview, selection


def item(kind, key, start, end, price, quantity=1, room=None):
    return {"type": kind, "catalog_id": key, "room_id": room, "start": start,
            "end": end, "quantity": quantity, "price_inr": price}


def valid_total(items, catalog, req):
    trip = to_trip_json({"trip_id": "audit-oracle", "traveler": {"name": "Audit", "home_airport": "HOM",
                         "adults": 2, "child_ages": []}, "country": "Zedland", "start_date": req.start_date,
                         "end_date": req.start_date + timedelta(days=req.nights),
                         "budget_inr": req.budget, "items": items}, catalog)
    return trip["total_inr"] if not validate_trip(trip, catalog, "INITIAL") else None


def test_identical_hotel_and_street_names_with_different_known_cities_stay_separate():
    first = {**hotel("a"), "name": "Sunset Rooms", "address": "Jalan Pantai No. 8",
             "city": "Ubud", "lat": None, "lng": None}
    second = {**first, "id": "b", "supplier": "Different Provider", "city": "Sanur"}
    assert not compare_hotels(first, second)["merge"]
    assert len(hotel_groups({"hotels": [first, second]})) == 2
    assert compare_hotels(first, {**second, "city": 123}) == compare_hotels(first, {**second, "city": None})


def test_unknown_transfer_inclusion_keeps_fare_and_total_unknown_but_retains_driving_time():
    sample = {"hotels": [hotel("stay", lng=0.25)], "experiences": [
        activity("confirmed", transfers=True), activity("unknown", transfers=None)
    ]}
    change = preview(sample, selection("stay", "confirmed"), "experience", "unknown", "confirmed")
    assert change["before"]["metrics"]["transport"] == 0
    after = change["after"]
    assert not after["feasible"]
    assert after["metrics"]["transport"] is None
    assert after["metrics"]["total"] is None
    assert after["metrics"]["travel_minutes"] == 140
    assert after["schedule"][0]["events"][0]["transport_cost"] is None
    assert change["delta"]["total"] is None
    assert any("transfer inclusion" in reason for reason in after["violations"])
    assert planning.discover({}, sample)["recommended"]["selection"]["experience_offer_ids"] == ["confirmed"]


def test_a_truncated_prism_search_distinguishes_unknown_from_proven_infeasibility(monkeypatch):
    monkeypatch.setattr(planning, "MAX_SEARCH_PLANS", 1)
    # Hotel "a" fits the budget alone but not with the outing, so the one allowed evaluation is spent on an
    # infeasible package and the cap stops the search before the feasible hotel "b" is reached.
    sample = {"hotels": [hotel("a", price=800), hotel("b", price=500)],
              "experiences": [activity("museum")]}
    discovery = planning.discover({"budget": 2500}, sample)
    assert discovery["plans"] == []
    assert discovery["status"] == "SEARCH_INCOMPLETE" and not discovery["search_complete"]
    assert any("cap was reached" in line for line in discovery["diagnostics"])
    assert any("feasibility is undetermined" in line for line in discovery["diagnostics"])
    assert not any("No sample ground package with an outing met" in line for line in discovery["diagnostics"])
    assert planning.evaluate({"budget": 2500}, selection("b", "museum"), sample)["feasible"]


def test_rank_preferences_are_applied_to_terms_without_discarding_missing_values():
    flexible = {**hotel("flex", price=3600), "supplier_property_id": "shared", "reliability": None}
    saver = {**hotel("save", price=3100), "supplier_property_id": "shared", "refundable": False}
    sample = {"hotels": [flexible, saver], "experiences": [activity("museum")]}

    def offers(request_flexibility):
        return planning.discover({"flexible_cancellation": request_flexibility}, sample)["hotel_groups"][0]["offers"]

    requested, ignored = offers(True), offers(False)
    assert [row["id"] for row in requested] == ["flex", "save"]
    assert [row["id"] for row in ignored] == ["save", "flex"]
    flex, save = requested
    assert flex["score_breakdown"]["reliability"] == 7.5
    assert any("reliability is unavailable" in line and "neutrally" in line for line in flex["explanations"])
    assert flex["score_breakdown"]["cancellation"] == 20
    assert save["score_breakdown"]["cancellation"] == 0
    assert save["score"] < ignored[0]["score"]
    assert flex["score"] == ignored[1]["score"]
    for row in requested:
        assert row["score"] == pytest.approx(sum(row["score_breakdown"].values()))


def test_three_prism_universes_choose_different_objective_winners():
    sample = {"hotels": [hotel("budget", price=100, quality=3), hotel("middle", price=400, quality=4),
                         hotel("premium", price=3000, quality=5)],
              "experiences": [activity("museum"), activity("forest", hint=1), activity("walk", hint=2)]}
    prefs = {"days": 3, "budget": 10000}
    found = planning.discover(prefs, sample)
    plans = {plan["label"]: plan for plan in found["plans"]}
    assert {label: plan["hotel"]["id"] for label, plan in plans.items()} == {
        "Budget Optimized": "budget", "Balanced": "middle", "Experience First": "premium"
    }
    candidates = [planning.evaluate(prefs, selection(offer["id"], "museum", "forest", "walk"), sample)
                  for offer in sample["hotels"]]
    assert all(plan["feasible"] and plan["metrics"]["total"] <= prefs["budget"] for plan in candidates)
    costs = [plan["metrics"]["total"] for plan in candidates]
    scores = [plan["metrics"]["fit_score"] for plan in candidates]
    experience_scores = [sum(points for factor, points in plan["score_breakdown"].items() if factor != "budget")
                         for plan in candidates]
    assert costs == [1700, 2300, 7500] and costs[0] == min(costs)
    assert scores[1] == max(scores) and experience_scores[2] == max(experience_scores)
    assert found["recommended"]["id"] == plans["Balanced"]["id"]


def test_original_search_admits_validator_legal_cheaper_overnight_pickup():
    world = simple_world()
    world.flights[0]["arrival_local"] = "2027-04-10T20:00:00"
    world.transfers.clear()
    world.airport_transfer("daytime", "AX", "X", 150, window=("07:00", "08:00"))
    world.airport_transfer("late-taxi", "AX", "X", 900)
    req = request(budget=5860)
    catalog = world.loaded()
    # One hotel and fixed flights. At a fixed provider fare the earliest inbound and
    # latest outbound pickup dominate all other timings for required visits.
    arrivals = [item("transfer", "daytime", "2027-04-11T07:00", "2027-04-11T07:30", 150),
                item("transfer", "late-taxi", "2027-04-10T21:00", "2027-04-10T21:30", 900)]
    departures = [item("transfer", "daytime", "2027-04-13T08:00", "2027-04-13T08:30", 150),
                  item("transfer", "late-taxi", "2027-04-13T14:30", "2027-04-13T15:00", 900)]
    fixed = [item("flight", "F-IN", "2027-04-09T22:00", "2027-04-10T20:00", 2000, 2),
             item("hotel", "H1", "2027-04-10", "2027-04-13", 1500, room="R1"),
             item("flight", "F-OUT-3", "2027-04-13T18:00", "2027-04-13T23:00", 2000, 2)]
    totals = []
    for inbound, outbound, outings in product(arrivals, departures, permutations((1, 2, 3), 2)):
        visits = [item("attraction", f"ATT-X-{key}", f"2027-04-{day}T10:00", f"2027-04-{day}T11:00",
                       20 * key, 2) for day, key in zip((11, 12), outings)]
        total = valid_total([*fixed, inbound, outbound, *visits], catalog, req)
        if total is not None:
            totals.append(total)
    minimum = min(totals)
    assert len(totals) == 24 and minimum == 5860
    for objective in MINIMUM_COST, WITHIN_BUDGET:
        found = build_package(req, catalog, objective)
        assert found.status == FOUND and found.search_complete
        assert found.package.total == minimum
        assert found.package.arrival_transfer.pickup.date().isoformat() == "2027-04-11"


@pytest.mark.parametrize("seed", range(16))
def test_generated_original_search_matches_independent_exhaustive_enumeration(seed):
    world = simple_world()
    world.flights[:] = [f for f in world.flights if f["flight_id"] in {"F-IN", "F-OUT-3"}]
    rng = Random(seed)
    adults = 1 + seed % 3
    children = () if seed % 2 == 0 else (6,)
    world.hotels.clear()
    world.rooms.clear()
    world.availability.clear()
    world.attractions.clear()
    world.transfers.clear()
    world.airport_transfer("unserved-area", "AX", "X", 100, area="never-used")
    world.flight("F-IN-B", "HOM", "AX", "2027-04-09T23:00:00", "2027-04-10T09:00:00",
                 rng.choice([700, 1000, 1300]), seats=rng.choice([2, 6]))
    for idx in range(3):
        area = f"area-{idx}"
        world.hotel(f"H-{idx}", "X", area=area)
        world.room(f"R-{idx}", f"H-{idx}", rng.choice([180, 300, 700]),
                   max_adults=rng.choice([1, 2]), max_children=1, rooms_left=rng.choice([1, 4]))
        if idx == 1 and seed % 5:
            world.airport_transfer(f"taxi-{idx}", "AX", "X", rng.choice([60, 400]), area=area,
                                   max_passengers=2)
        if idx == 2 and seed % 5:
            world.airport_transfer(f"bus-{idx}", "AX", "X", 180, area=area,
                                   pricing="PER_PERSON", child_price=10)
    world.set_rooms_left("R-2", "2027-04-12", 0 if seed % 3 == 0 else 4)
    for idx in range(4):
        world.attraction(f"X-{idx}", "X", rng.choice([0, 50, 120]), child_price=10,
                         open_days=rng.choice([("SUN",), ("MON",), ("SUN", "MON")]))
    budget = [1000, 4600, 12000, 20000][seed % 4]
    req = request(adults=adults, children=children, budget=budget)
    expected, valid = oracle_minimum(world, req)
    catalog = world.loaded()
    result = build_package(req, catalog, MINIMUM_COST)
    assert result.search_complete
    assert result.cheapest_total == expected
    within = build_package(req, catalog, WITHIN_BUDGET)
    assert within.search_complete
    if not valid:
        assert within.status == result.status == INFEASIBLE
        assert within.package is None and result.package is None
    else:
        assert result.status == (FOUND if expected <= budget else OVER_BUDGET)
        assert result.package.total == expected
        assert validate_trip(to_trip_json(result.package, catalog), catalog, "INITIAL") == []
        assert within.status == result.status
        if within.status == FOUND:
            assert expected <= within.package.total <= budget
            assert validate_trip(to_trip_json(within.package, catalog), catalog, "INITIAL") == []
        else:
            assert within.cheapest_total == expected


def test_original_search_tries_earlier_service_when_preferred_departure_blocks_next_full_day():
    world = World(cities=("X", "Y"), links=(("X", "Y"),))
    world.flight("in", "HOM", "AX", "2027-04-09T22:00:00", "2027-04-10T08:00:00", 1000)
    world.flight("out", "AY", "HOM", "2027-04-14T18:00:00", "2027-04-14T23:00:00", 1000)
    for city in ("X", "Y"):
        world.hotel(f"hotel-{city}", city)
        world.room(f"room-{city}", f"hotel-{city}", 500)
        world.airport_transfer(f"taxi-{city}", f"A{city}", city, 100)
    world.attraction("x-visit", "X", 50)
    world.attraction("y-visit", "Y", 50, hours=("00:00", "01:00"))
    world.intercity("overnight-coach", "X", "Y", 50, frequency=600, duration=900)
    catalog = world.loaded()
    req = request(nights=4)
    fixed = [item("flight", "in", "2027-04-09T22:00", "2027-04-10T08:00", 2000, 2),
             item("transfer", "taxi-X", "2027-04-10T09:00", "2027-04-10T09:30", 100),
             item("hotel", "hotel-X", "2027-04-10", "2027-04-12", 1000, room="room-X"),
             item("attraction", "x-visit", "2027-04-11T10:00", "2027-04-11T11:00", 100, 2),
             item("hotel", "hotel-Y", "2027-04-12", "2027-04-14", 1000, room="room-Y"),
             item("attraction", "y-visit", "2027-04-13T00:00", "2027-04-13T01:00", 100, 2),
             item("transfer", "taxi-Y", "2027-04-14T14:30", "2027-04-14T15:00", 100),
             item("flight", "out", "2027-04-14T18:00", "2027-04-14T23:00", 2000, 2)]
    feasible = []
    for hour in (0, 10, 20):
        pickup = datetime(2027, 4, 12, hour)
        coach = item("transfer", "overnight-coach", pickup, pickup + timedelta(hours=15), 100, 2)
        if (total := valid_total([*fixed, coach], catalog, req)) is not None:
            feasible.append((hour, total))
    assert feasible == [(0, 6500)]
    result = build_package(req, catalog, MINIMUM_COST)
    assert result.status == FOUND and result.cheapest_total == feasible[0][1]
    assert result.package.intercity[0].pickup.hour == 0
    assert result.package.intercity[0].arrive.date() == date(2027, 4, 12)
    assert validate_trip(to_trip_json(result.package, catalog), catalog, "INITIAL") == []


def test_original_search_cap_is_not_a_proof_and_counts_only_actual_evaluations(monkeypatch):
    world = simple_world()
    monkeypatch.setattr(original_build, "MAX_COMBINATIONS", 0)
    result = build_package(request(), world.loaded(), MINIMUM_COST)
    assert result.status == original_build.SEARCH_INCOMPLETE
    assert not result.search_complete and result.cheapest_total is None
    assert result.stats.combinations_evaluated == 0
