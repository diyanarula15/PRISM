# 02 — Canonical Hotel Identity and Deduplication

**Area:** Inventory intelligence  
**Priority / stage:** P0  
**Status evidence:** Core TBO requirement; consolidation shown in prior demo pitch.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Identify the same physical hotel across suppliers and display one canonical property rather than a clutter of duplicate search results.

## 2. Functional requirements and expected behavior

- **FR-02.01:** Generate candidates within sensible location blocks; compare normalized names, aliases, address and geographic evidence.
- **FR-02.02:** Separate a confirmed match, uncertain candidate and distinct property; retain supplier-specific IDs and all individual offers.
- **FR-02.03:** Never merge merely on name similarity; hard geographic or address contradictions block automatic merging.
- **FR-02.04:** Support operator review, reversible mapping corrections and stable canonical identity.

## 3. Technical implementation requirements

- Candidate blocking by destination, geo buckets or normalized tokens reduces all-pairs work. Score corroborating attributes; thresholds are tuned using labeled examples, not arbitrary universal guarantees.
- Use canonical_property and supplier_property_link or equivalent storage; link every offer to its source and canonical property.
- Avoid transitive false merges: verify cluster consistency when adding a member. Store decision evidence and version.
- Search returns one property card with room groups and supplier counts.

## 4. Example user or system scenario

Illustrative: 11 supplier hotel offers map to four properties in the pitch dataset; this is consolidation, not a measured accuracy result.

## 5. Acceptance criteria

- [ ] **AC-02.01:** Same property aliases merge; identically named properties in different cities do not.
- [ ] **AC-02.02:** Missing geo and weak textual match stays uncertain.
- [ ] **AC-02.03:** A contradictory third record cannot join an otherwise valid cluster through a chain of pairwise matches.

## 6. Integration and dependencies

- [Supplier Ingestion and Normalization](01_SUPPLIER_INGESTION_AND_NORMALIZATION.md)
- [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md)
- [Inventory Operator Console and Match Review](16_INVENTORY_OPERATOR_CONSOLE_AND_MATCH_REVIEW.md)
- [Matching Evidence and Recommendation Explanations](17_MATCHING_EVIDENCE_AND_RECOMMENDATION_EXPLANATIONS.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
