"""Comprehensive backend tests for PRISM Phase 2:
- Feature #02: Canonical Hotel Identity & Deduplication (reason codes, conflicts, anti-transitive clustering, stable IDs)
- Feature #03: Room Matching (all 8 required cases) & Rate-Plan Comparability
- Feature #04: Experience Fingerprint (5-way classification incl. insufficient_evidence, structured fingerprint)
- Feature #16: Inventory Operator Console & Match Review (RBAC auth, review queue, merge/split/relink, locks, audit, reversal, cache invalidation, revalidation)
- Feature #17 (matching portion): Two-level explainability & typed reason codes
- Part D & Part G: Independent adversarial suite, reconciled price breakdown, FULL reset protection, supported date window.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import connect, create_tables
from app.main import app
from app.prism.adversarial_eval import evaluate_adversarial_suite
from app.prism.matching import (
    ALGORITHM_VERSION,
    cluster_hotels_with_diagnostics,
    evaluate_experience_pair,
    evaluate_hotel_pair,
    evaluate_rate_plan_comparability,
    evaluate_room_pair,
)
from app.repositories import prism_catalogue as repo
from app.services import prism_ingestion as ingestion
from app.services import prism_operator as operator

OPERATOR_HEADERS = {
    "X-PRISM-Operator-Role": "inventory_operator",
    "X-PRISM-Operator-Actor": "qa-operator",
}

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "data" / "prism" / "operator_review_cases.json"


@pytest.fixture()
def isolated_client(tmp_path, monkeypatch):
    db_file = tmp_path / "phase2_test.db"
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    monkeypatch.setenv("PRISM_OPERATOR_MODE", "demo_local")
    monkeypatch.delenv("PRISM_OPERATOR_TOKEN", raising=False)
    repo.clear_snapshot_cache()
    create_tables()
    yield TestClient(app), db_file
    repo.clear_snapshot_cache()


def _hotel(
    offer_id: str,
    name: str,
    *,
    supplier: str = "AtlasBed",
    supplier_property_id: str | None = None,
    destination: str = "Bali",
    country: str = "ID",
    neighborhood: str = "Ubud",
    address: str = "18 Jalan Monkey Forest, Ubud",
    lat: float | None = -8.5150,
    lng: float | None = 115.2610,
    aliases: list[str] | None = None,
    property_type: str = "hotel",
    room: dict | None = None,
    base_price: int = 4200,
    taxes: int = 500,
    mandatory_fees: int = 300,
    discount_amount: int = 0,
    total_price: int | None = None,
    meal: str | None = "Breakfast included",
    refundable: bool | None = True,
    payment: str | None = "Pay now",
    cancellation: str | None = "Free cancellation",
) -> dict:
    if total_price is None:
        total_price = base_price + taxes + mandatory_fees - discount_amount
    return {
        "id": offer_id,
        "supplier": supplier,
        "supplier_property_id": supplier_property_id or f"ext-{offer_id}",
        "destination": destination,
        "country": country,
        "neighborhood": neighborhood,
        "name": name,
        "aliases": aliases or [],
        "address": address,
        "lat": lat,
        "lng": lng,
        "property_type": property_type,
        "quality": 4.5,
        "room": room or {"name": "Deluxe King Room", "bed": "king", "occupancy": 2, "size_sqm": 34},
        "base_price": base_price,
        "taxes": taxes,
        "mandatory_fees": mandatory_fees,
        "discount_amount": discount_amount,
        "total_price": total_price,
        "meal": meal,
        "refundable": refundable,
        "cancellation": cancellation,
        "payment": payment,
        "available": True,
        "currency": "INR",
    }


def _experience(
    offer_id: str,
    name: str,
    *,
    supplier: str = "Kaleido",
    destination: str = "Bali",
    neighborhood: str = "Ubud",
    attraction: str = "Tirta Empul Temple",
    lat: float | None = -8.4157,
    lng: float | None = 115.3153,
    guide: bool | None = True,
    transfers: bool | None = False,
    transfers_status: str | None = None,
    group_mode: str | None = "group",
    access: str | None = "standard",
    equipment: list[str] | None = None,
    meal: bool | None = False,
    duration_minutes: int | None = 180,
    total_price: int = 2400,
    refundable: bool | None = True,
    cancellation: str | None = "Free cancellation up to 24h",
) -> dict:
    rec = {
        "id": offer_id,
        "supplier": supplier,
        "supplier_product_id": f"exp-{offer_id}",
        "destination": destination,
        "neighborhood": neighborhood,
        "name": name,
        "attraction": attraction,
        "lat": lat,
        "lng": lng,
        "guide": guide,
        "transfers": transfers,
        "group_mode": group_mode,
        "access": access,
        "equipment": [] if equipment is None else equipment,
        "meal": meal,
        "duration_minutes": duration_minutes,
        "start_minute": 540,
        "end_minute": 780,
        "total_price": total_price,
        "base_price": total_price,
        "taxes": 0,
        "mandatory_fees": 0,
        "refundable": refundable,
        "cancellation": cancellation,
        "available": True,
        "currency": "INR",
        "quality": 4.6,
        "interests": ["culture"],
    }
    if transfers_status is not None:
        rec["transfers_status"] = transfers_status
    return rec


# ------------------------------------------------------------------ 1. Feature #02 Hotel Matching & Anti-Transitive Clustering


def test_hotel_aliases_merge_with_structured_evidence():
    a = _hotel("h-a", "The Ubud Teak Boutique Hotel", supplier="AtlasBed")
    b = _hotel("h-b", "Ubud Teak Boutique Htl", supplier="BazaarStays", lat=-8.5152, lng=115.2611)
    ev = evaluate_hotel_pair(a, b)
    assert ev["classification"] == "merge"
    assert ev["display_classification"] == "confirmed_equivalent"
    assert ev["algorithm_version"] == ALGORITHM_VERSION
    assert any(c in ev["reason_codes"] for c in ("NAME_AGREEMENT", "ALIAS_AGREEMENT", "SIMILAR_NAME_MATCH"))
    assert "GEO_PROXIMITY" in ev["reason_codes"]
    assert ev["field_comparisons"]


def test_hotel_same_name_different_cities_stays_separate():
    a = _hotel("h-bali", "Grand Meridian Resort", destination="Bali", country="ID", address="10 Jalan Raya, Ubud", lat=-8.51, lng=115.26)
    b = _hotel("h-bkk", "Grand Meridian Resort", destination="Bangkok", country="TH", address="10 Sukhumvit Rd, Bangkok", lat=13.73, lng=100.56)
    ev = evaluate_hotel_pair(a, b)
    assert ev["classification"] == "separate"
    assert ev["display_classification"] == "distinct"
    assert "DESTINATION_CONFLICT" in ev["reason_codes"]


def test_hotel_conflicting_street_number_and_geo_block_auto_merge():
    a = _hotel("h-1", "Lotus Canopy Boutique Hotel", address="18 Jalan Raya Pengosekan, Ubud", lat=-8.5234, lng=115.2632)
    b = _hotel("h-2", "Lotus Canopy Boutique Htl", supplier="BazaarStays", address="92 Jalan Raya Pengosekan, Ubud", lat=-8.5342, lng=115.2668)
    ev = evaluate_hotel_pair(a, b)
    assert ev["classification"] == "separate"
    assert ev["needs_review"] is True
    assert "STREET_NUMBER_CONFLICT" in ev["reason_codes"]
    assert "GEO_DISTANCE_CONFLICT" in ev["reason_codes"]


def test_hotel_missing_coordinates_and_address_becomes_uncertain():
    a = _hotel("h-u1", "Dera Family Suites", destination="Jaipur", country="IN", address="", lat=None, lng=None)
    b = _hotel("h-u2", "Family Suites Dera", supplier="Meridian", destination="Jaipur", country="IN", address="", lat=None, lng=None)
    ev = evaluate_hotel_pair(a, b)
    assert ev["classification"] == "uncertain"
    assert ev["needs_review"] is True
    assert "MISSING_COORDINATES" in ev["reason_codes"]
    assert "INSUFFICIENT_EVIDENCE" in ev["reason_codes"]


def test_hotel_transitive_chain_abc_false_merge_is_rejected():
    # A matches B (~110m, no street conflict), B matches C (~110m, no street conflict),
    # but A and C contradict on numbered street addresses (10 vs 88 Riverside Rd).
    a = _hotel("chain-a", "Riverfront Pavilion Hotel", supplier="Sup1", address="10 Riverside Rd", lat=-8.5000, lng=115.2600)
    b = _hotel("chain-b", "Riverfront Pavilion Hotel", supplier="Sup2", address="Riverside Rd", lat=-8.5010, lng=115.2600)
    c = _hotel("chain-c", "Riverfront Pavilion Hotel", supplier="Sup3", address="88 Riverside Rd", lat=-8.5020, lng=115.2600)
    clusters, diagnostics = cluster_hotels_with_diagnostics([a, b, c])
    for cl in clusters:
        ids = {o["id"] for o in cl}
        assert not ({"chain-a", "chain-c"} <= ids)
    assert any("TRANSITIVE_CLUSTER_CONFLICT" in d.get("reason_codes", []) for d in diagnostics)


def test_canonical_hotel_id_stable_across_tier1_commercial_update(isolated_client):
    h1 = _hotel("stable-a", "Sawah Sanctuary Villa", supplier="AtlasBed", base_price=4200)
    h2 = _hotel("stable-b", "Sawah Sanctuary Villa", supplier="BazaarStays", base_price=4600, lat=-8.5151, lng=115.2611)
    ingestion.ingest_batch({"hotels": [h1, h2], "experiences": []}, source_name="run1", adapter_name="canonical")
    snap1 = repo.load_persisted_snapshot(destination="Bali")
    canon_id_1 = snap1["hotel_groups"][0]["id"]

    # Tier 1 commercial-only price update should preserve canonical hotel ID cleanly.
    h1_updated = _hotel("stable-a", "Sawah Sanctuary Villa", supplier="AtlasBed", base_price=3900)
    res2 = ingestion.ingest_batch({"hotels": [h1_updated], "experiences": []}, source_name="run2", adapter_name="canonical")
    assert res2["counts"]["updated"] == 1
    snap2 = repo.load_persisted_snapshot(destination="Bali")
    assert snap2["hotel_groups"][0]["id"] == canon_id_1


# ------------------------------------------------------------------ 2. Feature #03 Room Matching (All 8 Cases) & Rate-Plan Comparability


def test_room_matching_all_eight_required_cases():
    # Case 1: Deluxe King Room vs King Deluxe -> equivalent
    r1 = evaluate_room_pair(
        _hotel("r1a", "Ubud Haven", room={"name": "Deluxe King Room", "bed": "king", "occupancy": 2, "size_sqm": 34}),
        _hotel("r1b", "Ubud Haven", supplier="B", room={"name": "King Deluxe", "bed": "king", "occupancy": 2, "size_sqm": 35}),
    )
    assert r1["classification"] == "equivalent" and r1["compatible"] is True

    # Case 2: Deluxe King vs Deluxe Twin -> separate
    r2 = evaluate_room_pair(
        _hotel("r2a", "Ubud Haven", room={"name": "Deluxe King Room", "bed": "king", "occupancy": 2, "size_sqm": 34}),
        _hotel("r2b", "Ubud Haven", supplier="B", room={"name": "Deluxe Twin Room", "bed": "twin", "occupancy": 2, "size_sqm": 34}),
    )
    assert r2["classification"] == "separate" and "BED_CONFIGURATION_CONFLICT" in r2["reason_codes"]

    # Case 3: Standard Room vs Superior Room -> separate
    r3 = evaluate_room_pair(
        _hotel("r3a", "Ubud Haven", room={"name": "Standard Queen Room", "bed": "queen", "occupancy": 2, "size_sqm": 24}),
        _hotel("r3b", "Ubud Haven", supplier="B", room={"name": "Superior Queen Room", "bed": "queen", "occupancy": 2, "size_sqm": 28}),
    )
    assert r3["classification"] == "separate" and "ROOM_CATEGORY_CONFLICT" in r3["reason_codes"]

    # Case 4: Family Suite vs Standard Double -> separate
    r4 = evaluate_room_pair(
        _hotel("r4a", "Ubud Haven", room={"name": "Family Suite", "bed": "king", "occupancy": 4, "size_sqm": 56}),
        _hotel("r4b", "Ubud Haven", supplier="B", room={"name": "Standard Double", "bed": "double", "occupancy": 2, "size_sqm": 24}),
    )
    assert r4["classification"] == "separate" and "OCCUPANCY_CONFLICT" in r4["reason_codes"]

    # Case 5: Generic "Deluxe Room" missing bed vs "Deluxe King Room" -> uncertain (not forced equivalent)
    r5 = evaluate_room_pair(
        _hotel("r5a", "Ubud Haven", room={"name": "Deluxe King Room", "bed": "king", "occupancy": 2, "size_sqm": 34}),
        _hotel("r5b", "Ubud Haven", supplier="B", room={"name": "Deluxe Room", "bed": None, "occupancy": 2, "size_sqm": 34}),
    )
    assert r5["classification"] == "uncertain"
    assert r5["compatible"] is False
    assert "MISSING_BED_CONFIGURATION" in r5["reason_codes"]

    # Case 6 & 7: Same physical room with different meal plan / refundability -> same room, distinct comparable rate plans
    h6a = _hotel("rp1", "Ubud Haven", meal="Breakfast included", refundable=True, cancellation="Free cancellation", base_price=4800)
    h6b = _hotel("rp2", "Ubud Haven", supplier="B", meal="Room only", refundable=False, cancellation="Non-refundable", base_price=4000)
    r6 = evaluate_room_pair(h6a, h6b)
    assert r6["classification"] == "equivalent"
    rp_cmp = evaluate_rate_plan_comparability(h6a, h6b)
    assert rp_cmp["directly_comparable"] is True
    assert "MEAL_PLAN_DIFFERENCE" in rp_cmp["reason_codes"]
    assert "CANCELLATION_POLICY_DIFFERENCE" in rp_cmp["reason_codes"]

    # Case 8: Same room name across different hotels -> never matched
    r8 = evaluate_room_pair(
        _hotel("r8a", "Hotel Alpha", address="10 Beach Rd", lat=-8.50, lng=115.26),
        _hotel("r8b", "Hotel Beta", supplier="B", address="99 Hill Rd", lat=-8.65, lng=115.17),
    )
    assert r8["classification"] == "separate" and "CROSS_PROPERTY_CONFLICT" in r8["reason_codes"]


def test_rate_plan_comparability_invalidated_on_context_mismatch():
    a = _hotel("c1", "Ubud Haven")
    b = _hotel("c2", "Ubud Haven", supplier="B")
    cmp_res = evaluate_rate_plan_comparability(
        a, b,
        context_a={"start_date": "2027-04-10", "nights": 3, "adults": 2},
        context_b={"start_date": "2027-04-10", "nights": 3, "adults": 3},
    )
    assert cmp_res["directly_comparable"] is False
    assert "OCCUPANCY_CONTEXT_MISMATCH" in cmp_res["reason_codes"]


# ------------------------------------------------------------------ 3. Feature #04 Experience Fingerprint


def test_experience_five_way_classification_and_fingerprint():
    base = _experience(
        "e-base", "Tirta Empul Guided Sacred Spring Walk",
        guide=True, transfers=False, group_mode="group", total_price=1900, refundable=True,
    )
    # 1. Equivalent entitlements despite different cancellation & price
    equiv = _experience(
        "e-eq", "Tirta Empul Sacred Spring Guided Walk", supplier="Meridian",
        guide=True, transfers=False, group_mode="group", total_price=2200, refundable=False, cancellation="Non-refundable",
    )
    ev_eq = evaluate_experience_pair(base, equiv)
    assert ev_eq["classification"] == "equivalent"
    fp_eq = ev_eq["fingerprint"]
    assert fp_eq["classification"] == "equivalent"
    assert fp_eq["commercial_differences"]  # refundability/price difference surfaced

    # 2. Different inclusions (transfers + private tour)
    priv = _experience(
        "e-priv", "Private Tirta Empul Tour with Hotel Transfers", supplier="Atlas",
        guide=True, transfers=True, group_mode="private", total_price=4800,
    )
    ev_diff_inc = evaluate_experience_pair(base, priv)
    assert ev_diff_inc["classification"] == "different_inclusions"
    assert "TRANSFER_INCLUSION_DIFFERENCE" in ev_diff_inc["reason_codes"]
    assert "GROUP_MODE_DIFFERENCE" in ev_diff_inc["reason_codes"]
    fp_inc = ev_diff_inc["fingerprint"]
    assert any("transfer" in d.lower() or "private" in d.lower() for d in fp_inc["different"])

    # 3. Insufficient evidence when transfer inclusion is None
    unknown = _experience(
        "e-unk", "Tirta Empul Sacred Spring Visit", supplier="Meridian",
        guide=True, transfers=None, group_mode="group",
    )
    ev_unk = evaluate_experience_pair(base, unknown)
    assert ev_unk["classification"] == "insufficient_evidence"
    assert "INSUFFICIENT_EVIDENCE" in ev_unk["reason_codes"]
    assert "Hotel transfers" in ev_unk["fingerprint"]["unknown"]

    # 4. Different distinct temple
    other = _experience(
        "e-oth", "Uluwatu Cliff Sunset Kecak Dance", supplier="Meridian",
        attraction="Uluwatu Temple", neighborhood="Uluwatu", lat=-8.8291, lng=115.0849,
    )
    ev_oth = evaluate_experience_pair(base, other)
    assert ev_oth["classification"] == "different"


# ------------------------------------------------------------------ 4. Feature #16 Operator Auth, Queue, Actions, Locks, Audit & Reversal


def test_operator_authorization_enforced_across_modes(isolated_client, monkeypatch):
    client, _ = isolated_client
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    ingestion.ingest_batch(payload, source_name="auth_test", adapter_name="canonical")
    queue = operator.list_review_queue(status="pending")
    review_id = queue["items"][0]["review_id"]
    rev = queue["catalogue_revision"]

    # Missing role header -> 403
    r_no_hdr = client.post(
        f"/api/prism/match-review/{review_id}/resolve",
        json={"action": "defer_review", "reason": "Unauthorized attempt", "expected_revision": rev},
    )
    assert r_no_hdr.status_code == 403

    # Disabled mode -> 403 even with role header
    monkeypatch.setenv("PRISM_OPERATOR_MODE", "disabled")
    r_dis = client.post(
        f"/api/prism/match-review/{review_id}/resolve",
        headers=OPERATOR_HEADERS,
        json={"action": "defer_review", "reason": "Disabled mode attempt", "expected_revision": rev},
    )
    assert r_dis.status_code == 403

    # Token mode -> requires valid X-PRISM-Operator-Token
    monkeypatch.setenv("PRISM_OPERATOR_MODE", "token")
    monkeypatch.setenv("PRISM_OPERATOR_TOKEN", "secret-tbo-token")
    r_bad_tok = client.post(
        f"/api/prism/match-review/{review_id}/resolve",
        headers={**OPERATOR_HEADERS, "X-PRISM-Operator-Token": "wrong"},
        json={"action": "defer_review", "reason": "Wrong token", "expected_revision": rev},
    )
    assert r_bad_tok.status_code in (401, 403)

    r_ok_tok = client.post(
        f"/api/prism/match-review/{review_id}/resolve",
        headers={**OPERATOR_HEADERS, "X-PRISM-Operator-Token": "secret-tbo-token"},
        json={"action": "defer_review", "reason": "Deferred with valid token", "expected_revision": rev},
    )
    assert r_ok_tok.status_code == 200
    assert r_ok_tok.json()["action"] == "defer_review"


def test_end_to_end_keep_separate_merge_split_relink_locks_audit_and_reversal(isolated_client):
    client, _ = isolated_client
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    ingest_res = ingestion.ingest_batch(payload, source_name="op_fixture", adapter_name="canonical")
    assert ingest_res["counts"]["inserted"] == 8
    assert ingest_res["counts"]["quarantined"] == 1

    # 1. Verify overview & queue expose review scenarios + 1 quarantine
    ov = client.get("/api/prism/operator/overview", headers=OPERATOR_HEADERS).json()
    assert ov["counts"]["pending_reviews"] >= 4
    assert ov["counts"]["quarantined_records"] == 1
    assert ov["supported_date_range"]["min_date"]

    queue = client.get("/api/prism/match-review?status=pending&limit=50", headers=OPERATOR_HEADERS).json()
    by_pair = {(i["left_record_id"], i["right_record_id"]): i for i in queue["items"]}
    ubud_item = by_pair[("rev-case-ubud-lotus-a", "rev-case-ubud-lotus-b")]
    kyoto_item = by_pair[("rev-case-kyoto-rebrand-a", "rev-case-kyoto-rebrand-b")]

    # Inspect side-by-side detail
    detail = client.get(f"/api/prism/match-review/{ubud_item['review_id']}", headers=OPERATOR_HEADERS).json()
    assert detail["record_a"]["offer_id"] == "rev-case-ubud-lotus-a"
    assert detail["record_b"]["offer_id"] == "rev-case-ubud-lotus-b"
    assert any(fc["state"] == "conflict" for fc in detail["matching_evidence"]["field_comparisons"])

    # Stale expected_revision -> 409 Conflict
    r_stale = client.post(
        f"/api/prism/match-review/{ubud_item['review_id']}/resolve",
        headers=OPERATOR_HEADERS,
        json={"action": "keep_separate", "reason": "Stale revision test", "expected_revision": 0},
    )
    assert r_stale.status_code == 409

    # 2. Keep Separate on Ubud Lotus Canopy (Section 26 workflow)
    r_sep = client.post(
        f"/api/prism/match-review/{ubud_item['review_id']}/resolve",
        headers=OPERATOR_HEADERS,
        json={
            "action": "keep_separate",
            "reason": "Verified street 18 vs street 92 are separate properties 1.3 km apart.",
            "expected_revision": queue["catalogue_revision"],
        },
    )
    assert r_sep.status_code == 200
    rev_after_sep = r_sep.json()["catalogue_revision"]
    assert rev_after_sep > queue["catalogue_revision"]

    # Re-ingest an identity update attempting to pull Ubud Lotus B onto Ubud Lotus A's coords/address ->
    # MUST preserve human Keep Separate lock rather than silently merging!
    contradictory_b = dict(payload["hotels"][1])
    contradictory_b["address"] = payload["hotels"][0]["address"]
    contradictory_b["lat"] = payload["hotels"][0]["lat"]
    contradictory_b["lng"] = payload["hotels"][0]["lng"]
    ingestion.ingest_batch(
        {"hotels": [contradictory_b], "experiences": []},
        source_name="reingest_contradiction",
        adapter_name="canonical",
    )
    snap_bali = repo.load_persisted_snapshot(destination="Bali")
    lotus_groups = [g for g in snap_bali["hotel_groups"] if "Lotus Canopy" in g["name"]]
    assert len(lotus_groups) == 2

    # 3. Confirm Equivalent (Merge) on Kyoto Rebrand + save an itinerary referencing it
    queue2 = client.get("/api/prism/match-review?status=pending&destination=Kyoto", headers=OPERATOR_HEADERS).json()
    kyoto_rev = queue2["catalogue_revision"]
    r_merge = client.post(
        f"/api/prism/match-review/{kyoto_item['review_id']}/resolve",
        headers=OPERATOR_HEADERS,
        json={
            "action": "confirm_equivalent",
            "reason": "Verified hotel rebranded from Old Kamo Machiya House to Kamo Zen Pavilion at same address.",
            "expected_revision": kyoto_rev,
        },
    )
    assert r_merge.status_code == 200
    merge_body = r_merge.json()
    merged_canonical_id = kyoto_item["left_summary"]["canonical_id"]
    audit_merge_id = merge_body["audit_id"]
    rev_after_merge = merge_body["catalogue_revision"]

    # Verify both Kyoto offers now sit under one canonical hotel with locked_by_operator=1
    snap_kyoto = repo.load_persisted_snapshot(destination="Kyoto")
    merged_grp = next(g for g in snap_kyoto["hotel_groups"] if g["id"] == merged_canonical_id)
    assert {o["id"] for o in merged_grp["offers"]} == {"rev-case-kyoto-rebrand-a", "rev-case-kyoto-rebrand-b"}

    with connect() as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        locked_cnt = conn.execute(
            "SELECT COUNT(*) FROM prism_supplier_links WHERE offer_id IN ('rev-case-kyoto-rebrand-a', 'rev-case-kyoto-rebrand-b') AND locked_by_operator = 1"
        ).fetchone()[0]
        assert locked_cnt == 2

    # Save an itinerary pinning Kyoto offer B, then SPLIT offer B out -> itinerary flagged for revalidation, historical snapshot untouched!
    saved_itin = repo.save_itinerary(
        name="Kyoto Audit Trip",
        preferences={"destination": "Kyoto", "start_date": "2027-04-10", "days": 4, "adults": 2, "budget": 90000},
        selection={"hotel_offer_id": "rev-case-kyoto-rebrand-b", "experience_offer_ids": ["rev-case-bali-exp-a"], "locked_offer_ids": []},
        plan_snapshot={
            "id": "p1",
            "label": "Balanced",
            "hotel": {"id": "rev-case-kyoto-rebrand-b", "total_price": 12400},
            "experiences": [{"id": "rev-case-bali-exp-a", "total_price": 1900}],
            "metrics": {"total": 30000},
        },
        is_demo=False,
    )
    r_split = client.post(
        "/api/prism/operator/split",
        headers=OPERATOR_HEADERS,
        json={
            "entity_type": "hotel",
            "canonical_id": merged_canonical_id,
            "offer_ids": ["rev-case-kyoto-rebrand-b"],
            "new_name": "Kamo Zen Pavilion Kyoto",
            "reason": "Annex operates as distinct property.",
            "expected_revision": rev_after_merge,
        },
    )
    assert r_split.status_code == 200
    split_body = r_split.json()
    assert len(split_body["itineraries_requiring_revalidation"]) == 1
    reval_entry = split_body["itineraries_requiring_revalidation"][0]
    assert reval_entry["itinerary_id"] == saved_itin["itinerary_id"]
    assert reval_entry["action_required"] == "revalidate_quotes"
    assert "rev-case-kyoto-rebrand-b" in reval_entry["affected_offer_ids"]
    new_kyoto_b_id = split_body["new_canonical_id"]
    audit_split_id = split_body["audit_id"]

    # Historical saved itinerary snapshot & status remain completely untouched!
    with connect() as conn:
        itin_row = conn.execute(
            "SELECT status, plan_snapshot_json FROM prism_itineraries WHERE itinerary_id = ?",
            (saved_itin["itinerary_id"],),
        ).fetchone()
        assert itin_row["status"] == "SAVED"
        assert json.loads(itin_row["plan_snapshot_json"])["metrics"]["total"] == 30000

    # Reversing the OLDER merge decision MUST be blocked (409) because a newer split touched the same offer!
    r_conflict_rev = client.post(
        f"/api/prism/operator/history/{audit_merge_id}/reverse",
        headers=OPERATOR_HEADERS,
        json={"reason": "Should be blocked by newer split", "expected_revision": split_body["catalogue_revision"]},
    )
    assert r_conflict_rev.status_code == 409

    # Reversing the LATEST split decision succeeds cleanly and restores both offers into merged_canonical_id!
    r_ok_rev = client.post(
        f"/api/prism/operator/history/{audit_split_id}/reverse",
        headers=OPERATOR_HEADERS,
        json={"reason": "Re-verified annex shares reception.", "expected_revision": split_body["catalogue_revision"]},
    )
    assert r_ok_rev.status_code == 200
    snap_kyoto_after_rev = repo.load_persisted_snapshot(destination="Kyoto")
    restored_grp = next(g for g in snap_kyoto_after_rev["hotel_groups"] if g["id"] == merged_canonical_id)
    assert {o["id"] for o in restored_grp["offers"]} == {"rev-case-kyoto-rebrand-a", "rev-case-kyoto-rebrand-b"}
    assert not any(g["id"] == new_kyoto_b_id for g in snap_kyoto_after_rev["hotel_groups"])

    # Invalid cross-destination merge -> 422 and clean rollback
    bali_canon = lotus_groups[0]["id"]
    r_invalid_merge = client.post(
        "/api/prism/operator/merge",
        headers=OPERATOR_HEADERS,
        json={
            "entity_type": "hotel",
            "source_canonical_id": merged_canonical_id,
            "target_canonical_id": bali_canon,
            "reason": "Invalid cross-destination merge",
            "expected_revision": r_ok_rev.json()["catalogue_revision"],
        },
    )
    assert r_invalid_merge.status_code == 422

    # History preserves immutable audit rows + reversal event
    hist = client.get("/api/prism/operator/history", headers=OPERATOR_HEADERS).json()
    actions = [h["action"] for h in hist["items"]]
    assert "reversed" in actions
    assert "split" in actions


# ------------------------------------------------------------------ 5. Part G Fixes & Part D Adversarial Suite


def test_demo_reset_blocked_by_default_and_when_full_manifest_present(isolated_client, monkeypatch):
    client, _ = isolated_client
    # 1. Unauthenticated ingest & demo reset are rejected (403)
    assert client.post("/api/prism/ingest", json={"source_name": "unauth", "hotels": [], "experiences": []}).status_code == 403
    assert client.post("/api/prism/demo/reset").status_code == 403

    # 2. Even with operator headers, demo reset is OFF by default unless PRISM_ALLOW_DEMO_RESET=true
    monkeypatch.delenv("PRISM_ALLOW_DEMO_RESET", raising=False)
    assert client.post("/api/prism/demo/reset", headers=OPERATOR_HEADERS).status_code == 403

    # 3. Even when PRISM_ALLOW_DEMO_RESET=true, FULL dataset manifest is protected
    monkeypatch.setenv("PRISM_ALLOW_DEMO_RESET", "true")
    with connect(immediate=True) as conn:
        conn.execute(
            "INSERT INTO prism_dataset_manifests (profile, dataset_version, seed_value, generator_version, reference_date, counts_json, generated_at) "
            "VALUES ('full', '2027.04-v2', 42, '2.0', '2027-04-01', '{}', '2027-04-01T00:00:00Z')"
        )
    r = client.post("/api/prism/demo/reset", headers=OPERATOR_HEADERS)
    assert r.status_code == 403
    assert "full" in r.text.lower()


def test_dated_quote_price_reconciliation_no_rounding_drift(isolated_client):
    # Base=10000, taxes=1201, mandatory_fees=500, discount=200 over 3 nights -> stay total=11501.
    # Nightly display must satisfy base + taxes + fees - discount == total_price (0 rounding drift!).
    h = _hotel("price-rec-1", "Reconciled Villa", base_price=3333, taxes=400, mandatory_fees=167, discount_amount=67, total_price=3833)
    ingestion.ingest_batch({"hotels": [h], "experiences": []}, source_name="price_rec", adapter_name="canonical")
    with connect(immediate=True) as conn:
        rp = conn.execute("SELECT rate_plan_id FROM prism_hotel_rate_plans WHERE offer_id = 'price-rec-1'").fetchone()
        assert rp is not None
        for day, (b, t, f, d) in [
            ("2027-04-10", (3334, 401, 167, 67)),
            ("2027-04-11", (3333, 400, 167, 67)),
            ("2027-04-12", (3333, 400, 166, 66)),
        ]:
            conn.execute(
                """INSERT INTO prism_hotel_rate_quotes
                   (rate_plan_id, stay_date, guest_occupancy, base_amount, mandatory_taxes, mandatory_fees,
                    discount_amount, total_payable_amount, currency, availability_status, available_inventory,
                    quoted_at, source_type, quote_version)
                   VALUES (?, ?, 2, ?, ?, ?, ?, ?, 'INR', 'available', 4, '2027-04-01T00:00:00Z', 'sample_fixture', 1)""",
                (rp["rate_plan_id"], day, b, t, f, d, b + t + f - d),
            )
    snap = repo.load_persisted_snapshot(destination="Bali", start_date="2027-04-10", days=4, adults=2)
    offer = snap["hotel_groups"][0]["offers"][0]
    assert offer["stay_total_per_room"] == 11501
    assert offer["stay_base_per_room"] + offer["stay_taxes_per_room"] + offer["stay_fees_per_room"] - offer["stay_discount_per_room"] == offer["stay_total_per_room"]
    assert offer["base_price"] + offer["taxes"] + offer["mandatory_fees"] - offer["discount_amount"] == offer["total_price"]


def test_independent_adversarial_suite_meets_scale_and_safety_bar():
    res = evaluate_adversarial_suite(split_filter=None)
    assert res["total_pair_examples"] >= 200
    assert res["total_cluster_scenarios"] >= 8
    assert res["hotels"]["candidate_generation_recall"] == 1.0
    assert res["hotels"]["fp"] == 0
    assert res["hotel_clusters"]["cluster_precision"] == 1.0
    assert res["hotel_clusters"]["transitive_false_merges"] == 0
    assert res["rooms"]["fp"] == 0
    assert res["experiences"]["candidate_generation_recall"] == 1.0
    assert res["experiences"]["macro_f1"] >= 0.90


# ------------------------------------------------------------------ 6. Audit Remediation Regressions (C1, C3, H1, H2, H5, H6, M1, M3, M4, M5)


def test_c1_activity_priced_on_actual_scheduled_date_and_skips_sold_out_day(isolated_client):
    from app.prism.planning import discover
    from app.prism.schemas import Preferences

    h = _hotel("c1-hotel", "Ubud Haven Hotel", base_price=3000, taxes=0, mandatory_fees=0, total_price=3000)
    e = _experience("c1-exp", "Sacred Spring Guided Tour", total_price=1000)
    e["day_hint"] = 0
    ingestion.ingest_batch({"hotels": [h], "experiences": [e]}, source_name="c1_test", adapter_name="canonical")
    with connect(immediate=True) as conn:
        rp = conn.execute("SELECT rate_plan_id FROM prism_hotel_rate_plans WHERE offer_id = 'c1-hotel'").fetchone()
        for dt in ("2027-04-10", "2027-04-11", "2027-04-12"):
            conn.execute(
                """INSERT INTO prism_hotel_rate_quotes
                   (rate_plan_id, stay_date, guest_occupancy, base_amount, mandatory_taxes, mandatory_fees,
                    discount_amount, total_payable_amount, currency, availability_status, available_inventory,
                    quoted_at, source_type, quote_version)
                   VALUES (?, ?, 2, 3000, 360, 0, 0, 3000, 'INR', 'available', 4, '2027-04-01T00:00:00Z', 'sample_fixture', 1)""",
                (rp["rate_plan_id"], dt),
            )
        sem = conn.execute("SELECT mapping_id FROM prism_supplier_experience_mappings WHERE offer_id = 'c1-exp'").fetchone()
        # Day 1 (2027-04-10): cheaper ₹900 BUT sold out!
        # Day 2 (2027-04-11): available at ₹2,200!
        # Day 3 (2027-04-12): available at ₹2,600!
        for dt, price, status, spots in [
            ("2027-04-10", 900, "sold_out", 0),
            ("2027-04-11", 2200, "available", 6),
            ("2027-04-12", 2600, "available", 6),
            ("2027-04-13", 2800, "available", 6),
        ]:
            conn.execute(
                """INSERT INTO prism_experience_quotes
                   (supplier_experience_mapping_id, applicable_date, pricing_unit, base_amount, mandatory_taxes,
                    mandatory_fees, total_payable_amount, currency, available_spots, availability_status,
                    quoted_at, source_type, quote_version)
                   VALUES (?, ?, 'per_person', ?, 0, 0, ?, 'INR', ?, ?, '2027-04-01T00:00:00Z', 'sample_fixture', 1)""",
                (sem["mapping_id"], dt, price, price, spots, status),
            )

    prefs = Preferences(destination="Bali", start_date="2027-04-10", days=4, adults=2, budget=60000).model_dump()
    snap = repo.load_persisted_snapshot(destination="Bali", start_date="2027-04-10", days=4, adults=2)
    # C3: Tax-inclusive quote (base=3000, tax=360, total=3000) automatically flagged tax_inclusive=True!
    assert snap["hotels"][0]["tax_inclusive"] is True

    disc = discover(prefs, snap)
    plan = disc["recommended"]
    assert plan is not None
    scheduled_events = [ev for d in plan["schedule"] for ev in d["events"]]
    assert len(scheduled_events) == 1
    ev = scheduled_events[0]
    assert ev["scheduled_date"] == "2027-04-11"  # Skipped sold-out Day 1!
    assert ev["scheduled_unit_price"] == 2200
    assert ev["scheduled_total_price"] == 4400  # 2 adults * 2200
    assert plan["metrics"]["activities"] == 4400
    assert plan["metrics"]["total"] == plan["metrics"]["accommodation"] + 4400 + plan["metrics"]["transport"]

    # H2: Out-of-range date (2019-06-10) on dated DB cleanly rejected with supported date window diagnostic!
    snap_old = repo.load_persisted_snapshot(destination="Bali", start_date="2019-06-10", days=4, adults=2)
    disc_old = discover({**prefs, "start_date": "2019-06-10"}, snap_old)
    assert disc_old["status"] == "INFEASIBLE"
    assert disc_old["plans"] == []
    assert any("No dated supplier quotes exist for 2019-06-10" in d for d in disc_old["diagnostics"])


def test_h5_h6_m1_m3_m5_trust_routes_canonical_names_and_ripple_supplier_switch():
    from app.prism.matching import choose_canonical_hotel_name, clean_display_name
    from app.prism.planning import build_structured_deltas, discover
    from app.prism.schemas import Preferences

    # M1: Clean canonical hotel names & strip supplier suffixes
    assert choose_canonical_hotel_name([
        {"name": "Maha Inn Al"},
        {"name": "Al Maha Inn"},
    ]) == "Al Maha Inn"
    assert choose_canonical_hotel_name([{"name": "Sari Grand Palace Htl"}]) == "Sari Grand Palace Hotel"
    assert clean_display_name("Campuhan Ridge Walk Guided Tour (Meridian)") == "Campuhan Ridge Walk Guided Tour"

    # M5: Duplicate interests deduplicated cleanly
    p = Preferences(interests=["nature", "culture", "nature", "shopping", "nightlife", "architecture"])
    assert p.interests == ["nature", "culture", "shopping", "nightlife", "architecture"]

    # H5 & H6: Trust Radar overrides static reliability, unknown refundability scores neutral (0.5),
    # and stored route_estimates feed Stay Gravity & travel minutes!
    h1 = {**_hotel("tr-h1", "Al Maha Inn", supplier="AtlasBed", base_price=4000, taxes=0, mandatory_fees=0),
          "canonical_id": "hotel-maha", "canonical_name": "Al Maha Inn", "trust_score": 0.94, "reliability": 0.4}
    h2 = {**_hotel("tr-h2", "Maha Inn Al", supplier="BazaarStays", base_price=4000, taxes=0, mandatory_fees=0),
          "canonical_id": "hotel-maha", "canonical_name": "Al Maha Inn", "trust_score": 0.62, "reliability": 0.99, "refundable": None}
    e1 = {**_experience("tr-e1", "Desert Walk (Meridian)", total_price=1200),
          "canonical_id": "exp-desert", "display_name": "Desert Walk", "operating_hours": {5: {"open_minute": 540, "close_minute": 780, "is_closed": False}}}
    inv = {
        "hotels": [h1, h2],
        "experiences": [e1],
        "route_estimates": {("hotel-maha", "exp-desert"): {"minutes": 18, "distance_km": 7.5, "one_way_cost_inr": 195, "mode": "car_taxi", "method": "stored", "is_estimated": True}},
    }
    disc = discover(Preferences(start_date="2027-04-10", days=4, budget=50000).model_dump(), inv)
    ranked_offers = disc["hotel_groups"][0]["offers"]
    assert ranked_offers[0]["id"] == "tr-h1"  # Trust Radar 0.94 beats 0.62 despite lower static reliability!
    assert ranked_offers[0]["is_recommended"] is True
    assert ranked_offers[1]["score_breakdown"]["cancellation"] == 10.0  # Neutral 0.5 * 20 for refundable=None
    plan = disc["recommended"]
    assert plan["stay_gravity"]["estimation_method"] == "stored_route_estimates"
    assert plan["metrics"]["travel_minutes"] == 36
    assert plan["metrics"]["transport"] == 390

    # M3: Same-canonical-ID supplier switch across aliased names emits 'supplier_changed'
    deltas = build_structured_deltas(
        {"hotel": h1, "experiences": [e1], "schedule": [], "metrics": {"accommodation": 12000, "activities": 2400, "transport": 390, "total": 14790}},
        {"hotel": h2, "experiences": [e1], "schedule": [], "metrics": {"accommodation": 12000, "activities": 2400, "transport": 390, "total": 14790}},
        {"accommodation": 0, "activities": 0, "transport": 0, "total": 0},
        Preferences(),
    )
    assert any(d["delta_category"] == "supplier_changed" and d["reason_code"] == "HOTEL_SUPPLIER_SWITCH" for d in deltas)
