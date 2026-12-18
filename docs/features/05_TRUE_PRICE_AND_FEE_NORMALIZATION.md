# 05 — True Price and Fee Normalization

**Area:** Inventory intelligence  
**Priority / stage:** P0  
**Status evidence:** Demo foundation; payable totals shown in supplier comparison.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Make price comparisons economically meaningful by using equivalent booking context and all known mandatory charges.

## 2. Functional requirements and expected behavior

- **FR-05.01:** Distinguish base, taxes, mandatory fees, included services and optional extras. Calculate total payable once using correct per-person, per-room, per-night or per-stay basis.
- **FR-05.02:** Compare only compatible date, occupancy, product and currency context; show different inclusions alongside the price, not as a false like-for-like saving.
- **FR-05.03:** Display currency, price timestamp, assumptions and unknown fees. Keep estimated ground transport separate from confirmed quote charges.
- **FR-05.04:** If conversion is supported, use a documented rate and timestamp; otherwise decline cross-currency comparisons.

## 3. Technical implementation requirements

- Use integer minor units or precise decimal; define rounding rules, currency precision and explicit fee basis.
- Normalize inclusive versus exclusive taxes to avoid double counting. Derive totals server-side with provenance.
- Quote identity binds offer, dates, occupancy, currency and version; stale quote cannot be represented as verified current price.
- Use consistent price components in ranking, X-Ray, itinerary and ripple.

## 4. Example user or system scenario

A supplier advertising ₹3,300 plus ₹1,365 fees is more expensive than one advertising ₹3,600 plus ₹540 taxes; all-in totals are ₹4,665 and ₹4,140 respectively (illustrative).

## 5. Acceptance criteria

- [ ] **AC-05.01:** Inclusive taxes are not counted twice; totals match exact component sums.
- [ ] **AC-05.02:** Per-person activity and per-night room units multiply correctly.
- [ ] **AC-05.03:** Missing mandatory fee flags incomplete comparison; currency mismatch cannot silently pass.

## 6. Integration and dependencies

- [Supplier Ingestion and Normalization](01_SUPPLIER_INGESTION_AND_NORMALIZATION.md)
- [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md)
- [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md)
- [Supplier X-Ray](06_SUPPLIER_X_RAY.md)
- [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md)
- [Price and Availability Revalidation](22_PRICE_AND_AVAILABILITY_REVALIDATION.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
