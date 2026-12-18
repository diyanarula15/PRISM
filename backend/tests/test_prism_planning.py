"""Planning tests use small injected supplier fixtures with known implications."""

from copy import deepcopy

import pytest

from app.prism.planning import discover, evaluate, ripple


def hotel(key, *, lng=0.0, price=1000, occupancy=2, quality=4, available=True):
    return {
        "id": key, "name": key, "supplier": "Test Hotel", "supplier_property_id": key,
        "lat": 0.0, "lng": lng, "room": {"occupancy": occupancy},
        "base_price": price, "taxes": 0, "mandatory_fees": 0, "currency": "INR",
        "total_price": price, "available": available, "quality": quality,
        "refundable": True, "reliability": 0.9,
    }


def activity(key, *, hint=0, lng=0.0, price=250, start=540, end=720, duration=60,
             interest="culture", transfers=False, core=None, included=()):
    return {
        "id": key, "name": key, "supplier": "Test Outings", "supplier_product_id": key,
        "lat": 0.0, "lng": lng, "attraction": core or key,
        "day_hint": hint, "start_minute": start, "end_minute": end, "duration_minutes": duration,
        "currency": "INR", "base_price": price, "taxes": 0, "mandatory_fees": 0,
        "total_price": price, "quality": 4, "available": True, "transfers": transfers,
        "interests": [interest], "refundable": True, "reliability": 0.9,
        "included_attractions": list(included),
    }


def selection(hotel_id, *experience_ids, locks=()):
    return dict(hotel_offer_id=hotel_id, experience_offer_ids=list(experience_ids),
                locked_offer_ids=list(locks))


def preview(inventory, selected, kind, offer, replace=None, preferences=None):
    return ripple({
        "preferences": preferences or {},
        "selection": selected,
        "change_kind": kind,
        "offer_id": offer,
        "replace_offer_id": replace,
    }, inventory)


def test_hotel_switch_uses_room_count_and_can_increase_total_despite_cheaper_rate():
    inventory = {
        "hotels": [hotel("local"), hotel("remote", lng=0.25, price=900)],
        "experiences": [activity("museum")],
    }
    result = preview(inventory, selection("local", "museum"), "hotel", "remote",
                     preferences={"adults": 3})
    assert result["before"]["metrics"]["accommodation"] == 6000
    assert result["before"]["metrics"]["activities"] == 750
    assert result["after"]["metrics"]["accommodation"] == 5400
    assert result["after"]["feasible"]
    assert result["delta"]["accommodation"] == -600
    # A quarter degree at the equator is about 27.8 km. The modeled round trip
    # is 69.5 road km at 30 km/h, with each leg rounded up to a whole minute.
    assert result["delta"]["travel_minutes"] == 140
    assert result["delta"]["transport"] == 1807
    assert result["delta"]["total"] == 1207
    assert result["after"]["schedule"][0]["events"][0]["start_minute"] == 550
    assert any("Total cost increases by ₹1,207" in reason for reason in result["explanations"])
    assert any("Accommodation decreases by ₹600" in reason for reason in result["explanations"])
    for key, delta in result["delta"].items():
        assert delta == pytest.approx(
            result["after"]["metrics"][key] - result["before"]["metrics"][key], abs=0.001
        )


def test_included_transfer_keeps_driving_minutes_without_double_charging():
    inventory = {"hotels": [hotel("remote", lng=0.25)],
                 "experiences": [activity("guided", transfers=True)]}
    result = evaluate({}, selection("remote", "guided"), inventory)
    assert result["feasible"]
    assert result["metrics"]["transport"] == 0
    assert result["metrics"]["travel_minutes"] == 140
    assert result["schedule"][0]["events"][0]["transport_cost"] == 0


def test_switching_rates_on_one_property_does_not_change_local_travel():
    direct = hotel("direct", price=900)
    second_rate = hotel("second-rate", lng=0.001, price=1100)
    second_rate["supplier_property_id"] = direct["supplier_property_id"]
    inventory = {"hotels": [direct, second_rate], "experiences": [activity("museum", lng=0.02)]}

    result = preview(inventory, selection("direct", "museum"), "hotel", "second-rate")
    assert result["after"]["hotel"]["lng"] == 0.001
    assert result["delta"]["transport"] == 0
    assert result["delta"]["travel_minutes"] == 0
    assert result["delta"]["total"] == result["delta"]["accommodation"] == 600


def test_actual_conflicting_switch_remains_visible_and_reflow_preserves_locks():
    inventory = {
        "hotels": [hotel("local"), hotel("other", price=1100)],
        "experiences": [
            activity("museum", start=540, end=600),
            activity("timed-museum", start=600, end=660, core="museum"),
            activity("concert", start=600, end=660),
        ],
    }
    result = preview(inventory, selection("local", "museum", "concert", locks=("local", "concert")),
                     "experience", "timed-museum", "museum")
    assert result["before"]["feasible"]
    assert not result["after"]["feasible"]
    assert result["after"]["selection"]["experience_offer_ids"] == ["timed-museum", "concert"]
    assert any("day 1" in issue and "timed-museum" in issue and "concert" in issue
               for issue in result["after"]["violations"])
    alternative = result["alternatives"][0]
    assert alternative["label"] == "Rescheduled Selection"
    assert alternative["feasible"] and alternative["selection"] == result["after"]["selection"]
    assert [len(day["events"]) for day in alternative["schedule"]][:2] == [1, 1]
    assert all(option["selection"]["hotel_offer_id"] == "local" and
               "concert" in option["selection"]["experience_offer_ids"] for option in result["alternatives"])


def test_lock_removed_by_attempt_invalidates_preview_and_is_kept_by_alternatives():
    inventory = {"hotels": [hotel("local"), hotel("other")],
                 "experiences": [activity("museum"), activity("forest", hint=1, interest="nature")]}
    before = selection("local", "museum", locks=("local", "museum"))
    result = preview(inventory, before, "hotel", "other")
    assert result["after"]["selection"]["hotel_offer_id"] == "other"
    assert result["after"]["selection"]["locked_offer_ids"] == ["museum"]
    assert not result["after"]["feasible"]
    assert any("local is locked" in issue for issue in result["after"]["violations"])
    assert result["alternatives"]
    for option in result["alternatives"]:
        assert option["feasible"] and option["selection"] == before


def test_missing_price_coordinates_and_room_occupancy_are_never_eligible():
    inventory = {
        "hotels": [
            hotel("known"), hotel("unknown-price", price=None), hotel("unknown-location", lng=None),
            hotel("unknown-occupancy", occupancy=None),
        ],
        "experiences": [activity("museum"), activity("unpinned", lng=None)],
    }
    result = discover({}, inventory)
    assert all(plan["selection"] == selection("known", "museum") for plan in result["plans"])
    start = selection("known", "museum")
    for hotel_id, component in [
        ("unknown-price", "accommodation"),
        ("unknown-location", "transport"),
        ("unknown-occupancy", "accommodation"),
    ]:
        impact = preview(inventory, start, "hotel", hotel_id)
        assert impact["after"]["hotel"]["id"] == hotel_id
        assert not impact["after"]["feasible"]
        assert impact["after"]["metrics"][component] is None
        assert impact["after"]["metrics"]["total"] is None
        assert impact["delta"][component] is None
        assert impact["delta"]["total"] is None
    unpinned = preview(inventory, start, "experience", "unpinned", "museum")
    assert not unpinned["after"]["feasible"]
    assert unpinned["after"]["metrics"]["travel_minutes"] is None
    assert unpinned["after"]["metrics"]["transport"] is None
    assert any("coordinates" in issue for issue in unpinned["after"]["violations"])


def test_budget_quality_availability_and_pace_are_hard_limits():
    inventory = {
        "hotels": [hotel("local"), hotel("low", quality=2), hotel("closed", available=False)],
        "experiences": [activity("museum"), activity("forest", hint=1, interest="nature"),
                        activity("too-long", start=480, end=1200, duration=361)],
    }
    assert discover({"budget": 1000}, inventory)["plans"] == []
    constrained = {"pace": "relaxed", "budget": 4000, "min_quality": 3}
    results = discover(constrained, inventory)
    assert results["plans"]
    for plan in results["plans"]:
        assert plan["feasible"] and plan["selection"]["hotel_offer_id"] == "local"
        assert "too-long" not in plan["selection"]["experience_offer_ids"]
        assert plan["metrics"]["total"] <= constrained["budget"]
        assert all(len(day["events"]) <= 1 for day in plan["schedule"])
    overloaded = evaluate(constrained, selection("local", "too-long"), inventory)
    assert not overloaded["feasible"]
    assert any("360 active minutes" in issue for issue in overloaded["violations"])
    low_quality_unavailable = evaluate(constrained, selection("closed", "museum"), inventory)
    assert any("unavailable" in issue for issue in low_quality_unavailable["violations"])


def test_admission_overlap_blocks_packages_even_on_different_days():
    inventory = {
        "hotels": [hotel("local")],
        "experiences": [activity("temple", hint=1, included=("Concert auditorium",)),
                        activity("concert", hint=2, core="Concert auditorium"),
                        activity("walk", hint=0, interest="nature")],
    }
    result = preview(inventory, selection("local", "concert", "walk"), "experience", "temple")
    assert not result["after"]["feasible"]
    assert {"concert", "walk", "temple"} == set(result["after"]["selection"]["experience_offer_ids"])
    assert any("same attraction or admission" in issue for issue in result["after"]["violations"])
    assert result["alternatives"]
    for alternative in result["alternatives"]:
        assert alternative["feasible"]
        assert "temple" in alternative["selection"]["experience_offer_ids"]
        assert "concert" not in alternative["selection"]["experience_offer_ids"]


def test_unverified_inclusions_do_not_allow_duplicate_visits_to_same_attraction():
    direct = activity("museum-direct", core="Museum")
    direct["guide"] = False
    broker = activity("museum-broker", core="Museum", lng=0.001, hint=1)
    broker["guide"] = None
    inventory = {"hotels": [hotel("local")], "experiences": [direct, broker]}
    discovery = discover({}, inventory)
    assert len(discovery["experience_groups"]) == 2
    assert all(len(plan["experiences"]) == 1 for plan in discovery["plans"])

    result = evaluate({}, selection("local", direct["id"], broker["id"]), inventory)
    assert not result["feasible"]
    assert any("same attraction or admission" in issue for issue in result["violations"])


def test_discovery_is_personalized_deterministic_and_leaves_fixture_unchanged():
    inventory = {
        "hotels": [hotel("local"), hotel("remote", lng=0.05, price=1200)],
        "experiences": [
            activity("museum", hint=0), activity("concert", hint=1), activity("temple", hint=2),
            activity("surf", hint=0, interest="adventure"), activity("zipline", hint=1, interest="adventure"),
            activity("hike", hint=2, interest="adventure"),
        ],
    }
    pristine = deepcopy(inventory)
    details = {"days": 3, "start_date": "2027-04-29"}
    culture = discover({**details, "interests": ["culture"]}, inventory)
    adventure = discover({**details, "interests": ["adventure"]}, inventory)
    assert discover({**details, "interests": ["culture"]}, inventory) == culture
    assert inventory == pristine
    assert set(culture["recommended"]["selection"]["experience_offer_ids"]) == {"museum", "concert", "temple"}
    assert set(adventure["recommended"]["selection"]["experience_offer_ids"]) == {"surf", "zipline", "hike"}
    assert [day["date"] for day in adventure["recommended"]["schedule"]] == [
        "2027-04-29", "2027-04-30", "2027-05-01"
    ]
    assert {plan["label"] for plan in adventure["plans"]} == {"Budget Optimized", "Balanced", "Experience First"}
    assert len({plan["id"] for plan in adventure["plans"]}) == 3
    for plan in adventure["plans"]:
        assert plan["feasible"]
        assert 0 <= plan["metrics"]["fit_score"] <= 100
        assert plan["metrics"]["fit_score"] == pytest.approx(sum(plan["score_breakdown"].values()))


def test_feasible_preview_schedule_is_reproducible_after_apply():
    inventory = {"hotels": [hotel("local")],
                 "experiences": [activity("museum", hint=0), activity("forest", hint=2, interest="nature")]}
    first = preview(inventory, selection("local", "museum"), "experience", "forest", "museum")
    assert first["after"]["feasible"]
    assert first["after"]["schedule"][2]["events"][0]["offer_id"] == "forest"
    assert any("moves from day 1 to day 3" in note for note in first["after"]["explanations"])
    second = preview(inventory, first["after"]["selection"], "hotel", "local")
    assert second["before"]["schedule"] == first["after"]["schedule"]
    assert second["before"]["id"] == first["after"]["id"]


@pytest.mark.parametrize("selected", [
    selection("missing", "museum"),
    selection("local", "missing"),
    selection("local", "museum", "museum"),
    selection("local", "museum", locks=("missing",)),
    selection("local", "museum", locks=("local", "local")),
])
def test_malformed_selection_raises_value_error(selected):
    inventory = {"hotels": [hotel("local")], "experiences": [activity("museum")]}
    with pytest.raises(ValueError):
        evaluate({}, selected, inventory)


def test_invalid_replace_reference_raises_value_error():
    inventory = {"hotels": [hotel("local"), hotel("remote")],
                 "experiences": [activity("museum"), activity("forest")]}
    with pytest.raises(ValueError, match="selected experience"):
        preview(inventory, selection("local", "museum"), "experience", "forest", "local")
    with pytest.raises(ValueError, match="selected hotel"):
        preview(inventory, selection("local", "museum"), "hotel", "remote", "museum")
