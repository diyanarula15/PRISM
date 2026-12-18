# 04 — Experience Fingerprint

**Area:** Inventory intelligence  
**Priority / stage:** P0  
**Status evidence:** Shown in ideation demo: exact/same-core/related/different classifications.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Resolve sightseeing products by their underlying attraction and actual entitlements, not just title similarity.

## 2. Functional requirements and expected behavior

- **FR-04.01:** Extract location, admission/access type, guide, duration, time slot, meals, transfers, equipment and activity options.
- **FR-04.02:** Classify pairs as exact equivalent, same core experience with differing inclusions, related experience or different product; keep insufficient evidence as uncertain.
- **FR-04.03:** Group by shared core where justified; preserve distinct variants and each supplier offer.
- **FR-04.04:** Show the difference explicitly in search and Supplier X-Ray; do not imply that an entry ticket includes an optional bundle.

## 3. Technical implementation requirements

- Represent experience_group, experience_variant and experience_offer separately. Keep normalized structured fields and raw policy text.
- Block candidates by attraction/geography, apply hard contradictions to exact-equivalence decisions, then score textual/attribute evidence.
- Use deterministic extraction and rules first; optional NLP extraction must produce evidence and unknown values when uncertain.
- An exact variant match still preserves rate/cancellation differences at offer level.

## 4. Example user or system scenario

Pitch example: ₹620 temple entry and ₹4,300 temple/dance/transfer bundle can share a core attraction, but they are not interchangeable tickets.

## 5. Acceptance criteria

- [ ] **AC-04.01:** Identical entry entitlements group correctly despite different titles.
- [ ] **AC-04.02:** Guide, duration, transfer or admission-type differences prevent exact equivalence.
- [ ] **AC-04.03:** Unknown inclusion does not become an assumed inclusion; missing data shown.

## 6. Integration and dependencies

- [Supplier Ingestion and Normalization](01_SUPPLIER_INGESTION_AND_NORMALIZATION.md)
- [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md)
- [Supplier X-Ray](06_SUPPLIER_X_RAY.md)
- [Inventory Operator Console and Match Review](16_INVENTORY_OPERATOR_CONSOLE_AND_MATCH_REVIEW.md)
- [Matching Evidence and Recommendation Explanations](17_MATCHING_EVIDENCE_AND_RECOMMENDATION_EXPLANATIONS.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
