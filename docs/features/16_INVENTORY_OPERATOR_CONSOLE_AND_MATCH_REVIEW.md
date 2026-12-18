# 16 — Inventory Operator Console and Match Review

**Area:** Operations intelligence  
**Priority / stage:** P1  
**Status evidence:** Planned in engineering roadmap.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Give inventory staff a controlled way to correct uncertain matches, inspect provenance and prevent costly wrong-product sales.

## 2. Functional requirements and expected behavior

- **FR-16.01:** Queue low-confidence or contradictory property, room and experience matches for review with side-by-side source evidence.
- **FR-16.02:** Allow authorized merge, keep separate, split or relink decisions with reason and history; preserve supplier offers.
- **FR-16.03:** Surface data completeness, stale records, malformed feed issues and problematic content.
- **FR-16.04:** Propagate accepted corrections to search indices/caches and flag affected stale selections for revalidation.

## 3. Technical implementation requirements

- Use review entities with status, candidate IDs, evidence, decision, reviewer and timestamp; enforce role-based access.
- Apply changes transactionally, version mappings and keep reversible audit trail. Validate cluster consistency before commit.
- Provide filtered queues and existing UI components; avoid building an unrelated admin redesign.
- Maintain operator feedback as labeled evaluation data only with governance and separation from held-out tests.

## 4. Example user or system scenario

Two similarly named hotels near each other have inconsistent addresses. The operator inspects the records and keeps them separate, preventing a misleading combined listing.

## 5. Acceptance criteria

- [ ] **AC-16.01:** Unauthorized users cannot approve merges.
- [ ] **AC-16.02:** Split restores correct supplier links without orphaning offers.
- [ ] **AC-16.03:** Review audit records preserve previous and new mapping; cached results refresh.

## 6. Integration and dependencies

- [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md)
- [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md)
- [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md)
- [Hotel and Experience Content Enrichment](07_HOTEL_AND_EXPERIENCE_CONTENT_ENRICHMENT.md)
- [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md)
- [Supplier Intelligence Lab and Evaluation](18_SUPPLIER_INTELLIGENCE_LAB_AND_EVALUATION.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
