"""PRISM Feature #18 — Supplier Intelligence Lab and Evaluation Service.

Provides reproducible, persisted, non-fabricated evaluation of:
1. Entity Resolution quality (FR-18.01):
   - Synthetic labeled benchmark (`prism_eval_match_examples`, grouped by split & entity type: hotel, room, experience)
   - Independent 252-pair + 8-cluster adversarial suite (`prism.adversarial_eval`, zero generator leakage)
2. Relevance Ranking vs Price-First Baseline & Comparable-Context Price Competitiveness (FR-18.02, AC-18.03):
   - Evaluates `prism-rank-v2` vs `price_first_baseline` on the EXACT same `prism_eval_ranking_cases`
     dataset, candidate pools, and constraints (`NDCG@3`, `NDCG@5`, `MRR`, win/tie/loss).
   - Computes price competitiveness strictly within comparable `(canonical_property_id, room_group_id, refundable_status, meal_plan)` buckets.
3. Optimizer Feasibility, Exact-Scope Oracle Agreement & Wall-Clock Latency p50/p95 (FR-18.03):
   - Measures real `discover()` latencies, feasibility rate, schedule-memo hit rate, and verifies
     exact-scope agreement against an independent exhaustive oracle on the deterministic fixture.
4. Operational Quality & Honest Pilot Denominators (FR-18.04):
   - Reports exact numerators/denominators for duplicate consolidation, revalidation drift, and
     Supplier Trust Radar (incl. Wilson lower bound).
   - Explicitly keeps live-only pilot metrics (`search_to_book_conversion`, `time_to_decision_sec`)
     as `None` (`requires_authorized_pilot`); never infers conversion uplift from offline fixtures.
5. Honest Failure Persistence (AC-18.02):
   - Failed evaluation runs are persisted verbatim in `prism_eval_runs` with `status='failed'` and
     remain visible in run history — never hidden or fabricated as passed.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
import hashlib
from math import log2
import platform
import sqlite3
import statistics
import time
from typing import Any
import uuid

from app.db import connect
from app.lib.catalog_identity import canonical_json
from app.prism.adversarial_eval import evaluate_adversarial_suite
from app.prism.explanations import RANKING_VERSION
from app.prism.inventory import load_inventory
from app.prism.matching import ALGORITHM_VERSION as MATCH_ALGORITHM_VERSION
from app.prism.ml_ranking import (
    ML_MODEL_VERSION,
    get_ml_ranking_state,
    safe_rerank_offers,
    set_ml_ranking_state,
    train_pairwise_ltr_model,
)
from app.prism.normalize import is_whole as _whole
from app.prism.planning import _Planner, discover
from app.prism.reoptimization import REOPT_CACHE, clear_reoptimization_cache
from app.prism.schemas import Preferences
from app.repositories import prism_catalogue as cat_repo
from app.repositories import prism_intelligence as intel_repo

LAB_VERSION = "prism-lab-v1"
PRICE_BASELINE_VERSION = "price-first-baseline-v1"

DOCUMENTED_FORMULAS = {
    "precision": "TP / (TP + FP)",
    "recall": "TP / (TP + FN)",
    "f1": "2 * precision * recall / (precision + recall)",
    "ndcg_at_k": "DCG@k / IDCG@k, where DCG@k = sum_{i=1..k} (2^{rel_i} - 1) / log2(i + 1)",
    "mrr": "mean(1 / rank_of_top_relevant_item)",
    "oracle_agreement": "exact_match(optimizer_best_total, oracle_best_total) AND exact_match(optimizer_best_fit, oracle_best_fit)",
    "trust_lower_bound": "Wilson 95% lower bound (z=1.96) over observed operational + revalidation events",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _runtime_environment() -> dict[str, Any]:
    status = cat_repo.get_catalogue_status()
    manifests = status.get("manifests") or []
    profile = manifests[0]["profile"] if manifests else "fixture"
    return {
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "dataset_profile": profile,
        "catalogue_revision": status.get("catalogue_revision", 0),
        "match_algorithm_version": MATCH_ALGORITHM_VERSION,
        "ranking_version": RANKING_VERSION,
        "lab_version": LAB_VERSION,
    }


def _percentiles(samples: list[float]) -> dict[str, float]:
    if not samples:
        return {"p50_ms": 0.0, "p95_ms": 0.0, "min_ms": 0.0, "max_ms": 0.0, "sample_count": 0}
    ordered = sorted(samples)
    p50 = statistics.median(ordered)
    p95_idx = min(len(ordered) - 1, int(len(ordered) * 0.95))
    return {
        "p50_ms": round(p50, 2),
        "p95_ms": round(ordered[p95_idx], 2),
        "min_ms": round(ordered[0], 2),
        "max_ms": round(ordered[-1], 2),
        "sample_count": len(ordered),
    }


def _dcg_at_k(relevances: list[float], k: int) -> float:
    return sum(((2.0 ** rel) - 1.0) / log2(idx + 2) for idx, rel in enumerate(relevances[:k]))


def _ndcg_at_k(ranked_ids: list[str], judgments: dict[str, float], k: int) -> float:
    rels = [float(judgments.get(cid, 0.0)) for cid in ranked_ids]
    ideal = sorted((float(v) for v in judgments.values()), reverse=True)
    idcg = _dcg_at_k(ideal, k)
    if idcg <= 0.0:
        return 1.0
    return _dcg_at_k(rels, k) / idcg


def _mrr(ranked_ids: list[str], judgments: dict[str, float]) -> float:
    if not judgments:
        return 0.0
    top_rel = max(float(v) for v in judgments.values())
    if top_rel <= 0.0:
        return 0.0
    for idx, cid in enumerate(ranked_ids, start=1):
        if float(judgments.get(cid, 0.0)) >= top_rel:
            return 1.0 / idx
    return 0.0


def _persist_eval_run(
    *,
    eval_run_id: str,
    dataset_version: str,
    algorithm_version: str,
    config: dict[str, Any],
    runtime_ms: float,
    precision_score: float | None,
    recall_score: float | None,
    f1_score: float | None,
    false_positives: int,
    false_negatives: int,
    metrics: dict[str, Any],
    experiments: list[tuple[str, str, float, str, str]],
    actor: str = "operator",
) -> None:
    cat_repo.ensure_schema()
    now = _now()
    with connect(immediate=True) as conn:
        conn.execute(
            """INSERT INTO prism_eval_runs
               (eval_run_id, dataset_version, algorithm_version, config_json, executed_at,
                runtime_ms, precision_score, recall_score, f1_score, false_positives, false_negatives, metrics_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                eval_run_id,
                dataset_version,
                algorithm_version,
                canonical_json(config),
                now,
                round(max(0.0, runtime_ms), 2),
                precision_score,
                recall_score,
                f1_score,
                max(0, int(false_positives)),
                max(0, int(false_negatives)),
                canonical_json(metrics),
            ),
        )
        for exp_type, m_name, m_val, unit, notes in experiments:
            conn.execute(
                """INSERT INTO prism_eval_experiment_results
                   (eval_run_id, experiment_type, metric_name, metric_value, unit, notes, recorded_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (eval_run_id, exp_type, m_name, float(m_val), unit, notes, now),
            )
        cat_repo._audit(
            conn,
            "eval_run",
            eval_run_id,
            f"executed_{metrics.get('suite_type', 'eval')}",
            None,
            {"status": metrics.get("status", "passed"), "algorithm_version": algorithm_version},
            now,
            actor=actor,
        )


# ------------------------------------------------------------------ 1. Matching Suites (FR-18.01)


def evaluate_matching_synthetic_persisted(*, actor: str = "operator") -> dict[str, Any]:
    """Run synthetic labeled matching evaluation and enrich its stored metadata with suite_type & environment."""
    env = _runtime_environment()
    result = intel_repo.run_matching_evaluation(
        dataset_version=f"{env['dataset_profile']}@rev-{env['catalogue_revision']}",
        algorithm_version=MATCH_ALGORITHM_VERSION,
    )
    if result.get("status") == "no_examples":
        eval_run_id = "eval-msyn-" + uuid.uuid4().hex[:10]
        metrics = {
            "suite_type": "matching_synthetic",
            "status": "failed",
            "error": "No labeled examples found in prism_eval_match_examples.",
            "is_synthetic": True,
            "environment": env,
        }
        _persist_eval_run(
            eval_run_id=eval_run_id,
            dataset_version=f"{env['dataset_profile']}@rev-{env['catalogue_revision']}",
            algorithm_version=MATCH_ALGORITHM_VERSION,
            config={"suite_type": "matching_synthetic"},
            runtime_ms=0.0,
            precision_score=None,
            recall_score=None,
            f1_score=None,
            false_positives=0,
            false_negatives=0,
            metrics=metrics,
            experiments=[],
            actor=actor,
        )
        return {"eval_run_id": eval_run_id, **metrics}

    # Stamp suite_type='matching_synthetic', status='passed', environment onto the persisted metrics_json.
    eval_run_id = result["eval_run_id"]
    with connect(immediate=True) as conn:
        row = conn.execute("SELECT metrics_json FROM prism_eval_runs WHERE eval_run_id = ?", (eval_run_id,)).fetchone()
        existing = json.loads(row["metrics_json"] or "{}") if row else {}
        existing.update({
            "suite_type": "matching_synthetic",
            "status": "passed",
            "is_synthetic": True,
            "environment": env,
            "evaluated": result["evaluated"],
            "total_including_ambiguous": result["total_including_ambiguous"],
            "note": result["note"],
        })
        conn.execute(
            "UPDATE prism_eval_runs SET config_json = ?, metrics_json = ? WHERE eval_run_id = ?",
            (canonical_json({"suite_type": "matching_synthetic"}), canonical_json(existing), eval_run_id),
        )
    return {**result, "suite_type": "matching_synthetic", "status": "passed", "is_synthetic": True, "environment": env}


def evaluate_matching_adversarial_persisted(*, actor: str = "operator") -> dict[str, Any]:
    """Run the independent 252-pair + 8-cluster adversarial matching benchmark and persist results (FR-18.01)."""
    env = _runtime_environment()
    started = time.perf_counter()
    adv = evaluate_adversarial_suite()
    runtime_ms = round((time.perf_counter() - started) * 1000.0, 2)

    hotels = adv["hotels"]
    rooms = adv["rooms"]
    exps = adv["experiences"]
    clusters = adv["hotel_clusters"]
    total_pairs = adv["total_pair_examples"]
    conf_mat = exps.get("confusion_matrix") or {}
    exp_false_eq = sum(
        int(row.get("equivalent", 0))
        for true_cls, row in conf_mat.items()
        if true_cls != "equivalent" and isinstance(row, dict)
    )

    total_tp = hotels["tp"] + rooms["tp"]
    total_fp = hotels["fp"] + rooms["fp"]
    total_fn = hotels["fn"] + rooms["fn"]
    prec = round(total_tp / (total_tp + total_fp), 4) if (total_tp + total_fp) else 1.0
    rec = round(total_tp / (total_tp + total_fn), 4) if (total_tp + total_fn) else 1.0
    f1 = round(2 * prec * rec / (prec + rec), 4) if (prec + rec) else 0.0

    eval_run_id = "eval-madv-" + uuid.uuid4().hex[:10]
    metrics = {
        "suite_type": "matching_adversarial",
        "status": "passed",
        "is_synthetic": False,
        "benchmark_origin": "independent_handcrafted_adversarial_suite",
        "total_pairs": total_pairs,
        "by_type": {
            "hotel": {
                "precision": hotels["precision"],
                "recall": hotels["recall"],
                "f1": hotels["f1"],
                "tp": hotels["tp"],
                "fp": hotels["fp"],
                "fn": hotels["fn"],
                "tn": hotels["tn"],
                "total": hotels["total"],
                "candidate_generation_recall": hotels.get("candidate_generation_recall"),
                "uncertain_gt_total": hotels.get("uncertain_gt_total", 0),
                "uncertain_gt_captured": hotels.get("uncertain_gt_captured", 0),
            },
            "room": {
                "precision": rooms["precision"],
                "recall": rooms["recall"],
                "f1": rooms["f1"],
                "tp": rooms["tp"],
                "fp": rooms["fp"],
                "fn": rooms["fn"],
                "tn": rooms["tn"],
                "total": rooms["total"],
                "uncertain_gt_total": rooms.get("uncertain_gt_total", 0),
                "uncertain_gt_captured": rooms.get("uncertain_gt_captured", 0),
            },
            "experience": {
                "macro_f1": exps["macro_f1"],
                "accuracy": exps["multiclass_accuracy"],
                "candidate_generation_recall": exps.get("candidate_generation_recall"),
                "total": exps["total"],
                "per_class": exps["per_class"],
                "false_equivalent_merges": exp_false_eq,
            },
        },
        "clusters": clusters,
        "environment": env,
        "note": adv["note"],
    }
    experiments = [
        ("matching_quality", "adversarial_hotel_f1", hotels["f1"], "ratio", "Independent 252-pair adversarial suite"),
        ("matching_quality", "adversarial_room_f1", rooms["f1"], "ratio", "Independent room equivalence evaluation"),
        ("matching_quality", "adversarial_experience_macro_f1", exps["macro_f1"], "ratio", "Independent 5-class experience fingerprint"),
        ("matching_quality", "adversarial_false_merges", float(total_fp), "count", "Total false merges across hotel/room adversarial pairs"),
    ]
    _persist_eval_run(
        eval_run_id=eval_run_id,
        dataset_version="adversarial-suite-252p-8c",
        algorithm_version=MATCH_ALGORITHM_VERSION,
        config={"suite_type": "matching_adversarial", "total_pairs": total_pairs},
        runtime_ms=runtime_ms,
        precision_score=prec,
        recall_score=rec,
        f1_score=f1,
        false_positives=total_fp,
        false_negatives=total_fn,
        metrics=metrics,
        experiments=experiments,
        actor=actor,
    )
    return {
        "eval_run_id": eval_run_id,
        "dataset_version": "adversarial-suite-252p-8c",
        "algorithm_version": MATCH_ALGORITHM_VERSION,
        "runtime_ms": runtime_ms,
        "precision": prec,
        "recall": rec,
        "f1": f1,
        "fp": total_fp,
        "fn": total_fn,
        **metrics,
    }


# ------------------------------------------------------------------ 2. Ranking NDCG@k vs Price-First Baseline & Comparable Price Competitiveness (FR-18.02, AC-18.03)


def _compute_comparable_price_competitiveness(conn) -> dict[str, Any]:
    """Compare supplier price competitiveness STRICTLY within comparable contexts (FR-18.02).

    Comparable context = same (canonical_property_id, room_group_id, refundable_status, meal_plan)
    with at least 2 distinct active suppliers offering confirmed all-in INR prices.
    Never compares across different properties, rooms, meal plans, or cancellation policies!
    """
    rows = conn.execute(
        """SELECT o.canonical_id, o.room_group_id,
                  COALESCE(rp.refundable_status, 'unknown') AS refundable_status,
                  COALESCE(lower(trim(rp.meal_plan)), 'room_only') AS meal_plan,
                  o.supplier, MIN(o.total_price) AS best_price
           FROM prism_offers o
           LEFT JOIN prism_hotel_rate_plans rp ON rp.offer_id = o.offer_id
           WHERE o.kind = 'hotel' AND o.active = 1 AND o.available = 1
             AND o.total_price IS NOT NULL AND o.room_group_id IS NOT NULL
           GROUP BY o.canonical_id, o.room_group_id, refundable_status, meal_plan, o.supplier"""
    ).fetchall()

    buckets: dict[tuple[str, str, str, str], list[tuple[str, int]]] = defaultdict(list)
    for r in rows:
        key = (r["canonical_id"], r["room_group_id"], r["refundable_status"], r["meal_plan"])
        buckets[key].append((r["supplier"], int(r["best_price"])))

    comparable_buckets = {k: v for k, v in buckets.items() if len(v) >= 2}
    supplier_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"comparable_buckets": 0, "cheapest_wins": 0, "spread_pct_sum": 0.0, "gap_inr_sum": 0}
    )
    spreads: list[float] = []
    for entries in comparable_buckets.values():
        min_p = min(p for _, p in entries)
        max_p = max(p for _, p in entries)
        if min_p > 0:
            spreads.append(((max_p - min_p) / min_p) * 100.0)
        for sup, price in entries:
            st = supplier_stats[sup]
            st["comparable_buckets"] += 1
            if price == min_p:
                st["cheapest_wins"] += 1
            st["gap_inr_sum"] += (price - min_p)
            st["spread_pct_sum"] += (((price - min_p) / min_p) * 100.0) if min_p > 0 else 0.0

    by_supplier = []
    for sup, st in sorted(supplier_stats.items()):
        n = st["comparable_buckets"]
        by_supplier.append({
            "supplier": sup,
            "comparable_contexts": n,
            "cheapest_win_rate": round(st["cheapest_wins"] / n, 4) if n else 0.0,
            "avg_gap_above_lowest_inr": round(st["gap_inr_sum"] / n, 1) if n else 0.0,
            "avg_gap_above_lowest_pct": round(st["spread_pct_sum"] / n, 2) if n else 0.0,
        })
    by_supplier.sort(key=lambda x: (-x["cheapest_win_rate"], x["avg_gap_above_lowest_pct"], x["supplier"]))
    return {
        "comparable_context_definition": "(canonical_property_id, room_group_id, refundable_status, meal_plan) with >= 2 suppliers",
        "comparable_bucket_count": len(comparable_buckets),
        "avg_cross_supplier_spread_pct": round(sum(spreads) / len(spreads), 2) if spreads else 0.0,
        "by_supplier": by_supplier,
    }


def _detect_ranking_split_leakage(
    cases_by_split: dict[str, list[tuple[str, list[str], dict[str, float]]]],
    canonical_by_offer: dict[str, str],
) -> dict[str, Any]:
    """Verify zero candidate-offer, canonical-property, or case-signature leakage across splits (AC-24.01)."""
    train_items = cases_by_split.get("train") or []
    val_items = cases_by_split.get("validation") or []
    test_items = cases_by_split.get("test") or []
    held_out_items = [*val_items, *test_items]

    def _collect(items: list[tuple[str, list[str], dict[str, float]]]) -> tuple[set[str], set[str], set[str]]:
        oids: set[str] = set()
        cprops: set[str] = set()
        sigs: set[str] = set()
        for _, cids, judgments in items:
            oids.update(cids)
            for oid in cids:
                cid = canonical_by_offer.get(oid)
                if cid:
                    cprops.add(cid)
            sig = hashlib.sha256(canonical_json({"c": sorted(cids), "j": judgments}).encode("utf-8")).hexdigest()[:16]
            sigs.add(sig)
        return oids, cprops, sigs

    tr_o, tr_p, tr_s = _collect(train_items)
    ho_o, ho_p, ho_s = _collect(held_out_items)
    va_o, va_p, va_s = _collect(val_items)
    te_o, te_p, te_s = _collect(test_items)

    tr_ho_offers = sorted(tr_o & ho_o)
    tr_ho_props = sorted(tr_p & ho_p)
    tr_ho_sigs = sorted(tr_s & ho_s)
    va_te_offers = sorted(va_o & te_o)
    va_te_props = sorted(va_p & te_p)

    # Leakage occurs whenever train shares any offer, canonical property, or case signature with held-out splits
    # OR when validation and test share candidate offers/properties when train is also present.
    leakage = bool(
        tr_ho_offers
        or tr_ho_props
        or tr_ho_sigs
        or (train_items and (va_te_offers or va_te_props))
    )
    return {
        "leakage_detected": leakage,
        "train_held_out_offer_overlap_count": len(tr_ho_offers),
        "train_held_out_property_overlap_count": len(tr_ho_props),
        "train_held_out_duplicate_case_count": len(tr_ho_sigs),
        "validation_test_offer_overlap_count": len(va_te_offers),
        "validation_test_property_overlap_count": len(va_te_props),
        "sample_overlapping_offers": tr_ho_offers[:5] or va_te_offers[:5],
        "sample_overlapping_properties": tr_ho_props[:5] or va_te_props[:5],
    }


def _count_ineligible_positive_labels(
    offers: list[dict[str, Any]],
    eligible_ids: set[str],
    judgments: dict[str, float],
) -> int:
    return sum(
        1
        for o in offers
        if o["id"] not in eligible_ids and float(judgments.get(o["id"], 0.0)) > 0.0
    )


def evaluate_ranking_vs_baseline(*, dataset_split: str | None = None, actor: str = "operator") -> dict[str, Any]:
    """Evaluate PRISM ranker vs price-first baseline on identical prism_eval_ranking_cases (FR-18.02, AC-18.03)."""
    cat_repo.ensure_schema()
    env = _runtime_environment()
    started = time.perf_counter()

    with connect() as conn:
        if dataset_split:
            case_rows = conn.execute(
                "SELECT * FROM prism_eval_ranking_cases WHERE dataset_split = ? ORDER BY case_id",
                (dataset_split,),
            ).fetchall()
        else:
            case_rows = conn.execute("SELECT * FROM prism_eval_ranking_cases ORDER BY case_id").fetchall()

        all_candidate_ids: set[str] = set()
        parsed_cases = []
        for r in case_rows:
            cids = json.loads(r["candidate_ids_json"] or "[]")
            judgments = json.loads(r["relevance_judgments_json"] or "{}")
            ctx = json.loads(r["search_context_json"] or "{}")
            all_candidate_ids.update(cids)
            parsed_cases.append((r, ctx, cids, judgments))

        offers_by_id: dict[str, dict[str, Any]] = {}
        canonical_by_offer: dict[str, str] = {}
        if all_candidate_ids:
            # Playbook §13: json_each(?) avoids unbounded IN lists
            for orow in conn.execute(
                "SELECT offer_id, canonical_id, normalized_json FROM prism_offers WHERE offer_id IN (SELECT value FROM json_each(?))",
                (json.dumps(sorted(all_candidate_ids)),),
            ).fetchall():
                offers_by_id[orow["offer_id"]] = json.loads(orow["normalized_json"])
                if orow["canonical_id"]:
                    canonical_by_offer[orow["offer_id"]] = orow["canonical_id"]

        price_comp = _compute_comparable_price_competitiveness(conn)

    if not parsed_cases:
        eval_run_id = "eval-rank-" + uuid.uuid4().hex[:10]
        metrics = {
            "suite_type": "ranking",
            "status": "failed",
            "error": "No labeled ranking cases found in prism_eval_ranking_cases.",
            "same_dataset_and_constraints": True,
            "comparable_price_competitiveness": price_comp,
            "environment": env,
        }
        _persist_eval_run(
            eval_run_id=eval_run_id,
            dataset_version=f"{env['dataset_profile']}@rev-{env['catalogue_revision']}",
            algorithm_version=RANKING_VERSION,
            config={"suite_type": "ranking", "dataset_split": dataset_split},
            runtime_ms=round((time.perf_counter() - started) * 1000.0, 2),
            precision_score=None,
            recall_score=None,
            f1_score=None,
            false_positives=0,
            false_negatives=0,
            metrics=metrics,
            experiments=[],
            actor=actor,
        )
        return {"eval_run_id": eval_run_id, **metrics}

    # Hydrate live Trust Radar scores once (single-query Playbook §15!) for real PRISM ranking.
    trust_map = {t["supplier_name"]: t["trust_score"] for t in intel_repo.compute_supplier_trust()}

    prism_ndcg3: list[float] = []
    prism_ndcg5: list[float] = []
    prism_mrr: list[float] = []
    base_ndcg3: list[float] = []
    base_ndcg5: list[float] = []
    base_mrr: list[float] = []
    wins = ties = losses = 0
    by_split: dict[str, dict[str, list[float]]] = defaultdict(
        lambda: {"prism_ndcg3": [], "base_ndcg3": [], "prism_ndcg5": [], "base_ndcg5": []}
    )
    evaluated_cases = 0
    ineligible_positive_labels = 0
    cases_by_split_for_audit: dict[str, list[tuple[str, list[str], dict[str, float]]]] = defaultdict(list)

    for row, ctx, cids, judgments in parsed_cases:
        # Filter both rankers to the EXACT same present candidate pool (AC-18.03)
        present_offers = []
        for cid in cids:
            off = offers_by_id.get(cid)
            if off is not None:
                o_copy = dict(off)
                if o_copy.get("supplier") in trust_map:
                    o_copy["trust_score"] = trust_map[o_copy["supplier"]]
                present_offers.append(o_copy)
        if len(present_offers) < 2:
            continue
        evaluated_cases += 1

        # Build identical candidate context for PRISM ranker vs Price-First Baseline
        dest_name = str(ctx.get("destination") or "Bali").title()
        prefs = Preferences(
            destination=dest_name,
            start_date="2027-04-10",
            days=int(ctx.get("days") or 4),
            adults=int(ctx.get("adults") or 2),
            budget=int(ctx.get("budget") or 65000),
            flexible_cancellation=True,
            min_quality=3.0,
        )
        mini_inv = {
            "hotels": present_offers,
            "experiences": [],
            "hotel_groups": [{"id": "eval-group", "name": "Eval Group", "confidence": 1.0, "evidence": [], "offers": present_offers}],
            "experience_groups": [],
            "hotel_positions": {},
            "core": {},
            "duplicate_pairs": frozenset(),
            "catalogue_revision": env["catalogue_revision"],
        }
        planner = _Planner(prefs, mini_inv)
        ranked_group = planner.ranked_groups(planner.properties, hotels=True)[0]
        prism_order = [o["id"] for o in ranked_group["offers"]]

        # Price-first baseline on EXACT same candidate pool & availability rule
        eligible_ids = {o["id"] for o in ranked_group["offers"] if o.get("eligible")}
        ineligible_positive_labels += _count_ineligible_positive_labels(present_offers, eligible_ids, judgments)
        cases_by_split_for_audit[row["dataset_split"]].append(
            (row["case_id"], [o["id"] for o in present_offers], judgments)
        )
        baseline_order = [
            o["id"]
            for o in sorted(
                present_offers,
                key=lambda o: (
                    o["id"] not in eligible_ids,
                    o["total_price"] if _whole(o.get("total_price")) else 10**12,
                    o["id"],
                ),
            )
        ]

        p3 = _ndcg_at_k(prism_order, judgments, 3)
        p5 = _ndcg_at_k(prism_order, judgments, 5)
        pm = _mrr(prism_order, judgments)
        b3 = _ndcg_at_k(baseline_order, judgments, 3)
        b5 = _ndcg_at_k(baseline_order, judgments, 5)
        bm = _mrr(baseline_order, judgments)

        prism_ndcg3.append(p3)
        prism_ndcg5.append(p5)
        prism_mrr.append(pm)
        base_ndcg3.append(b3)
        base_ndcg5.append(b5)
        base_mrr.append(bm)

        sp = row["dataset_split"]
        by_split[sp]["prism_ndcg3"].append(p3)
        by_split[sp]["base_ndcg3"].append(b3)
        by_split[sp]["prism_ndcg5"].append(p5)
        by_split[sp]["base_ndcg5"].append(b5)

        if round(p5, 4) > round(b5, 4):
            wins += 1
        elif round(p5, 4) < round(b5, 4):
            losses += 1
        else:
            ties += 1

    runtime_ms = round((time.perf_counter() - started) * 1000.0, 2)
    mean_p3 = round(sum(prism_ndcg3) / len(prism_ndcg3), 4) if prism_ndcg3 else 0.0
    mean_p5 = round(sum(prism_ndcg5) / len(prism_ndcg5), 4) if prism_ndcg5 else 0.0
    mean_pm = round(sum(prism_mrr) / len(prism_mrr), 4) if prism_mrr else 0.0
    mean_b3 = round(sum(base_ndcg3) / len(base_ndcg3), 4) if base_ndcg3 else 0.0
    mean_b5 = round(sum(base_ndcg5) / len(base_ndcg5), 4) if base_ndcg5 else 0.0
    mean_bm = round(sum(base_mrr) / len(base_mrr), 4) if base_mrr else 0.0

    split_summary = {
        sp: {
            "cases": len(vals["prism_ndcg5"]),
            "prism_ndcg3": round(sum(vals["prism_ndcg3"]) / len(vals["prism_ndcg3"]), 4),
            "baseline_ndcg3": round(sum(vals["base_ndcg3"]) / len(vals["base_ndcg3"]), 4),
            "prism_ndcg5": round(sum(vals["prism_ndcg5"]) / len(vals["prism_ndcg5"]), 4),
            "baseline_ndcg5": round(sum(vals["base_ndcg5"]) / len(vals["base_ndcg5"]), 4),
        }
        for sp, vals in sorted(by_split.items())
        if vals["prism_ndcg5"]
    }

    split_hygiene = _detect_ranking_split_leakage(cases_by_split_for_audit, canonical_by_offer)
    beats_baseline = bool(mean_p5 >= mean_b5 and mean_p3 >= mean_b3)
    rank_errors: list[str] = []
    if evaluated_cases == 0:
        rank_errors.append("No ranking cases had >= 2 resolvable candidates.")
    if ineligible_positive_labels > 0:
        rank_errors.append(
            f"Label hygiene violation: {ineligible_positive_labels} ineligible offer(s) labeled with relevance > 0."
        )
    if split_hygiene["leakage_detected"]:
        rank_errors.append(
            "Split hygiene violation: train/held-out ranking cases share overlapping offers, properties, or case signatures."
        )
    if evaluated_cases >= 6 and mean_p5 < mean_b5:
        rank_errors.append(
            f"{RANKING_VERSION} regressed below {PRICE_BASELINE_VERSION} on NDCG@5 ({mean_p5:.4f} < {mean_b5:.4f})."
        )
    rank_status = "failed" if rank_errors else "passed"

    eval_run_id = "eval-rank-" + uuid.uuid4().hex[:10]
    metrics = {
        "suite_type": "ranking",
        "status": rank_status,
        **({"error": " ".join(rank_errors)} if rank_errors else {}),
        "is_synthetic": True,
        "same_dataset_and_constraints": True,
        "beats_baseline": beats_baseline,
        "ineligible_positive_labels": ineligible_positive_labels,
        "split_hygiene": split_hygiene,
        "cases_evaluated": evaluated_cases,
        "prism_ranker": {
            "algorithm_version": RANKING_VERSION,
            "ndcg_at_3": mean_p3,
            "ndcg_at_5": mean_p5,
            "mrr": mean_pm,
        },
        "price_first_baseline": {
            "algorithm_version": PRICE_BASELINE_VERSION,
            "ndcg_at_3": mean_b3,
            "ndcg_at_5": mean_b5,
            "mrr": mean_bm,
        },
        "delta_vs_baseline": {
            "ndcg_at_3": round(mean_p3 - mean_b3, 4),
            "ndcg_at_5": round(mean_p5 - mean_b5, 4),
            "mrr": round(mean_pm - mean_bm, 4),
            "wins": wins,
            "ties": ties,
            "losses": losses,
        },
        "by_split": split_summary,
        "comparable_price_competitiveness": price_comp,
        "environment": env,
        "note": (
            "Offline NDCG@k evaluated on identical prism_eval_ranking_cases and availability constraints. "
            "Does not claim live booking conversion uplift."
        ),
    }
    experiments = [
        ("ranking_quality", "prism_ndcg_at_3", mean_p3, "ratio", f"{RANKING_VERSION} on {evaluated_cases} cases"),
        ("ranking_quality", "prism_ndcg_at_5", mean_p5, "ratio", f"{RANKING_VERSION} on {evaluated_cases} cases"),
        ("ranking_quality", "price_baseline_ndcg_at_3", mean_b3, "ratio", f"{PRICE_BASELINE_VERSION} on identical cases"),
        ("ranking_quality", "price_baseline_ndcg_at_5", mean_b5, "ratio", f"{PRICE_BASELINE_VERSION} on identical cases"),
        (
            "price_competitiveness",
            "avg_comparable_spread_pct",
            price_comp["avg_cross_supplier_spread_pct"],
            "percent",
            f"Across {price_comp['comparable_bucket_count']} strictly comparable hotel/room/policy buckets",
        ),
    ]
    _persist_eval_run(
        eval_run_id=eval_run_id,
        dataset_version=f"{env['dataset_profile']}@rev-{env['catalogue_revision']}",
        algorithm_version=RANKING_VERSION,
        config={"suite_type": "ranking", "baseline": PRICE_BASELINE_VERSION, "dataset_split": dataset_split},
        runtime_ms=runtime_ms,
        precision_score=None,
        recall_score=None,
        f1_score=None,
        false_positives=0,
        false_negatives=0,
        metrics=metrics,
        experiments=experiments,
        actor=actor,
    )
    return {"eval_run_id": eval_run_id, "runtime_ms": runtime_ms, **metrics}


# ------------------------------------------------------------------ 3. Optimizer Feasibility, Oracle Agreement & Latency (FR-18.03)


def _run_exact_oracle_agreement_check() -> dict[str, Any]:
    """Independent exact-scope brute-force oracle check on the deterministic Bali fixture (FR-18.03)."""
    inv = load_inventory()
    prefs = Preferences(
        destination="Bali",
        start_date="2027-04-10",
        days=4,
        adults=2,
        budget=65000,
        interests=["nature", "culture", "relaxation"],
        pace="balanced",
        flexible_cancellation=True,
        min_quality=3.0,
    ).model_dump()
    disc = discover(prefs, inv)
    planner = _Planner(prefs, inv)

    # Independent exhaustive enumeration over all eligible (hotel, experience_set) at target count
    from itertools import combinations

    eligible_h = planner.eligible_hotels
    eligible_e = planner.eligible_experiences
    oracle_feasible: list[dict[str, Any]] = []
    for k in range(min(planner.target, len(eligible_e)), 0, -1):
        for h in eligible_h:
            for combo in combinations(eligible_e, k):
                if planner._duplicate_coverage(combo) is not None:
                    continue
                p = planner.plan(h, list(combo), locks=(), search=False)
                if p["feasible"]:
                    oracle_feasible.append(p)
        if oracle_feasible:
            break

    if not oracle_feasible or not disc["plans"]:
        return {
            "checked": True,
            "oracle_feasible_count": len(oracle_feasible),
            "budget_total_agrees": False,
            "balanced_fit_agrees": False,
            "agreement_rate": 0.0,
            "optimality_scope": disc.get("optimality_scope"),
        }

    oracle_min_total = min(p["metrics"]["total"] for p in oracle_feasible)
    oracle_max_fit = max(p["metrics"]["fit_score"] for p in oracle_feasible)
    disc_budget = next((p for p in disc["plans"] if p["label"] == "Budget Optimized"), disc["plans"][0])
    disc_best_fit = max(p["metrics"]["fit_score"] for p in disc["plans"])
    budget_ok = disc_budget["metrics"]["total"] == oracle_min_total
    fit_ok = abs(disc_best_fit - oracle_max_fit) < 0.01
    agreement = 1.0 if (budget_ok and fit_ok) else (0.5 if (budget_ok or fit_ok) else 0.0)
    return {
        "checked": True,
        "fixture": "data/prism/bali.json",
        "optimality_scope": disc.get("optimality_scope"),
        "oracle_feasible_count": len(oracle_feasible),
        "oracle_min_total_inr": oracle_min_total,
        "optimizer_min_total_inr": disc_budget["metrics"]["total"],
        "budget_total_agrees": budget_ok,
        "oracle_max_fit": oracle_max_fit,
        "optimizer_max_fit": disc_best_fit,
        "balanced_fit_agrees": fit_ok,
        "agreement_rate": agreement,
    }


def evaluate_optimizer_and_latency(
    *,
    destinations: list[str] | None = None,
    reps: int = 2,
    actor: str = "operator",
) -> dict[str, Any]:
    """Measure real optimizer feasibility, schedule-memo efficiency, oracle agreement & latencies (FR-18.03)."""
    cat_repo.ensure_schema()
    env = _runtime_environment()
    started = time.perf_counter()

    dest_list = destinations or [d["name"] for d in intel_repo.list_destinations()] or ["Bali"]
    # Keep default interactive lab run snappy (up to 6 destinations * reps)
    dest_list = dest_list[:6]
    safe_reps = max(1, min(5, int(reps)))

    discover_samples: list[float] = []
    trust_samples: list[float] = []
    feasible_runs = 0
    total_runs = 0
    scope_counts: dict[str, int] = defaultdict(int)
    sched_calls_total = 0
    sched_hits_total = 0
    per_destination: list[dict[str, Any]] = []

    for dest in dest_list:
        prefs = Preferences(
            destination=dest,
            start_date="2027-04-10",
            days=4,
            adults=2,
            budget=120000,
            interests=["nature", "culture", "food"],
            pace="balanced",
            flexible_cancellation=True,
            min_quality=3.0,
        ).model_dump()
        # Warm snapshot once, then measure dated overlay + optimizer
        dest_times: list[float] = []
        last_disc = None
        for _ in range(safe_reps):
            t0 = time.perf_counter()
            snap = cat_repo.load_persisted_snapshot(
                destination=dest,
                start_date=prefs["start_date"],
                days=prefs["days"],
                adults=prefs["adults"],
            )
            last_disc = discover(prefs, snap)
            elapsed = (time.perf_counter() - t0) * 1000.0
            discover_samples.append(elapsed)
            dest_times.append(elapsed)
            total_runs += 1
            if last_disc.get("plans"):
                feasible_runs += 1
            scope_counts[last_disc.get("optimality_scope") or "unknown"] += 1
            stats = last_disc.get("solver_stats") or {}
            sched_calls_total += int(stats.get("schedule_calls") or 0)
            sched_hits_total += int(stats.get("schedule_cache_hits") or 0)

        per_destination.append({
            "destination": dest,
            "feasible": bool(last_disc and last_disc.get("plans")),
            "plans_returned": len(last_disc["plans"]) if last_disc else 0,
            "optimality_scope": last_disc.get("optimality_scope") if last_disc else None,
            "recommended_total_inr": last_disc["recommended"]["metrics"]["total"] if (last_disc and last_disc.get("recommended")) else None,
            "p50_ms": _percentiles(dest_times)["p50_ms"],
        })

    for _ in range(3):
        t0 = time.perf_counter()
        intel_repo.compute_supplier_trust()
        trust_samples.append((time.perf_counter() - t0) * 1000.0)

    oracle = _run_exact_oracle_agreement_check()
    runtime_ms = round((time.perf_counter() - started) * 1000.0, 2)
    disc_lat = _percentiles(discover_samples)
    trust_lat = _percentiles(trust_samples)
    feasibility_rate = round(feasible_runs / total_runs, 4) if total_runs else 0.0
    memo_hit_rate = round(sched_hits_total / sched_calls_total, 4) if sched_calls_total else 0.0

    eval_run_id = "eval-opt-" + uuid.uuid4().hex[:10]
    metrics = {
        "suite_type": "optimizer",
        "status": "passed" if oracle["agreement_rate"] >= 1.0 else "failed",
        "is_synthetic": True,
        "runs_executed": total_runs,
        "feasibility_rate": feasibility_rate,
        "optimality_scope_distribution": dict(scope_counts),
        "schedule_memo_stats": {
            "schedule_calls": sched_calls_total,
            "schedule_cache_hits": sched_hits_total,
            "hit_rate": memo_hit_rate,
        },
        "oracle_agreement": oracle,
        "latencies": {
            "discover_and_optimize": disc_lat,
            "trust_radar_single_query": trust_lat,
        },
        "per_destination": per_destination,
        "environment": env,
        "note": "Local wall-clock measurements on active SQLite database; not production multi-tenant SLA latency.",
    }
    experiments = [
        ("optimization_runtime", "discover_p50_ms", disc_lat["p50_ms"], "ms", f"Warm discover+optimize across {len(dest_list)} destinations"),
        ("optimization_runtime", "discover_p95_ms", disc_lat["p95_ms"], "ms", f"p95 over {total_runs} runs"),
        ("optimization_runtime", "optimizer_feasibility_rate", feasibility_rate, "ratio", "Fraction of test queries returning >=1 feasible plan"),
        ("optimization_runtime", "exact_oracle_agreement", oracle["agreement_rate"], "ratio", "Exact-scope brute-force oracle check on Bali fixture"),
        ("search_latency", "trust_radar_p50_ms", trust_lat["p50_ms"], "ms", "Single-query GROUP BY Trust Radar aggregation"),
    ]
    _persist_eval_run(
        eval_run_id=eval_run_id,
        dataset_version=f"{env['dataset_profile']}@rev-{env['catalogue_revision']}",
        algorithm_version="prism-planner-v2",
        config={"suite_type": "optimizer", "destinations": dest_list, "reps": safe_reps},
        runtime_ms=runtime_ms,
        precision_score=None,
        recall_score=None,
        f1_score=None,
        false_positives=0,
        false_negatives=0,
        metrics=metrics,
        experiments=experiments,
        actor=actor,
    )
    return {"eval_run_id": eval_run_id, "runtime_ms": runtime_ms, **metrics}


# ------------------------------------------------------------------ 4. Operational Quality & Honest Pilot Metrics (FR-18.04)


def compute_operational_and_pilot_metrics() -> dict[str, Any]:
    """Compute sample operational metrics with explicit denominators and zero fabricated conversion claims (FR-18.04)."""
    cat_repo.ensure_schema()
    with connect() as conn:
        active_hotel_offers = conn.execute(
            "SELECT COUNT(*) FROM prism_offers WHERE kind = 'hotel' AND active = 1"
        ).fetchone()[0]
        canonical_hotels = conn.execute(
            "SELECT COUNT(*) FROM prism_canonical_properties WHERE active_status = 'active'"
        ).fetchone()[0]
        multi_supplier_hotels = conn.execute(
            """SELECT COUNT(*) FROM (
                   SELECT canonical_id FROM prism_offers
                   WHERE kind = 'hotel' AND active = 1
                   GROUP BY canonical_id HAVING COUNT(DISTINCT supplier) >= 2
               )"""
        ).fetchone()[0]
        active_exp_offers = conn.execute(
            "SELECT COUNT(*) FROM prism_offers WHERE kind = 'experience' AND active = 1"
        ).fetchone()[0]
        canonical_exps = conn.execute(
            "SELECT COUNT(*) FROM prism_experience_groups WHERE active_status = 'active'"
        ).fetchone()[0]

        reval_rows = conn.execute(
            "SELECT outcome_class, COUNT(*) AS cnt FROM prism_quote_revalidation_events GROUP BY outcome_class"
        ).fetchall()
        reval_counts = {r["outcome_class"]: r["cnt"] for r in reval_rows}
        reval_total = sum(reval_counts.values())

        op_rows = conn.execute(
            "SELECT event_type, COUNT(*) AS cnt FROM prism_supplier_operational_events GROUP BY event_type"
        ).fetchall()
        op_counts = {r["event_type"]: r["cnt"] for r in op_rows}

    # Exact duplicate consolidation ratio (explicitly sample consolidation, NOT conversion!)
    dup_removed = max(0, active_hotel_offers - canonical_hotels)
    dup_rate = round(dup_removed / active_hotel_offers, 4) if active_hotel_offers else None

    # Live revalidation drift vs synthetic operational drift (clearly separated!)
    reval_failures = (
        reval_counts.get("unavailable", 0)
        + reval_counts.get("expired", 0)
        + reval_counts.get("error", 0)
    )
    reval_price_drift = reval_counts.get("price_increased", 0) + reval_counts.get("price_decreased", 0)

    op_quote_den = op_counts.get("quote_returned", 0) + op_counts.get("price_changed_revalidation", 0)
    op_price_drift = op_counts.get("price_changed_revalidation", 0)
    op_avail_den = op_counts.get("quote_returned", 0) + op_counts.get("availability_changed", 0)
    op_avail_fail = op_counts.get("availability_changed", 0)

    return {
        "sample_consolidation": {
            "active_hotel_offers": active_hotel_offers,
            "canonical_properties": canonical_hotels,
            "multi_supplier_properties": multi_supplier_hotels,
            "offers_consolidated": dup_removed,
            "consolidation_ratio": dup_rate,
            "denominator": active_hotel_offers,
            "formula": "(active_hotel_offers - canonical_properties) / active_hotel_offers",
            "active_experience_offers": active_exp_offers,
            "canonical_experience_groups": canonical_exps,
            "note": "Sample inventory deduplication only; never implies booking conversion uplift.",
        },
        "revalidation_live_ledger": {
            "total_rechecks": reval_total,
            "recheck_failure_rate": round(reval_failures / reval_total, 4) if reval_total else None,
            "recheck_failure_numerator": reval_failures,
            "price_drift_rate": round(reval_price_drift / reval_total, 4) if reval_total else None,
            "price_drift_numerator": reval_price_drift,
            "denominator": reval_total,
            "note": (
                "Computed from persisted prism_quote_revalidation_events."
                if reval_total
                else "No saved-itinerary revalidation checks have been executed yet (denominator = 0)."
            ),
        },
        "operational_event_ledger_synthetic": {
            "is_synthetic": True,
            "price_drift_rate": round(op_price_drift / op_quote_den, 4) if op_quote_den else None,
            "price_drift_numerator": op_price_drift,
            "price_drift_denominator": op_quote_den,
            "availability_change_rate": round(op_avail_fail / op_avail_den, 4) if op_avail_den else None,
            "availability_change_numerator": op_avail_fail,
            "availability_change_denominator": op_avail_den,
        },
        "pilot_only_metrics": {
            "search_to_book_conversion": {
                "value": None,
                "denominator": 0,
                "status": "requires_authorized_pilot",
                "note": "Requires controlled live pilot traffic; never inferred from offline deduplication or NDCG.",
            },
            "time_to_decision_seconds": {
                "value": None,
                "denominator": 0,
                "status": "requires_authorized_pilot",
                "note": "Requires live traveler session telemetry in an authorized pilot.",
            },
        },
    }


# ------------------------------------------------------------------ 4B. Feature #24 ML Ranking Train / Held-Out Eval & Feature #28 Reoptimization Equivalence


def evaluate_ml_ranking_persisted(*, actor: str = "operator") -> dict[str, Any]:
    """Train Pairwise LTR strictly on train split and evaluate on held-out validation/test splits (FR-24.01..04, AC-24.01..03)."""
    cat_repo.ensure_schema()
    env = _runtime_environment()
    started = time.perf_counter()

    with connect() as conn:
        case_rows = conn.execute("SELECT * FROM prism_eval_ranking_cases ORDER BY case_id").fetchall()
        all_cids: set[str] = set()
        parsed = []
        for r in case_rows:
            cids = json.loads(r["candidate_ids_json"] or "[]")
            judgments = json.loads(r["relevance_judgments_json"] or "{}")
            ctx = json.loads(r["search_context_json"] or "{}")
            all_cids.update(cids)
            parsed.append((r, ctx, cids, judgments))
        offers_by_id: dict[str, dict[str, Any]] = {}
        canonical_by_offer: dict[str, str] = {}
        if all_cids:
            for orow in conn.execute(
                "SELECT offer_id, canonical_id, normalized_json FROM prism_offers WHERE offer_id IN (SELECT value FROM json_each(?))",
                (json.dumps(sorted(all_cids)),),
            ).fetchall():
                offers_by_id[orow["offer_id"]] = json.loads(orow["normalized_json"])
                if orow["canonical_id"]:
                    canonical_by_offer[orow["offer_id"]] = orow["canonical_id"]

    trust_map = {t["supplier_name"]: t["trust_score"] for t in intel_repo.compute_supplier_trust()}

    train_cases: list[dict[str, Any]] = []
    held_out_cases: list[tuple[Any, dict[str, Any], list[dict[str, Any]], dict[str, float]]] = []
    cases_by_split_for_audit: dict[str, list[tuple[str, list[str], dict[str, float]]]] = defaultdict(list)
    train_ineligible_pos = 0
    for r, ctx, cids, judgments in parsed:
        present = []
        for cid in cids:
            off = offers_by_id.get(cid)
            if off is not None:
                oc = dict(off)
                if oc.get("supplier") in trust_map:
                    oc["trust_score"] = trust_map[oc["supplier"]]
                present.append(oc)
        if len(present) < 2:
            continue
        cases_by_split_for_audit[r["dataset_split"]].append(
            (r["case_id"], [o["id"] for o in present], judgments)
        )
        if r["dataset_split"] == "train":
            elig_ids_tr = {
                o["id"] for o in present
                if o.get("available") is True
                and o.get("currency", "INR") == "INR"
                and _whole(o.get("total_price")) and o["total_price"] > 0
                and isinstance(o.get("quality"), (int, float)) and 3.0 <= float(o["quality"]) <= 5.0
                and isinstance(o.get("lat"), (int, float)) and isinstance(o.get("lng"), (int, float))
                and _whole((o.get("room") or {}).get("occupancy")) and (o.get("room") or {}).get("occupancy", 0) > 0
            }
            train_ineligible_pos += _count_ineligible_positive_labels(present, elig_ids_tr, judgments)
            train_cases.append({"case_id": r["case_id"], "offers": present, "judgments": judgments})
        else:
            held_out_cases.append((r, ctx, present, judgments))

    # AC-24.01 hard leakage gate: assert zero candidate, canonical-property, or case-signature overlap across splits!
    split_hygiene = _detect_ranking_split_leakage(cases_by_split_for_audit, canonical_by_offer)
    if split_hygiene["leakage_detected"] or train_ineligible_pos > 0:
        if split_hygiene["leakage_detected"]:
            reason = (
                "AC-24.01 data leakage detected across ranking splits "
                f"(train/held-out offer_overlap={split_hygiene['train_held_out_offer_overlap_count']}, "
                f"property_overlap={split_hygiene['train_held_out_property_overlap_count']}, "
                f"duplicate_cases={split_hygiene['train_held_out_duplicate_case_count']}, "
                f"val/test offer_overlap={split_hygiene['validation_test_offer_overlap_count']}, "
                f"val/test property_overlap={split_hygiene['validation_test_property_overlap_count']}). "
                "Training aborted; active ML ranking state unchanged."
            )
        else:
            reason = (
                f"AC-24.02 label hygiene violation: {train_ineligible_pos} ineligible offer(s) in train split "
                "labeled with relevance > 0. Training aborted."
            )
        eval_run_id = "eval-ml-" + uuid.uuid4().hex[:10]
        metrics = {
            "suite_type": "ml_ranking",
            "status": "failed",
            "error": reason,
            "leakage_detected": split_hygiene["leakage_detected"],
            "split_hygiene": split_hygiene,
            "ineligible_positive_labels": train_ineligible_pos,
            "train_cases": len(train_cases),
            "held_out_cases": len(held_out_cases),
            "no_leakage_enforced": not split_hygiene["leakage_detected"],
            "environment": env,
        }
        _persist_eval_run(
            eval_run_id=eval_run_id,
            dataset_version=f"{env['dataset_profile']}@rev-{env['catalogue_revision']}",
            algorithm_version=ML_MODEL_VERSION,
            config={"suite_type": "ml_ranking"},
            runtime_ms=round((time.perf_counter() - started) * 1000.0, 2),
            precision_score=None,
            recall_score=None,
            f1_score=None,
            false_positives=0,
            false_negatives=0,
            metrics=metrics,
            experiments=[],
            actor=actor,
        )
        return {"eval_run_id": eval_run_id, **metrics}

    model, gate_info = train_pairwise_ltr_model(train_cases)
    if model is None or not held_out_cases:
        reason = gate_info.get("reason") if model is None else "No held-out validation/test cases available for leak-free evaluation."
        eval_run_id = "eval-ml-" + uuid.uuid4().hex[:10]
        metrics = {
            "suite_type": "ml_ranking",
            "status": "failed",
            "error": reason,
            "data_sufficiency_gate": gate_info,
            "split_hygiene": split_hygiene,
            "held_out_cases": len(held_out_cases),
            "no_leakage_enforced": True,
            "environment": env,
        }
        _persist_eval_run(
            eval_run_id=eval_run_id,
            dataset_version=f"{env['dataset_profile']}@rev-{env['catalogue_revision']}",
            algorithm_version=ML_MODEL_VERSION,
            config={"suite_type": "ml_ranking"},
            runtime_ms=round((time.perf_counter() - started) * 1000.0, 2),
            precision_score=None,
            recall_score=None,
            f1_score=None,
            false_positives=0,
            false_negatives=0,
            metrics=metrics,
            experiments=[],
            actor=actor,
        )
        return {"eval_run_id": eval_run_id, **metrics}

    ml_ndcg3, ml_ndcg5, ml_mrr = [], [], []
    det_ndcg3, det_ndcg5, det_mrr = [], [], []
    price_ndcg3, price_ndcg5, price_mrr = [], [], []
    invalid_rescued = 0
    held_out_ineligible_pos = 0

    for row, ctx, present, judgments in held_out_cases:
        dest_name = str(ctx.get("destination") or "Bali").title()
        prefs = Preferences(
            destination=dest_name,
            start_date="2027-04-10",
            days=int(ctx.get("days") or 4),
            adults=int(ctx.get("adults") or 2),
            budget=int(ctx.get("budget") or 65000),
            flexible_cancellation=True,
            min_quality=3.0,
        )
        mini_inv = {
            "hotels": present,
            "experiences": [],
            "hotel_groups": [{"id": "ml-eval-group", "name": "ML Eval", "confidence": 1.0, "evidence": [], "offers": present}],
            "experience_groups": [],
            "hotel_positions": {},
            "core": {},
            "duplicate_pairs": frozenset(),
            "catalogue_revision": env["catalogue_revision"],
        }
        planner = _Planner(prefs, mini_inv)
        det_offers = planner.ranked_groups(planner.properties, hotels=True)[0]["offers"]
        eligible_ids = {o["id"] for o in det_offers if o.get("eligible")}
        held_out_ineligible_pos += _count_ineligible_positive_labels(present, eligible_ids, judgments)

        ml_offers, _ = safe_rerank_offers(det_offers, eligible_ids=eligible_ids, model=model, mode="ml_rerank")
        # AC-24.02 check: verify no ineligible offer appeared ahead of any eligible offer
        seen_ineligible = False
        for o in ml_offers:
            if o["id"] not in eligible_ids:
                seen_ineligible = True
            elif seen_ineligible:
                invalid_rescued += 1

        price_order = [
            o["id"]
            for o in sorted(
                present,
                key=lambda o: (o["id"] not in eligible_ids, o["total_price"] if _whole(o.get("total_price")) else 10**12, o["id"]),
            )
        ]
        det_order = [o["id"] for o in det_offers]
        ml_order = [o["id"] for o in ml_offers]

        ml_ndcg3.append(_ndcg_at_k(ml_order, judgments, 3))
        ml_ndcg5.append(_ndcg_at_k(ml_order, judgments, 5))
        ml_mrr.append(_mrr(ml_order, judgments))
        det_ndcg3.append(_ndcg_at_k(det_order, judgments, 3))
        det_ndcg5.append(_ndcg_at_k(det_order, judgments, 5))
        det_mrr.append(_mrr(det_order, judgments))
        price_ndcg3.append(_ndcg_at_k(price_order, judgments, 3))
        price_ndcg5.append(_ndcg_at_k(price_order, judgments, 5))
        price_mrr.append(_mrr(price_order, judgments))

    # Persist validated artifact in SQLite prism_catalogue_meta without silently flipping live mode (FR-24.04)
    if invalid_rescued == 0 and held_out_ineligible_pos == 0:
        set_ml_ranking_state(model=model, persist=True)

    runtime_ms = round((time.perf_counter() - started) * 1000.0, 2)
    m_ml3 = round(sum(ml_ndcg3) / len(ml_ndcg3), 4)
    m_ml5 = round(sum(ml_ndcg5) / len(ml_ndcg5), 4)
    m_mlm = round(sum(ml_mrr) / len(ml_mrr), 4)
    m_d3 = round(sum(det_ndcg3) / len(det_ndcg3), 4)
    m_d5 = round(sum(det_ndcg5) / len(det_ndcg5), 4)
    m_dm = round(sum(det_mrr) / len(det_mrr), 4)
    m_p3 = round(sum(price_ndcg3) / len(price_ndcg3), 4)
    m_p5 = round(sum(price_ndcg5) / len(price_ndcg5), 4)
    m_pm = round(sum(price_mrr) / len(price_mrr), 4)

    eval_run_id = "eval-ml-" + uuid.uuid4().hex[:10]
    ml_ok = (invalid_rescued == 0 and held_out_ineligible_pos == 0)
    metrics = {
        "suite_type": "ml_ranking",
        "status": "passed" if ml_ok else "failed",
        **({"error": f"Held-out label hygiene violation: {held_out_ineligible_pos} ineligible offer(s) labeled > 0."} if held_out_ineligible_pos > 0 else {}),
        "is_synthetic": True,
        "no_leakage_enforced": True,
        "leakage_detected": False,
        "split_hygiene": split_hygiene,
        "ineligible_positive_labels": held_out_ineligible_pos,
        "train_cases": len(train_cases),
        "held_out_cases": len(held_out_cases),
        "invalid_offers_rescued": invalid_rescued,
        "model": model.to_dict(),
        "held_out_comparison": {
            "ml_ranker": {"algorithm_version": ML_MODEL_VERSION, "ndcg_at_3": m_ml3, "ndcg_at_5": m_ml5, "mrr": m_mlm},
            "deterministic_baseline": {"algorithm_version": RANKING_VERSION, "ndcg_at_3": m_d3, "ndcg_at_5": m_d5, "mrr": m_dm},
            "price_first_baseline": {"algorithm_version": PRICE_BASELINE_VERSION, "ndcg_at_3": m_p3, "ndcg_at_5": m_p5, "mrr": m_pm},
        },
        "rollout_recommendation": (
            "Eligible for ml_shadow observation behind feature flag; deterministic fallback stays active."
            if m_ml5 >= m_d5
            else "Keep deterministic prism-rank-v2 active; offline held-out ML model did not beat weighted baseline."
        ),
        "environment": env,
    }
    experiments = [
        ("ranking_quality", "ml_held_out_ndcg_at_3", m_ml3, "ratio", f"{ML_MODEL_VERSION} strictly held-out"),
        ("ranking_quality", "ml_held_out_ndcg_at_5", m_ml5, "ratio", f"{ML_MODEL_VERSION} strictly held-out"),
        ("ranking_quality", "det_held_out_ndcg_at_5", m_d5, "ratio", f"{RANKING_VERSION} on identical held-out split"),
        ("ranking_quality", "price_held_out_ndcg_at_5", m_p5, "ratio", f"{PRICE_BASELINE_VERSION} on identical held-out split"),
    ]
    _persist_eval_run(
        eval_run_id=eval_run_id,
        dataset_version=f"{env['dataset_profile']}@rev-{env['catalogue_revision']}",
        algorithm_version=ML_MODEL_VERSION,
        config={"suite_type": "ml_ranking", "feature_schema": model.feature_schema_version},
        runtime_ms=runtime_ms,
        precision_score=None,
        recall_score=None,
        f1_score=None,
        false_positives=invalid_rescued,
        false_negatives=0,
        metrics=metrics,
        experiments=experiments,
        actor=actor,
    )
    return {"eval_run_id": eval_run_id, "runtime_ms": runtime_ms, **metrics}


def evaluate_reoptimization_equivalence_persisted(*, actor: str = "operator") -> dict[str, Any]:
    """Verify Feature #28 incremental vs full solve equivalence & measure speedup (AC-28.01..03)."""
    cat_repo.ensure_schema()
    env = _runtime_environment()
    started = time.perf_counter()

    dests = [d["name"] for d in intel_repo.list_destinations()][:3] or ["Bali"]
    cases_checked = 0
    exact_matches = 0
    full_times: list[float] = []
    inc_times: list[float] = []
    replay_times: list[float] = []

    clear_reoptimization_cache()
    for dest in dests:
        base_prefs = Preferences(
            destination=dest,
            start_date="2027-04-10",
            days=4,
            adults=2,
            budget=120000,
            interests=["nature", "culture"],
            pace="balanced",
            flexible_cancellation=True,
            min_quality=3.0,
        ).model_dump()
        snap = cat_repo.load_persisted_snapshot(
            destination=dest, start_date=base_prefs["start_date"], days=base_prefs["days"], adults=base_prefs["adults"]
        )
        # 1. Cold full solve (fills route + schedule + discovery dependency layers)
        t0 = time.perf_counter()
        full_base = discover(base_prefs, snap, use_reopt_cache=True)
        full_times.append((time.perf_counter() - t0) * 1000.0)

        # 2. Exact replay incremental check
        t1 = time.perf_counter()
        inc_replay = discover(base_prefs, snap, use_reopt_cache=True)
        replay_times.append((time.perf_counter() - t1) * 1000.0)
        cases_checked += 1
        if (
            inc_replay["status"] == full_base["status"]
            and (inc_replay["recommended"]["metrics"] if inc_replay["recommended"] else None)
            == (full_base["recommended"]["metrics"] if full_base["recommended"] else None)
        ):
            exact_matches += 1

        # 3. Soft preference change (cancellation / interests) -> incremental route & schedule reuse vs cold full solve!
        mutated_prefs = {**base_prefs, "flexible_cancellation": False, "interests": ["nature", "culture", "food"]}
        t2 = time.perf_counter()
        inc_mut = discover(mutated_prefs, snap, use_reopt_cache=True)
        inc_times.append((time.perf_counter() - t2) * 1000.0)

        t3 = time.perf_counter()
        full_mut = discover(mutated_prefs, snap, use_reopt_cache=False)
        full_times.append((time.perf_counter() - t3) * 1000.0)

        cases_checked += 1
        if (
            inc_mut["status"] == full_mut["status"]
            and (inc_mut["recommended"]["metrics"] if inc_mut["recommended"] else None)
            == (full_mut["recommended"]["metrics"] if full_mut["recommended"] else None)
            and [p["id"] for p in inc_mut["plans"]] == [p["id"] for p in full_mut["plans"]]
        ):
            exact_matches += 1

    runtime_ms = round((time.perf_counter() - started) * 1000.0, 2)
    full_p50 = _percentiles(full_times)["p50_ms"]
    inc_p50 = _percentiles(inc_times)["p50_ms"]
    replay_p50 = _percentiles(replay_times)["p50_ms"]
    agreement = round(exact_matches / cases_checked, 4) if cases_checked else 1.0
    speedup_inc = round(full_p50 / inc_p50, 2) if inc_p50 > 0 else 1.0
    speedup_replay = round(full_p50 / replay_p50, 2) if replay_p50 > 0 else 1.0

    eval_run_id = "eval-reopt-" + uuid.uuid4().hex[:9]
    metrics = {
        "suite_type": "reoptimization",
        "status": "passed" if agreement == 1.0 else "failed",
        "cases_checked": cases_checked,
        "exact_equivalence_matches": exact_matches,
        "equivalence_rate": agreement,
        "full_solve_p50_ms": full_p50,
        "incremental_reuse_p50_ms": inc_p50,
        "exact_replay_p50_ms": replay_p50,
        "speedup_incremental_x": speedup_inc,
        "speedup_replay_x": speedup_replay,
        "cache_stats": REOPT_CACHE.snapshot_stats(),
        "environment": env,
    }
    experiments = [
        ("optimization_runtime", "reopt_equivalence_rate", agreement, "ratio", "Incremental vs full cold solve exact agreement (AC-28.01)"),
        ("optimization_runtime", "reopt_incremental_speedup_x", speedup_inc, "multiplier", "Soft-change incremental reuse speedup vs full solve"),
        ("optimization_runtime", "reopt_exact_replay_p50_ms", replay_p50, "ms", "Fingerprint exact-replay p50 latency"),
    ]
    _persist_eval_run(
        eval_run_id=eval_run_id,
        dataset_version=f"{env['dataset_profile']}@rev-{env['catalogue_revision']}",
        algorithm_version="prism-reopt-v1",
        config={"suite_type": "reoptimization", "destinations": dests},
        runtime_ms=runtime_ms,
        precision_score=None,
        recall_score=None,
        f1_score=None,
        false_positives=cases_checked - exact_matches,
        false_negatives=0,
        metrics=metrics,
        experiments=experiments,
        actor=actor,
    )
    return {"eval_run_id": eval_run_id, "runtime_ms": runtime_ms, **metrics}


# ------------------------------------------------------------------ 5. Unified Runner, Failed Run Recording & Dashboard Overview


def record_failed_eval_run(
    *,
    suite_type: str,
    error_message: str,
    actor: str = "operator",
    algorithm_version: str = LAB_VERSION,
) -> dict[str, Any]:
    """Persist a failed evaluation run verbatim so failed runs remain visible (AC-18.02)."""
    env = _runtime_environment()
    eval_run_id = "eval-fail-" + uuid.uuid4().hex[:10]
    metrics = {
        "suite_type": suite_type,
        "status": "failed",
        "error": error_message,
        "environment": env,
    }
    _persist_eval_run(
        eval_run_id=eval_run_id,
        dataset_version=f"{env['dataset_profile']}@rev-{env['catalogue_revision']}",
        algorithm_version=algorithm_version,
        config={"suite_type": suite_type},
        runtime_ms=0.0,
        precision_score=None,
        recall_score=None,
        f1_score=None,
        false_positives=0,
        false_negatives=0,
        metrics=metrics,
        experiments=[],
        actor=actor,
    )
    return {"eval_run_id": eval_run_id, **metrics}


def run_evaluation_suite(*, suite: str = "full", actor: str = "operator", reps: int = 2) -> dict[str, Any]:
    """Execute one or all Supplier Intelligence Lab suites and persist every result (incl. failures)."""
    valid_suites = {"matching_synthetic", "matching_adversarial", "ranking", "ml_ranking", "optimizer", "reoptimization", "full"}
    if suite not in valid_suites:
        raise ValueError(f"Unknown evaluation suite '{suite}'. Expected one of {sorted(valid_suites)}.")

    results: dict[str, Any] = {}
    targets = (
        ["matching_adversarial", "matching_synthetic", "ranking", "ml_ranking", "optimizer", "reoptimization"]
        if suite == "full"
        else [suite]
    )
    for target in targets:
        try:
            if target == "matching_synthetic":
                results[target] = evaluate_matching_synthetic_persisted(actor=actor)
            elif target == "matching_adversarial":
                results[target] = evaluate_matching_adversarial_persisted(actor=actor)
            elif target == "ranking":
                results[target] = evaluate_ranking_vs_baseline(actor=actor)
            elif target == "ml_ranking":
                results[target] = evaluate_ml_ranking_persisted(actor=actor)
            elif target == "optimizer":
                results[target] = evaluate_optimizer_and_latency(reps=reps, actor=actor)
            elif target == "reoptimization":
                results[target] = evaluate_reoptimization_equivalence_persisted(actor=actor)
        except Exception as exc:
            # AC-18.02: Never swallow or fabricate passed tests — record the real failure in prism_eval_runs!
            results[target] = record_failed_eval_run(
                suite_type=target,
                error_message=f"{type(exc).__name__}: {exc}",
                actor=actor,
            )

    return {
        "suite": suite,
        "executed_at": _now(),
        "results": results,
    }


def _parse_eval_run_row(row, experiments_by_run: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    metrics = json.loads(row["metrics_json"] or "{}")
    config = json.loads(row["config_json"] or "{}")
    suite_type = metrics.get("suite_type") or config.get("suite_type") or "matching_synthetic"
    status = metrics.get("status") or ("passed" if row["f1_score"] is not None or metrics else "unknown")
    return {
        "eval_run_id": row["eval_run_id"],
        "suite_type": suite_type,
        "status": status,
        "error": metrics.get("error"),
        "dataset_version": row["dataset_version"],
        "algorithm_version": row["algorithm_version"],
        "executed_at": row["executed_at"],
        "runtime_ms": row["runtime_ms"],
        "precision": row["precision_score"],
        "recall": row["recall_score"],
        "f1": row["f1_score"],
        "false_positives": row["false_positives"],
        "false_negatives": row["false_negatives"],
        "metrics": metrics,
        "experiments": experiments_by_run.get(row["eval_run_id"], []),
    }


def list_eval_runs(*, limit: int = 25, suite: str | None = None) -> dict[str, Any]:
    """List persisted evaluation runs (both passed and failed) with their experiment metrics (AC-18.02)."""
    cat_repo.ensure_schema()
    safe_limit = max(1, min(100, int(limit)))
    with connect() as conn:
        rows = conn.execute(
            """SELECT eval_run_id, dataset_version, algorithm_version, config_json, executed_at,
                      runtime_ms, precision_score, recall_score, f1_score,
                      false_positives, false_negatives, metrics_json
               FROM prism_eval_runs
               ORDER BY executed_at DESC, eval_run_id DESC
               LIMIT ?""",
            (safe_limit * 2 if suite else safe_limit,),
        ).fetchall()
        run_ids = [r["eval_run_id"] for r in rows]
        exp_by_run: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if run_ids:
            for er in conn.execute(
                """SELECT eval_run_id, experiment_type, metric_name, metric_value, unit, notes, recorded_at
                   FROM prism_eval_experiment_results
                   WHERE eval_run_id IN (SELECT value FROM json_each(?))
                   ORDER BY id ASC""",
                (json.dumps(run_ids),),
            ).fetchall():
                exp_by_run[er["eval_run_id"]].append(dict(er))

    parsed = [_parse_eval_run_row(r, exp_by_run) for r in rows]
    if suite:
        parsed = [r for r in parsed if r["suite_type"] == suite]
    parsed = parsed[:safe_limit]
    return {
        "total": len(parsed),
        "runs": parsed,
    }


def get_lab_overview() -> dict[str, Any]:
    """Fast indexed read of Supplier Intelligence Lab datasets, latest persisted runs, Trust Radar & denominators."""
    cat_repo.ensure_schema()
    env = _runtime_environment()

    with connect() as conn:
        match_by_type = {
            r["entity_type"]: r["cnt"]
            for r in conn.execute(
                "SELECT entity_type, COUNT(*) AS cnt FROM prism_eval_match_examples GROUP BY entity_type ORDER BY entity_type"
            ).fetchall()
        }
        match_by_split = {
            r["dataset_split"]: r["cnt"]
            for r in conn.execute(
                "SELECT dataset_split, COUNT(*) AS cnt FROM prism_eval_match_examples GROUP BY dataset_split ORDER BY dataset_split"
            ).fetchall()
        }
        ranking_by_split = {
            r["dataset_split"]: r["cnt"]
            for r in conn.execute(
                "SELECT dataset_split, COUNT(*) AS cnt FROM prism_eval_ranking_cases GROUP BY dataset_split ORDER BY dataset_split"
            ).fetchall()
        }
        price_comp = _compute_comparable_price_competitiveness(conn)

    runs_data = list_eval_runs(limit=40)
    all_runs = runs_data["runs"]

    latest_by_suite: dict[str, dict[str, Any] | None] = {
        "matching_synthetic": None,
        "matching_adversarial": None,
        "ranking": None,
        "ml_ranking": None,
        "optimizer": None,
        "reoptimization": None,
    }
    previous_by_suite: dict[str, dict[str, Any] | None] = {k: None for k in latest_by_suite}
    failed_count = 0
    for run in all_runs:
        if run["status"] == "failed":
            failed_count += 1
        st = run["suite_type"]
        if st in latest_by_suite:
            if latest_by_suite[st] is None:
                latest_by_suite[st] = run
            elif previous_by_suite[st] is None:
                previous_by_suite[st] = run

    trust_radar = intel_repo.compute_supplier_trust()
    operational = compute_operational_and_pilot_metrics()

    return {
        "lab_version": LAB_VERSION,
        "environment": env,
        "datasets": {
            "matching_examples_total": sum(match_by_type.values()),
            "matching_examples_by_type": match_by_type,
            "matching_examples_by_split": match_by_split,
            "adversarial_suite_pairs": 252,
            "adversarial_suite_clusters": 8,
            "ranking_cases_total": sum(ranking_by_split.values()),
            "ranking_cases_by_split": ranking_by_split,
        },
        "latest_runs": latest_by_suite,
        "previous_runs": previous_by_suite,
        "failed_runs_count": failed_count,
        "recent_runs": all_runs[:15],
        "comparable_price_competitiveness": price_comp,
        "supplier_trust_radar": trust_radar,
        "operational_and_pilot": operational,
        "ml_ranking_state": get_ml_ranking_state(force_reload=True),
        "reoptimization_cache_stats": REOPT_CACHE.snapshot_stats(),
        "documented_formulas": DOCUMENTED_FORMULAS,
    }
