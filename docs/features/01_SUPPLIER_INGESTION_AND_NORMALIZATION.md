# 01 — Supplier Ingestion and Normalization

**Area:** Inventory intelligence  
**Priority / stage:** P0  
**Status evidence:** Demo foundation; fixture-backed scope in prior pitch.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Convert heterogeneous hotel and sightseeing supplier records into a consistent, traceable catalogue without losing the original commercial terms.

## 2. Functional requirements and expected behavior

- **FR-01.01:** Accept supplier-specific hotel, room, rate and experience records through adapters; retain source identifiers, raw values and ingestion timestamps.
- **FR-01.02:** Validate required fields, date ranges, currency, numeric values and geographic coordinates. Quarantine invalid records individually; a malformed row must not stop unrelated records.
- **FR-01.03:** Normalize names, address tokens, bed and amenity aliases, fee types, occupancy and structured inclusion fields. Keep unknown values distinct from false or zero.
- **FR-01.04:** Support repeat ingestion and updated records without duplicating offers; preserve version history or equivalent traceable provenance.

## 3. Technical implementation requirements

- Adapter interface maps raw payload to normalized domain schemas. Use the existing validation framework and DB conventions.
- Store raw source records keyed by supplier, external ID and payload hash/version; transactional upsert preserves canonical links.
- Provide batch ingestion outcome counts and reason codes; downstream matching consumes normalized records rather than raw descriptions.
- Never treat sample feeds as live; use deterministic fixtures and explicit mode metadata.

## 4. Example user or system scenario

Two feeds call a hotel “Teak Boutique Ubud” and “Ubud Teak Boutique Hotel”. Both are normalized for matching, but each original supplier name and cancellation text is retained.

## 5. Acceptance criteria

- [ ] **AC-01.01:** Reingesting identical payloads creates no additional active records.
- [ ] **AC-01.02:** Changed price creates a traceable new quote/version without losing identity.
- [ ] **AC-01.03:** Malformed currency and negative price are rejected or quarantined; missing optional meal data remains unknown.

## 6. Integration and dependencies

- [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md)
- [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md)
- [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md)
- [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md)
- [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md)
- [Travel Logistics, Maps and Schedule Validation](20_TRAVEL_LOGISTICS_MAPS_AND_SCHEDULE_VALIDATION.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
