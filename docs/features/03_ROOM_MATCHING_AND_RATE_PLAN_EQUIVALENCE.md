# 03 — Room Matching and Rate-Plan Equivalence

**Area:** Inventory intelligence  
**Priority / stage:** P0  
**Status evidence:** Core requirement; X-Ray comparisons shown in demo, exact implementation not audited here.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Compare compatible room inventory independently of property identity while preserving distinct saleable rate plans.

## 2. Functional requirements and expected behavior

- **FR-03.01:** Within a canonical property, identify compatible room categories by occupancy, beds, room size/category and amenities where reliable.
- **FR-03.02:** Separate room identity from rate plan: breakfast, cancellation, payment schedule and price remain distinct offers.
- **FR-03.03:** Require same travel dates, occupancy and comparable currency context before calling prices comparable.
- **FR-03.04:** Expose missing room attributes and uncertain equivalence instead of promising an identical room.

## 3. Technical implementation requirements

- Store room_group, supplier_room_link and hotel_offer with context and evidence. Use structured compatibility rules before similarity.
- Handle ambiguous labels like Deluxe King vs Deluxe Twin using bed and occupancy contradictions; do not assume generic Deluxe is equivalent.
- Normalize cancellation deadlines in property timezone, rate conditions and occupancy details without removing source text.
- Comparison API returns room groups and separate bookable offers with eligibility and non-equivalence reasons.

## 4. Example user or system scenario

A Deluxe King room with breakfast and free cancellation is the same compatible room group as a room-only nonrefundable Deluxe King, but the offers are not identical rate plans.

## 5. Acceptance criteria

- [ ] **AC-03.01:** Different beds or incompatible occupancy remain separate or uncertain.
- [ ] **AC-03.02:** Same room, different refund policy stays separately selectable.
- [ ] **AC-03.03:** Changing dates or guest count invalidates comparison until refreshed.

## 6. Integration and dependencies

- [Supplier Ingestion and Normalization](01_SUPPLIER_INGESTION_AND_NORMALIZATION.md)
- [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md)
- [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md)
- [Supplier X-Ray](06_SUPPLIER_X_RAY.md)
- [Price and Availability Revalidation](22_PRICE_AND_AVAILABILITY_REVALIDATION.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
