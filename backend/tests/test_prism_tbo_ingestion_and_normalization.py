"""Comprehensive tests for TBO Finale Track 1:
- Upgrade 1: GDS/OTA room vocabulary parser & free-text Burj Khalifa sightseeing parser
- Upgrade 1: 70-supplier hotel + 150-variant Burj Khalifa stress fixture & zero false merges
- Feature #01: Dead-letter quarantine triage, patched replay, dismissal, and O(1)-RAM streaming bulk CSV import
- Feature #26: TBO Staging connector SQLite zlib replay cache, atomic daily quota + finale reserve, 429 guard & zero-secret scrub
"""

from __future__ import annotations

import csv
import json
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.prism.generator.tbo_stress_fixture import build_tbo_stress_payload
from app.prism.matching import evaluate_room_pair, experience_groups
from app.prism.normalize import parse_room_descriptor
from app.prism.sightseeing_parser import parse_sightseeing_text
from app.prism.validator import validate_database
from app.repositories import prism_catalogue as cat_repo
from app.services import prism_connectivity as connectivity
from app.services.prism_bulk_import import import_bulk_file
from app.services.prism_ingestion import clear_fixture_sync_cache, ensure_demo_catalogue_synced

OP_HEADERS = {
    "X-PRISM-Operator-Role": "inventory_operator",
    "X-PRISM-Operator-Actor": "tbo-test-operator",
}


def _isolate_db(tmp_path: Path, monkeypatch, filename: str) -> Path:
    db_file = tmp_path / filename
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    cat_repo.clear_snapshot_cache()
    clear_fixture_sync_cache()
    with connectivity._CONNECTOR_LOCK:
        connectivity._CONNECTORS.clear()
        connectivity._CONNECTORS.update(connectivity._build_default_connectors())
    return db_file


# ------------------------------------------------------------------ 1. Upgrade 1: GDS/OTA Room Vocabulary Matrix

def test_gds_room_vocabulary_normalization_and_pair_matching():
    """Exact Pankaj scenarios: STANDARD/STNDRD/STD codes cluster; views/smoking/ROH conflicts block; missing bed stays null."""
    std_a = parse_room_descriptor("STANDARD DBL ROOM")
    std_b = parse_room_descriptor("STNDRD-DBL-RO-NRF")
    std_c = parse_room_descriptor("STD-DBL-BB-NS")
    std_d = parse_room_descriptor("Classic Double Room Only")

    for parsed in (std_a, std_b, std_c, std_d):
        assert parsed["category"] == "standard"
        assert parsed["bed"] == "double"

    assert std_b["board_meal"] == "Room only"
    assert std_b["refundable_hint"] is False
    assert std_c["board_meal"] == "Breakfast included"
    assert std_c["smoking"] == "non_smoking"

    # Pair matching confirms STANDARD == STNDRD-DBL-RO-NRF == STD-DBL-BB-NS (physical room equivalence)
    pair_std = evaluate_room_pair(
        {"room": {"name": "STANDARD DBL ROOM", "occupancy": 2}},
        {"room": {"name": "STNDRD-DBL-RO-NRF", "occupancy": 2}},
    )
    assert pair_std["compatible"] is True
    assert pair_std["classification"] == "equivalent"
    assert pair_std["decision_score"] >= 0.85

    # Tokenized GDS deluxe sea view vs city view -> explicit VIEW_CONFLICT
    dlx_sv = parse_room_descriptor("DLX-KNG-SV-BB")
    assert dlx_sv["category"] == "deluxe"
    assert dlx_sv["bed"] == "king"
    assert dlx_sv["view"] == "sea_view"
    assert dlx_sv["board_meal"] == "Breakfast included"
    pair_view_conflict = evaluate_room_pair(
        {"room": {"name": "DLX-KNG-SV-BB", "occupancy": 2}},
        {"room": {"name": "Deluxe King City View BB", "occupancy": 2}},
    )
    assert pair_view_conflict["compatible"] is False
    assert "VIEW_CONFLICT" in pair_view_conflict["reason_codes"]

    # Glued count + bed + smoking conflict -> SMOKING_CONFLICT
    sup_ns = parse_room_descriptor("SUP-2TWN-CV-HB-NS")
    sup_smk = parse_room_descriptor("Superior 2 Twin City View Smoking")
    assert sup_ns["category"] == "superior"
    assert sup_ns["bed"] == "two twin"
    assert sup_ns["view"] == "city_view"
    assert sup_ns["board_meal"] == "Half board"
    assert sup_ns["smoking"] == "non_smoking"
    assert sup_smk["smoking"] == "smoking"
    pair_smoke = evaluate_room_pair(
        {"room": {"name": "SUP-2TWN-CV-HB-NS", "occupancy": 2}},
        {"room": {"name": "Superior 2 Twin City View Smoking", "occupancy": 2}},
    )
    assert pair_smoke["compatible"] is False
    assert "SMOKING_CONFLICT" in pair_smoke["reason_codes"]

    # Run of House (ROH) NEVER merges into concrete Standard/Deluxe tiers
    roh = parse_room_descriptor("ROH-DBL-RO-NRF")
    assert roh["category"] == "run_of_house"
    pair_roh = evaluate_room_pair(
        {"room": {"name": "ROH-DBL-RO-NRF", "occupancy": 2}},
        {"room": {"name": "STANDARD DBL ROOM", "occupancy": 2}},
    )
    assert pair_roh["compatible"] is False
    assert "ROH_TIER_INCOMPATIBLE" in pair_roh["reason_codes"]

    # Null-preservation invariant: missing bed/view/smoking stays empty/None
    sparse = parse_room_descriptor("Deluxe Room")
    assert sparse["category"] == "deluxe"
    assert sparse["bed"] == ""
    assert sparse["view"] is None
    assert sparse["smoking"] is None
    assert sparse["refundable_hint"] is None


# ------------------------------------------------------------------ 2. Upgrade 1: Free-Text Burj Khalifa Parser Matrix

def test_burj_khalifa_free_text_inclusion_parser_and_negation_guard():
    """Negation-safe extraction + zero false same_offering merges across Burj Khalifa inclusion buckets."""
    p_a = parse_sightseeing_text(
        "Burj Khalifa At The Top 124 & 125 Non-Prime Ticket Only (Without Hotel Pickup)",
        description="Direct entry to levels 124 and 125 during non-prime hours. Meeting point only; no hotel pickup and no meals.",
    )
    p_b = parse_sightseeing_text(
        "At The Top Burj Khalifa L124+125 Off-Peak Admission Only - No Transfers",
        description="Non-prime direct observation deck admission. Without transfers.",
    )
    assert p_a.canonical_attraction == "burj khalifa"
    assert p_b.canonical_attraction == "burj khalifa"
    assert p_a.access_tier == "level_124_125"
    assert p_b.access_tier == "level_124_125"
    assert p_a.time_slot_tier == "non_prime"
    assert p_b.time_slot_tier == "non_prime"
    # Negation guard: "without hotel pickup" / "no transfers" MUST NOT trigger transfers_bool=True!
    assert p_a.transfer_status == "excluded"
    assert p_a.transfers_bool is False
    assert p_b.transfer_status == "excluded"
    assert p_b.transfers_bool is False
    assert p_a.variant_signature == p_b.variant_signature

    # Rich bundle with pickup + dinner + light & sound + fountain show
    p_bundle = parse_sightseeing_text(
        "Burj Khalifa At The Top 124/125 Non-Prime + Dubai Fountain Light & Sound Show + Hotel Pickup & Buffet Dinner",
        description="Includes shared hotel pickup and drop-off, buffet dinner, Dubai Fountain show and LED light and sound show.",
    )
    assert p_bundle.transfers_bool is True
    assert p_bundle.transfer_status == "included_shared"
    assert "dinner" in p_bundle.meals
    assert "light_and_sound_show" in p_bundle.show_addons
    assert "fountain_show" in p_bundle.show_addons
    assert p_bundle.variant_signature != p_a.variant_signature

    # SKY 148 vs Lounge 152-154 vs Aquarium Combo
    p_sky = parse_sightseeing_text("Burj Khalifa At The Top SKY Level 148 + 124/125 Prime Sunset w/ Private Hotel Transfer")
    assert p_sky.access_tier == "level_124_125_148_sky"
    assert p_sky.time_slot_tier == "prime_sunset"
    assert p_sky.transfer_status == "included_private"

    p_lounge = parse_sightseeing_text("The Lounge Burj Khalifa Levels 152-154 High Tea & Canapes (Without Transfers)")
    assert p_lounge.access_tier == "level_152_154_lounge"
    assert p_lounge.transfers_bool is False
    assert "high_tea" in p_lounge.meals

    p_combo = parse_sightseeing_text("Burj Khalifa At The Top 124/125 Non-Prime + Dubai Aquarium & Underwater Zoo Combo (No Transfers)")
    assert "dubai_aquarium" in p_combo.combo_attractions

    # End-to-end experience classifier: equivalent pair -> same_offering; all other buckets -> different_inclusions/different_bundle
    offers = [
        {"id": "bk-a", "supplier": "Klook", "destination": "Dubai", "name": "Burj Khalifa At The Top 124 & 125 Non-Prime Ticket Only (Without Hotel Pickup)", "description": "Meeting point only; no hotel pickup and no meals.", "lat": 25.1972, "lng": 55.2744, "duration_minutes": 90, "total_price": 3900},
        {"id": "bk-b", "supplier": "Viator", "destination": "Dubai", "name": "At The Top Burj Khalifa L124+125 Off-Peak Admission Only - No Transfers", "description": "Non-prime entry only, no transfers, no meals.", "lat": 25.1973, "lng": 55.2743, "duration_minutes": 90, "total_price": 4100},
        {"id": "bk-prime", "supplier": "Headout", "destination": "Dubai", "name": "Burj Khalifa At The Top 124/125 Prime Sunset Hours Ticket Only (No Transfers)", "description": "Prime sunset hours, no transfers.", "lat": 25.1972, "lng": 55.2744, "duration_minutes": 90, "total_price": 5900},
        {"id": "bk-bundle", "supplier": "Rayna", "destination": "Dubai", "name": "Burj Khalifa At The Top 124/125 Non-Prime + Dubai Fountain Light & Sound Show + Hotel Pickup & Buffet Dinner", "description": "Shared hotel pickup, buffet dinner, light and sound show.", "lat": 25.1972, "lng": 55.2744, "duration_minutes": 240, "total_price": 11200},
        {"id": "bk-sky", "supplier": "Tiqets", "destination": "Dubai", "name": "Burj Khalifa At The Top SKY Level 148 + 124/125 Prime Sunset w/ Private Hotel Transfer", "description": "Level 148 SKY VIP with private car transfer.", "lat": 25.1972, "lng": 55.2744, "duration_minutes": 180, "total_price": 17900},
        {"id": "bk-combo", "supplier": "GetYourGuide", "destination": "Dubai", "name": "Burj Khalifa At The Top 124/125 Non-Prime + Dubai Aquarium & Underwater Zoo Combo (No Transfers)", "description": "Combo ticket without transfers.", "lat": 25.1972, "lng": 55.2744, "duration_minutes": 210, "total_price": 7200},
    ]
    groups = experience_groups({"experiences": offers})
    assert len(groups) == 1
    rels = {r["offer_id"]: r for r in groups[0]["relations"]}
    assert rels["bk-b"]["classification"] == "equivalent"
    for diff_id in ("bk-prime", "bk-bundle", "bk-sky", "bk-combo"):
        assert rels[diff_id]["classification"] == "different_inclusions", f"{diff_id} falsely merged: {rels[diff_id]}"


# ------------------------------------------------------------------ 3. 70-Supplier + 150 Burj Stress Fixture & Validation Proof

def test_70_supplier_and_150_burj_stress_ingestion_and_zero_false_merges(tmp_path: Path, monkeypatch):
    """Ingest full 70-supplier hotel + 150-variant Burj Khalifa stress payload via TBO shadow_fixture mode and prove precision."""
    db_file = _isolate_db(tmp_path, monkeypatch, "tbo_stress_70.db")
    stress_meta = build_tbo_stress_payload(seed=2026, hotel_suppliers=70, burj_variants=150, include_malformed=True)
    hotel_truth = stress_meta["ground_truth"]["hotels"]
    burj_truth = stress_meta["ground_truth"]["burj_khalifa"]

    res = connectivity.sync_connector(
        "tbo-staging-api",
        mode="shadow_fixture",
        endpoint="hotel_search",
        search_params={"seed": 2026, "hotel_suppliers": 70, "burj_variants": 150, "include_malformed": True},
        actor="stress-verifier",
    )
    assert res["status"] == "ok"
    assert res["live_api_calls_used"] == 0
    assert res["stress_summary"]["hotel_suppliers"] == 70
    assert res["stress_summary"]["burj_khalifa_variants"] == 150
    assert res["ingestion"]["inserted"] == stress_meta["summary"]["valid_room_offers"] + 150
    assert res["ingestion"]["quarantined"] == 4  # Exact 4 malformed quarantine trap rows isolated!
    assert res["cache"]["compression_ratio"] >= 2.0

    # Verify ZERO cross-property false merges (incl. JW Marriott Marquis vs Marina, Address Downtown vs Boulevard!)
    with connect() as conn:
        hotel_rows = conn.execute(
            """SELECT offer_id, canonical_id, room_group_id, supplier
               FROM prism_offers
               WHERE kind = 'hotel' AND offer_id LIKE 'tbo70-h-%'"""
        ).fetchall()
        distinct_suppliers = {r["supplier"] for r in hotel_rows}
        assert len(distinct_suppliers) == 70

        by_canonical_hotel: dict[str, set[str]] = {}
        by_truth_hotel: dict[str, set[str]] = {}
        by_room_group: dict[str, set[str]] = {}
        for r in hotel_rows:
            t = hotel_truth[r["offer_id"]]
            by_canonical_hotel.setdefault(r["canonical_id"], set()).add(t["hotel_truth_id"])
            by_truth_hotel.setdefault(t["hotel_truth_id"], set()).add(r["canonical_id"])
            by_room_group.setdefault(r["room_group_id"], set()).add(t["room_truth"])

        # Pure hotel clusters: NO canonical property mixes two distinct truth properties (zero false merges!)
        for cid, truths in by_canonical_hotel.items():
            assert len(truths) == 1, f"False hotel merge in {cid}: {truths}"
        # Complete consolidation: all 70 suppliers of JW Marriott Marquis land in ONE canonical property!
        assert len(by_truth_hotel["canon-dxb-jwmarquis"]) == 1
        assert by_truth_hotel["canon-dxb-jwmarquis"] != by_truth_hotel["canon-dxb-jwmarina-TRAP"]
        assert by_truth_hotel["canon-dxb-address-dt"] != by_truth_hotel["canon-dxb-address-blvd-TRAP"]

        # Pure room clusters: STANDARD/STNDRD/STD cluster cleanly without mixing ROH or conflicting views!
        for rg_id, r_truths in by_room_group.items():
            assert len(r_truths) == 1, f"False room merge in {rg_id}: {r_truths}"

        # Verify all 150 Burj Khalifa variants cluster under ONE canonical Burj Khalifa attraction group
        # with ZERO cross-bucket false `same_offering` collapses!
        bk_groups = conn.execute(
            """SELECT experience_group_id, canonical_name, anchor_offer_id, relations_json
               FROM prism_experience_groups
               WHERE LOWER(normalized_attraction) LIKE '%burj khalifa%'"""
        ).fetchall()
        assert len(bk_groups) == 1
        relations_list = json.loads(bk_groups[0]["relations_json"])
        assert len(relations_list) == 150

        anchor_id = bk_groups[0]["anchor_offer_id"]
        anchor_bucket = burj_truth[anchor_id]["variant_bucket"]
        for rel in relations_list:
            oid = rel["offer_id"]
            if rel["classification"] == "equivalent":
                assert burj_truth[oid]["variant_bucket"] == anchor_bucket, (
                    f"Cross-inclusion false merge! {oid} ({burj_truth[oid]['variant_bucket']}) merged with {anchor_bucket}"
                )
            else:
                assert burj_truth[oid]["variant_bucket"] != anchor_bucket

    # Automated database integrity & legacy-trigger validator passes 100%
    report = validate_database(db_file)
    assert report["passed"] is True, f"Validation failed: {report}"


# ------------------------------------------------------------------ 4. Feature #01: Dead-Letter Quarantine Triage & Replay API

def test_quarantine_list_patched_replay_dismiss_and_rbac(tmp_path: Path, monkeypatch):
    """Verify GET /quarantine, operator-guarded patched replay -> canonical promotion, and dismiss audit."""
    _isolate_db(tmp_path, monkeypatch, "tbo_quarantine.db")
    client = TestClient(app)

    # Seed stress fixture containing 4 malformed records (negative fare, bad currency, bad lat, empty id)
    sync_resp = client.post(
        "/api/prism/connectors/tbo-staging-api/sync",
        json={"mode": "shadow_fixture", "endpoint": "hotel_search", "search_params": {"hotel_suppliers": 5, "burj_variants": 12}},
        headers=OP_HEADERS,
    )
    assert sync_resp.status_code == 200
    assert sync_resp.json()["ingestion"]["quarantined"] == 4

    q_list = client.get("/api/prism/quarantine", params={"status": "open"}, headers=OP_HEADERS)
    assert q_list.status_code == 200
    body = q_list.json()
    assert body["status_counts"].get("open", 0) == 4
    items = body["items"]
    assert len(items) == 4

    # Pick the negative-fare record and verify non-operator RBAC rejection first
    neg_rec = next(item for item in items if item["external_id"] == "tbo70-bad-neg-1")
    unauth = client.post(f"/api/prism/quarantine/{neg_rec['id']}/replay", json={})
    assert unauth.status_code in (401, 403)

    # Patch the negative TotalFare -> valid positive fare and replay!
    rep = client.post(
        f"/api/prism/quarantine/{neg_rec['id']}/replay",
        json={"patched_record": {"TotalFare": 11200, "TotalTax": 1200}},
        headers=OP_HEADERS,
    )
    assert rep.status_code == 200
    rep_data = rep.json()
    assert rep_data["replayed"] is True
    assert rep_data["resolution"]["resolution_status"] == "replayed"
    assert rep_data["ingestion"]["counts"]["inserted"] == 1
    assert rep_data["ingestion"]["counts"]["quarantined"] == 0

    # Verify promoted offer now lives in prism_offers
    with connect() as conn:
        promoted = conn.execute(
            "SELECT offer_id, total_price FROM prism_offers WHERE offer_id = 'tbo70-bad-neg-1'"
        ).fetchone()
    assert promoted is not None
    assert promoted["total_price"] == 11200

    # Dismiss the empty-id unrecoverable row
    empty_rec = next(item for item in items if not item["external_id"])
    dis = client.post(
        f"/api/prism/quarantine/{empty_rec['id']}/dismiss",
        json={"reason": "Supplier omitted BookingCode and HotelName permanently"},
        headers=OP_HEADERS,
    )
    assert dis.status_code == 200
    assert dis.json()["resolution_status"] == "dismissed"

    q_after = client.get("/api/prism/quarantine", params={"status": "open"}, headers=OP_HEADERS).json()
    assert q_after["status_counts"].get("open", 0) == 2
    assert q_after["status_counts"].get("replayed", 0) == 1
    assert q_after["status_counts"].get("dismissed", 0) == 1


# ------------------------------------------------------------------ 5. Feature #26: TBO Replay Cache, Hard Quota, Finale Reserve & Zero-Secret Scrub

def test_tbo_staging_replay_cache_hard_quota_finale_reserve_429_and_secret_scrub(tmp_path: Path, monkeypatch):
    """Prove 0-waste replay cache, atomic quota cap + finale reserve, no retry on 429, and zero secrets persisted."""
    _isolate_db(tmp_path, monkeypatch, "tbo_quota_replay.db")
    ensure_demo_catalogue_synced()
    client = TestClient(app)

    # 1. replay_only before any recording -> miss with 0 live calls
    miss = connectivity.sync_connector("tbo-staging-api", mode="replay_only", endpoint="hotel_search", search_params={"City": "Dubai"})
    assert miss["status"] == "replay_cache_miss"
    assert miss["live_api_calls_used"] == 0

    # Configure mock credentials & tight quota: limit=4, finale_reserve=2 -> dev budget = 2!
    secret_token = "SUPER_SECRET_TBO_API_KEY_987654321"
    secret_cookie = "SESSION_SECRET_COOKIE_XYZ"
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "https://staging.example.invalid/tbo")
    monkeypatch.setenv("PRISM_TBO_STAGING_API_KEY", secret_token)
    monkeypatch.setenv("PRISM_TBO_DAILY_CALL_LIMIT", "4")
    monkeypatch.setenv("PRISM_TBO_FINALE_RESERVE", "2")

    fetcher_calls: list[tuple[str, dict]] = []

    def fake_fetcher(ep: str, params: dict):
        fetcher_calls.append((ep, dict(params)))
        return (
            200,
            {"content-type": "application/json", "set-cookie": secret_cookie, "x-api-key": secret_token},
            {
                "TokenId": secret_token,
                "Password": "NEVER_STORE_THIS_PASSWORD",
                "HotelResult": [
                    {
                        "HotelCode": f"LIVE-DXB-{len(fetcher_calls)}",
                        "HotelName": "Rove Downtown Dubai",
                        "Address": "312 Al Mustaqbal Street, Dubai",
                        "CityName": "Dubai",
                        "Map": "25.1994|55.2825",
                        "HotelRating": 3,
                        "SupplierName": "TBO Staging Live",
                        "Rooms": [
                            {
                                "BookingCode": f"tbo-live-offer-{len(fetcher_calls)}",
                                "Name": ["STNDRD-DBL-RO-NRF"],
                                "TotalFare": 9400,
                                "TotalTax": 1128,
                                "Currency": "INR",
                                "MaxOccupancy": 2,
                            }
                        ],
                    }
                ],
            },
            42,
        )

    # 2. First cache_first call -> misses cache, spends 1 call, scrubs secrets, caches zlib payload
    c1 = connectivity.sync_connector(
        "tbo-staging-api",
        mode="cache_first",
        endpoint="hotel_search",
        search_params={"City": "Dubai", "CheckIn": "2027-04-10", "ApiKey": secret_token},
        _http_fetcher=fake_fetcher,
    )
    assert c1["status"] == "ok"
    assert c1["source"] == "live_tbo_staging"
    assert c1["live_api_calls_used"] == 1
    assert c1["cache_hit"] is False
    assert len(fetcher_calls) == 1

    # 3. Second identical cache_first call -> HITS SQLite replay cache, spends 0 calls!
    c2 = connectivity.sync_connector(
        "tbo-staging-api",
        mode="cache_first",
        endpoint="hotel_search",
        search_params={"City": "Dubai", "CheckIn": "2027-04-10"},
        _http_fetcher=fake_fetcher,
    )
    assert c2["status"] == "ok"
    assert c2["source"] == "replay_cache"
    assert c2["live_api_calls_used"] == 0
    assert c2["cache_hit"] is True
    assert len(fetcher_calls) == 1  # Fetcher NOT called a second time!
    assert c2["quota"]["calls_used"] == 1
    assert c2["quota"]["replay_hits"] == 1
    assert c2["quota"]["calls_saved_pct"] == 50.0

    # Verify ZERO secrets persisted anywhere in SQLite replay cache!
    with connect() as conn:
        cache_rows = conn.execute("SELECT request_params_json, response_headers_json, response_body_gzip FROM prism_connector_replay_cache").fetchall()
        assert len(cache_rows) == 1
        for cr in cache_rows:
            body_text = zlib.decompress(cr["response_body_gzip"]).decode("utf-8")
            combined = f"{cr['request_params_json']} {cr['response_headers_json']} {body_text}"
            assert secret_token not in combined
            assert secret_cookie not in combined
            assert "NEVER_STORE_THIS_PASSWORD" not in combined

    # 4. Spend 2nd dev call via live_refresh -> dev budget (2/4) now exhausted!
    c3 = connectivity.sync_connector(
        "tbo-staging-api",
        mode="live_refresh",
        endpoint="hotel_search",
        search_params={"City": "Dubai", "CheckIn": "2027-04-11"},
        _http_fetcher=fake_fetcher,
    )
    assert c3["status"] == "ok"
    assert c3["quota"]["calls_used"] == 2
    assert c3["quota"]["dev_remaining"] == 0

    # 5. Next call WITHOUT allow_finale_reserve -> BLOCKED by finale reserve guard!
    c4_blocked = connectivity.sync_connector(
        "tbo-staging-api",
        mode="live_refresh",
        endpoint="hotel_search",
        search_params={"City": "Dubai", "CheckIn": "2027-04-12"},
        allow_finale_reserve=False,
        _http_fetcher=fake_fetcher,
    )
    assert c4_blocked["status"] == "finale_reserve_protected"
    assert c4_blocked["live_api_calls_used"] == 0
    assert len(fetcher_calls) == 2

    # 6. Unlock finale reserve for live judging: calls 3 & 4 succeed (429 on call 4 does NOT retry!)
    c5_ok = connectivity.sync_connector(
        "tbo-staging-api",
        mode="live_refresh",
        endpoint="hotel_search",
        search_params={"City": "Dubai", "CheckIn": "2027-04-12"},
        allow_finale_reserve=True,
        _http_fetcher=fake_fetcher,
    )
    assert c5_ok["status"] == "ok"
    assert c5_ok["quota"]["calls_used"] == 3

    calls_429 = 0

    def fetcher_429(ep: str, params: dict):
        nonlocal calls_429
        calls_429 += 1
        return 429, {}, {"error": "Too Many Requests"}, 18

    c6_429 = connectivity.sync_connector(
        "tbo-staging-api",
        mode="live_refresh",
        endpoint="hotel_search",
        search_params={"City": "Dubai", "CheckIn": "2027-04-13"},
        allow_finale_reserve=True,
        _http_fetcher=fetcher_429,
    )
    assert c6_429["status"] == "rate_limited"
    assert calls_429 == 1  # NEVER auto-retried on HTTP 429!
    assert c6_429["quota"]["calls_used"] == 4

    # 7. Call 5 EVEN WITH allow_finale_reserve=True -> HARD-BLOCKED by daily_quota_exhausted!
    c7_hard = connectivity.sync_connector(
        "tbo-staging-api",
        mode="live_refresh",
        endpoint="hotel_search",
        search_params={"City": "Dubai", "CheckIn": "2027-04-14"},
        allow_finale_reserve=True,
        _http_fetcher=fake_fetcher,
    )
    assert c7_hard["status"] == "daily_quota_exhausted"
    assert c7_hard["live_api_calls_used"] == 0

    # 8. REST API checks for quota, replay-cache listing, and replay-cache deletion
    q_resp = client.get("/api/prism/connectors/tbo-staging-api/quota", headers=OP_HEADERS)
    assert q_resp.status_code == 200
    assert q_resp.json()["calls_used"] == 4
    assert q_resp.json()["blocked_calls"] == 2
    assert secret_token not in q_resp.text

    rc_resp = client.get("/api/prism/connectors/tbo-staging-api/replay-cache", headers=OP_HEADERS)
    assert rc_resp.status_code == 200
    assert rc_resp.json()["count"] >= 1
    assert secret_token not in rc_resp.text

    del_resp = client.delete("/api/prism/connectors/tbo-staging-api/replay-cache", headers=OP_HEADERS)
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted_entries"] >= 1


# ------------------------------------------------------------------ 6. Feature #01: Streaming Bulk CSV Import (Kaggle / TBO Static Dump)

def test_streaming_bulk_csv_import_chunks_quarantine_and_drains_jobs(tmp_path: Path, monkeypatch):
    """Stream-import 2,500 Kaggle/TBO flat hotel CSV rows in O(1) RAM chunks with 25 malformed rows & V6 job drain."""
    _isolate_db(tmp_path, monkeypatch, "tbo_bulk_csv.db")
    csv_path = tmp_path / "kaggle_tbo_static_2500.csv"
    fieldnames = [
        "HotelCode", "HotelName", "CityName", "Address", "Map", "HotelRating",
        "SupplierName", "RoomName", "TotalFare", "TotalTax", "Currency", "BookingCode",
    ]
    room_labels = ["STANDARD DBL", "STNDRD-DBL-RO-NRF", "DLX-KNG-SV-BB", "SUP-2TWN-CV-HB-NS"]
    suppliers = ["Hotelbeds", "WebBeds", "Expedia Rapid", "Agoda Wholesale", "DOTW"]

    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for idx in range(2500):
            hotel_bucket = idx % 25  # 25 distinct properties across 2,500 rows
            is_bad = (idx % 100 == 0)  # 25 deliberate malformed negative-fare rows
            writer.writerow({
                "HotelCode": f"CSV-H-{hotel_bucket:03d}-{idx % 5}",
                "HotelName": f"Dubai Marina Test Hotel {hotel_bucket:02d}",
                "CityName": "Dubai",
                "Address": f"{10 + hotel_bucket} Marina Walk, Dubai",
                "Map": f"{25.0700 + hotel_bucket * 0.012:.6f}|{55.1300 + hotel_bucket * 0.012:.6f}",
                "HotelRating": 4,
                "SupplierName": suppliers[idx % len(suppliers)],
                "RoomName": room_labels[idx % len(room_labels)],
                "TotalFare": -500 if is_bad else (8500 + (idx % 10) * 250),
                "TotalTax": 0 if is_bad else 1020,
                "Currency": "INR",
                "BookingCode": f"csv-bulk-{idx:05d}",
            })

    report = import_bulk_file(
        csv_path,
        adapter_name="csv_static_hotel",
        chunk_size=500,
        data_mode="sample_feed",
        policy="strict",
        drain_jobs=True,
    )
    assert report["counts"]["rows_read"] == 2500
    assert report["counts"]["chunks_processed"] == 5
    assert report["counts"]["inserted"] == 2475
    assert report["counts"]["quarantined"] == 25
    assert report["jobs_drained"] >= 1
    assert report["rows_per_sec"] > 0

    with connect() as conn:
        pending_jobs = conn.execute("SELECT COUNT(*) FROM prism_jobs WHERE status = 'pending'").fetchone()[0]
        assert pending_jobs == 0
        imported_count = conn.execute("SELECT COUNT(*) FROM prism_offers WHERE kind = 'hotel' AND offer_id LIKE 'csv-bulk-%'").fetchone()[0]
        assert imported_count == 2475


# ------------------------------------------------------------------ 7. Live TBOHolidays_HotelAPI Shape (USD + AED Supplements + Static Merge)

def test_live_tbo_holidays_api_payload_static_merge_fx_and_deduped_supplements(tmp_path: Path, monkeypatch):
    """Verify exact live TBOHolidays_HotelAPI schema: /TBOHotelCodeList join, DayRates nightly FX, deduped AED Supplements & MealType."""
    _isolate_db(tmp_path, monkeypatch, "tbo_live_shape.db")
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "http://example.invalid/TBOHolidays_HotelAPI")
    monkeypatch.setenv("PRISM_TBO_STAGING_USERNAME", "testuser")
    monkeypatch.setenv("PRISM_TBO_STAGING_PASSWORD", "TEST_ONLY_SECRET_PW")

    def fake_live_tbo(ep: str, params: dict):
        if ep == "hotel_static":
            return (
                200,
                {"content-type": "application/json"},
                {
                    "Status": {"Code": 200, "Description": "Success"},
                    "Hotels": [
                        {
                            "HotelCode": "1014834",
                            "HotelName": "Shangri-La Dubai",
                            "Latitude": "25.2082",
                            "Longitude": "55.2719",
                            "HotelRating": "FiveStar",
                            "Address": "Sheikh Zayed Road, Dubai",
                            "CityName": "Dubai",
                            "CountryCode": "AE",
                        }
                    ],
                },
                120,
            )
        return (
            200,
            {"content-type": "application/json"},
            {
                "Status": {"Code": 200, "Description": "Successful"},
                "HotelResult": [
                    {
                        "HotelCode": "1014834",
                        "Currency": "USD",
                        "Rooms": [
                            {
                                "Name": ["Deluxe Double or Twin Room,1 King Bed, Sea View"],
                                "BookingCode": "1014834!TB!1!TB!live-test-uuid!TB!N!TB!AFF!",
                                "Inclusion": "Free valet parking,Free self parking",
                                "MealType": "Room_Only",
                                "DayRates": [[{"BasePrice": 194.19}, {"BasePrice": 194.19}]],
                                "TotalFare": 488.84,
                                "TotalTax": 100.47,
                                "IsRefundable": False,
                                "CancelPolicies": [
                                    {"FromDate": "11-12-2026 00:00:00", "ChargeType": "Fixed", "CancellationCharge": 0},
                                    {"FromDate": "12-12-2026 00:00:00", "ChargeType": "Percentage", "CancellationCharge": 100},
                                ],
                                "Supplements": [
                                    [
                                        {"Index": 1, "Type": "AtProperty", "Description": "mandatory_tax", "Price": 40, "Currency": "AED"},
                                        {"Index": 1, "Type": "AtProperty", "Description": "City Tax", "Price": 40, "Currency": "AED"},
                                    ]
                                ],
                                "WithTransfers": False,
                            }
                        ],
                    }
                ],
            },
            250,
        )

    # 1. Cache static directory first (not ingested as offers)
    st = connectivity.sync_connector(
        "tbo-staging-api",
        mode="cache_first",
        endpoint="hotel_static",
        search_params={"CityCode": "115936", "IsDetailedResponse": "true"},
        _http_fetcher=fake_live_tbo,
    )
    assert st["status"] == "ok"
    assert st["ingestion"]["run_id"] is None

    # 2. Live search auto-hydrates HotelName/Address/Coords from static cache + converts USD & deduped AED supplements -> INR!
    sr = connectivity.sync_connector(
        "tbo-staging-api",
        mode="cache_first",
        endpoint="hotel_search",
        search_params={
            "CheckIn": "2026-12-20",
            "CheckOut": "2026-12-22",
            "HotelCodes": "1014834",
            "PaxRooms": [{"Adults": 2, "Children": 0, "ChildrenAges": []}],
        },
        _http_fetcher=fake_live_tbo,
    )
    assert sr["status"] == "ok"
    assert sr["ingestion"]["inserted"] == 1
    assert sr["ingestion"]["quarantined"] == 0

    with connect() as conn:
        row = conn.execute(
            """SELECT o.currency, o.base_price, o.taxes, o.mandatory_fees, o.total_price, o.normalized_json,
                      p.canonical_name, r.category, r.normalized_bed, r.view_type
               FROM prism_offers o
               JOIN prism_canonical_properties p ON p.canonical_id = o.canonical_id
               JOIN prism_room_groups r ON r.room_group_id = o.room_group_id
               WHERE o.offer_id = '1014834!TB!1!TB!live-test-uuid!TB!N!TB!AFF!'"""
        ).fetchone()
    assert row is not None
    assert row["canonical_name"] == "Shangri-La Dubai"
    assert row["currency"] == "INR"
    assert row["category"] == "deluxe"
    assert row["normalized_bed"] == "king"
    assert row["view_type"] == "sea_view"
    # 40 AED / 2 nights = 20 AED/night -> 460 INR (deduped ONCE, not 920 INR!)
    assert row["mandatory_fees"] == 460
    assert row["base_price"] + row["taxes"] + row["mandatory_fees"] == row["total_price"]
    norm = json.loads(row["normalized_json"])
    assert norm["meal"] == "Room only"
    assert norm["room"]["occupancy"] == 2
    assert "100% penalty" in norm["cancellation"]



def test_tbo_in_body_error_status_is_not_cached_or_ingested(tmp_path: Path, monkeypatch):
    """TBO answers bad credentials / failures as HTTP 200 + non-200 `Status.Code`; treat it as an upstream error."""
    _isolate_db(tmp_path, monkeypatch, "tbo_body_status.db")
    ensure_demo_catalogue_synced()
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "https://staging.example.invalid/tbo")
    monkeypatch.setenv("PRISM_TBO_STAGING_USERNAME", "test-user")
    monkeypatch.setenv("PRISM_TBO_STAGING_PASSWORD", "test-password")

    def unauthorised(ep: str, params: dict):
        return 200, {"content-type": "application/json"}, {
            "Status": {"Code": 401, "Description": "Access Credentials is incorrect"}
        }, 37

    params = {"CheckIn": "2027-04-10", "CheckOut": "2027-04-12", "HotelCodes": "1000001", "GuestNationality": "IN"}
    res = connectivity.sync_connector(
        "tbo-staging-api", mode="live_refresh", endpoint="hotel_search", search_params=params, _http_fetcher=unauthorised
    )
    assert res["status"] == "upstream_error"
    assert res["http_status"] == 200
    assert res["supplier_status_code"] == 401
    assert res["supplier_message"] == "Access Credentials is incorrect"
    assert res["live_api_calls_used"] == 1
    assert res["connector"]["freshness_state"] != "verified_live"
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM prism_connector_replay_cache WHERE is_fixture_seed = 0").fetchone()[0] == 0

    # Nothing was recorded, so a replay of the same request is still a miss.
    miss = connectivity.sync_connector("tbo-staging-api", mode="replay_only", endpoint="hotel_search", search_params=params)
    assert miss["status"] == "replay_cache_miss"


def test_tbo_compact_raw_and_repriced_room_keep_independent_history(tmp_path, monkeypatch):
    from app.lib.catalog_identity import canonical_hash
    from app.services.prism_ingestion import ingest_batch, replay_quarantine_record

    _isolate_db(tmp_path, monkeypatch, "tbo_independent.db")
    rooms = [
        {"BookingCode": "room-a", "Name": ["Deluxe King"], "TotalFare": 9000, "TotalTax": 900},
        {"BookingCode": "room-b", "Name": ["Deluxe King"], "TotalFare": 8500, "TotalTax": 850},
        {"BookingCode": "room-c", "Name": ["Deluxe King"], "TotalFare": -5, "TotalTax": 800},
    ]
    payload = {
        "CheckIn": "2027-04-12", "CheckOut": "2027-04-14", "RecordedAt": "2027-04-01T10:00:00Z",
        "requested_adults": 2, "requested_rooms": 1, "quote_source": "live",
        "HotelResult": [{"HotelCode": "1088123", "HotelName": "Harbour Lights Dubai", "Currency": "INR",
                         "CityName": "Dubai", "Latitude": "25.2048", "Longitude": "55.2708",
                         "RoomDetails": rooms}],
    }

    def ingest():
        return ingest_batch(payload, source_name="independent-tbo-rooms", adapter_name="tbo_staging", data_mode="live")

    first = ingest()
    assert first["counts"]["inserted"] == 2 and first["counts"]["quarantined"] == 1
    with connect() as conn:
        raw = conn.execute("SELECT raw_json, raw_hash FROM prism_raw_records WHERE external_id = 'room-a'").fetchone()
        qid = conn.execute("SELECT id FROM prism_quarantine WHERE external_id = 'room-c'").fetchone()[0]
    record = json.loads(raw["raw_json"])
    assert "RoomDetails" not in record["hotel"] and record["room"] == rooms[0]
    assert raw["raw_hash"] == canonical_hash(record)
    assert len(payload["HotelResult"][0]["RoomDetails"]) == 3
    rooms[1]["TotalFare"] = 8200
    with monkeypatch.context() as guard:
        guard.setattr(cat_repo, "_recluster_hotels", lambda *a, **kw: pytest.fail("commercial-only reclustering"))
        second = ingest()
    assert second["counts"]["updated"] == second["counts"]["unchanged"] == 1
    assert replay_quarantine_record(qid, patched_record={"TotalFare": 8000})["replayed"]
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM prism_raw_records WHERE external_id = 'room-a'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM prism_hotel_rate_quotes WHERE rate_plan_id = 'rp-room-b'").fetchone()[0] == 4
        current = conn.execute(
            """SELECT rate_plan_id, SUM(total_payable_amount), COUNT(*), MAX(checkout_date), MAX(quoted_at)
               FROM prism_hotel_rate_quotes_current GROUP BY rate_plan_id ORDER BY rate_plan_id"""
        ).fetchall()
    assert [tuple(row) for row in current] == [
        (f"rp-room-{code}", total, 2, payload["CheckOut"], payload["RecordedAt"])
        for code, total in (("a", 9000), ("b", 8200), ("c", 8000))
    ]
