# 15 — Supplier Trust Radar

**Area:** Operations intelligence  
**Priority / stage:** P1  
**Status evidence:** Planned in submitted pitch.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Assess supplier reliability using operational evidence instead of assuming the cheapest supplier is the most dependable.

## 2. Functional requirements and expected behavior

- **FR-15.01:** Track recheck success, price drift, availability mismatches, policy discrepancies, booking rejection and other contractually available outcomes.
- **FR-15.02:** Show observation window, sample count, uncertainty and contributing metrics; unknown/new suppliers remain unscored or cautiously prior-weighted.
- **FR-15.03:** Use trust signals as one ranking input, not an unexplained blanket exclusion. Allow operators to investigate anomalies.
- **FR-15.04:** Distinguish simulated reliability seeds from measured live supplier history.

## 3. Technical implementation requirements

- Store structured events with supplier/offer ID, timestamps, result code and comparable quote context; avoid PII.
- Calculate rates with valid denominators, recency windows and optional shrinkage for sparse data; report confidence/coverage.
- Implement configurable thresholds and monitor supplier-specific error patterns. Separate supplier downtime from user cancellation or internal errors.
- Expose summary via comparator/ranker and operator console; no unsupported percentages or automated punitive action.

## 4. Example user or system scenario

A supplier with repeated price mismatches may rank below a slightly more expensive supplier when the user values reliability; the displayed evidence states the observed event counts.

## 5. Acceptance criteria

- [ ] **AC-15.01:** New supplier with zero observations is not assigned perfect trust.
- [ ] **AC-15.02:** Price drift is measured on the same booking context.
- [ ] **AC-15.03:** Event retries are deduplicated and error attribution is correct.

## 6. Integration and dependencies

- [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md)
- [Matching Evidence and Recommendation Explanations](17_MATCHING_EVIDENCE_AND_RECOMMENDATION_EXPLANATIONS.md)
- [Supplier Intelligence Lab and Evaluation](18_SUPPLIER_INTELLIGENCE_LAB_AND_EVALUATION.md)
- [Price and Availability Revalidation](22_PRICE_AND_AVAILABILITY_REVALIDATION.md)
- [Live Multi-Supplier Connectivity](26_LIVE_MULTI_SUPPLIER_CONNECTIVITY.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
