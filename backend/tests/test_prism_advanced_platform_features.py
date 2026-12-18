"""Tests for PRISM Features #24 (Advanced ML Ranking), #25 (Consent-Based Preference Learning),
#26 (Live Multi-Supplier Connectivity Framework), #28 (Change-Aware Reoptimization),
and #29 (Travel Knowledge Graph).

Strictly isolated from backend/app.db via conftest.py HOLIDAY_DB_PATH fixture.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
import pytest

from app.db import connect
from app.main import app
from app.prism.ml_ranking import (
    PairwiseLTRModel,
    safe_rerank_offers,
    set_ml_ranking_state,
)
from app.prism.reoptimization import REOPT_CACHE, clear_reoptimization_cache
from app.repositories.prism_catalogue import clear_snapshot_cache
from app.repositories.prism_intelligence import clear_intelligence_caches
from app.services import prism_connectivity as connectivity
from app.services.prism_ingestion import clear_fixture_sync_cache

OP_HEADERS = {
    "X-PRISM-Operator-Role": "inventory_operator",
    "X-PRISM-Operator-Actor": "test-platform-operator",
}


@pytest.fixture(autouse=True)
def _isolated_per_test_db(tmp_path, monkeypatch):
    """Give each advanced-feature test its own throwaway SQLite DB so seeded eval cases,
    sandbox connector ingests, and operator splits never leak across test files."""
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "prism_advanced.db"))
    clear_snapshot_cache()
    clear_intelligence_caches()
    clear_fixture_sync_cache()
    clear_reoptimization_cache()
    yield
    clear_snapshot_cache()
    clear_intelligence_caches()
    clear_fixture_sync_cache()
    clear_reoptimization_cache()


def test_feature_24_ml_ranking_no_leakage_eligibility_guard_and_deterministic_fallback():
    """FR-24.01..04, AC-24.01..03: Train-only LTR, held-out eval, zero invalid-offer rescue, automatic fallback."""
    set_ml_ranking_state(mode="deterministic", model=None, keep_model=False)
    try:
        with TestClient(app) as client:
            demo = client.get("/api/prism/demo").json()
            # Partition Bali fixture hotel groups into strictly property-disjoint train / validation / test pools (AC-24.01)
            all_groups = [
                [o for o in g["offers"] if o.get("available") and o.get("total_price")]
                for g in demo["hotel_groups"]
            ]
            multi_groups = sorted([g for g in all_groups if len(g) >= 2], key=lambda g: -len(g))
            extra_groups = [g for g in all_groups if len(g) == 1]
            assert len(multi_groups) >= 3
            hotel_offers = [o for g in all_groups for o in g]

            train_pool = [*multi_groups[0], *(o for g in extra_groups for o in g)]
            train_ids = [o["id"] for o in train_pool]
            val_ids = [o["id"] for o in multi_groups[1]]
            test_ids = [o["id"] for o in multi_groups[2]]
            train_judg = {oid: max(1, 5 - i) for i, oid in enumerate(train_ids)}
            val_judg = {oid: max(1, 5 - i * 2) for i, oid in enumerate(val_ids)}
            test_judg = {oid: max(1, 5 - i * 2) for i, oid in enumerate(test_ids)}

            # Seed >=6 disjoint train cases + 1 validation + 1 test case (satisfies FR-24.02 sufficiency gate & AC-24.01!)
            with connect(immediate=True) as conn:
                for idx in range(6):
                    # Vary train candidate slices strictly within train properties
                    cslice = train_ids if idx % 2 == 0 else list(reversed(train_ids))
                    conn.execute(
                        """INSERT OR REPLACE INTO prism_eval_ranking_cases
                           (case_id, destination_id, search_context_json, candidate_ids_json,
                            relevance_judgments_json, objective, dataset_split, created_at)
                           VALUES (?, NULL, ?, ?, ?, 'Balanced', 'train', '2027-04-01T00:00:00+00:00')""",
                        (
                            f"ml-train-{idx}",
                            json.dumps({"destination": "Bali", "days": 4, "adults": 2, "budget": 65000}),
                            json.dumps(cslice),
                            json.dumps(train_judg),
                        ),
                    )
                for case_id, sp, cids, judg in (
                    ("ml-ho-val-0", "validation", val_ids, val_judg),
                    ("ml-ho-test-0", "test", test_ids, test_judg),
                ):
                    conn.execute(
                        """INSERT OR REPLACE INTO prism_eval_ranking_cases
                           (case_id, destination_id, search_context_json, candidate_ids_json,
                            relevance_judgments_json, objective, dataset_split, created_at)
                           VALUES (?, NULL, ?, ?, ?, 'Balanced', ?, '2027-04-01T00:00:00+00:00')""",
                        (
                            case_id,
                            json.dumps({"destination": "Bali", "days": 4, "adults": 2, "budget": 65000}),
                            json.dumps(cids),
                            json.dumps(judg),
                            sp,
                        ),
                    )

            resp = client.post("/api/prism/lab/runs", json={"suite": "ml_ranking", "reps": 1}, headers=OP_HEADERS)
            assert resp.status_code == 201
            ml = resp.json()["results"]["ml_ranking"]
            assert ml["status"] == "passed"
            assert ml["no_leakage_enforced"] is True
            assert ml["train_cases"] == 6
            assert ml["held_out_cases"] == 2
            assert ml["invalid_offers_rescued"] == 0
            assert ml["model"]["artifact_fingerprint"]
            assert ml["held_out_comparison"]["ml_ranker"]["ndcg_at_5"] >= 0.0

            # Toggle versioned rollout mode behind operator auth (FR-24.04)
            toggle = client.post("/api/prism/lab/ml-ranking/mode", json={"ranking_mode": "ml_shadow"}, headers=OP_HEADERS)
            assert toggle.status_code == 200
            assert toggle.json()["ranking_mode"] == "ml_shadow"

            # Direct AC-24.02 guard: ineligible high-quality offer can NEVER be rescued ahead of eligible offers!
            bad_offer = {**hotel_offers[0], "id": "ineligible-luxury", "quality": 5.0, "total_price": 100, "refundable": True}
            good_offer = {**hotel_offers[1], "id": "eligible-standard", "quality": 3.5, "total_price": 6000, "refundable": False}
            fake_model = PairwiseLTRModel(
                model_version="test-ltr",
                feature_schema_version="ml-features-v1",
                feature_names=("price_parity", "quality_norm", "refundable_flag", "trust_score_norm", "interest_match", "meal_included", "transfers_included"),
                weights={k: 1.0 for k in ("price_parity", "quality_norm", "refundable_flag", "trust_score_norm", "interest_match", "meal_included", "transfers_included")},
                bias=0.0,
                train_cases=8,
                train_pairs=40,
                epochs=10,
                learning_rate=0.1,
                l2_reg=0.01,
                artifact_fingerprint="testfp",
            )
            ordered, meta = safe_rerank_offers(
                [good_offer, bad_offer],
                eligible_ids={"eligible-standard"},
                model=fake_model,
                mode="ml_rerank",
            )
            assert ordered[0]["id"] == "eligible-standard"
            assert ordered[1]["id"] == "ineligible-luxury"
            assert meta["fallback_used"] is False

            # Direct AC-24.03 guard: corrupted schema version falls back transparently to deterministic ranker!
            broken_model = PairwiseLTRModel(
                model_version="broken-ltr",
                feature_schema_version="wrong-schema-v99",
                feature_names=fake_model.feature_names,
                weights=fake_model.weights,
                bias=0.0,
                train_cases=8,
                train_pairs=40,
                epochs=10,
                learning_rate=0.1,
                l2_reg=0.01,
                artifact_fingerprint="badfp",
            )
            fb_ordered, fb_meta = safe_rerank_offers(
                [good_offer, bad_offer],
                eligible_ids={"eligible-standard"},
                model=broken_model,
                mode="ml_rerank",
            )
            assert fb_meta["fallback_used"] is True
            assert fb_meta["active_mode"] == "deterministic"
            assert fb_ordered[0]["id"] == "eligible-standard"
    finally:
        set_ml_ranking_state(mode="deterministic", model=None, keep_model=False)


def test_feature_25_consent_learning_opt_out_explicit_priority_and_cold_start():
    """FR-25.01..04, AC-25.01..03: Opt-out blocks collection, explicit overrides win, cold start works, opt-out purges."""
    with TestClient(app) as client:
        client.get("/api/prism/demo")
        created = client.post(
            "/api/prism/traveler-profiles",
            json={
                "profile_name": "Consent Test Traveler",
                "travel_pace": "relaxed",
                "budget_min_inr": 30000,
                "budget_max_inr": 75000,
                "walking_tolerance": 0.4,  # explicit override
                "interest_weights": {"nature": 0.9},  # explicit override
                "learning_consent": False,
                "retention_policy": "session_only",
            },
        )
        assert created.status_code == 201
        pid = created.json()["profile_id"]

        # AC-25.03: Cold start works cleanly while opted out
        s0 = client.get(f"/api/prism/traveler-profiles/{pid}/suggestions").json()
        assert s0["active"] is False
        assert s0["cold_start"] is True
        assert s0["hard_constraints_untouched"] is True

        # AC-25.01: Feedback is NOT recorded when learning_consent is False!
        fb_blocked = client.post(
            f"/api/prism/traveler-profiles/{pid}/feedback",
            json={"signal_type": "explicit_like", "payload": {"interests": ["culture"]}},
        )
        assert fb_blocked.status_code == 200
        assert fb_blocked.json()["recorded"] is False
        assert fb_blocked.json()["reason"] == "learning_consent_disabled"

        # Enable opt-in learning consent (FR-25.01)
        opt_in = client.post(
            f"/api/prism/traveler-profiles/{pid}/consent",
            json={"learning_consent": True, "retention_policy": "profile_retained"},
        )
        assert opt_in.status_code == 200
        assert opt_in.json()["profile"]["learning_consent"] is True

        # Record consented likes on both 'culture' (no explicit override) and 'nature' (explicit override = 0.9)
        fb1 = client.post(
            f"/api/prism/traveler-profiles/{pid}/feedback",
            json={"signal_type": "explicit_like", "payload": {"interests": ["culture", "nature"], "walking_tolerance": 0.9, "comfort_preference": 0.8}},
        )
        assert fb1.status_code == 200
        assert fb1.json()["recorded"] is True
        sugg = fb1.json()["suggestions"]
        assert sugg["active"] is True
        assert sugg["hard_constraints_untouched"] is True
        assert "culture" in sugg["suggested_interest_weights"]
        assert "comfort_preference" in sugg["suggested_soft_dimensions"]

        # AC-25.02: Explicit overrides ('nature' & 'walking_tolerance') MUST NOT be overridden by inferred values!
        blocked_fields = {b["field"] for b in sugg["blocked_by_explicit_overrides"]}
        assert "interest:nature" in blocked_fields
        assert "walking_tolerance" in blocked_fields
        assert "nature" not in sugg["suggested_interest_weights"]
        assert "walking_tolerance" not in sugg["suggested_soft_dimensions"]

        # AC-25.01: Opting out halts collection and purges learned signals
        opt_out = client.post(
            f"/api/prism/traveler-profiles/{pid}/consent",
            json={"learning_consent": False, "retention_policy": "session_only", "purge_learned_on_opt_out": True},
        )
        assert opt_out.status_code == 200
        assert opt_out.json()["purged_signals"] >= 1
        assert opt_out.json()["suggestions"]["active"] is False


def test_feature_26_connectivity_pagination_rate_limit_circuit_breaker_and_no_secrets():
    """FR-26.01..04, AC-26.01..03: Paginated sandbox sync, 429 rate-limit, circuit breaker outage fallback, zero secrets."""
    with TestClient(app) as client:
        client.get("/api/prism/demo")
        connectivity.reset_connector_controls("sandbox-hotel-partner")
        connectivity.reset_connector_controls("sandbox-sightseeing-partner")

        # 1. Inspect connector registry — no secrets ever exposed, demo has no live side effects (AC-26.02)
        reg = client.get("/api/prism/connectors", headers=OP_HEADERS).json()
        assert reg["demo_has_no_live_side_effects"] is True
        by_id = {c["connector_id"]: c for c in reg["connectors"]}
        assert "sandbox-hotel-partner" in by_id
        assert "sandbox-sightseeing-partner" in by_id
        assert by_id["authorized-live-hotel-partner"]["credentials_configured"] is False

        # Live partner stays strictly unconfigured with zero outbound calls in demo mode
        live_try = client.post("/api/prism/connectors/authorized-live-hotel-partner/sync", json={}, headers=OP_HEADERS)
        assert live_try.status_code == 200
        assert live_try.json()["status"] == "unconfigured_live"
        assert live_try.json()["live_side_effects"] is False

        # 2. Normal paginated sandbox sync (2 pages -> idempotent ingestion — AC-26.01)
        s1 = client.post("/api/prism/connectors/sandbox-hotel-partner/sync", json={}, headers=OP_HEADERS)
        assert s1.status_code == 200
        b1 = s1.json()
        assert b1["status"] == "ok"
        assert b1["pages_fetched"] == 2
        assert b1["records_fetched"] == 2
        assert b1["freshness_state"] == "verified_sandbox"
        assert b1["ingestion"]["inserted"] == 2

        # Re-running sync is idempotent (0 new inserts, 2 unchanged!)
        s2 = client.post("/api/prism/connectors/sandbox-hotel-partner/sync", json={}, headers=OP_HEADERS)
        assert s2.json()["ingestion"]["unchanged"] == 2

        # 3. Rate limit fault (429 handling — AC-26.01)
        rl = client.post("/api/prism/connectors/sandbox-hotel-partner/sync", json={"simulate_fault": "rate_limit"}, headers=OP_HEADERS)
        assert rl.status_code == 200
        assert rl.json()["status"] == "rate_limited"
        assert rl.json()["retry_after_sec"] > 0
        assert rl.json()["fallback_preserves_existing_records"] is True

        # Reset controls and verify circuit breaker trips on consecutive timeouts (AC-26.03)
        client.post("/api/prism/connectors/sandbox-hotel-partner/reset-circuit", headers=OP_HEADERS)
        t1 = client.post("/api/prism/connectors/sandbox-hotel-partner/sync", json={"simulate_fault": "timeout"}, headers=OP_HEADERS)
        assert t1.json()["status"] == "outage_timeout"
        t2 = client.post("/api/prism/connectors/sandbox-hotel-partner/sync", json={"simulate_fault": "timeout"}, headers=OP_HEADERS)
        assert t2.json()["circuit_state"] == "open"
        # 3rd call hits open circuit -> stale_fallback, never fake availability!
        t3 = client.post("/api/prism/connectors/sandbox-hotel-partner/sync", json={}, headers=OP_HEADERS)
        assert t3.json()["status"] == "circuit_open"
        assert t3.json()["freshness_state"] == "stale_fallback"

        # Reset circuit recovers cleanly
        rst = client.post("/api/prism/connectors/sandbox-hotel-partner/reset-circuit", headers=OP_HEADERS)
        assert rst.status_code == 200
        assert rst.json()["circuit_breaker"]["state"] == "closed"


def test_feature_28_change_aware_reoptimization_equivalence_invalidation_and_fallback():
    """FR-28.01..04, AC-28.01..03: Incremental == full equivalence, fingerprint invalidation, fallback_full on global shifts."""
    clear_reoptimization_cache()
    with TestClient(app) as client:
        # 1. Cold discovery populates REOPT_CACHE; exact replay hits cache & returns bit-for-bit identical JSON!
        stats_before = REOPT_CACHE.snapshot_stats()
        d1 = client.get("/api/prism/demo").json()
        fp1 = d1["solver_stats"]["input_fingerprint"]
        assert fp1.startswith("reopt-")
        stats_after_cold = REOPT_CACHE.snapshot_stats()
        assert stats_after_cold["discovery_misses"] == stats_before["discovery_misses"] + 1

        d2 = client.post("/api/prism/discover", json=d1["preferences"]).json()
        stats_after_replay = REOPT_CACHE.snapshot_stats()
        assert stats_after_replay["discovery_hits"] == stats_after_cold["discovery_hits"] + 1
        assert d2 == d1

        # 2. AC-28.02: Budget change invalidates discovery fingerprint deterministically while reusing schedule/route layers!
        prefs_changed = {**d1["preferences"], "budget": d1["preferences"]["budget"] - 1000}
        d3 = client.post("/api/prism/discover", json=prefs_changed).json()
        stats_after_budget = REOPT_CACHE.snapshot_stats()
        assert d3["solver_stats"]["input_fingerprint"] != fp1
        assert stats_after_budget["discovery_misses"] == stats_after_replay["discovery_misses"] + 1
        assert stats_after_budget["schedule_hits"] > stats_after_replay["schedule_hits"]

        # 3. AC-28.03: Soft preference change in What-If classifies 'incremental'; global date change classifies 'fallback_full'
        wi_soft = client.post(
            "/api/prism/what-if",
            json={
                "baseline_preferences": d1["preferences"],
                "baseline_selection": d1["recommended"]["selection"],
                "overrides": {"flexible_cancellation": False},
            },
        ).json()
        assert wi_soft["reoptimization"]["solve_mode"] == "incremental"
        assert "schedule_memo" in wi_soft["reoptimization"]["reused_layers"]

        wi = client.post(
            "/api/prism/what-if",
            json={
                "baseline_preferences": d1["preferences"],
                "baseline_selection": d1["recommended"]["selection"],
                "overrides": {"start_date": "2027-04-12"},
            },
        ).json()
        assert wi["reoptimization"]["solve_mode"] == "fallback_full"
        assert "start_date" in wi["reoptimization"]["changed_dimensions"]

        # 4. AC-28.01: Full Lab equivalence benchmark confirms 100% agreement between incremental & cold full solve!
        lab_reopt = client.post("/api/prism/lab/runs", json={"suite": "reoptimization", "reps": 1}, headers=OP_HEADERS)
        assert lab_reopt.status_code == 201
        ro = lab_reopt.json()["results"]["reoptimization"]
        assert ro["status"] == "passed"
        assert ro["equivalence_rate"] == 1.0


def test_feature_29_knowledge_graph_paths_neighborhood_and_operator_correction_invalidation():
    """FR-29.01..04, AC-29.01..03: Cross-category path query, focused neighborhood, and live edge invalidation on operator split."""
    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        cid = demo["hotel_groups"][0]["id"]

        # 1. Cross-category path query: refundable hotels near preferred attractions (AC-29.01, AC-29.03)
        paths_resp = client.get(
            "/api/prism/knowledge-graph/paths",
            params={"destination": "Bali", "refundable_only": "true", "max_minutes": 90, "min_attractions": 1},
        )
        assert paths_resp.status_code == 200
        pdata = paths_resp.json()
        assert pdata["graph_path_does_not_imply_live_availability"] is True
        assert pdata["total_matches"] >= 1
        first_cand = pdata["candidates"][0]
        assert first_cand["nearby_attraction_count"] >= 1
        assert first_cand["relationship_paths"]

        # 2. Focused 1-hop neighborhood subgraph (FR-29.04)
        nb_resp = client.get(
            "/api/prism/knowledge-graph/neighborhood",
            params={"entity_type": "hotel", "entity_id": cid, "limit": 30},
        )
        assert nb_resp.status_code == 200
        nb = nb_resp.json()
        assert nb["center"]["id"] == cid
        assert nb["node_count"] >= 2
        assert nb["edge_count"] >= 1
        assert nb["graph_path_does_not_imply_live_availability"] is True

        # 3. AC-29.02: Operator split immediately updates live knowledge graph edges (no stale edge drift!)
        multi_group = next((g for g in demo["hotel_groups"] if len(g["offers"]) >= 2), None)
        if multi_group is not None:
            split_offer_id = multi_group["offers"][0]["id"]
            rev = client.get("/api/prism/operator/overview", headers=OP_HEADERS).json()["catalogue_revision"]
            split_resp = client.post(
                "/api/prism/operator/split",
                json={
                    "entity_type": "hotel",
                    "canonical_id": multi_group["id"],
                    "offer_ids": [split_offer_id],
                    "reason": "AC-29.02 graph edge invalidation verification",
                    "expected_revision": rev,
                },
                headers=OP_HEADERS,
            )
            assert split_resp.status_code == 200
            new_cid = split_resp.json()["new_canonical_id"]
            new_edges = client.get(
                "/api/prism/knowledge-graph",
                params={"entity_type": "hotel", "entity_id": new_cid},
            ).json()
            assert new_edges["count"] >= 1


def test_feature_13_and_20_stay_gravity_reachability_daily_legs_and_unknown_route_guard():
    """FR-13.01..04, AC-13.01..03, FR-20.03..04, AC-20.02..03: Per-activity Stay Gravity, directed daily legs & unknown-route guard."""
    from app.prism.planning import evaluate as prism_evaluate

    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        rec = demo["recommended"]
        sg = rec["stay_gravity"]

        # 1. Hydrated winning plan carries hotel pin, per-activity reachability bands, and exact schedule-aligned daily legs
        assert sg["hotel_pin"] is not None
        assert sg["activity_reachability"]
        assert len(sg["activity_reachability"]) == len(rec["experiences"])
        assert sg["easy_count"] + sg["moderate_count"] + sg["distant_count"] + sg["unknown_count"] == len(rec["experiences"])
        assert sg["daily_legs"]
        assert sg["estimation_disclaimer"]

        # Every scheduled day with events emits outbound + return legs and respects included transfers (AC-20.02)
        scheduled_days = {d["day"] for d in rec["schedule"] if d["events"]}
        leg_days = {l["day"] for l in sg["daily_legs"]}
        assert scheduled_days <= leg_days
        for leg in sg["daily_legs"]:
            if leg["included_in_offer"]:
                assert leg["estimated_cost_inr"] == 0

        # 2. AC-13.03: An activity with missing coordinates MUST display unknown (None) — NEVER 0 min!
        hotel = rec["hotel"]
        exp_missing = {
            **rec["experiences"][0],
            "id": "exp-missing-geo",
            "name": "Mystery Unmapped Cave Tour",
            "lat": None,
            "lng": None,
            "canonical_id": "exp-missing-geo-grp",
        }
        mini_inv = {
            "hotels": [hotel],
            "experiences": [exp_missing],
            "hotel_groups": [{"id": hotel.get("canonical_id") or "h1", "name": hotel["name"], "confidence": 1.0, "evidence": [], "offers": [hotel]}],
            "experience_groups": [{"id": "exp-missing-geo-grp", "name": exp_missing["name"], "confidence": 1.0, "evidence": [], "offers": [exp_missing]}],
        }
        ev_plan = prism_evaluate(
            demo["preferences"],
            {"hotel_offer_id": hotel["id"], "experience_offer_ids": ["exp-missing-geo"], "locked_offer_ids": []},
            mini_inv,
        )
        sg_missing = ev_plan["stay_gravity"]
        assert sg_missing["unknown_count"] == 1
        assert sg_missing["unknown_route_warning"] is not None
        act_row = sg_missing["activity_reachability"][0]
        assert act_row["accessibility_band"] == "unknown"
        assert act_row["one_way_minutes"] is None
        assert act_row["is_missing_route"] is True


def test_feature_15_trust_radar_error_attribution_anomalies_and_retry_deduplicated_events():
    """FR-15.01..04, AC-15.01..03: Zero-obs conservative prior, error attribution, anomaly flags & retry-deduplicated event drill-down."""
    with TestClient(app) as client:
        client.get("/api/prism/demo")
        now = "2027-04-02T10:00:00+00:00"
        with connect(immediate=True) as conn:
            # 1. Zero-observation new supplier (AC-15.01: MUST NOT receive 100% trust!)
            conn.execute(
                """INSERT INTO prism_suppliers
                   (supplier_id, supplier_code, name, adapter_name, integration_type, data_source_type, active, created_at, updated_at)
                   VALUES ('sup-brand-new', 'brand_new_sup', 'Brand New Supplier', 'canonical', 'simulated_feed', 'synthetic', 1, ?, ?)""",
                (now, now),
            )
            # 2. Supplier with timeout & price-drift anomalies + duplicate retry event (AC-15.03)
            conn.execute(
                """INSERT INTO prism_suppliers
                   (supplier_id, supplier_code, name, adapter_name, integration_type, data_source_type, active, created_at, updated_at)
                   VALUES ('sup-noisy-radar', 'noisy_radar_sup', 'Noisy Radar Supplier', 'canonical', 'simulated_feed', 'synthetic', 1, ?, ?)""",
                (now, now),
            )
            events_to_insert = [
                ("sup-noisy-radar", "timeout", "off-1", 4200, None, "504", "2027-04-02T10:00:00+00:00"),
                # Exact duplicate retry row sharing (offer_id, event_type, status_code, occurred_at)
                ("sup-noisy-radar", "timeout", "off-1", 4200, None, "504", "2027-04-02T10:00:00+00:00"),
                ("sup-noisy-radar", "search_succeeded", "off-2", 210, None, "200", "2027-04-02T10:01:00+00:00"),
                ("sup-noisy-radar", "price_changed_revalidation", "off-2", 180, 750, "200", "2027-04-02T10:02:00+00:00"),
                ("sup-noisy-radar", "quote_returned", "off-3", 150, 0, "200", "2027-04-02T10:03:00+00:00"),
            ]
            for sid, etype, oid, lat, delta, code, ts in events_to_insert:
                conn.execute(
                    """INSERT INTO prism_supplier_operational_events
                       (supplier_id, destination_id, event_type, offer_id, latency_ms, price_delta_inr, status_code, details_json, is_synthetic, occurred_at)
                       VALUES (?, NULL, ?, ?, ?, ?, ?, '{}', 1, ?)""",
                    (sid, etype, oid, lat, delta, code, ts),
                )

        tr = client.get("/api/prism/suppliers/trust", headers=OP_HEADERS).json()
        by_id = {s["supplier_id"]: s for s in tr["suppliers"]}

        # AC-15.01: Brand-new supplier gets conservative prior (0.72), never 1.0, and explicit flag
        new_sup = by_id["sup-brand-new"]
        assert new_sup["observation_count"] == 0
        assert new_sup["trust_score"] == 0.72
        assert new_sup["trust_lower_bound"] == 0.0
        assert any(f["code"] == "ZERO_OBSERVATIONS_PRIOR_ONLY" for f in new_sup["anomaly_flags"])
        assert new_sup["is_synthetic"] is True

        # FR-15.01..03: Noisy supplier shows attribution counts & anomaly flags
        noisy = by_id["sup-noisy-radar"]
        assert noisy["error_attribution"]["timeouts"] == 2
        assert noisy["error_attribution"]["price_drifts"] == 1
        flag_codes = {f["code"] for f in noisy["anomaly_flags"]}
        assert "ELEVATED_TIMEOUT_RATE" in flag_codes
        assert "FREQUENT_PRICE_DRIFT" in flag_codes

        # AC-15.03: Event drill-down endpoint collapses duplicate retry and stores zero PII
        ev_resp = client.get("/api/prism/suppliers/trust/sup-noisy-radar/events", headers=OP_HEADERS)
        assert ev_resp.status_code == 200
        ev_data = ev_resp.json()
        assert ev_data["raw_event_count"] == 5
        assert ev_data["deduplicated_event_count"] == 4
        assert ev_data["duplicate_retry_count"] == 1
        assert ev_data["no_pii_stored"] is True

        # Unknown supplier returns 404
        assert client.get("/api/prism/suppliers/trust/nonexistent-sup/events", headers=OP_HEADERS).status_code == 404


def test_b1_ml_ranking_leakage_gate_restart_persistence_and_fingerprint_invalidation():
    """Audit B1: Leakage fails ML run visibly, ineligible rel>0 fails, ML state survives restart, retrain invalidates discovery cache."""
    from app.prism.ml_ranking import clear_ml_ranking_cache, get_ml_ranking_state

    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        all_groups = [
            [o for o in g["offers"] if o.get("available") and o.get("total_price")]
            for g in demo["hotel_groups"]
        ]
        multi_groups = sorted([g for g in all_groups if len(g) >= 2], key=lambda g: -len(g))
        extra_groups = [g for g in all_groups if len(g) == 1]
        assert len(multi_groups) >= 3
        leaked_ids = [o["id"] for o in multi_groups[0]]
        leaked_judg = {oid: max(1, 5 - i) for i, oid in enumerate(leaked_ids)}

        # 1. Seed overlapping train + validation cases -> AC-24.01 leakage gate MUST fail visibly!
        with connect(immediate=True) as conn:
            for idx in range(6):
                conn.execute(
                    """INSERT OR REPLACE INTO prism_eval_ranking_cases
                       (case_id, destination_id, search_context_json, candidate_ids_json,
                        relevance_judgments_json, objective, dataset_split, created_at)
                       VALUES (?, NULL, ?, ?, ?, 'Balanced', 'train', '2027-04-01T00:00:00+00:00')""",
                    (f"leak-tr-{idx}", json.dumps({"destination": "Bali"}), json.dumps(leaked_ids), json.dumps(leaked_judg)),
                )
            conn.execute(
                """INSERT OR REPLACE INTO prism_eval_ranking_cases
                   (case_id, destination_id, search_context_json, candidate_ids_json,
                    relevance_judgments_json, objective, dataset_split, created_at)
                   VALUES ('leak-val-0', NULL, ?, ?, ?, 'Balanced', 'validation', '2027-04-01T00:00:00+00:00')""",
                (json.dumps({"destination": "Bali"}), json.dumps(leaked_ids), json.dumps(leaked_judg)),
            )

        leak_resp = client.post("/api/prism/lab/runs", json={"suite": "ml_ranking", "reps": 1}, headers=OP_HEADERS)
        assert leak_resp.status_code == 201
        leak_ml = leak_resp.json()["results"]["ml_ranking"]
        assert leak_ml["status"] == "failed"
        assert leak_ml["leakage_detected"] is True
        assert leak_ml["no_leakage_enforced"] is False
        assert leak_ml["split_hygiene"]["train_held_out_offer_overlap_count"] >= 2
        # Leaked run must NOT load or persist any model
        assert client.get("/api/prism/lab/ml-ranking", headers=OP_HEADERS).json()["model_loaded"] is False

        # 2. Replace with strictly disjoint splits -> succeeds & persists to SQLite across simulated restart!
        train_ids = [o["id"] for o in [*multi_groups[0], *(o for g in extra_groups for o in g)]]
        val_ids = [o["id"] for o in multi_groups[1]]
        test_ids = [o["id"] for o in multi_groups[2]]
        with connect(immediate=True) as conn:
            conn.execute("DELETE FROM prism_eval_ranking_cases")
            for idx in range(6):
                conn.execute(
                    """INSERT INTO prism_eval_ranking_cases
                       (case_id, destination_id, search_context_json, candidate_ids_json,
                        relevance_judgments_json, objective, dataset_split, created_at)
                       VALUES (?, NULL, ?, ?, ?, 'Balanced', 'train', '2027-04-01T00:00:00+00:00')""",
                    (f"clean-tr-{idx}", json.dumps({"destination": "Bali"}), json.dumps(train_ids), json.dumps({oid: max(1, 5 - i) for i, oid in enumerate(train_ids)})),
                )
            conn.execute(
                """INSERT INTO prism_eval_ranking_cases
                   (case_id, destination_id, search_context_json, candidate_ids_json,
                    relevance_judgments_json, objective, dataset_split, created_at)
                   VALUES ('clean-val-0', NULL, ?, ?, ?, 'Balanced', 'validation', '2027-04-01T00:00:00+00:00')""",
                (json.dumps({"destination": "Bali"}), json.dumps(val_ids), json.dumps({oid: max(1, 5 - i * 2) for i, oid in enumerate(val_ids)})),
            )
            conn.execute(
                """INSERT INTO prism_eval_ranking_cases
                   (case_id, destination_id, search_context_json, candidate_ids_json,
                    relevance_judgments_json, objective, dataset_split, created_at)
                   VALUES ('clean-test-0', NULL, ?, ?, ?, 'Balanced', 'test', '2027-04-01T00:00:00+00:00')""",
                (json.dumps({"destination": "Bali"}), json.dumps(test_ids), json.dumps({oid: max(1, 5 - i * 2) for i, oid in enumerate(test_ids)})),
            )

        ok_resp = client.post("/api/prism/lab/runs", json={"suite": "ml_ranking", "reps": 1}, headers=OP_HEADERS)
        assert ok_resp.status_code == 201
        ok_ml = ok_resp.json()["results"]["ml_ranking"]
        assert ok_ml["status"] == "passed"
        fp1 = ok_ml["model"]["artifact_fingerprint"]
        assert all(w >= 0.0 for w in ok_ml["model"]["weights"].values()), ok_ml["model"]["weights"]

        mode_resp = client.post("/api/prism/lab/ml-ranking/mode", json={"ranking_mode": "ml_rerank"}, headers=OP_HEADERS)
        assert mode_resp.status_code == 200
        assert mode_resp.json()["ranking_mode"] == "ml_rerank"

        # Simulate process restart by wiping RAM cache -> SQLite re-hydrates mode AND model artifact!
        clear_ml_ranking_cache()
        hydrated = get_ml_ranking_state()
        assert hydrated["ranking_mode"] == "ml_rerank"
        assert hydrated["model_loaded"] is True
        assert hydrated["model"]["artifact_fingerprint"] == fp1

        # 3. Retraining / swapping model artifact while in ml_rerank MUST change discovery input_fingerprint!
        disc1 = client.post("/api/prism/discover", json=demo["preferences"]).json()
        reopt_fp1 = disc1["solver_stats"]["input_fingerprint"]

        new_model = PairwiseLTRModel(
            model_version="prism-ltr-pairwise-v1",
            feature_schema_version="ml-features-v1",
            feature_names=("price_parity", "quality_norm", "refundable_flag", "trust_score_norm", "interest_match", "meal_included", "transfers_included"),
            weights={
                "price_parity": 0.9, "quality_norm": 0.8, "refundable_flag": 0.7,
                "trust_score_norm": 0.6, "interest_match": 0.5, "meal_included": 0.4, "transfers_included": 0.3,
            },
            bias=0.0,
            train_cases=6,
            train_pairs=36,
            epochs=80,
            learning_rate=0.25,
            l2_reg=0.01,
            artifact_fingerprint="retrained-fp-9999",
        )
        set_ml_ranking_state(mode="ml_rerank", model=new_model, persist=True)
        disc2 = client.post("/api/prism/discover", json=demo["preferences"]).json()
        reopt_fp2 = disc2["solver_stats"]["input_fingerprint"]
        assert reopt_fp2 != reopt_fp1
        assert any(
            (g.get("ml_ranking_meta") or {}).get("artifact_fingerprint") == "retrained-fp-9999"
            for g in disc2["hotel_groups"]
        )
