"""The exact large-catalogue search must return what full enumeration returns, and say so when it cannot."""

import random

import pytest

from app.prism import exact_search, planning
from test_prism_planning import activity, hotel

INTERESTS = ("culture", "food", "nature", "adventure")


def catalogue(seed, hotels=12, cores=8):
    """A random catalogue: hotels sharing pins and properties, attractions sold as competing offers."""
    rng = random.Random(seed)
    pins = [round(rng.uniform(0.0, 0.12), 3) for _ in range(5)]
    hotel_rows = []
    for index in range(hotels):
        pin = index % len(pins)
        row = hotel(f"h{index:02d}", lng=pins[pin], price=rng.randrange(700, 2600, 50), quality=rng.choice((3, 4, 5)))
        row["supplier_property_id"] = f"property-{pin}-{index % 2}"
        row["refundable"] = rng.random() < 0.7
        row["reliability"] = rng.choice((0.7, 0.85, 0.95))
        hotel_rows.append(row)
    activity_rows = []
    for core in range(cores):
        lng = round(rng.uniform(0.0, 0.15), 3)
        for variant in range(rng.choice((1, 1, 2, 3))):
            start = rng.choice((480, 540, 600, 780, 900))
            row = activity(
                f"a{core:02d}-{variant}", hint=rng.randrange(0, 5), lng=lng, price=rng.randrange(150, 1400, 25),
                start=start, end=start + rng.choice((180, 300, 480)), duration=rng.choice((60, 90, 150, 210)),
                interest=rng.choice(INTERESTS), transfers=rng.random() < 0.4, core=f"core-{core}",
            )
            row["quality"] = rng.choice((3, 4, 4.5, 5))
            row["refundable"] = rng.random() < 0.6
            row["reliability"] = rng.choice((0.7, 0.9, 0.97))
            activity_rows.append(row)
    return {"hotels": hotel_rows, "experiences": activity_rows}


def planner_for(prefs, inventory):
    planner = planning._Planner(planning.Preferences.model_validate(prefs), inventory, use_reopt_cache=False)
    properties = {offer["id"]: group["id"] for group in planner.properties for offer in group["offers"]}
    return planner, properties


def keys(plans):
    return [(p["label"], p["selection"]["hotel_offer_id"], tuple(p["selection"]["experience_offer_ids"]),
             p["metrics"]["total"], p["metrics"]["fit_score"]) for p in plans]


@pytest.fixture
def unlimited(monkeypatch):
    """Lift the work budgets: these tests are about the answer, not about how fast it is proven."""
    monkeypatch.setattr(exact_search, "NODE_BUDGET", 10**9)
    monkeypatch.setattr(exact_search, "EVAL_BUDGET", 10**9)


def brute_force(monkeypatch, prefs, inventory, locks=()):
    with monkeypatch.context() as patch:
        patch.setattr(planning, "MAX_SEARCH_PLANS", 10**9)  # enumerate everything, no prefilter
        planner, properties = planner_for(prefs, inventory)
        plans, recommended = planning._top_options(planner.search(planner.target, locks), properties, planner.core)
    return plans, recommended, planner


SCENARIOS = [
    (seed, days, pace, budget, interests)
    for seed, (days, pace, budget, interests) in enumerate([
        (3, "relaxed", 9000, []), (3, "balanced", 12000, ["culture"]), (3, "active", 30000, ["food", "nature"]),
        (4, "relaxed", 30000, ["adventure"]), (4, "balanced", 14000, []), (4, "active", 16000, ["culture", "food"]),
        (5, "relaxed", 16000, ["nature"]), (5, "balanced", 40000, ["culture", "adventure"]), (5, "active", 22000, []),
        (6, "relaxed", 40000, []), (6, "balanced", 24000, ["food"]), (7, "relaxed", 26000, ["culture", "nature"]),
    ])
]


@pytest.mark.parametrize("seed,days,pace,budget,interests", SCENARIOS)
def test_exact_search_equals_full_enumeration(monkeypatch, unlimited, seed, days, pace, budget, interests):
    inventory = catalogue(seed)
    prefs = {"days": days, "pace": pace, "budget": budget, "interests": interests,
             "flexible_cancellation": seed % 3 == 0}
    expected, expected_rec, brute = brute_force(monkeypatch, prefs, inventory)

    planner, properties = planner_for(prefs, inventory)
    plans, recommended = exact_search.search_top_options(planner, planner.target, properties)
    assert keys(plans) == keys(expected)
    assert (recommended or {}).get("id") == (expected_rec or {}).get("id")
    assert not planner.truncated and planner.optimality_scope == "exact"
    assert planner.enumerated <= brute.enumerated

    # Through the public entry point: a catalogue over the enumeration cap takes the exact search, and the
    # heuristic answer it starts from does not change the result.
    monkeypatch.setattr(planning, "MAX_SEARCH_PLANS", 50)
    routed, properties = planner_for(prefs, inventory)
    plans, _ = planning._search_top_options_lazy(routed, routed.target, properties, routed.core)
    assert keys(plans) == keys(expected)
    assert routed.optimality_scope == "exact" and routed.prefilter_summary is None


@pytest.mark.parametrize("seed,days,pace,budget", [(21, 4, "balanced", 20000), (22, 5, "active", 30000),
                                                   (23, 6, "relaxed", 30000)])
def test_exact_search_keeps_locks_and_equals_full_enumeration(monkeypatch, unlimited, seed, days, pace, budget):
    inventory = catalogue(seed)
    prefs = {"days": days, "pace": pace, "budget": budget, "interests": ["culture"]}
    base, _, _ = brute_force(monkeypatch, prefs, inventory)
    assert base
    chosen = base[0]["selection"]
    for locks in [(chosen["hotel_offer_id"],), (chosen["experience_offer_ids"][0],),
                  (chosen["hotel_offer_id"], chosen["experience_offer_ids"][-1])]:
        expected, _, _ = brute_force(monkeypatch, prefs, inventory, locks)
        planner, properties = planner_for(prefs, inventory)
        plans, _ = exact_search.search_top_options(planner, planner.target, properties, locks)
        assert keys(plans) == keys(expected), locks
        for plan in plans:
            selected = plan["selection"]
            assert set(locks) <= {selected["hotel_offer_id"], *selected["experience_offer_ids"]}


def test_large_catalogue_discovery_is_exact_and_beats_the_prefilter(monkeypatch, unlimited):
    inventory = catalogue(31, hotels=30, cores=11)
    prefs = {"days": 4, "pace": "balanced", "budget": 30000, "interests": ["culture", "food"]}
    expected, _, _ = brute_force(monkeypatch, prefs, inventory)

    monkeypatch.setattr(planning, "MAX_SEARCH_PLANS", 200)
    heuristic, properties = planner_for(prefs, inventory)
    seeds, _ = planning._search_top_options_lazy_impl(
        heuristic, heuristic.target, properties, heuristic.core, heuristic_only=True)
    assert heuristic.optimality_scope == "restricted_candidate_set"

    discovery = planning.discover(prefs, inventory, use_reopt_cache=False)
    assert discovery["status"] == "FOUND" and discovery["search_complete"]
    assert discovery["optimality_scope"] == "exact"
    assert keys(discovery["plans"]) == keys(expected)
    cheapest = discovery["plans"][0]["metrics"]["total"]
    assert cheapest <= min(plan["metrics"]["total"] for plan in seeds)


def test_search_cut_short_returns_the_best_found_without_claiming_a_proof(monkeypatch):
    inventory = catalogue(32, hotels=40, cores=14)
    prefs = {"days": 5, "pace": "balanced", "budget": 30000}
    monkeypatch.setattr(planning, "MAX_SEARCH_PLANS", 200)
    heuristic, properties = planner_for(prefs, inventory)
    seeds, _ = planning._search_top_options_lazy_impl(
        heuristic, heuristic.target, properties, heuristic.core, heuristic_only=True)
    assert seeds

    monkeypatch.setattr(exact_search, "NODE_BUDGET", 1)
    discovery = planning.discover(prefs, inventory, use_reopt_cache=False)
    assert discovery["status"] == "FOUND" and discovery["plans"]
    assert not discovery["search_complete"]
    assert discovery["optimality_scope"] == "timeout_limited"
    assert any("may exist" in line for line in discovery["diagnostics"])
    # Never worse than the heuristic answer it started from.
    assert discovery["plans"][0]["metrics"]["total"] <= seeds[0]["metrics"]["total"]
    assert len(discovery["plans"]) >= len(seeds)


def test_search_cut_short_with_nothing_found_reports_unknown_feasibility(monkeypatch):
    inventory = catalogue(33)
    prefs = {"days": 4, "pace": "balanced", "budget": 20000}
    monkeypatch.setattr(exact_search, "NODE_BUDGET", 0)
    planner, properties = planner_for(prefs, inventory)
    plans, recommended = exact_search.search_top_options(planner, planner.target, properties)
    assert plans == [] and recommended is None
    assert planner.truncated
