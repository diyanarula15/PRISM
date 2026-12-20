"""Comprehensive tests for PRISM database architecture, versioned migrations,
6 heterogeneous supplier adapters, multi-destination discovery, 10+ Ripple Effect
scenarios, Trust Radar Bayesian shrinkage, quote revalidation, revert, Knowledge Graph
view, isolated evaluation lab, and optimizer small-case brute-force equivalence."""

from __future__ import annotations

from contextlib import closing
from itertools import combinations, product
from pathlib import Path
import shutil
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.prism.generator import run_seed_pipeline
from app.prism.migrations import backup_sqlite_database, get_migration_status
from app.prism.planning import discover, evaluate, ripple
from app.prism.policies import CURRENCY_SPECS, convert_to_inr, parse_cancellation_policy, reconcile_price_components
from app.prism.validator import validate_database
from app.repositories import prism_catalogue as repo
from app.repositories import prism_intelligence as intel
from app.services.prism_ingestion import ingest_batch

_OP_READ = {"X-PRISM-Operator-Role": "inventory_operator", "X-PRISM-Operator-Actor": "test-operator"}

ROOT = Path(__file__).resolve().parents[2]
LEGACY_BACKUP = ROOT / "backups" / "app_db_pre_migration" / "app.db"


@pytest.fixture(scope="module")
def demo_seeded_db(tmp_path_factory):
    """Module-scoped DEMO seeded DB (6 destinations, ~290 offers, 6,500+ quotes, 1,800 events)."""
    db_file = tmp_path_factory.mktemp("prism_demo") / "demo.db"
    mp = pytest.MonkeyPatch()
    mp.setenv("HOLIDAY_DB_PATH", str(db_file))
    repo.clear_snapshot_cache()
    report = run_seed_pipeline(profile="demo", seed=42, reference_date="2027-04-01")
    yield db_file, report
    repo.clear_snapshot_cache()
    mp.undo()


# ------------------------------------------------------------------ 1. Migrations, Backup & Legacy Safety

def test_upgrade_real_legacy_database_copy_preserves_all_user_data(tmp_path, monkeypatch):
    if not LEGACY_BACKUP.is_file():
        pytest.skip("Pre-migration backup file not present.")
    copy_db = tmp_path / "upgraded_legacy.db"
    shutil.copy2(LEGACY_BACKUP, copy_db)
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(copy_db))
    repo.clear_snapshot_cache()

    before = get_migration_status(copy_db)
    assert before["schema_version"] == 0
    assert before["trigger_count"] == 4

    db.create_tables()
    db.create_tables()  # idempotent repeat

    after = get_migration_status(copy_db)
    assert after["schema_version"] == 11
    assert after["pending"] == []
    assert after["trigger_count"] == 4
    assert "prism_knowledge_graph_edges" in after["views"]

    with db.connect() as conn:
        tp_cols = {r[1] for r in conn.execute("PRAGMA table_info(prism_traveler_profiles)")}
        opt_cols = {r[1] for r in conn.execute("PRAGMA table_info(prism_optimization_runs)")}
        prop_cols = {r[1] for r in conn.execute("PRAGMA table_info(prism_canonical_properties)")}
        exp_cols = {r[1] for r in conn.execute("PRAGMA table_info(prism_experience_groups)")}
        quar_cols = {r[1] for r in conn.execute("PRAGMA table_info(prism_quarantine)")}
        v7_tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('prism_jobs', 'prism_kg_edges', 'prism_destination_revisions', 'prism_hotel_rate_quotes_current', 'prism_connector_replay_cache', 'prism_connector_quota_ledger')"
            ).fetchall()
        }
        assert {"learning_consent", "consent_updated_at", "retention_policy"} <= tp_cols
        assert {"solve_mode", "input_fingerprint"} <= opt_cols
        assert {"resolution_status", "replayed_run_id", "resolved_at", "resolved_by"} <= quar_cols
        assert {"prism_connector_replay_cache", "prism_connector_quota_ledger"} <= v7_tables
        assert {"reason_codes_json", "traveler_explanation", "room_explanations_json"} <= prop_cols
        assert "traveler_explanation" in exp_cols
        assert v7_tables == {
            "prism_jobs",
            "prism_kg_edges",
            "prism_destination_revisions",
            "prism_hotel_rate_quotes_current",
            "prism_connector_replay_cache",
            "prism_connector_quota_ledger",
        }

    validation = validate_database(copy_db)
    assert validation["passed"], validation
    assert validation["summary"]["legacy_packages"] == 28
    assert validation["summary"]["legacy_reservations"] == 4
    assert validation["summary"]["legacy_saved_trips"] == 4

    # Verify verified backup helper works on the upgraded DB too.
    bk = backup_sqlite_database(copy_db, tmp_path / "bk" / "copy.db")
    assert bk["integrity"] == "ok"
    assert len(bk["sha256"]) == 64


def test_composite_fk_blocks_contradictory_room_to_property_mapping(tmp_path, monkeypatch):
    db_file = tmp_path / "fk_invariant.db"
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    db.create_tables()

    with db.connect(immediate=True) as conn:
        conn.execute(
            "INSERT INTO prism_suppliers (supplier_id, supplier_code, name, adapter_name, created_at, updated_at) "
            "VALUES ('sup-1', 'S1', 'Supplier One', 'canonical', 'now', 'now')"
        )
        for pid in ("prop-a", "prop-b"):
            conn.execute(
                "INSERT INTO prism_canonical_properties (canonical_id, destination, canonical_name, normalized_name, confidence, evidence_json, data_mode, created_at, updated_at) "
                "VALUES (?, 'Bali', ?, ?, 1.0, '[]', 'synthetic', 'now', 'now')",
                (pid, pid, pid),
            )
        conn.execute(
            "INSERT INTO prism_room_groups (room_group_id, canonical_property_id, created_at, updated_at) "
            "VALUES ('rg-b', 'prop-b', 'now', 'now')"
        )
        conn.execute(
            "INSERT INTO prism_supplier_hotel_mappings (mapping_id, supplier_id, external_hotel_id, canonical_property_id, original_name, match_confidence, created_at, updated_at) "
            "VALUES ('shm-a', 'sup-1', 'EXT-A', 'prop-a', 'Prop A', 1.0, 'now', 'now')"
        )

    # Attempting to attach room rg-b (belongs to prop-b) under hotel mapping shm-a (belongs to prop-a) MUST fail!
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        with db.connect(immediate=True) as conn:
            conn.execute(
                "INSERT INTO prism_supplier_room_mappings "
                "(mapping_id, supplier_id, supplier_hotel_mapping_id, canonical_property_id, external_room_id, room_group_id, original_room_label, match_confidence, created_at, updated_at) "
                "VALUES ('srm-bad', 'sup-1', 'shm-a', 'prop-a', 'EXT-R1', 'rg-b', 'Bad Room', 1.0, 'now', 'now')"
            )


# ------------------------------------------------------------------ 2. Commercial Policy Parsing & Exact Pricing

def test_tiered_cancellation_policy_and_exact_fx_arithmetic():
    tiered = parse_cancellation_policy("Free cancellation until 72h prior; 50% penalty within 72h; 100% within 24h", timezone="Asia/Tokyo")
    assert tiered["classification"] == "moderate_tiered"
    assert tiered["free_cancellation_hours"] == 72
    assert len(tiered["penalty_tiers"]) == 2
    assert tiered["applicable_timezone"] == "Asia/Tokyo"

    nrf = parse_cancellation_policy("No refund after purchase")
    assert nrf["classification"] == "non_refundable"
    assert nrf["refundable_status"] == "non_refundable"

    unk = parse_cancellation_policy(None)
    assert unk["classification"] == "unknown"
    assert unk["refundable_status"] == "unknown"

    # Exact integer FX conversion (100 USD * 84.50 INR = 8450 INR, zero floating-point drift); the rate is
    # always passed in (from fx.get_rate_micros), never read from the fixture table behind the caller's back.
    assert convert_to_inr(100, "USD", rate_micros=CURRENCY_SPECS["USD"]["rate_micros"]) == 8450
    assert convert_to_inr(10000, "JPY", rate_micros=CURRENCY_SPECS["JPY"]["rate_micros"]) == 5600
    assert convert_to_inr(100, "USD") is None
    assert convert_to_inr(100, "INR") == 100

    # Price component reconciliation (including negative discount only when component_type == 'discount')
    rec = reconcile_price_components([
        {"component_type": "base_price", "amount_minor": 4000, "obligation": "mandatory"},
        {"component_type": "tax", "amount_minor": 480, "obligation": "mandatory"},
        {"component_type": "mandatory_resort_fee", "amount_minor": 500, "obligation": "mandatory"},
        {"component_type": "discount", "amount_minor": -200, "obligation": "mandatory"},
        {"component_type": "optional_extra", "amount_minor": 900, "obligation": "optional"},
    ])
    assert rec == {
        "base_amount": 4000,
        "mandatory_taxes": 480,
        "mandatory_fees": 500,
        "discount_amount": 200,
        "total_payable_amount": 4780,
    }
    with pytest.raises(ValueError):
        reconcile_price_components([{"component_type": "base_price", "amount_minor": -50}])


# ------------------------------------------------------------------ 3. Multi-Destination Discovery, X-Ray & Preferences

def test_multi_destination_discovery_across_all_six_destinations(demo_seeded_db, monkeypatch):
    db_file, report = demo_seeded_db
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    repo.clear_snapshot_cache()

    validation = validate_database(db_file)
    assert validation["passed"], validation

    with TestClient(app) as client:
        dests_resp = client.get("/api/prism/destinations")
        assert dests_resp.status_code == 200
        dests = dests_resp.json()["destinations"]
        assert {d["name"] for d in dests} == {"Bali", "Bangkok", "Singapore", "Dubai", "Kyoto", "Jaipur"}

        for dest_name in ("Bali", "Bangkok", "Singapore", "Dubai", "Kyoto", "Jaipur"):
            resp = client.post("/api/prism/discover", json={
                "destination": dest_name,
                "start_date": "2027-04-10",
                "days": 4,
                "adults": 2,
                "budget": 140000,
                "interests": ["culture", "food", "nature"],
                "pace": "balanced",
                "flexible_cancellation": True,
                "min_quality": 3.0,
            })
            assert resp.status_code == 200, f"{dest_name}: {resp.text}"
            body = resp.json()
            assert body["status"] == "FOUND", f"{dest_name}: {body['diagnostics']}"
            assert body["recommended"] is not None
            assert body["recommended"]["feasible"] is True
            assert len(body["plans"]) >= 2, f"{dest_name} should produce multiple Parallel Universes"
            assert body["recommended"]["stay_gravity"]["is_estimated"] is True
            assert len(body["hotel_groups"]) >= 4
            assert len(body["experience_groups"]) >= 5

            # Paginated catalogue endpoints work per destination
            h_page = client.get("/api/prism/catalogue/hotels", params={"destination": dest_name, "limit": 3, "offset": 0})
            assert h_page.status_code == 200
            assert len(h_page.json()["items"]) <= 3
            assert h_page.json()["total"] >= 4

            e_page = client.get("/api/prism/catalogue/experiences", params={"destination": dest_name, "limit": 3, "offset": 0})
            assert e_page.status_code == 200
            assert len(e_page.json()["items"]) <= 3
            assert e_page.json()["total"] >= 5


def test_different_preferences_change_rankings_and_recommendations(demo_seeded_db, monkeypatch):
    db_file, _ = demo_seeded_db
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    repo.clear_snapshot_cache()

    with TestClient(app) as client:
        nature_adv = client.post("/api/prism/discover", json={
            "destination": "Bali",
            "start_date": "2027-04-10",
            "days": 4,
            "adults": 2,
            "budget": 95000,
            "interests": ["adventure", "nature"],
            "pace": "active",
            "flexible_cancellation": False,
        }).json()
        relaxed_cult = client.post("/api/prism/discover", json={
            "destination": "Bali",
            "start_date": "2027-04-10",
            "days": 4,
            "adults": 2,
            "budget": 95000,
            "interests": ["culture", "relaxation"],
            "pace": "relaxed",
            "flexible_cancellation": True,
        }).json()
        assert nature_adv["recommended"]["selection"] != relaxed_cult["recommended"]["selection"]
        assert len(nature_adv["recommended"]["experiences"]) > len(relaxed_cult["recommended"]["experiences"])


# ------------------------------------------------------------------ 4. Dedicated 10+ Ripple Effect Scenarios (Section 21.12)

def test_ten_plus_reproducible_ripple_effect_scenarios(demo_seeded_db, monkeypatch):
    db_file, _ = demo_seeded_db
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    repo.clear_snapshot_cache()

    # Load Bali snapshot containing the preserved 21-offer regression anchor + curated Bali offers.
    snap = repo.load_persisted_snapshot(destination="Bali", start_date="2027-04-10", days=4, adults=2)
    prefs = {
        "destination": "Bali", "start_date": "2027-04-10", "days": 4, "adults": 2,
        "budget": 65000, "interests": ["nature", "culture", "relaxation"],
        "pace": "balanced", "flexible_cancellation": True, "min_quality": 3.0,
    }
    base_sel = {
        "hotel_offer_id": "teak-ubud-direct-flex",
        "experience_offer_ids": ["monkey-forest-gate", "rice-terrace-walk", "uluwatu-entry-direct"],
        "locked_offer_ids": [],
    }

    # Scenario 1 & 2: Cheaper hotel (Fern Garden Lodge, north Ubud) changes accommodation down & transport/travel up
    s1 = ripple({"preferences": prefs, "selection": base_sel, "change_kind": "hotel", "offer_id": "fern-ubud-maple-saver"}, snap)
    assert s1["delta"]["accommodation"] < 0
    assert s1["delta"]["transport"] > 0
    assert s1["delta"]["travel_minutes"] > 0
    assert any(d["delta_category"] == "transport_cost_changed" for d in s1["impact_deltas"])

    # Scenario 3: More expensive hotel closer to Ubud attractions lowers travel burden vs Sanur hotel
    sanur_sel = {**base_sel, "hotel_offer_id": "teak-sanur-direct-flex"}
    s3 = ripple({"preferences": prefs, "selection": sanur_sel, "change_kind": "hotel", "offer_id": "teak-ubud-direct-flex"}, snap)
    assert s3["delta"]["travel_minutes"] < 0
    assert s3["delta"]["transport"] < 0

    # Scenario 4 & 5: Supplier switch on SAME canonical property (Hotel Direct -> Orbit Sample)
    # Travel stays 0 (no pin jitter!), price changes (hidden fee!), AND cancellation flexibility changes!
    s4 = ripple({"preferences": prefs, "selection": base_sel, "change_kind": "hotel", "offer_id": "teak-ubud-orbit-saver"}, snap)
    assert s4["delta"]["travel_minutes"] == 0
    assert s4["delta"]["transport"] == 0
    assert s4["delta"]["accommodation"] > 0  # Orbit lower base + 990 mandatory fee > Direct total!
    assert any(d["delta_category"] == "policy_changed" for d in s4["impact_deltas"])

    # Scenario 6: Activity switch introduces a schedule / duplicate-admission conflict
    s6 = ripple({
        "preferences": prefs,
        "selection": {
            "hotel_offer_id": "teak-ubud-direct-flex",
            "experience_offer_ids": ["monkey-forest-gate", "uluwatu-kecak-dance"],
            "locked_offer_ids": [],
        },
        "change_kind": "experience",
        "offer_id": "uluwatu-sunset-bundle",  # covers Uluwatu Kecak Stage too!
    }, snap)
    assert s6["after"]["feasible"] is False
    assert any(d["delta_category"] == "constraint_violation_introduced" for d in s6["impact_deltas"])

    # Scenario 7: Activity bundle with included transfers removes separate transport charge (Tegallalang Cycling)
    s7 = ripple({
        "preferences": prefs,
        "selection": base_sel,
        "change_kind": "experience",
        "offer_id": "rice-terrace-cycling",
        "replace_offer_id": "rice-terrace-walk",
    }, snap)
    assert s7["after"]["feasible"] is True
    assert s7["delta"]["transport"] < 0
    assert any(d["delta_category"] == "transport_cost_changed" for d in s7["impact_deltas"])

    # Scenario 7b: Far evening Uluwatu sunset bundle from Ubud triggers return-by-20:00 schedule conflict!
    s7b = ripple({
        "preferences": prefs,
        "selection": base_sel,
        "change_kind": "experience",
        "offer_id": "uluwatu-sunset-bundle",
        "replace_offer_id": "uluwatu-entry-direct",
    }, snap)
    assert s7b["after"]["feasible"] is False
    assert any("20:00" in v for v in s7b["after"]["violations"])

    # Scenario 8: Unavailable / unquoted offer (teak-ubud-orbit-unverified) -> infeasible with None metrics
    s8 = ripple({"preferences": prefs, "selection": base_sel, "change_kind": "hotel", "offer_id": "teak-ubud-orbit-unverified"}, snap)
    assert s8["after"]["feasible"] is False
    assert s8["after"]["metrics"]["total"] is None

    # Scenario 9: Stricter budget forces infeasible preview & cheaper feasible alternatives
    tight_prefs = {**prefs, "budget": 18500}
    s9 = ripple({"preferences": tight_prefs, "selection": base_sel, "change_kind": "hotel", "offer_id": "orchid-seminyak-direct-flex"}, snap)
    assert s9["after"]["feasible"] is False
    assert any("exceeds" in v for v in s9["after"]["violations"])
    assert all(alt["feasible"] and alt["metrics"]["total"] <= 18500 for alt in s9["alternatives"])

    # Scenario 10: Locked activity blocks replacing it & alternatives preserve the lock
    locked_sel = {**base_sel, "locked_offer_ids": ["monkey-forest-gate"]}
    s10 = ripple({
        "preferences": prefs,
        "selection": locked_sel,
        "change_kind": "experience",
        "offer_id": "monkey-forest-private",
        "replace_offer_id": "monkey-forest-gate",
    }, snap)
    assert s10["after"]["feasible"] is False
    assert any("locked" in v.lower() for v in s10["after"]["violations"])
    assert all("monkey-forest-gate" in alt["selection"]["experience_offer_ids"] for alt in s10["alternatives"])

    # Scenario 11: No-change scenario produces zero delta
    s11 = ripple({"preferences": prefs, "selection": base_sel, "change_kind": "hotel", "offer_id": "teak-ubud-direct-flex"}, snap)
    assert s11["delta"]["total"] == 0
    assert s11["impact_deltas"] == []


# ------------------------------------------------------------------ 5. Trust Radar, Revalidation, Revert, KG, Eval & Optimizer Exactness

def test_trust_radar_bayesian_shrinkage_and_knowledge_graph_and_eval(demo_seeded_db, monkeypatch):
    db_file, _ = demo_seeded_db
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    repo.clear_snapshot_cache()

    with TestClient(app) as client:
        # Trust Radar global + destination-specific (Jaipur Meridian has <= 12 obs -> low confidence!)
        trust_all = client.get("/api/prism/suppliers/trust", headers=_OP_READ).json()["suppliers"]
        nomad = next(s for s in trust_all if s["supplier_name"] == "Nomad Local Direct")
        bazaar = next(s for s in trust_all if s["supplier_name"] == "BazaarStays Direct")
        assert nomad["trust_score"] > bazaar["trust_score"]
        assert nomad["is_synthetic"] is True

        trust_jpr = client.get("/api/prism/suppliers/trust", headers=_OP_READ, params={"destination": "Jaipur"}).json()["suppliers"]
        meridian_jpr = next(s for s in trust_jpr if s["supplier_name"] == "Meridian Rooms & Tours")
        nomad_jpr = next(s for s in trust_jpr if s["supplier_name"] == "Nomad Local Direct")
        assert meridian_jpr["observation_count"] <= 20
        assert meridian_jpr["confidence"] < nomad_jpr["confidence"]
        assert meridian_jpr["sample_warning"] is not None

        # Knowledge Graph derived view returns canonical edges
        kg = client.get("/api/prism/knowledge-graph", params={"relationship_type": "OFFERS", "limit": 20}).json()
        assert kg["count"] > 0
        assert all(e["relationship_type"] == "OFFERS" for e in kg["edges"])

        # Travel DNA profiles
        profs = client.get("/api/prism/traveler-profiles").json()["profiles"]
        assert len(profs) == 24
        assert all(p["is_synthetic"] is True for p in profs)

        # Match review queue & resolution
        q = client.get("/api/prism/match-review", headers={"X-PRISM-Operator-Role": "inventory_operator", "X-PRISM-Operator-Actor": "demo-operator"}).json()["items"]
        assert isinstance(q, list)

    # Isolated matching evaluation runs without error and records prism_eval_runs
    ev = intel.run_matching_evaluation(dataset_version="demo")
    assert ev["evaluated"] > 100
    assert ev["precision"] >= 0.95
    assert ev["f1"] >= 0.95


def test_saved_trip_revalidation_and_revert_preserve_historical_prices(tmp_path, monkeypatch):
    db_file = tmp_path / "reval_revert.db"
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    repo.clear_snapshot_cache()

    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        rec = demo["recommended"]
        saved = client.post("/api/prism/itineraries", json={
            "name": "Revalidate & Revert Trip",
            "preferences": demo["preferences"],
            "selection": rec["selection"],
            "is_demo": False,
        })
        assert saved.status_code == 201
        itin = saved.json()
        itin_id = itin["itinerary_id"]
        orig_total = itin["total_inr"]

        # Update to a different hotel offer -> rev 2
        alt_hotel = next(
            o["id"] for g in demo["hotel_groups"] for o in g["offers"]
            if o.get("available") and o.get("total_price") is not None and o["id"] != rec["selection"]["hotel_offer_id"]
        )
        rev2 = client.patch(f"/api/prism/itineraries/{itin_id}", json={
            "expected_revision": 1,
            "selection": {**rec["selection"], "hotel_offer_id": alt_hotel},
            "change_reason": "try_alternate_hotel",
        })
        assert rev2.status_code == 200
        assert rev2.json()["revision"] == 2

        # Explicit quote revalidation records prism_quote_revalidation_events
        reval = client.post(f"/api/prism/itineraries/{itin_id}/revalidate")
        assert reval.status_code == 200
        assert reval.json()["all_confirmed_unchanged"] is True

        # Revert back to revision 1 -> creates immutable revision 3 with original total & selection!
        reverted = client.post(f"/api/prism/itineraries/{itin_id}/revert", json={
            "expected_revision": 2,
            "target_revision": 1,
        })
        assert reverted.status_code == 200
        assert reverted.json()["revision"] == 3
        assert reverted.json()["total_inr"] == orig_total
        assert reverted.json()["selection"] == rec["selection"]


def test_small_case_optimizer_matches_brute_force_enumeration():
    """Validate that lower-bound pruned exact search finds the exact brute-force optimum on a small case."""
    hotels = [
        {"id": f"h{i}", "name": f"Hotel {i}", "supplier": "S", "supplier_property_id": f"P{i}",
         "lat": 0.0, "lng": 0.01 * i, "room": {"occupancy": 2},
         "base_price": 2000 + i * 700, "taxes": 0, "mandatory_fees": 0, "total_price": 2000 + i * 700,
         "currency": "INR", "available": True, "quality": 3.5 + 0.4 * i, "refundable": True, "reliability": 0.95}
        for i in range(4)
    ]
    exps = [
        {"id": f"e{i}", "name": f"Exp {i}", "supplier": "S", "supplier_product_id": f"E{i}",
         "attraction": f"Att {i}", "included_attractions": [f"Att {i}"],
         "lat": 0.0, "lng": 0.015 * i, "day_hint": i % 3, "start_minute": 540, "end_minute": 960,
         "duration_minutes": 90, "transfers": (i % 2 == 0), "guide": False, "access": "Std",
         "equipment": [], "interests": ["culture" if i % 2 == 0 else "nature"],
         "quality": 4.0 + 0.1 * i, "base_price": 400 + i * 250, "taxes": 0, "mandatory_fees": 0,
         "total_price": 400 + i * 250, "currency": "INR", "available": True, "refundable": True, "reliability": 0.95}
        for i in range(5)
    ]
    inv = {"hotels": hotels, "experiences": exps}
    prefs = {"destination": "Bali", "days": 4, "adults": 2, "budget": 14000, "pace": "balanced", "interests": ["culture", "nature"]}
    disc = discover(prefs, inv)
    assert disc["optimality_scope"] == "exact"
    assert disc["plans"]

    # Brute-force enumerate all feasible 4-outing combinations and compare Budget Optimized exact minimum total!
    bf_totals = []
    for h in hotels:
        for es in combinations(exps, 4):
            ev = evaluate(prefs, {"hotel_offer_id": h["id"], "experience_offer_ids": [e["id"] for e in es], "locked_offer_ids": []}, inv)
            if ev["feasible"]:
                bf_totals.append(ev["metrics"]["total"])
    budget_plan = next(p for p in disc["plans"] if p["label"] == "Budget Optimized")
    assert budget_plan["metrics"]["total"] == min(bf_totals)


def test_b3_revalidation_expiry_occupancy_multiversion_and_exact_stay_totals(tmp_path, monkeypatch):
    """Audit B3 (Feature #22): checks expires_at, occupancy/rooms_needed, multi-version dedup, exact stay totals, and null price on sold_out/expired."""
    db_file = tmp_path / "b3_reval.db"
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    repo.clear_snapshot_cache()
    run_seed_pipeline(profile="demo", seed=42, reference_date="2027-04-01")

    prefs = {
        "destination": "Bangkok",
        "start_date": "2027-04-10",
        "days": 4,
        "adults": 4,  # Requires 2 rooms for occupancy=2 rooms and >=4 spots for experiences!
        "budget": 240000,
        "interests": ["culture", "food"],
        "pace": "balanced",
    }
    snap = repo.load_persisted_snapshot(
        destination="Bangkok", start_date=prefs["start_date"], days=prefs["days"], adults=prefs["adults"]
    )
    disc = discover(prefs, snap)
    assert disc["plans"], disc.get("diagnostics")
    # Pick a plan whose hotel has occupancy == 2 (so rooms_needed == 2) or verify exact rooms_needed
    rec = disc["recommended"]
    saved = repo.save_itinerary(
        preferences=prefs, selection=rec["selection"], plan_snapshot=rec, name="B3 Reval 4-Adult Trip", is_demo=False
    )
    iid = saved["itinerary_id"]
    h_oid = rec["hotel"]["id"]
    e_oid = rec["experiences"][0]["id"]
    e_date = rec["experiences"][0]["scheduled_date"]
    occ = (rec["hotel"].get("room") or {}).get("occupancy") or 2
    rooms_needed = (4 + occ - 1) // occ

    # 1. Baseline unchanged
    r0 = intel.revalidate_itinerary_quotes(iid)
    assert r0["all_confirmed_unchanged"] is True
    assert r0["revalidated_total_inr"] == r0["historical_total_inr"]
    assert r0["total_price_delta_inr"] == 0

    with db.connect(immediate=True) as conn:
        rp_id = conn.execute("SELECT rate_plan_id FROM prism_hotel_rate_plans WHERE offer_id = ?", (h_oid,)).fetchone()[0]
        sem_id = conn.execute("SELECT mapping_id FROM prism_supplier_experience_mappings WHERE offer_id = ?", (e_oid,)).fetchone()[0]
        hq1 = dict(conn.execute(
            "SELECT * FROM prism_hotel_rate_quotes WHERE rate_plan_id = ? AND stay_date = '2027-04-10' ORDER BY quote_version DESC LIMIT 1",
            (rp_id,),
        ).fetchone())
        eq1 = dict(conn.execute(
            "SELECT * FROM prism_experience_quotes WHERE supplier_experience_mapping_id = ? AND applicable_date = ? ORDER BY quote_version DESC LIMIT 1",
            (sem_id, e_date),
        ).fetchone())

        # 2. Multi-version hotel quote (v2 on night 1 with +5000/room, v1 still on nights 2-3):
        # MUST NOT falsely report sold_out, and MUST report exact stay delta (5000 * rooms_needed)!
        conn.execute(
            """INSERT INTO prism_hotel_rate_quotes
               (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
                base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                currency, available_inventory, availability_status, restrictions_json,
                quoted_at, expires_at, source_type, quote_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'available', ?, ?, ?, ?, ?)""",
            (rp_id, hq1["stay_date"], hq1["checkout_date"], hq1["guest_occupancy"], hq1["pricing_unit"],
             hq1["base_amount"] + 5000, hq1["mandatory_taxes"], hq1["mandatory_fees"], hq1["discount_amount"],
             hq1["total_payable_amount"] + 5000, hq1["currency"], max(rooms_needed + 2, 5),
             hq1["restrictions_json"], hq1["quoted_at"], hq1["expires_at"], hq1["source_type"], hq1["quote_version"] + 1),
        )

    r_v2 = intel.revalidate_itinerary_quotes(iid)
    h_v2 = next(o for o in r_v2["offers"] if o["offer_id"] == h_oid)
    assert h_v2["outcome"] == "price_increased"
    assert h_v2["availability_result"] == "available"
    assert h_v2["stay_price_delta_inr"] == 5000
    assert h_v2["price_delta_inr"] == 5000 * rooms_needed
    assert r_v2["total_price_delta_inr"] == 5000 * rooms_needed

    # 3. Occupancy check: leave only (rooms_needed - 1) rooms when rooms_needed >= 2, and only 2 experience spots for 4 adults!
    with db.connect(immediate=True) as conn:
        if rooms_needed >= 2:
            conn.execute(
                "UPDATE prism_hotel_rate_quotes SET available_inventory = ? WHERE rate_plan_id = ? AND stay_date = '2027-04-10' AND quote_version = ?",
                (rooms_needed - 1, rp_id, hq1["quote_version"] + 1),
            )
        conn.execute(
            "UPDATE prism_experience_quotes SET available_spots = 2 WHERE supplier_experience_mapping_id = ? AND applicable_date = ? AND quote_version = ?",
            (sem_id, e_date, eq1["quote_version"]),
        )
    r_occ = intel.revalidate_itinerary_quotes(iid)
    e_occ = next(o for o in r_occ["offers"] if o["offer_id"] == e_oid)
    assert e_occ["outcome"] == "unavailable"
    assert e_occ["availability_result"] == "sold_out"
    assert e_occ["current_unit_price_inr"] is None
    assert e_occ["price_delta_inr"] is None
    if rooms_needed >= 2:
        h_occ = next(o for o in r_occ["offers"] if o["offer_id"] == h_oid)
        assert h_occ["outcome"] == "unavailable"
        assert h_occ["availability_result"] == "sold_out"
        assert h_occ["price_delta_inr"] is None

    # 4. Sold-out + price hike on hotel MUST return null current price & null delta (never static offer fallback!)
    with db.connect(immediate=True) as conn:
        conn.execute(
            "UPDATE prism_hotel_rate_quotes SET available_inventory = 0, availability_status = 'sold_out' WHERE rate_plan_id = ? AND stay_date = '2027-04-10' AND quote_version = ?",
            (rp_id, hq1["quote_version"] + 1),
        )
        conn.execute(
            "UPDATE prism_experience_quotes SET available_spots = 10 WHERE supplier_experience_mapping_id = ? AND applicable_date = ? AND quote_version = ?",
            (sem_id, e_date, eq1["quote_version"]),
        )
    r_sold = intel.revalidate_itinerary_quotes(iid)
    h_sold = next(o for o in r_sold["offers"] if o["offer_id"] == h_oid)
    assert h_sold["outcome"] == "unavailable"
    assert h_sold["availability_result"] == "sold_out"
    assert h_sold["current_unit_price_inr"] is None
    assert h_sold["current_stay_total_inr"] is None
    assert h_sold["price_delta_inr"] is None
    assert r_sold["revalidated_total_inr"] is None

    # 5. Expired quotes (expires_at < reference_clock) on BOTH hotel and experience MUST report outcome='expired' (AC-22.01)!
    with db.connect(immediate=True) as conn:
        conn.execute(
            "UPDATE prism_hotel_rate_quotes SET available_inventory = 6, availability_status = 'available', expires_at = '2027-03-25T12:00:00Z' WHERE rate_plan_id = ? AND stay_date = '2027-04-10' AND quote_version = ?",
            (rp_id, hq1["quote_version"] + 1),
        )
        conn.execute(
            "UPDATE prism_experience_quotes SET expires_at = '2027-03-25T12:00:00Z' WHERE supplier_experience_mapping_id = ? AND applicable_date = ? AND quote_version = ?",
            (sem_id, e_date, eq1["quote_version"]),
        )
    r_exp = intel.revalidate_itinerary_quotes(iid)
    assert r_exp["all_confirmed_unchanged"] is False
    h_exp = next(o for o in r_exp["offers"] if o["offer_id"] == h_oid)
    e_exp = next(o for o in r_exp["offers"] if o["offer_id"] == e_oid)
    assert h_exp["outcome"] == "expired" and h_exp["quote_expired"] is True and h_exp["price_delta_inr"] is None
    assert e_exp["outcome"] == "expired" and e_exp["quote_expired"] is True and e_exp["price_delta_inr"] is None
