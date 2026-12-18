"""Comprehensive tests for Feature #12 (Travel DNA) and Feature #23 (What-If Simulator).

Covers AC-12.01, AC-12.02, AC-12.03, AC-23.01, AC-23.02, AC-23.03, and FR-23.04 against
the real SQLite-persisted PRISM catalogue, planner, routes, and transaction locks.
"""

from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.repositories import prism_catalogue as repo


DEMO_OP_HEADERS = {
    "X-PRISM-Operator-Role": "inventory_operator",
    "X-PRISM-Operator-Actor": "test-operator",
}


# ------------------------------------------------------------------ Feature #12: Travel DNA

def test_travel_dna_neutral_defaults_and_score_transparency():
    """Unanswered soft preferences stay transparent neutral defaults; score is clearly explained out of 100."""
    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        summary = demo["travel_dna_summary"]
        assert summary["active"] is False
        assert summary["weights_total"] == 100.0
        assert "not a satisfaction probability" in summary["score_meaning"].lower()
        for dim in summary["dimensions"]:
            assert dim["raw_value"] is None
            assert dim["effective_value"] == 0.5
            assert dim["is_neutral_default"] is True
            assert dim["provenance"] == "neutral_default"
        rec_dna = demo["recommended"]["travel_dna_summary"]
        assert abs(sum(c["max_points"] for c in rec_dna["contributions"]) - 100.0) < 0.05


def test_ac_12_01_soft_travel_dna_changes_scores_and_weights():
    """AC-12.01: Adjusting pace, walking/crowd tolerance, convenience priority, or interest weights changes scores & rankings."""
    with TestClient(app) as client:
        low_walk_relaxed = client.post("/api/prism/discover", json={
            "destination": "Bali",
            "start_date": "2027-04-10",
            "days": 4,
            "adults": 2,
            "budget": 75000,
            "interests": ["nature", "culture", "adventure"],
            "pace": "relaxed",
            "travel_dna": {
                "walking_tolerance": 0.15,
                "crowd_tolerance": 0.15,
                "convenience_priority": 0.9,
                "budget_flexibility": 0.7,
                "interest_weights": {"culture": 1.0, "nature": 0.2, "adventure": 0.1},
                "provenance": {"walking_tolerance": "explicit", "crowd_tolerance": "explicit"},
            },
        })
        assert low_walk_relaxed.status_code == 200, low_walk_relaxed.text
        low_data = low_walk_relaxed.json()
        assert low_data["status"] == "FOUND"
        assert low_data["travel_dna_summary"]["active"] is True
        assert low_data["travel_dna_summary"]["weights_total"] == 100.0
        assert "mobility_crowd" in low_data["recommended"]["score_breakdown"]
        walk_dim = next(d for d in low_data["travel_dna_summary"]["dimensions"] if d["key"] == "walking_tolerance")
        assert walk_dim["raw_value"] == 0.15
        assert walk_dim["is_neutral_default"] is False
        assert walk_dim["provenance"] == "explicit"

        high_walk_active = client.post("/api/prism/discover", json={
            "destination": "Bali",
            "start_date": "2027-04-10",
            "days": 4,
            "adults": 2,
            "budget": 75000,
            "interests": ["nature", "culture", "adventure"],
            "pace": "active",
            "travel_dna": {
                "walking_tolerance": 0.95,
                "crowd_tolerance": 0.9,
                "convenience_priority": 0.15,
                "budget_flexibility": 0.15,
                "interest_weights": {"adventure": 1.0, "nature": 0.9, "culture": 0.1},
            },
        })
        assert high_walk_active.status_code == 200, high_walk_active.text
        high_data = high_walk_active.json()
        assert high_data["status"] == "FOUND"
        assert high_data["travel_dna_summary"]["weights_total"] == 100.0
        # Convenience-priority weight on pace must be strictly higher for the convenience-first profile
        assert low_data["travel_dna_summary"]["weights"]["pace"] > high_data["travel_dna_summary"]["weights"]["pace"]
        # Budget-sensitive profile puts more weight on budget
        assert high_data["travel_dna_summary"]["weights"]["budget"] > low_data["travel_dna_summary"]["weights"]["budget"]
        # Recommendations genuinely diverge across profiles
        assert low_data["recommended"]["selection"] != high_data["recommended"]["selection"]


def test_ac_12_02_hard_constraints_never_overridden_by_fit():
    """AC-12.02: Hard refundable, wheelchair-accessible, walking-distance, and daily-transit constraints are strictly enforced."""
    with TestClient(app) as client:
        # 1. Seed fixture catalogue, then verify fail-closed behavior when wheelchair/walking data is unknown
        demo = client.get("/api/prism/demo").json()
        unknown_wc = client.post("/api/prism/discover", json={
            "destination": "Bali",
            "start_date": "2027-04-10",
            "days": 4,
            "adults": 2,
            "budget": 95000,
            "travel_dna": {
                "hard_constraints": {"wheelchair_accessible_only": True},
            },
        }).json()
        # Unknown accessibility must fail closed (never coerced to accessible=True)
        assert unknown_wc["status"] == "INFEASIBLE"
        assert unknown_wc["plans"] == []

        # 2. Populate realistic prism_activity_requirements for canonical experience groups in the isolated test DB
        exp_groups = [g["id"] for g in demo["experience_groups"]]
        assert len(exp_groups) >= 3
        with connect(immediate=True) as conn:
            for idx, gid in enumerate(exp_groups):
                conn.execute(
                    """INSERT INTO prism_activity_requirements
                       (experience_group_id, physical_intensity, walking_distance_m,
                        stair_requirement, wheelchair_accessible, outdoor_exposure, minimum_age)
                       VALUES (?, ?, ?, ?, ?, 'full_outdoor', 0)""",
                    (
                        gid,
                        "low" if idx < 2 else "high",
                        600 if idx < 2 else 3800,
                        "none" if idx < 2 else "steep",
                        1 if idx < 2 else 0,
                    ),
                )
            conn.execute(
                "UPDATE prism_catalogue_meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'catalogue_revision'"
            )
        repo.clear_snapshot_cache()

        # 3. Hard require_refundable + wheelchair_accessible_only + max_walking_distance_m + max_daily_travel_minutes
        res = client.post("/api/prism/discover", json={
            "destination": "Bali",
            "start_date": "2027-04-10",
            "days": 4,
            "adults": 2,
            "budget": 95000,
            "interests": ["nature", "culture", "relaxation"],
            "pace": "relaxed",
            "travel_dna": {
                "hard_constraints": {
                    "require_refundable": True,
                    "wheelchair_accessible_only": True,
                    "max_walking_distance_m": 1500,
                    "max_daily_travel_minutes": 180,
                },
            },
        })
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["travel_dna_summary"]["active"] is True
        assert len(data["travel_dna_summary"]["hard_constraints_active"]) == 4

        # Every eligible hotel in ranked_groups must have refundable is True
        for group in data["hotel_groups"]:
            for offer in group["offers"]:
                if offer["eligible"]:
                    assert offer["refundable"] is True
                elif offer.get("refundable") is not True:
                    assert any("refundable" in line.lower() for line in offer["explanations"])

        # Every eligible experience in ranked_groups must pass ALL 3 offer-level hard constraints
        for group in data["experience_groups"]:
            for offer in group["offers"]:
                if offer["eligible"]:
                    assert offer["refundable"] is True
                    req = offer.get("activity_requirements") or {}
                    assert req.get("wheelchair_accessible") is True
                    assert req.get("walking_distance_m") is not None
                    assert req["walking_distance_m"] <= 1500

        # Every feasible returned plan must honor every hard constraint (including daily travel cap)
        assert data["plans"], "Expected feasible Bali plans from confirmed wheelchair/short-walk refundable groups"
        for plan in data["plans"]:
            assert plan["hotel"]["refundable"] is True
            for exp in plan["experiences"]:
                assert exp["refundable"] is True
                req = exp.get("activity_requirements") or {}
                assert req.get("wheelchair_accessible") is True
                assert req["walking_distance_m"] <= 1500
            for day in plan["schedule"]:
                day_travel = sum(ev["travel_minutes"] for ev in day["events"])
                assert day_travel <= 180

        # 4. Impossibly tight walking cap (100m) must NEVER be overridden by high fit score
        impossible = client.post("/api/prism/discover", json={
            "destination": "Bali",
            "start_date": "2027-04-10",
            "days": 4,
            "adults": 2,
            "budget": 150000,
            "travel_dna": {
                "walking_tolerance": 1.0,
                "hard_constraints": {"max_walking_distance_m": 100},
            },
        })
        assert impossible.status_code == 200
        assert impossible.json()["status"] == "INFEASIBLE"
        assert impossible.json()["plans"] == []


def test_ac_12_03_profile_persistence_patch_reset_and_demo_isolation(monkeypatch):
    """AC-12.03: Create/update/reset Travel DNA profiles cleanly; reset removes overrides and restores neutral defaults."""
    monkeypatch.setenv("PRISM_ALLOW_DEMO_RESET", "true")
    with TestClient(app) as client:
        created = client.post("/api/prism/traveler-profiles", json={
            "profile_name": "Quiet Culture Traveler",
            "travel_pace": "relaxed",
            "budget_min_inr": 25000,
            "budget_max_inr": 75000,
            "walking_tolerance": 0.2,
            "crowd_tolerance": 0.15,
            "convenience_priority": 0.85,
            "interest_weights": {"culture": 1.0, "relaxation": 0.8},
            "hard_constraints": {"require_refundable": True},
            "provenance": {"walking_tolerance": "explicit", "crowd_tolerance": "inferred"},
            "retention_policy": "profile_retained",
        })
        assert created.status_code == 201, created.text
        prof = created.json()
        pid = prof["profile_id"]
        assert prof["is_synthetic"] is False
        assert prof["profile_version"] == 1
        assert prof["walking_tolerance"] == 0.2
        assert prof["provenance"]["crowd_tolerance"] == "inferred"
        assert prof["budget_flexibility"] is None
        assert prof["provenance"]["budget_flexibility"] == "neutral_default"
        assert prof["hard_constraints"]["require_refundable"] is True

        # Score using the saved Travel DNA profile
        baseline_demo = client.get("/api/prism/demo").json()
        with_dna = client.post("/api/prism/discover", json={
            **baseline_demo["preferences"],
            "travel_dna": prof["travel_dna"],
        }).json()
        assert with_dna["travel_dna_summary"]["active"] is True
        assert with_dna["recommended"] is not None
        assert with_dna["recommended"]["metrics"]["fit_score"] != baseline_demo["recommended"]["metrics"]["fit_score"]

        # Patch explicit override
        patched = client.patch(f"/api/prism/traveler-profiles/{pid}", json={
            "crowd_tolerance": 0.8,
            "reason": "traveler_corrected_inferred_crowd",
        })
        assert patched.status_code == 200, patched.text
        p_after = patched.json()
        assert p_after["profile_version"] == 2
        assert p_after["crowd_tolerance"] == 0.8
        assert p_after["provenance"]["crowd_tolerance"] == "explicit"

        # Reset all overrides back to transparent neutral defaults (AC-12.03)
        reset_res = client.post(f"/api/prism/traveler-profiles/{pid}/reset", json={})
        assert reset_res.status_code == 200, reset_res.text
        p_reset = reset_res.json()
        assert p_reset["profile_version"] == 3
        for soft_key in ("walking_tolerance", "crowd_tolerance", "convenience_priority", "budget_flexibility", "comfort_preference", "cancellation_importance"):
            assert p_reset[soft_key] is None
            assert p_reset["provenance"][soft_key] == "neutral_default"
        assert p_reset["interest_weights"] == {}
        assert p_reset["hard_constraints"]["require_refundable"] is False
        assert p_reset["hard_constraints"]["max_walking_distance_m"] is None

        # Re-evaluating with the reset Travel DNA recalculates to neutral-default scores
        after_reset = client.post("/api/prism/discover", json={
            **baseline_demo["preferences"],
            "travel_dna": p_reset["travel_dna"],
        }).json()
        assert after_reset["recommended"]["metrics"]["fit_score"] == baseline_demo["recommended"]["metrics"]["fit_score"]
        assert after_reset["recommended"]["score_breakdown"] == baseline_demo["recommended"]["score_breakdown"]

        # Custom user profile (is_synthetic=0) survives demo reset!
        demo_reset = client.post("/api/prism/demo/reset", headers=DEMO_OP_HEADERS)
        assert demo_reset.status_code == 200, demo_reset.text
        still_there = client.get(f"/api/prism/traveler-profiles/{pid}")
        assert still_there.status_code == 200
        assert still_there.json()["profile_name"] == "Quiet Culture Traveler"


# ------------------------------------------------------------------ Feature #23: What-If Simulator

def test_ac_23_01_simulation_and_discard_leaves_baseline_unchanged():
    """AC-23.01: Running What-If simulations without applying leaves baseline & saved itinerary 100% untouched."""
    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        base_prefs = demo["preferences"]
        base_plan = demo["recommended"]

        saved = client.post("/api/prism/itineraries", json={
            "name": "Immutable Baseline Trip",
            "preferences": base_prefs,
            "selection": base_plan["selection"],
            "is_demo": False,
        })
        assert saved.status_code == 201, saved.text
        saved_before = saved.json()
        itin_id = saved_before["itinerary_id"]

        # Simulate drastic multi-axis hypothetical changes
        sim = client.post("/api/prism/what-if", json={
            "baseline_preferences": base_prefs,
            "baseline_selection": base_plan["selection"],
            "baseline_itinerary_id": itin_id,
            "baseline_revision": saved_before["revision"],
            "overrides": {
                "destination": "Kyoto",
                "days": 5,
                "adults": 3,
                "budget": 135000,
                "pace": "relaxed",
                "travel_dna": {
                    "walking_tolerance": 0.3,
                    "hard_constraints": {"require_refundable": True},
                },
            },
        })
        assert sim.status_code == 200, sim.text
        body = sim.json()
        assert body["mode"] == "hypothetical"
        assert body["mutated_baseline"] is False
        assert body["quote_context_invalidated"] is True
        assert body["baseline_stale"] is False
        assert body["scenario"]["preferences"]["destination"] == "Kyoto"
        assert body["scenario"]["preferences"]["adults"] == 3
        assert body["baseline"]["preferences"] == base_prefs

        # Discard (do NOT call apply) -> saved itinerary must be byte-identical!
        saved_after = client.get(f"/api/prism/itineraries/{itin_id}").json()
        assert saved_after["revision"] == saved_before["revision"]
        assert saved_after["total_inr"] == saved_before["total_inr"]
        assert saved_after["preferences"] == saved_before["preferences"]
        assert saved_after["selection"] == saved_before["selection"]


def test_ac_23_02_group_size_change_reevaluates_occupancy_and_per_person_costs():
    """AC-23.02: Increasing adults 2 -> 4 invalidates prior quotes and re-evaluates room occupancy & per-person costs."""
    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        base_prefs = demo["preferences"]
        base_plan = demo["recommended"]
        assert base_prefs["adults"] == 2

        sim = client.post("/api/prism/what-if", json={
            "baseline_preferences": base_prefs,
            "baseline_selection": base_plan["selection"],
            "overrides": {
                "adults": 4,
                "budget": 140000,
            },
        })
        assert sim.status_code == 200, sim.text
        body = sim.json()
        assert body["status"] == "FOUND"
        assert body["quote_context_invalidated"] is True
        assert "adults" in body["changed_dimensions"]

        occ = body["comparison"]["occupancy"]
        assert occ["adults_before"] == 2
        assert occ["adults_after"] == 4
        assert occ["rooms_before"] == 1
        rec_occ = body["scenario"]["recommended"]["hotel"]["room"]["occupancy"]
        assert occ["rooms_after"] * rec_occ >= 4

        # Locking a 2-occupancy hotel forces room count 1 -> 2 and doubles accommodation cost!
        two_occ_hotel = next(
            o for g in demo["hotel_groups"] for o in g["offers"]
            if o["available"] and (o.get("room") or {}).get("occupancy") == 2 and o.get("total_price") is not None
        )
        locked_sim = client.post("/api/prism/what-if", json={
            "baseline_preferences": base_prefs,
            "baseline_selection": {
                "hotel_offer_id": two_occ_hotel["id"],
                "experience_offer_ids": base_plan["selection"]["experience_offer_ids"],
                "locked_offer_ids": [two_occ_hotel["id"]],
            },
            "overrides": {
                "adults": 4,
                "budget": 140000,
                "keep_locks": True,
            },
        })
        assert locked_sim.status_code == 200, locked_sim.text
        locked_body = locked_sim.json()
        assert locked_body["status"] == "FOUND"
        assert locked_body["comparison"]["occupancy"]["rooms_before"] == 1
        assert locked_body["comparison"]["occupancy"]["rooms_after"] == 2
        assert locked_body["scenario"]["recommended"]["metrics"]["accommodation"] == (
            2 * locked_body["baseline"]["plan"]["metrics"]["accommodation"]
        )

        # Accommodation & activity totals genuinely increase for 4 adults
        deltas = body["comparison"]["metric_deltas"]
        assert deltas["total"] > 0
        assert deltas["activities"] > 0
        assert body["comparison"]["per_adult_total"]["after"] is not None
        assert body["comparison"]["impact_deltas"]

        # Also verify tight budget with 4 adults yields clear infeasibility + budget relaxation suggestion (FR-23.04)
        tight = client.post("/api/prism/what-if", json={
            "baseline_preferences": base_prefs,
            "baseline_selection": base_plan["selection"],
            "overrides": {
                "adults": 4,
                "budget": 15000,
            },
        })
        assert tight.status_code == 200, tight.text
        tight_body = tight.json()
        assert tight_body["status"] == "INFEASIBLE"
        assert tight_body["can_apply"] is False
        assert tight_body["baseline_carried_over"]["feasible"] is False
        budget_relax = next((r for r in tight_body["relaxations"] if r["dimension"] == "budget"), None)
        assert budget_relax is not None
        assert budget_relax["suggested_override"]["budget"] > 15000


def test_ac_23_03_stale_revision_and_unavailable_quote_block_apply():
    """AC-23.03: Stale baseline revision (409) or unavailable/out-of-range quote (422) blocks apply until refreshed."""
    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        base_prefs = demo["preferences"]
        base_plan = demo["recommended"]

        # 1. Save itinerary at revision #1
        created = client.post("/api/prism/itineraries", json={
            "name": "What-If Commit Guard Trip",
            "preferences": base_prefs,
            "selection": base_plan["selection"],
            "is_demo": False,
        }).json()
        itin_id = created["itinerary_id"]
        assert created["revision"] == 1

        # 2. Simulate a feasible What-If from revision #1 (e.g., 3 adults with updated budget)
        sim_v1 = client.post("/api/prism/what-if", json={
            "baseline_preferences": base_prefs,
            "baseline_selection": base_plan["selection"],
            "baseline_itinerary_id": itin_id,
            "baseline_revision": 1,
            "overrides": {"adults": 3, "budget": 120000, "pace": "relaxed"},
        }).json()
        assert sim_v1["status"] == "FOUND"
        assert sim_v1["can_apply"] is True

        # 3. Advance saved itinerary independently to revision #2
        other_plan = next(p for p in demo["plans"] if p["selection"] != base_plan["selection"])
        patched = client.patch(f"/api/prism/itineraries/{itin_id}", json={
            "expected_revision": 1,
            "preferences": base_prefs,
            "selection": other_plan["selection"],
            "change_reason": "concurrent_edit",
        })
        assert patched.status_code == 200
        assert patched.json()["revision"] == 2

        # 4. Re-simulating with stale baseline_revision=1 flags baseline_stale=True and blocks apply
        stale_sim = client.post("/api/prism/what-if", json={
            "baseline_preferences": base_prefs,
            "baseline_selection": base_plan["selection"],
            "baseline_itinerary_id": itin_id,
            "baseline_revision": 1,
            "overrides": {"adults": 3, "budget": 120000},
        }).json()
        assert stale_sim["baseline_stale"] is True
        assert stale_sim["current_saved_revision"] == 2
        assert stale_sim["can_apply"] is False
        assert "revision #2" in stale_sim["apply_blocked_reason"].lower()

        # 5. Attempting POST /what-if/apply with stale expected_revision=1 returns 409 Conflict!
        stale_apply = client.post("/api/prism/what-if/apply", json={
            "scenario_preferences": sim_v1["scenario"]["preferences"],
            "scenario_selection": sim_v1["scenario"]["recommended"]["selection"],
            "baseline_itinerary_id": itin_id,
            "expected_revision": 1,
            "scenario_fingerprint": sim_v1["scenario_fingerprint"],
        })
        assert stale_apply.status_code == 409, stale_apply.text
        assert stale_apply.json()["current_revision"] == 2

        # 6. Simulate a live hotel sellout between simulation and apply -> POST /what-if/apply returns 422!
        sold_out_hotel_id = sim_v1["scenario"]["recommended"]["selection"]["hotel_offer_id"]
        with connect(immediate=True) as conn:
            orig_row = conn.execute(
                "SELECT available, normalized_json FROM prism_offers WHERE offer_id = ?",
                (sold_out_hotel_id,),
            ).fetchone()
            import json as _json
            sold_norm = {**_json.loads(orig_row["normalized_json"]), "available": False}
            conn.execute(
                "UPDATE prism_offers SET available = 0, normalized_json = ? WHERE offer_id = ?",
                (_json.dumps(sold_norm), sold_out_hotel_id),
            )
            conn.execute(
                "UPDATE prism_catalogue_meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'catalogue_revision'"
            )
        repo.clear_snapshot_cache()

        unavailable_apply = client.post("/api/prism/what-if/apply", json={
            "scenario_preferences": sim_v1["scenario"]["preferences"],
            "scenario_selection": sim_v1["scenario"]["recommended"]["selection"],
            "baseline_itinerary_id": itin_id,
            "expected_revision": 2,
        })
        assert unavailable_apply.status_code == 422, unavailable_apply.text
        assert any("unavailable" in v.lower() for v in unavailable_apply.json()["violations"])
        # Saved itinerary still untouched at revision #2
        assert client.get(f"/api/prism/itineraries/{itin_id}").json()["revision"] == 2

        # Restore hotel availability so valid apply can succeed
        with connect(immediate=True) as conn:
            conn.execute(
                "UPDATE prism_offers SET available = ?, normalized_json = ? WHERE offer_id = ?",
                (orig_row["available"], orig_row["normalized_json"], sold_out_hotel_id),
            )
            conn.execute(
                "UPDATE prism_catalogue_meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'catalogue_revision'"
            )
        repo.clear_snapshot_cache()

        # 7. Valid apply with fresh expected_revision=2 commits atomically to revision #3!
        ok_apply = client.post("/api/prism/what-if/apply", json={
            "scenario_preferences": sim_v1["scenario"]["preferences"],
            "scenario_selection": sim_v1["scenario"]["recommended"]["selection"],
            "baseline_itinerary_id": itin_id,
            "expected_revision": 2,
            "scenario_fingerprint": sim_v1["scenario_fingerprint"],
            "change_reason": "what_if_3_adults",
        })
        assert ok_apply.status_code == 200, ok_apply.text
        applied = ok_apply.json()
        assert applied["applied"] is True
        assert applied["quote_revalidated"] is True
        assert applied["saved_itinerary"]["revision"] == 3
        assert applied["saved_itinerary"]["preferences"]["adults"] == 3
        assert applied["plan"]["feasible"] is True


def test_fr_23_04_infeasible_locks_and_hard_constraint_relaxation_hints():
    """FR-23.04: Locked conflicts and strict hard constraints explain infeasibility and suggest relaxations without mutating constraints."""
    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        base_prefs = demo["preferences"]
        base_plan = demo["recommended"]

        # Pick a non-refundable hotel to lock, then toggle hard require_refundable -> locks conflict!
        nonref_hotel = next(
            o for g in demo["hotel_groups"] for o in g["offers"]
            if o["available"] and o.get("refundable") is False and o.get("total_price") is not None
        )
        locked_sel = {
            "hotel_offer_id": nonref_hotel["id"],
            "experience_offer_ids": base_plan["selection"]["experience_offer_ids"],
            "locked_offer_ids": [nonref_hotel["id"]],
        }
        lock_conflict = client.post("/api/prism/what-if", json={
            "baseline_preferences": base_prefs,
            "baseline_selection": locked_sel,
            "overrides": {
                "travel_dna": {
                    "hard_constraints": {"require_refundable": True},
                },
            },
        })
        assert lock_conflict.status_code == 200, lock_conflict.text
        lc = lock_conflict.json()
        assert lc["status"] == "INFEASIBLE"
        assert lc["comparison"]["affected_decisions"]["locks_blocking"] is True
        assert any(r["dimension"] == "locks" for r in lc["relaxations"])
        assert any(r["dimension"] == "hard_constraints.require_refundable" for r in lc["relaxations"])
        # User's hard constraint is NOT mutated automatically
        assert lc["scenario"]["preferences"]["travel_dna"]["hard_constraints"]["require_refundable"] is True

        # Hard walking limit impossible -> suggests relaxing max_walking_distance_m without mutating scenario prefs
        walk_block = client.post("/api/prism/what-if", json={
            "baseline_preferences": base_prefs,
            "baseline_selection": base_plan["selection"],
            "overrides": {
                "travel_dna": {
                    "hard_constraints": {"max_walking_distance_m": 100},
                },
            },
        })
        assert walk_block.status_code == 200, walk_block.text
        wb = walk_block.json()
        assert wb["status"] == "INFEASIBLE"
        assert wb["scenario"]["preferences"]["travel_dna"]["hard_constraints"]["max_walking_distance_m"] == 100
        assert any(r["dimension"] == "hard_constraints.max_walking_distance_m" for r in wb["relaxations"])
