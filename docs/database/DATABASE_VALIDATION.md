# PRISM Database Validation & Benchmarks

This report records the automated integrity validation suite (`backend/app/prism/validator.py`) and measured query, discovery, optimization, and Ripple Effect benchmarks across `DEMO`, `FULL`, and `STRESS` profiles.

---

## 1. Automated Validation Suite (21 Checks)

Command:

```bash
.venv/bin/python scripts/prism_db.py validate-data
```

All **21 / 21 checks PASSED** on `DEMO`, `FULL` (`backend/app.db`), and `STRESS` (`backend/prism_stress.db`, 1,065,350 dated quotes):

| # | Category | Check Name | Verified `FULL` Result |
|---:|---|---|---|
| 1 | `referential_integrity` | `sqlite_integrity_check` | `ok` |
| 2 | `referential_integrity` | `sqlite_foreign_key_check` | `0 violations` |
| 3 | `persistence` | `legacy_trigger_count_exact_4` | Exact 4 legacy triggers intact |
| 4 | `referential_integrity` | `no_orphaned_rooms` | `0` |
| 5 | `referential_integrity` | `room_mappings_match_property_mappings` | `0` (enforced by composite FK) |
| 6 | `referential_integrity` | `no_orphaned_experience_variants` | `0` |
| 7 | `referential_integrity` | `no_unlinked_active_offers` | `0` |
| 8 | `referential_integrity` | `no_broken_rate_plans` | `0` |
| 9 | `referential_integrity` | `knowledge_graph_view_valid` | `8,918 edges, 0 null endpoints` |
| 10 | `pricing` | `no_negative_offer_prices` | `0` |
| 11 | `pricing` | `hotel_quote_totals_reconcile` | `0 unreconciled` |
| 12 | `pricing` | `experience_quote_totals_reconcile` | `0 unreconciled` |
| 13 | `pricing` | `price_components_sign_valid` | `0 invalid signs` |
| 14 | `referential_integrity` | `valid_geographic_coordinates` | `0 out-of-bounds` |
| 15 | `matching` | `ground_truth_isolated_from_offers` | `0 leaked rows` |
| 16 | `matching` | `ground_truth_isolated_from_raw_feeds` | `0 leaked rows` |
| 17 | `matching` | `distinct_rate_plans_preserved` | `2,369 rate plans preserved` |
| 18 | `availability` | `hotel_inventory_status_coherent` | `0 incoherent rows` |
| 19 | `availability` | `experience_inventory_status_coherent` | `0 incoherent rows` |
| 20 | `availability` | `valid_iso_quote_dates` | `0 malformed dates` |
| 21 | `persistence` | `operational_events_labeled` | `0 unlabeled flags` |

---

## 2. Measured Performance Benchmarks

**Environment:** `macOS-26.5.1-arm64` (Apple Silicon), Python `3.14.0`, SQLite `3.50.4`, `24` repetitions per operation. Memory was measured in a separate 1-shot `tracemalloc` pass after the latency loops so profiler hooks never skew wall-clock latency.

Command:

```bash
.venv/bin/python scripts/prism_db.py benchmark --profile full --reps 24
```

| Metric | `DEMO` (9.55 MB / 8,280 quotes) | `FULL` (87.36 MB / 92,670 quotes) | `STRESS` (403.03 MB / 1,065,350 quotes) |
|---|---:|---:|---:|
| Seed pipeline wall time | 1,674.92 ms | 19,374.50 ms | 47,879.45 ms |
| Paginated hotel SQL search (`p50 / p95`) | 4.66 / 5.39 ms | 5.55 / 6.20 ms | 5.59 / 6.26 ms |
| Dated quote index query (`p50 / p95`) | 0.03 / 0.04 ms | 0.03 / 0.04 ms | **0.03 / 0.04 ms** |
| Destination discover + optimize (`p50 / p95`) | 58.83 / 73.92 ms | 118.52 / 132.47 ms | 128.17 / 283.27 ms |
| Ripple Effect recalculation (`p50 / p95`) | 137.05 / 218.06 ms | 9.80 / 12.95 ms | 11.03 / 29.09 ms |
| Trust Radar aggregation (`p50 / p95`) | 6.13 / — ms | 16.14 / 51.36 ms | 18.56 / 19.48 ms |
| Peak Python traced memory (`discover`) | 1.78 MB | 4.54 MB | 4.54 MB |

> **Why `DEMO` Ripple p50 (137 ms) exceeds `FULL` Ripple p50 (9.8 ms):** In `DEMO`, a hotel swap triggers the full exact-enumeration branch over unfiltered candidates (`optimality_scope = exact`), whereas `FULL` / `STRESS` invoke transparent objective-diverse candidate prefiltering (`optimality_scope = restricted_candidate_set`) when the unfiltered product space exceeds `MAX_SEARCH_PLANS`.

---

## 3. Verified SQLite `EXPLAIN QUERY PLAN`

Confirmed across `FULL` and `STRESS` (1,065,350 dated quotes):

1. **Dated hotel quote lookup by rate plan + stay dates:**
   `SEARCH prism_hotel_rate_quotes USING INDEX idx_prism_hotel_quotes_plan_date (rate_plan_id=? AND stay_date>? AND stay_date<?)`
2. **Dated hotel availability + price ranking:**
   `SEARCH prism_hotel_rate_quotes USING COVERING INDEX idx_prism_hotel_quotes_date_avail (stay_date=? AND availability_status=? AND guest_occupancy=?)`
3. **Trust Radar aggregation by supplier:**
   `SEARCH prism_supplier_operational_events USING COVERING INDEX idx_prism_op_events_sup_dest (supplier_id=?)`

Zero full-table scans occur on hot dated-quote or trust-aggregation queries even above 1 million rows.

---

## 4. Remaining Limitations & Honesty Notes

1. **Optimizer scope on large catalogues:** Exact brute-force enumeration (`optimality_scope = exact`) is verified against small cases in `test_prism_database_expansion.py`. On `FULL`/`STRESS` destinations (25+ hotels, 30 experiences), `_Planner` caps the candidate frontier and explicitly reports `optimality_scope = 'restricted_candidate_set'` rather than claiming global optimality.
2. **STRESS quote scaling vs entity scaling:** The `STRESS` profile scales temporal quote volume >11x (`1,065,350` dated quotes over 365 hotel / 280 experience days) over the 6-destination entity graph (158 hotels, 180 experiences) to prove SQLite indexing and quote-overlay scalability independently from combinatorial planner enumeration.
3. **In-memory snapshot overlay:** Dated discovery loads destination-scoped canonical groups from the `catalogue_revision`-keyed cache and overlays live SQLite dated quotes for the requested check-in/stay window.
