# 06 — Supplier X-Ray

**Area:** User-facing intelligence  
**Priority / stage:** P0  
**Status evidence:** Live in demo per submitted pitch; fixture-backed, not live supplier quotes.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Expose what each supplier is actually selling in a compact, transparent comparison that supports a correct selection.

## 2. Functional requirements and expected behavior

- **FR-06.01:** Open from an existing hotel or sightseeing card using the current modal/drawer component. Show canonical identity and compatible room or experience group.
- **FR-06.02:** Compare all-in price, availability, included meals/transfers/guide, cancellation deadlines, payment terms, supplier reliability and recheck status. Use explicit Not provided for unknowns.
- **FR-06.03:** Mark exact versus related variants; explain why offers are grouped or why a bundle is not equivalent. Show recommended offer with grounded reasons.
- **FR-06.04:** Allow selection of an eligible offer or preview its itinerary impact; preserve existing confirmed selection until user applies a successful change.

## 3. Technical implementation requirements

- Backend comparison query joins canonical identity, group/variant, offers and source evidence. Filter context and expose incompatibility flags.
- Use ranking components and eligibility from shared services; frontend renders structured data without hardcoded prices or score explanations.
- Keep stable offer IDs and quote version, invalidate stale context after dates/occupancy change. Mobile view uses existing responsive patterns.
- Separate details from primary view via progressive disclosure; retain current accent, typography and components.

## 4. Example user or system scenario

Compare three offers for the same Ubud room: one includes breakfast, one has free cancellation, one is nonrefundable. The user can see why the lowest base price is not necessarily the best value.

## 5. Acceptance criteria

- [ ] **AC-06.01:** UI values reconcile with stored normalized records.
- [ ] **AC-06.02:** Related sightseeing bundles are visibly not exact equivalents.
- [ ] **AC-06.03:** Unavailable offer cannot be applied; selected valid offer reaches optimizer/preview flow.

## 6. Integration and dependencies

- [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md)
- [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md)
- [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md)
- [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md)
- [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Price and Availability Revalidation](22_PRICE_AND_AVAILABILITY_REVALIDATION.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
