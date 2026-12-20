import json

from app.prism import inventory as inventory_module
from app.prism import matching
from app.prism.inventory import load_inventory
from app.prism.matching import classify_experiences, compare_hotels, experience_groups, hotel_groups, room_compatible


def _by_id(rows):
    return {row["id"]: row for row in rows}


def test_hotel_aliases_resolve_to_four_distinct_sample_properties():
    inventory = load_inventory()
    listings = _by_id(inventory["hotels"])
    direct = listings["teak-ubud-direct-flex"]
    alias = listings["teak-ubud-orbit-saver"]
    similar = listings["teak-sanur-direct-flex"]

    match = compare_hotels(direct, alias)
    assert match["merge"]
    assert match["confidence"] > 0.9
    assert "Numbered street addresses match." in match["evidence"]
    conflict = compare_hotels(direct, similar)
    assert not conflict["merge"]
    assert any("km apart" in evidence for evidence in conflict["evidence"])

    groups = hotel_groups(inventory)
    assert len(groups) == 4
    teak = next(group for group in groups if group["name"] == "Ubud Teak Boutique Hotel")
    assert len(teak["offers"]) == 6
    assert similar["id"] not in _by_id(teak["offers"])
    assert hotel_groups({"hotels": list(reversed(inventory["hotels"]))}) == groups


def test_fuzzy_property_name_requires_address_and_proximity():
    direct = _by_id(load_inventory()["hotels"])["teak-ubud-direct-flex"]
    misspelled = {
        **direct,
        "id": "supplier-typo",
        "supplier": "Independent Sample",
        "supplier_property_id": "IS-013",
        "name": "Ubud Teak Boutiqe Hotel",
        "aliases": [],
    }
    assert compare_hotels(direct, misspelled)["merge"]
    assert len(hotel_groups({"hotels": [direct, misspelled]})) == 1
    assert not compare_hotels(direct, {**misspelled, "address": "Ubud, Bali"})["merge"]

    neighboring_property = {**misspelled, "address": "Jalan Raya Pengosekan No. 26, Ubud, Bali"}
    conflict = compare_hotels(direct, neighboring_property)
    assert not conflict["merge"]
    assert "Numbered street addresses differ." in conflict["evidence"]


def test_distinct_property_ids_and_unsubstantiated_names_do_not_merge():
    direct = _by_id(load_inventory()["hotels"])["teak-ubud-direct-flex"]
    distinct_id = {**direct, "supplier_property_id": "HD-DISTINCT"}
    assert not compare_hotels(direct, distinct_id)["merge"]

    vague = {
        **direct,
        "supplier": "Independent Sample",
        "address": "Ubud, Bali",
        "lat": None,
        "lng": None,
    }
    assert not compare_hotels(direct, vague)["merge"]


def test_ambiguous_alias_does_not_bridge_unmatched_properties():
    base = {"address": "Jalan Kayu Aya No. 18, Seminyak, Bali", "lat": -8.68425, "lng": 115.15745}
    cedar = {**base, "id": "a", "name": "Cedar Lodge"}
    bridge = {**base, "id": "b", "name": "Supplier Listing", "aliases": ["Cedar Lodge", "Amber Inn"]}
    amber = {**base, "id": "c", "name": "Amber Inn"}

    assert compare_hotels(cedar, bridge)["merge"]
    assert compare_hotels(bridge, amber)["merge"]
    assert not compare_hotels(cedar, amber)["merge"]
    groups = hotel_groups({"hotels": [amber, bridge, cedar]})
    assert [[offer["id"] for offer in group["offers"]] for group in groups] == [["a", "b"], ["c"]]


def test_room_compatibility_checks_category_bed_occupancy_and_known_size():
    listings = _by_id(load_inventory()["hotels"])
    king = listings["teak-ubud-direct-flex"]
    assert room_compatible(king, listings["teak-ubud-maple-king"])
    assert not room_compatible(king, listings["teak-ubud-maple-twin"])
    assert not room_compatible(king, listings["teak-ubud-direct-suite"])
    for field, value in [("category", "Standard"), ("occupancy", 3), ("size_sqm", 41), ("bed", None)]:
        other = {**king, "room": {**king["room"], field: value}}
        assert not room_compatible(king, other)


def test_room_grouping_blocks_once_and_preserves_all_member_constraints(monkeypatch):
    def rate(oid, **attributes):
        return {"id": oid, "room": {"name": "Deluxe", "bed": "king", "occupancy": 2, **attributes}}

    ordered = [
        rate("a"), rate("b", view="sea", size_sqm=30), rate("c", view="sea", size_sqm=36),
        rate("d", view="sea", size_sqm=37),  # fits c, conflicts with b
        rate("e", view="city"),  # fits a, conflicts with b
        rate("f"),  # multiple possible groups
        rate("g", bed=None), rate("h", bed=None),
        rate("i", occupancy=3, smoking="smoking"), rate("j", occupancy=3, smoking="non-smoking"),
        {**rate("k", occupancy=4), "canonical_id": "first"},
        {**rate("l", occupancy=4), "canonical_property_id": "second"},
    ]
    expected = matching._group_offers(ordered, room_compatible)
    original = matching._room_features
    calls = []

    def counted(offer):
        calls.append(offer["id"])
        return original(offer)

    monkeypatch.setattr(matching, "_room_features", counted)
    actual = matching._group_rooms(ordered)
    assert calls == [offer["id"] for offer in ordered]
    assert actual == expected
    assert ["".join(o["id"] for o in group) for group in actual] == [
        "abc", "d", "e", "f", "g", "h", "i", "j", "k", "l",
    ]


def test_room_rates_keep_policy_price_and_missing_supplier_data():
    inventory = load_inventory()
    teak = next(group for group in hotel_groups(inventory) if group["name"] == "Ubud Teak Boutique Hotel")
    listings = _by_id(teak["offers"])
    direct = listings["teak-ubud-direct-flex"]
    saver = listings["teak-ubud-orbit-saver"]
    incomplete = listings["teak-ubud-orbit-unverified"]

    assert direct["room_group_id"] == saver["room_group_id"] == incomplete["room_group_id"]
    assert direct["room_group_id"] != listings["teak-ubud-maple-twin"]["room_group_id"]
    assert direct["room_group_id"] != listings["teak-ubud-direct-suite"]["room_group_id"]
    assert saver["base_price"] < direct["base_price"]
    assert saver["mandatory_fees"] == 990
    assert saver["total_price"] == 4555 > direct["total_price"] == 4140
    assert direct["meal"] == "Breakfast"
    assert saver["meal"] == "Room only"
    assert direct["refundable"] and not saver["refundable"]
    assert direct["payment"] == "Pay at property"
    assert saver["payment"] == "Prepay"
    for key in ("taxes", "mandatory_fees", "total_price", "cancellation", "payment", "verified_at", "reliability", "lat"):
        assert incomplete[key] is None
    assert "room_group_id" not in inventory["hotels"][0]
    direct["room"]["name"] = "Edited"
    assert inventory["hotels"][0]["room"]["name"] == "Deluxe Garden King"


def test_inventory_recomputes_totals_and_keeps_incomplete_rates_unknown(tmp_path, monkeypatch):
    path = tmp_path / "supplier.json"
    complete = {"currency": "INR", "base_price": 100, "taxes": 10, "mandatory_fees": 40, "total_price": 110}
    fixtures = [
        complete,
        {**complete, "mandatory_fees": None},
        {**complete, "taxes": -1},
        {**complete, "base_price": True},
        {**complete, "currency": "USD"},
    ]
    for number, fixture in enumerate(fixtures, start=1):
        fixture.update(id=f"hotel-{number}", name=f"Hotel {number}", supplier="Test supplier",
                       supplier_property_id=f"test-property-{number}")
    free = {**complete, "base_price": 0, "taxes": 0, "mandatory_fees": 0,
            "id": "free-experience", "name": "Free entry", "attraction": "Test attraction",
            "supplier": "Test supplier", "supplier_product_id": "test-product"}
    path.write_text(json.dumps({"hotels": fixtures, "experiences": [free]}), encoding="utf-8")
    monkeypatch.setattr(inventory_module, "_INVENTORY_PATH", path)
    inventory = load_inventory()

    assert [row["total_price"] for row in inventory["hotels"]] == [150, None, None, None, None]
    assert inventory["experiences"][0]["total_price"] == 0
    assert inventory["hotels"][1]["mandatory_fees"] is None
    inventory["hotels"][0]["base_price"] = 1
    assert load_inventory()["hotels"][0]["base_price"] == 100


def test_experience_entry_equivalence_and_bundle_differences():
    inventory = load_inventory()
    offers = _by_id(inventory["experiences"])
    forest = offers["monkey-forest-gate"]
    assert classify_experiences(forest, offers["monkey-forest-orbit"])["classification"] == "equivalent"
    assert classify_experiences(forest, offers["rice-terrace-walk"])["classification"] == "different"

    entry = offers["uluwatu-entry-direct"]
    bundle = offers["uluwatu-sunset-bundle"]
    dance = offers["uluwatu-kecak-dance"]
    compare = classify_experiences(entry, bundle)
    assert compare["classification"] == "different_inclusions"
    assert "Booking windows differ." in compare["evidence"]
    for difference in ("included transfers", "included meal", "guide service", "admission and access", "attractions covered"):
        assert any(difference in evidence for evidence in compare["evidence"])
    assert classify_experiences(bundle, dance)["classification"] == "related"
    assert dance["attraction"] in bundle["included_attractions"]

    groups = experience_groups(inventory)
    assert len(groups) == 6
    temple = next(group for group in groups if group["name"] == "Uluwatu Temple")
    assert set(_by_id(temple["offers"])) == {entry["id"], bundle["id"]}
    relations = {relation["offer_id"]: relation for relation in temple["relations"]}
    assert relations[bundle["id"]]["classification"] == "different_inclusions"
    assert experience_groups({"experiences": list(reversed(inventory["experiences"]))}) == groups


def test_experience_equivalence_needs_structured_inclusion_data_and_matching_pins():
    forest = _by_id(load_inventory()["experiences"])["monkey-forest-gate"]
    unknown = {**forest, "guide": None, "access": None}
    assert classify_experiences(unknown, unknown)["classification"] == "related"
    assert classify_experiences(forest, {**forest, "lat": None})["classification"] == "related"
    assert classify_experiences(forest, {**forest, "lat": -8.8})["classification"] == "different"
