#!/usr/bin/env python3
"""PRISM database management, seeding, validation, matching evaluation, and benchmarking CLI.

Usage examples (from repository root):
  .venv/bin/python scripts/prism_db.py migrate
  .venv/bin/python scripts/prism_db.py backup
  .venv/bin/python scripts/prism_db.py seed --profile demo --seed 42
  .venv/bin/python scripts/prism_db.py seed --profile full --seed 42
  .venv/bin/python scripts/prism_db.py seed --profile stress --seed 42 --db backend/prism_stress.db
  .venv/bin/python scripts/prism_db.py validate-data
  .venv/bin/python scripts/prism_db.py evaluate-matching
  .venv/bin/python scripts/prism_db.py benchmark --profile full
  .venv/bin/python scripts/prism_db.py import-bulk --file data/hotels.csv --adapter csv_static_hotel --chunk-size 1000
  .venv/bin/python scripts/prism_db.py seed-tbo-stress --db backend/prism_tbo_stress.db
  .venv/bin/python scripts/prism_db.py reset-demo
  .venv/bin/python scripts/prism_db.py status
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import sys
import time
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import db  # noqa: E402
from app.prism import fx  # noqa: E402
from app.prism.adversarial_eval import evaluate_adversarial_suite  # noqa: E402
from app.prism.generator import run_seed_pipeline  # noqa: E402
from app.prism.migrations import backup_sqlite_database, get_migration_status  # noqa: E402
from app.prism.planning import discover, ripple  # noqa: E402
from app.prism.schemas import Preferences  # noqa: E402
from app.prism.validator import validate_database  # noqa: E402
from app.repositories import prism_catalogue as repo  # noqa: E402
from app.repositories.prism_intelligence import (  # noqa: E402
    compute_supplier_trust,
    list_destinations,
    query_paginated_hotels,
    run_matching_evaluation,
)
from app.services.prism_ingestion import ingest_batch, reset_demo_catalogue  # noqa: E402


def _set_db(db_arg: str | None) -> Path:
    if db_arg:
        p = Path(db_arg).resolve()
        os.environ["HOLIDAY_DB_PATH"] = str(p)
        repo.clear_snapshot_cache()
        return p
    return db.db_path().resolve()


def cmd_migrate(args: argparse.Namespace) -> int:
    target = _set_db(args.db)
    before = get_migration_status(target)
    db.create_tables()
    after = get_migration_status(target)
    print(json.dumps({"before": before.get("schema_version"), "after": after}, indent=2))
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    target = _set_db(args.db)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.out) if args.out else (ROOT / "backups" / f"app_db_{ts}")
    result = backup_sqlite_database(target, out_dir / target.name)
    print(json.dumps(result, indent=2))
    return 0


def cmd_seed(args: argparse.Namespace) -> int:
    if args.profile == "stress" and not args.db:
        # Protect normal dev DB from accidental 1M-row stress bloat unless explicitly overridden.
        args.db = str(ROOT / "backend" / "prism_stress.db")
        print(f"[info] Stress profile defaults to isolated database: {args.db}", file=sys.stderr)
    target = _set_db(args.db)
    print(f"[prism-db] Seeding profile='{args.profile}' seed={args.seed} ref_date={args.reference_date} -> {target}", file=sys.stderr)
    report = run_seed_pipeline(
        profile=args.profile,
        seed=args.seed,
        reference_date=args.reference_date,
        clean_prism_first=not args.append,
        verbose=args.verbose,
    )
    report["db_path"] = str(target)
    report["db_size_bytes"] = target.stat().st_size if target.exists() else 0
    print(json.dumps(report, indent=2))
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    target = _set_db(args.db)
    report = validate_database(target)
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


def cmd_reset_demo(args: argparse.Namespace) -> int:
    target = _set_db(args.db)
    if args.full_demo_profile:
        report = run_seed_pipeline(profile="demo", seed=args.seed, reference_date=args.reference_date)
        print(json.dumps({"mode": "demo_profile_reset", "db_path": str(target), **report}, indent=2))
    else:
        report = reset_demo_catalogue()
        print(json.dumps({"mode": "bali_baseline_reset", "db_path": str(target), "demo_itineraries_removed": report["demo_itineraries_removed"], "canonical_counts": report["ingestion"]["canonical_counts"]}, indent=2))
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    _set_db(args.db)
    result = run_matching_evaluation(dataset_version=args.dataset_version)
    print(json.dumps(result, indent=2))
    return 0


def cmd_evaluate_adversarial(args: argparse.Namespace) -> int:
    split = None if args.split == "all" else args.split
    result = evaluate_adversarial_suite(split_filter=split)
    print(json.dumps(result, indent=2))
    return 0


def cmd_seed_review_cases(args: argparse.Namespace) -> int:
    _set_db(args.db)
    fixture_path = Path(args.file) if args.file else (ROOT / "data" / "prism" / "operator_review_cases.json")
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    result = ingest_batch(
        payload,
        source_name=payload.get("source_name", fixture_path.name),
        adapter_name="canonical",
        data_mode="sample_feed",
        policy="strict",
    )
    print(json.dumps(result, indent=2))
    return 0


def cmd_evaluate_lab(args: argparse.Namespace) -> int:
    _set_db(args.db)
    from app.services.prism_eval_lab import run_evaluation_suite

    result = run_evaluation_suite(suite=args.suite, actor="cli", reps=args.reps)
    print(json.dumps(result, indent=2))
    return 0


def cmd_import_bulk(args: argparse.Namespace) -> int:
    target = _set_db(args.db)
    from app.services.prism_bulk_import import import_bulk_file

    report = import_bulk_file(
        args.file,
        adapter_name=args.adapter,
        chunk_size=args.chunk_size,
        source_name=args.source_name,
        data_mode=args.data_mode,
        policy=args.policy,
        drain_jobs=not args.no_drain,
        max_rows=args.max_rows,
    )
    report["db_path"] = str(target)
    print(json.dumps(report, indent=2))
    return 0


def cmd_seed_tbo_stress(args: argparse.Namespace) -> int:
    target = _set_db(args.db)
    from app.services.prism_connectivity import sync_connector

    sync_res = sync_connector(
        "tbo-staging-api",
        mode="shadow_fixture",
        endpoint="hotel_search",
        search_params={
            "seed": args.seed,
            "hotel_suppliers": args.hotel_suppliers,
            "burj_variants": args.burj_variants,
            "include_malformed": not args.no_malformed,
        },
        actor="cli",
    )
    validation = validate_database(target) if args.validate else None
    out = {
        "db_path": str(target),
        "sync": sync_res,
        "validation_passed": validation["passed"] if validation else None,
        "validation_checks": validation["summary"] if validation else None,
    }
    print(json.dumps(out, indent=2))
    return 0 if (validation is None or validation["passed"]) else 1


def cmd_status(args: argparse.Namespace) -> int:
    target = _set_db(args.db)
    mig = get_migration_status(target)
    cat = repo.get_catalogue_status() if target.exists() else {}
    print(json.dumps({"migration": {k: v for k, v in mig.items() if k not in ("tables",)}, "catalogue": cat}, indent=2))
    return 0


def cmd_fx_list(args: argparse.Namespace) -> int:
    _set_db(args.db)
    print(json.dumps(fx.list_active_rates(), indent=2))
    return 0


def cmd_fx_set(args: argparse.Namespace) -> int:
    _set_db(args.db)
    effective_at = args.effective_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    written = fx.upsert_exchange_rates(
        {args.currency: fx.rate_to_micros(args.rate)}, effective_at=effective_at, source=args.source
    )
    print(json.dumps({"written": written, "currency": args.currency.upper(), "effective_at": effective_at}))
    return 0


def cmd_fx_import(args: argparse.Namespace) -> int:
    """Import a provider's `{"base", "rates", "date"}` JSON file (no network)."""
    _set_db(args.db)
    doc = json.loads(Path(args.file).read_text(encoding="utf-8"))
    micros, effective_at = fx.rates_from_feed(doc)
    if args.only:
        wanted = {c.strip().upper() for c in args.only.split(",") if c.strip()}
        micros = {c: v for c, v in micros.items() if c in wanted}
    written = fx.upsert_exchange_rates(micros, effective_at=effective_at, source=args.source)
    print(json.dumps({"written": written, "effective_at": effective_at, "currencies": sorted(micros)}))
    return 0


def cmd_fx_refresh(args: argparse.Namespace) -> int:
    _set_db(args.db)
    only = {c.strip().upper() for c in args.only.split(",") if c.strip()} if args.only else None
    print(json.dumps(fx.refresh_rates_from_feed(args.url, only=only)))
    return 0


def _percentiles(samples: list[float]) -> dict[str, float]:
    if not samples:
        return {"p50_ms": 0.0, "p95_ms": 0.0, "min_ms": 0.0, "max_ms": 0.0}
    ordered = sorted(samples)
    p50 = statistics.median(ordered)
    p95_idx = min(len(ordered) - 1, int(len(ordered) * 0.95))
    return {
        "p50_ms": round(p50, 2),
        "p95_ms": round(ordered[p95_idx], 2),
        "min_ms": round(ordered[0], 2),
        "max_ms": round(ordered[-1], 2),
    }


def cmd_benchmark(args: argparse.Namespace) -> int:
    target = _set_db(args.db)
    if not target.exists():
        print(f"Database does not exist: {target}. Run seed first.", file=sys.stderr)
        return 1

    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    counts = {
        "canonical_hotels": conn.execute("SELECT COUNT(*) FROM prism_canonical_properties").fetchone()[0],
        "canonical_rooms": conn.execute("SELECT COUNT(*) FROM prism_room_groups").fetchone()[0],
        "hotel_rate_plans": conn.execute("SELECT COUNT(*) FROM prism_hotel_rate_plans").fetchone()[0],
        "hotel_rate_quotes": conn.execute("SELECT COUNT(*) FROM prism_hotel_rate_quotes").fetchone()[0],
        "canonical_experiences": conn.execute("SELECT COUNT(*) FROM prism_experience_groups").fetchone()[0],
        "experience_quotes": conn.execute("SELECT COUNT(*) FROM prism_experience_quotes").fetchone()[0],
        "operational_events": conn.execute("SELECT COUNT(*) FROM prism_supplier_operational_events").fetchone()[0],
        "eval_match_examples": conn.execute("SELECT COUNT(*) FROM prism_eval_match_examples").fetchone()[0],
    }

    # Inspect EXPLAIN QUERY PLAN for critical indexed queries
    plans = {}
    sample_rp = conn.execute("SELECT rate_plan_id FROM prism_hotel_rate_plans LIMIT 1").fetchone()
    if sample_rp:
        plans["hotel_dated_quote_lookup"] = [
            row["detail"]
            for row in conn.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM prism_hotel_rate_quotes WHERE rate_plan_id = ? AND stay_date BETWEEN '2027-04-10' AND '2027-04-13'",
                (sample_rp["rate_plan_id"],),
            ).fetchall()
        ]
    plans["hotel_date_price_range"] = [
        row["detail"]
        for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT rate_plan_id, total_payable_amount FROM prism_hotel_rate_quotes WHERE stay_date = '2027-04-10' AND availability_status = 'available' AND guest_occupancy = 2 ORDER BY total_payable_amount LIMIT 20"
        ).fetchall()
    ]
    plans["supplier_trust_aggregation"] = [
        row["detail"]
        for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT event_type, COUNT(*) FROM prism_supplier_operational_events WHERE supplier_id = 'sup-atlas' GROUP BY event_type"
        ).fetchall()
    ]
    conn.close()

    # Measure cold + warm snapshot load, dated search, optimizer, ripple, trust radar, and paginated SQL queries.
    reps = args.reps
    dests = [d["name"] for d in list_destinations()] or ["Bali"]

    # 1. Paginated SQL hotel search latency
    sql_search_ms: list[float] = []
    for i in range(reps):
        t0 = time.perf_counter()
        query_paginated_hotels(destination=dests[i % len(dests)], min_quality=3.5, limit=20, offset=0)
        sql_search_ms.append((time.perf_counter() - t0) * 1000.0)

    # 2. Dated quote range query latency directly on SQLite
    dated_sql_ms: list[float] = []
    c2 = sqlite3.connect(target)
    for i in range(reps):
        day = 10 + (i % 10)
        t0 = time.perf_counter()
        c2.execute(
            "SELECT rate_plan_id, total_payable_amount FROM prism_hotel_rate_quotes "
            "WHERE stay_date = ? AND availability_status = 'available' AND guest_occupancy = 2 "
            "ORDER BY total_payable_amount LIMIT 25",
            (f"2027-04-{day:02d}",),
        ).fetchall()
        dated_sql_ms.append((time.perf_counter() - t0) * 1000.0)
    c2.close()

    # 3. Full destination discover (snapshot + dated overlay + ranking + optimizer)
    discover_ms: list[float] = []
    ripple_ms: list[float] = []
    sample_results: dict[str, Any] = {}
    for i in range(reps):
        dest = dests[i % len(dests)]
        prefs = Preferences(destination=dest, start_date="2027-04-10", days=4, adults=2, budget=120000).model_dump()
        t0 = time.perf_counter()
        snap = repo.load_persisted_snapshot(destination=dest, start_date=prefs["start_date"], days=prefs["days"], adults=prefs["adults"])
        disc = discover(prefs, snap)
        discover_ms.append((time.perf_counter() - t0) * 1000.0)
        if dest not in sample_results and disc["recommended"]:
            sample_results[dest] = {
                "plans": len(disc["plans"]),
                "optimality_scope": disc.get("optimality_scope"),
                "recommended_total": disc["recommended"]["metrics"]["total"],
            }
        # Measure Ripple recalculation on recommended plan
        if disc["recommended"]:
            rec = disc["recommended"]
            alt_hotel = next(
                (o["id"] for g in disc["hotel_groups"] for o in g["offers"]
                 if o.get("available") and o.get("total_price") is not None and o["id"] != rec["hotel"]["id"]),
                None,
            )
            if alt_hotel:
                t1 = time.perf_counter()
                ripple({"preferences": prefs, "selection": rec["selection"], "change_kind": "hotel", "offer_id": alt_hotel}, snap)
                ripple_ms.append((time.perf_counter() - t1) * 1000.0)

    # 4. Trust Radar aggregation latency
    trust_ms: list[float] = []
    for _ in range(min(10, reps)):
        t0 = time.perf_counter()
        compute_supplier_trust()
        trust_ms.append((time.perf_counter() - t0) * 1000.0)

    # 5. Separate peak memory pass (so tracemalloc never distorts latency measurements!)
    tracemalloc.start()
    sample_dest = dests[0]
    p_mem = Preferences(destination=sample_dest, start_date="2027-04-10", days=4, adults=2, budget=120000).model_dump()
    s_mem = repo.load_persisted_snapshot(destination=sample_dest, start_date=p_mem["start_date"], days=p_mem["days"], adults=p_mem["adults"])
    discover(p_mem, s_mem)
    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    output = {
        "profile": args.profile,
        "db_path": str(target),
        "db_size_mb": round(target.stat().st_size / (1024 * 1024), 2),
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "platform": platform.platform(),
            "processor": platform.machine(),
        },
        "record_counts": counts,
        "repetitions": reps,
        "latencies": {
            "paginated_hotel_sql_search": _percentiles(sql_search_ms),
            "dated_quote_index_query": _percentiles(dated_sql_ms),
            "discover_dated_and_optimize": _percentiles(discover_ms),
            "ripple_recalculation": _percentiles(ripple_ms),
            "trust_radar_aggregation": _percentiles(trust_ms),
        },
        "memory_mb": {
            "current": round(current_mem / (1024 * 1024), 2),
            "peak_traced": round(peak_mem / (1024 * 1024), 2),
        },
        "query_plans": plans,
        "destination_discovery_samples": sample_results,
    }
    print(json.dumps(output, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="PRISM database, migration, seeding, validation & benchmark CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_mig = sub.add_parser("migrate", help="Apply versioned SQLite schema migrations")
    p_mig.add_argument("--db", default=None, help="Target SQLite path (defaults to backend/app.db)")
    p_mig.set_defaults(func=cmd_migrate)

    p_bak = sub.add_parser("backup", help="Create verified SQLite online backup")
    p_bak.add_argument("--db", default=None)
    p_bak.add_argument("--out", default=None)
    p_bak.set_defaults(func=cmd_backup)

    p_seed = sub.add_parser("seed", help="Generate and ingest a dataset profile (demo, full, stress)")
    p_seed.add_argument("--profile", choices=["demo", "full", "stress"], default="demo")
    p_seed.add_argument("--seed", type=int, default=42)
    p_seed.add_argument("--reference-date", default="2027-04-01")
    p_seed.add_argument("--db", default=None)
    p_seed.add_argument("--append", action="store_true")
    p_seed.add_argument("--verbose", action="store_true")
    p_seed.set_defaults(func=cmd_seed)

    p_val = sub.add_parser("validate-data", help="Run automated database & dataset integrity checks")
    p_val.add_argument("--db", default=None)
    p_val.set_defaults(func=cmd_validate)

    p_rst = sub.add_parser("reset-demo", help="Safely reset only isolated PRISM demo state")
    p_rst.add_argument("--db", default=None)
    p_rst.add_argument("--full-demo-profile", action="store_true", help="Re-seed full demo profile instead of 21-offer Bali fixture baseline")
    p_rst.add_argument("--seed", type=int, default=42)
    p_rst.add_argument("--reference-date", default="2027-04-01")
    p_rst.set_defaults(func=cmd_reset_demo)

    p_eval = sub.add_parser("evaluate-matching", help="Evaluate operational matchers against isolated ground-truth table")
    p_eval.add_argument("--db", default=None)
    p_eval.add_argument("--dataset-version", default="full")
    p_eval.set_defaults(func=cmd_evaluate)

    p_adv = sub.add_parser("evaluate-adversarial", help="Run independent 252-pair + 8-cluster adversarial matching suite")
    p_adv.add_argument("--split", choices=["all", "dev", "held_out"], default="all")
    p_adv.set_defaults(func=cmd_evaluate_adversarial)

    p_lab = sub.add_parser("evaluate-lab", help="Run Supplier Intelligence Lab evaluation suite (Feature #18/#24/#28)")
    p_lab.add_argument("--db", default=None)
    p_lab.add_argument("--suite", choices=["matching_synthetic", "matching_adversarial", "ranking", "ml_ranking", "optimizer", "reoptimization", "full"], default="full")
    p_lab.add_argument("--reps", type=int, default=2)
    p_lab.set_defaults(func=cmd_evaluate_lab)

    p_rev = sub.add_parser("seed-review-cases", help="Ingest dedicated operator review fixture without regenerating FULL dataset")
    p_rev.add_argument("--db", default=None)
    p_rev.add_argument("--file", default=None)
    p_rev.set_defaults(func=cmd_seed_review_cases)

    p_bulk = sub.add_parser("import-bulk", help="Stream-import large Kaggle/TBO static CSV or JSONL files in O(1) RAM chunks")
    p_bulk.add_argument("--file", required=True, help="Path to .csv, .jsonl, .ndjson, or .json dataset")
    p_bulk.add_argument("--adapter", default="csv_static_hotel", help="Adapter name (csv_static_hotel, tbo_staging, canonical, ...)")
    p_bulk.add_argument("--chunk-size", type=int, default=1000, help="Records per transaction chunk")
    p_bulk.add_argument("--source-name", default=None)
    p_bulk.add_argument("--data-mode", choices=["sample_feed", "sample_fixture", "synthetic", "live"], default="sample_feed")
    p_bulk.add_argument("--policy", choices=["strict", "fixture_compat"], default="strict")
    p_bulk.add_argument("--max-rows", type=int, default=None, help="Optional cap on rows to import")
    p_bulk.add_argument("--no-drain", action="store_true", help="Leave Tier-2 prism_jobs queued instead of draining at the end")
    p_bulk.add_argument("--db", default=None)
    p_bulk.set_defaults(func=cmd_import_bulk)

    p_tbo = sub.add_parser("seed-tbo-stress", help="Ingest deterministic 70-supplier hotel + 150-variant Burj Khalifa TBO stress fixture")
    p_tbo.add_argument("--seed", type=int, default=2026)
    p_tbo.add_argument("--hotel-suppliers", type=int, default=70)
    p_tbo.add_argument("--burj-variants", type=int, default=150)
    p_tbo.add_argument("--no-malformed", action="store_true", help="Skip malformed quarantine trap rows")
    p_tbo.add_argument("--validate", action="store_true", help="Run validate-data after seeding")
    p_tbo.add_argument("--db", default=None)
    p_tbo.set_defaults(func=cmd_seed_tbo_stress)

    p_bench = sub.add_parser("benchmark", help="Measure query, matching, discovery, and ripple latencies")
    p_bench.add_argument("--profile", default="full")
    p_bench.add_argument("--db", default=None)
    p_bench.add_argument("--reps", type=int, default=24)
    p_bench.set_defaults(func=cmd_benchmark)

    p_fxl = sub.add_parser("fx-list", help="Show the active INR exchange rate per currency and where it came from")
    p_fxl.add_argument("--db", default=None)
    p_fxl.set_defaults(func=cmd_fx_list)

    p_fxs = sub.add_parser("fx-set", help="Record one INR rate, e.g. fx-set USD 84.50 --source 'RBI reference'")
    p_fxs.add_argument("currency")
    p_fxs.add_argument("rate", help="INR per 1 unit, exact decimal")
    p_fxs.add_argument("--source", required=True)
    p_fxs.add_argument("--effective-at", default=None, help="ISO time (default: now, UTC)")
    p_fxs.add_argument("--db", default=None)
    p_fxs.set_defaults(func=cmd_fx_set)

    p_fxi = sub.add_parser("fx-import", help='Import a provider JSON file {"base", "rates", "date"}')
    p_fxi.add_argument("file")
    p_fxi.add_argument("--source", required=True)
    p_fxi.add_argument("--only", default=None, help="Comma-separated currencies to keep")
    p_fxi.add_argument("--db", default=None)
    p_fxi.set_defaults(func=cmd_fx_import)

    p_fxr = sub.add_parser("fx-refresh", help="Fetch rates from PRISM_FX_FEED_URL (or --url) and record them")
    p_fxr.add_argument("--url", default=None)
    p_fxr.add_argument("--only", default=None, help="Comma-separated currencies to keep")
    p_fxr.add_argument("--db", default=None)
    p_fxr.set_defaults(func=cmd_fx_refresh)

    p_st = sub.add_parser("status", help="Inspect schema migration version & catalogue counts")
    p_st.add_argument("--db", default=None)
    p_st.set_defaults(func=cmd_status)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
