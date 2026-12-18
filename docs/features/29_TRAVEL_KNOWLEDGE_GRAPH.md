# 29 — Travel Knowledge Graph

**Area:** Decision intelligence  
**Priority / stage:** P2  
**Status evidence:** Planned in submitted pitch.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Represent relationships between hotels, rooms, suppliers, policies, attractions and itineraries so the system can answer cross-domain questions and explain recommendations.

## 2. Functional requirements and expected behavior

- **FR-29.01:** Model canonical entities and typed relationships such as hotel contains room, supplier sells offer, variant belongs to attraction, hotel near activity and offer has policy.
- **FR-29.02:** Query cross-category relationships for discovery, explanation and impact analysis. Preserve provenance and uncertainty on edges.
- **FR-29.03:** Support operator correction propagation and context-aware queries without replacing authoritative prices, availability or itinerary validation.
- **FR-29.04:** Optionally visualize a focused neighborhood of relevant entities using existing visual language, not a decorative full graph.

## 3. Technical implementation requirements

- Start with relational tables/edges and indexed joins; introduce dedicated graph DB only after workload measurements justify it.
- Use stable IDs and edge properties (source, validity, confidence, context); do not create inferred equivalence from mere graph connectivity.
- Build versioned materialization or query layer; handle updates and deleted/corrected relationships.
- Use graph retrieval to ground explanations; deterministic eligibility and optimizer remain authoritative.

## 4. Example user or system scenario

Query hotels with compatible refundable offers near at least three preferred attractions. Return candidates plus the concrete relationship paths that explain why they fit.

## 5. Acceptance criteria

- [ ] **AC-29.01:** Query results agree with canonical catalogue and context filters.
- [ ] **AC-29.02:** Correcting a false match invalidates corresponding graph edges.
- [ ] **AC-29.03:** Graph path does not imply an unverified inclusion or live availability.

## 6. Integration and dependencies

- [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md)
- [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md)
- [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md)
- [Hotel and Experience Content Enrichment](07_HOTEL_AND_EXPERIENCE_CONTENT_ENRICHMENT.md)
- [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md)
- [Stay Gravity](13_STAY_GRAVITY.md)
- [Inventory Operator Console and Match Review](16_INVENTORY_OPERATOR_CONSOLE_AND_MATCH_REVIEW.md)
- [Matching Evidence and Recommendation Explanations](17_MATCHING_EVIDENCE_AND_RECOMMENDATION_EXPLANATIONS.md)
- [Travel Logistics, Maps and Schedule Validation](20_TRAVEL_LOGISTICS_MAPS_AND_SCHEDULE_VALIDATION.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
