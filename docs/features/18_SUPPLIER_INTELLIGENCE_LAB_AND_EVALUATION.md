# 18 — Supplier Intelligence Lab and Evaluation

**Area:** Operations intelligence  
**Priority / stage:** P1  
**Status evidence:** Planned internal evaluation dashboard; not a production conversion claim.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Demonstrate measurable quality of supplier matching, ranking and optimization through reproducible tests and operational metrics.

## 2. Functional requirements and expected behavior

- **FR-18.01:** Show dataset sizes, labeled matching results, precision/recall/F1, false merges and false splits for property and experience matching; distinguish room equivalence evaluation.
- **FR-18.02:** Compare relevance ranking NDCG@k against price-first baseline; show price competitiveness only for comparable contexts.
- **FR-18.03:** Report optimizer feasibility, oracle agreement, latency p50/p95 and actual test execution evidence.
- **FR-18.04:** For an authorized pilot, track duplicate exposure, search-to-book conversion, time to decision, recheck failures and price drift with clearly defined denominators.

## 3. Technical implementation requirements

- Version benchmark datasets, ground truth, algorithms and run configuration. Split by property/attraction group to prevent leakage.
- Keep sample/demo metrics separate from real operational outcomes; annotate uncertainty and hardware/runtime context.
- Store run artifacts and aggregate metrics; use existing UI chart patterns where useful.
- Never infer conversion uplift from fixture deduplication or offline ranking alone; use controlled experiments for causal claims.

## 4. Example user or system scenario

11 hotel offers resolving to four properties describes sample consolidation. Precision requires a labeled reference; conversion requires real or controlled pilot behavior.

## 5. Acceptance criteria

- [ ] **AC-18.01:** Metrics recompute from labeled records and documented formulas.
- [ ] **AC-18.02:** Failed runs remain visible; no fabricated passed tests.
- [ ] **AC-18.03:** Comparison baselines use same dataset and constraints.

## 6. Integration and dependencies

- [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md)
- [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md)
- [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Supplier Trust Radar](15_SUPPLIER_TRUST_RADAR.md)
- [Inventory Operator Console and Match Review](16_INVENTORY_OPERATOR_CONSOLE_AND_MATCH_REVIEW.md)
- [Advanced Ranking and Machine Learning](24_ADVANCED_RANKING_AND_MACHINE_LEARNING.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
