# 10 — Inventory Persistence and Catalogue Integrity

**Area:** Platform foundations  
**Priority / stage:** P0  
**Status evidence:** Engineering requirement; actual database and persistence must be audited.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Ensure inventory, source links, offers and relevant itinerary state have a consistent storage model and reliable lifecycle.

## 2. Functional requirements and expected behavior

- **FR-10.01:** Store canonical properties, rooms, experience groups/variants, supplier links, offers and provenance using existing database conventions.
- **FR-10.02:** Support migrations, atomic writes and stable IDs; keep data integrity during reingestion and corrections.
- **FR-10.03:** Preserve durable records across restart where promised; distinguish transient computations and fixture-backed data from persisted records.
- **FR-10.04:** Provide safe isolated demo reset and maintain audit history for important mappings and quote revisions.

## 3. Technical implementation requirements

- Prefer existing DB (SQLite if already used); do not mandate a migration to PostgreSQL without scale evidence.
- Use foreign keys/unique constraints, indexes on supplier IDs, property links, destination and offer context; enforce invariants at transaction boundary.
- Version records and itinerary revisions; ensure referential integrity and idempotent operations.
- Test on disposable DB; never reset production data. Document actual schema and backup/recovery requirements.

## 4. Example user or system scenario

After a hotel offer is updated, the canonical property remains stable; old itinerary snapshots can still reference the historical quoted amount instead of silently changing.

## 5. Acceptance criteria

- [ ] **AC-10.01:** Restart retains durable data; duplicate IDs and invalid references rejected.
- [ ] **AC-10.02:** Failed transaction cannot leave orphaned offers or partially applied itinerary.
- [ ] **AC-10.03:** Demo reset affects only isolated fixture state.

## 6. Integration and dependencies

- [Supplier Ingestion and Normalization](01_SUPPLIER_INGESTION_AND_NORMALIZATION.md)
- [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md)
- [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md)
- [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Deterministic Demo Mode and Reset](21_DETERMINISTIC_DEMO_MODE_AND_RESET.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
