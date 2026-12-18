"""Tests for PRISM Feature #17 (Matching Evidence & Recommendation Explanations),
Feature #18 (Supplier Intelligence Lab & Evaluation), and Playbook §8/§13/§15/§23 optimizations.

Strictly isolated from backend/app.db via conftest.py HOLIDAY_DB_PATH fixture.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.prism.explanations import (
    EXPLANATION_VERSION,
    RANKING_VERSION,
    build_offer_ranking_explanation,
)
from app.prism.planning import discover
from app.repositories import prism_catalogue as cat_repo
from app.repositories import prism_intelligence as intel_repo
from app.services import prism_eval_lab as eval_lab


OP_HEADERS = {
    "X-PRISM-Operator-Role": "inventory_operator",
    "X-PRISM-Operator-Actor": "test-lab-operator",
}


def test_ac_17_01_numeric_explanations_reconcile_and_separate_match_from_ranking():
    """AC-17.01, FR-17.01..04: Every numeric explanation reconciles and matching vs ranking are distinct."""
    with TestClient(app) as client:
        resp = client.get("/api/prism/demo")
        assert resp.status_code == 200
        body = resp.json()

        assert body["ranking_version"] == RANKING_VERSION
        assert body["explanation_version"] == EXPLANATION_VERSION
        assert body["plans"]

        plans = body["plans"]
        by_id = {p["id"]: p for p in plans}
        for plan in plans:
            bundle = plan.get("explanation_bundle")
            assert bundle is not None
            assert bundle["explanation_kind"] == "optimization"
            assert bundle["explanation_version"] == EXPLANATION_VERSION
            assert bundle["ranking_version"] == RANKING_VERSION
            assert bundle["explanation_fingerprint"]

            # AC-17.01: Pricing formula reconciles exactly
            pr = bundle["pricing_reconciliation"]
            assert pr["reconciled"] is True
            assert pr["accommodation_inr"] + pr["activities_inr"] + pr["transport_inr"] == pr["reported_total_inr"]
            assert pr["reported_total_inr"] == plan["metrics"]["total"]
            assert pr["budget_inr"] - pr["reported_total_inr"] == pr["budget_remaining_inr"]

            # AC-17.01: Preference contributions sum matches reported fit_score
            pc = bundle["preference_contributions"]
            assert pc["reconciled"] is True
            assert abs(pc["sum_earned"] - plan["metrics"]["fit_score"]) < 0.05

            # FR-17.02: Hard constraints checked
            assert len(bundle["hard_constraint_outcomes"]) >= 3
            assert all(hc["status"] == "passed" for hc in bundle["hard_constraint_outcomes"])

            # FR-17.03: Exact cross-plan trade-off reconciliation
            for tr in bundle["tradeoff_vs_alternatives"]:
                sib = by_id[tr["compared_plan_id"]]
                assert tr["total_delta_inr"] == plan["metrics"]["total"] - sib["metrics"]["total"]
                assert tr["travel_minutes_delta"] == plan["metrics"]["travel_minutes"] - sib["metrics"]["travel_minutes"]

            # FR-17.04: Audit trace carries IDs & versions
            trace = bundle["audit_trace"]
            assert trace["plan_id"] == plan["id"]
            assert trace["hotel_offer_id"] == plan["hotel"]["id"]
            assert trace["ranking_version"] == RANKING_VERSION
            assert trace["explanation_fingerprint"] == bundle["explanation_fingerprint"]

        # FR-17.01: Group matching evidence is explicitly separated from offer ranking explanation
        for group in body["hotel_groups"]:
            assert group["matching_explanation_kind"] == "matching"
            assert group["match_algorithm_version"]
            for offer in group["offers"]:
                rx = offer["ranking_explanation"]
                assert rx["explanation_kind"] == "ranking"
                assert rx["ranking_version"] == RANKING_VERSION
                assert rx["compact_summary"]
                assert rx["explanation_fingerprint"]
                assert rx["audit_metadata"]["offer_id"] == offer["id"]
                reconcile_fact = next(f for f in rx["facts"] if f["code"] == "RANK_SCORE_RECONCILIATION")
                assert reconcile_fact["reconciled"] is True


def test_ac_17_02_missing_evidence_is_unknown_never_fabricated():
    """AC-17.02: Missing reliability/refundability/weather is flagged as unknown/weak, never fabricated."""
    rx = build_offer_ranking_explanation(
        {
            "id": "offer-missing-1",
            "canonical_id": "hotel-x",
            "supplier": "Test Supplier",
            "total_price": 5000,
            "quality": 4.2,
            "refundable": None,
            "reliability": None,
            "trust_score": None,
        },
        hotels=True,
        eligible=True,
        rank_cost=15000,
        best_bucket_cost=15000,
        is_recommended=True,
        is_lowest_price=True,
        breakdown={"quality": 25.2, "price": 35.0, "cancellation": 10.0, "reliability": 7.5},
        weights={"quality": 30, "price": 35, "cancellation": 20, "reliability": 15},
        rel_val=0.5,
        rel_src="neutral_missing",
        flexible_requested=True,
        violations=[],
        catalogue_revision=3,
    )
    missing_fields = {m["field"]: m["status"] for m in rx["missing_evidence"]}
    assert missing_fields["refundable"] == "unknown"
    assert missing_fields["reliability"] == "unknown"
    assert "MISSING_REFUNDABILITY_NEUTRAL" in rx["reason_codes"]
    assert "MISSING_RELIABILITY_NEUTRAL" in rx["reason_codes"]
    rel_fact = next(f for f in rx["facts"] if f["code"] == "SUPPLIER_RELIABILITY_UNKNOWN")
    assert rel_fact["value"] is None
    assert rel_fact["status"] == "unknown"


def test_ac_17_03_updating_offer_data_invalidates_prior_explanation():
    """AC-17.03: Updating offer pricing invalidates prior explanation fingerprints deterministically."""
    with TestClient(app) as client:
        before = client.get("/api/prism/demo").json()
        rec_before = before["recommended"]
        old_plan_fp = rec_before["explanation_bundle"]["explanation_fingerprint"]
        target_hotel = rec_before["hotel"]
        old_offer = next(
            o for g in before["hotel_groups"] for o in g["offers"] if o["id"] == target_hotel["id"]
        )
        old_offer_fp = old_offer["ranking_explanation"]["explanation_fingerprint"]

        # Mutate the winning hotel's commercial price in SQLite and bump catalogue_revision
        with connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT normalized_json, total_price FROM prism_offers WHERE offer_id = ?",
                (target_hotel["id"],),
            ).fetchone()
            norm = json.loads(row["normalized_json"])
            new_price = int(norm["total_price"]) + 250
            norm["total_price"] = new_price
            norm["base_price"] = int(norm.get("base_price") or 0) + 250
            conn.execute(
                "UPDATE prism_offers SET total_price = ?, normalized_json = ?, current_version = current_version + 1 WHERE offer_id = ?",
                (new_price, json.dumps(norm), target_hotel["id"]),
            )
            cat_repo._bump_revision(conn, "2027-04-01T00:00:00+00:00")
        cat_repo.clear_snapshot_cache()

        after = client.get("/api/prism/demo").json()
        new_offer = next(
            o for g in after["hotel_groups"] for o in g["offers"] if o["id"] == target_hotel["id"]
        )
        assert new_offer["ranking_explanation"]["explanation_fingerprint"] != old_offer_fp
        # Find the same selection or updated recommended plan; explanation fingerprint must invalidate
        matching_plan = next((p for p in after["plans"] if p["hotel"]["id"] == target_hotel["id"]), after["recommended"])
        assert matching_plan["explanation_bundle"]["explanation_fingerprint"] != old_plan_fp


def test_ac_18_01_and_18_03_lab_suites_recompute_from_labels_and_identical_ranking_baseline():
    """FR-18.01..04, AC-18.01, AC-18.03: Adversarial matching (distinguishing rooms), ranking NDCG@k vs price-first on identical cases, optimizer oracle & pilot denominators."""
    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        hotel_offers = [o for g in demo["hotel_groups"] for o in g["offers"] if o.get("available") and o.get("total_price")]
        assert len(hotel_offers) >= 4

        # Seed two deterministic labeled ranking cases into prism_eval_ranking_cases (isolated test DB)
        sample_ids = [o["id"] for o in hotel_offers[:4]]
        judgments = {
            sample_ids[0]: 5,
            sample_ids[1]: 3,
            sample_ids[2]: 2,
            sample_ids[3]: 1,
        }
        with connect(immediate=True) as conn:
            for idx, split in enumerate(("validation", "test")):
                conn.execute(
                    """INSERT OR REPLACE INTO prism_eval_ranking_cases
                       (case_id, destination_id, search_context_json, candidate_ids_json,
                        relevance_judgments_json, objective, dataset_split, created_at)
                       VALUES (?, NULL, ?, ?, ?, 'Balanced', ?, '2027-04-01T00:00:00+00:00')""",
                    (
                        f"rc-test-{idx}",
                        json.dumps({"destination": "Bali", "days": 4, "adults": 2, "budget": 65000}),
                        json.dumps(sample_ids),
                        json.dumps(judgments),
                        split,
                    ),
                )

        # 1. Run independent adversarial matching suite via API (FR-18.01)
        adv_resp = client.post("/api/prism/lab/runs", json={"suite": "matching_adversarial", "reps": 1}, headers=OP_HEADERS)
        assert adv_resp.status_code == 201
        adv = adv_resp.json()["results"]["matching_adversarial"]
        assert adv["status"] == "passed"
        assert adv["is_synthetic"] is False
        assert adv["by_type"]["hotel"]["f1"] >= 0.90
        assert adv["by_type"]["room"]["f1"] >= 0.90  # Room equivalence distinguished!
        assert adv["by_type"]["experience"]["macro_f1"] >= 0.90

        # 2. Run ranking NDCG@k vs price-first baseline on identical cases (FR-18.02, AC-18.03)
        rank_resp = client.post("/api/prism/lab/runs", json={"suite": "ranking", "reps": 1}, headers=OP_HEADERS)
        assert rank_resp.status_code == 201
        rank = rank_resp.json()["results"]["ranking"]
        assert rank["status"] == "passed"
        assert rank["same_dataset_and_constraints"] is True
        assert rank["cases_evaluated"] == 2
        assert 0.0 <= rank["prism_ranker"]["ndcg_at_3"] <= 1.0
        assert 0.0 <= rank["price_first_baseline"]["ndcg_at_3"] <= 1.0
        assert set(rank["by_split"].keys()) == {"validation", "test"}

        # 3. Run optimizer feasibility, exact oracle agreement & latency check (FR-18.03)
        opt_resp = client.post("/api/prism/lab/runs", json={"suite": "optimizer", "reps": 1}, headers=OP_HEADERS)
        assert opt_resp.status_code == 201
        opt = opt_resp.json()["results"]["optimizer"]
        assert opt["status"] == "passed"
        assert opt["feasibility_rate"] == 1.0
        assert opt["oracle_agreement"]["agreement_rate"] == 1.0
        assert opt["oracle_agreement"]["budget_total_agrees"] is True
        assert opt["oracle_agreement"]["balanced_fit_agrees"] is True
        assert opt["latencies"]["discover_and_optimize"]["p50_ms"] > 0

        # 4. Inspect lab overview & honest pilot denominators (FR-18.04)
        ov_resp = client.get("/api/prism/lab/overview", headers=OP_HEADERS)
        assert ov_resp.status_code == 200
        ov = ov_resp.json()
        assert ov["latest_runs"]["matching_adversarial"]["status"] == "passed"
        assert ov["latest_runs"]["ranking"]["status"] == "passed"
        assert ov["latest_runs"]["optimizer"]["status"] == "passed"
        assert ov["operational_and_pilot"]["pilot_only_metrics"]["search_to_book_conversion"]["value"] is None
        assert ov["operational_and_pilot"]["pilot_only_metrics"]["search_to_book_conversion"]["status"] == "requires_authorized_pilot"
        assert "ndcg_at_k" in ov["documented_formulas"]


def test_ac_18_02_failed_eval_runs_remain_visible_never_fabricated():
    """AC-18.02: Failed evaluation runs are persisted verbatim in prism_eval_runs and stay visible."""
    with TestClient(app) as client:
        client.get("/api/prism/demo")
        # Fixture DB has 0 rows in prism_eval_match_examples -> running matching_synthetic records an honest failure!
        syn_resp = client.post("/api/prism/lab/runs", json={"suite": "matching_synthetic", "reps": 1}, headers=OP_HEADERS)
        assert syn_resp.status_code == 201
        syn = syn_resp.json()["results"]["matching_synthetic"]
        assert syn["status"] == "failed"
        assert "No labeled examples" in syn["error"]

        # Record another explicit failure and verify both remain visible in GET /lab/runs & /lab/overview
        extra_fail = eval_lab.record_failed_eval_run(
            suite_type="optimizer",
            error_message="Simulated threshold failure for AC-18.02 audit check",
            actor="test-audit",
        )
        runs_resp = client.get("/api/prism/lab/runs", headers=OP_HEADERS)
        assert runs_resp.status_code == 200
        run_ids = {r["eval_run_id"]: r for r in runs_resp.json()["runs"]}
        assert syn["eval_run_id"] in run_ids
        assert run_ids[syn["eval_run_id"]]["status"] == "failed"
        assert extra_fail["eval_run_id"] in run_ids
        assert run_ids[extra_fail["eval_run_id"]]["status"] == "failed"

        ov = client.get("/api/prism/lab/overview", headers=OP_HEADERS).json()
        assert ov["failed_runs_count"] >= 2


def test_playbook_optimizations_schedule_memo_destination_cache_and_single_query_trust():
    """Playbook §8B, §09, §15: Schedule memoization hits across same-property rates; list_destinations caches by rev; Trust Radar runs single-query with Wilson bound."""
    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        stats = demo["solver_stats"]
        assert stats["schedule_calls"] > 0
        # Bali fixture has multiple supplier rate offers on the same canonical hotel pin -> schedule memo hits!
        assert stats["schedule_cache_hits"] > 0

        # Destination caching by (db_path, catalogue_revision)
        d1 = intel_repo.list_destinations()
        d2 = intel_repo.list_destinations()
        assert d1 == d2
        cat_repo.clear_snapshot_cache()
        d3 = intel_repo.list_destinations()
        assert d3 == d1

        # Single-query Trust Radar includes Wilson lower bound & folds revalidation events
        with connect(immediate=True) as conn:
            sup = conn.execute("SELECT supplier_id, name FROM prism_suppliers LIMIT 1").fetchone()
            assert sup is not None
            conn.execute(
                """INSERT INTO prism_quote_revalidation_events
                   (supplier_id, offer_id, original_quote_version, revalidated_quote_version,
                    original_price_inr, updated_price_inr, availability_result, policy_changed,
                    outcome_class, is_synthetic, revalidated_at)
                   VALUES (?, 'test-reval-offer', 1, 2, 5000, 5000, 'available', 0,
                           'confirmed_unchanged', 0, '2027-04-01T00:00:00+00:00')""",
                (sup["supplier_id"],),
            )
        trust = intel_repo.compute_supplier_trust()
        target = next(t for t in trust if t["supplier_id"] == sup["supplier_id"])
        assert "trust_lower_bound" in target
        assert 0.0 <= target["trust_lower_bound"] <= 1.0
        assert target["revalidation_events"] >= 1
