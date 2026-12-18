# 21 — Deterministic Demo Mode and Reset

**Area:** Platform foundations  
**Priority / stage:** P0  
**Status evidence:** Sample dataset used in demo; reset mechanism must be verified.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Provide a reliable, repeatable, clearly labeled sample environment that exercises real algorithms without commercial supplier access.

## 2. Functional requirements and expected behavior

- **FR-21.01:** Load a coherent Bali fixture dataset with multiple suppliers, property aliases, similar but distinct hotels, room/rate variants, experience bundles, fees, policies and travel legs.
- **FR-21.02:** Support a fresh start and repeatable reset to baseline; document exact supported dates, traveler context and best recording scenario.
- **FR-21.03:** Indicate sample data and estimated values throughout. Do not silently call live suppliers or simulate real reservations as completed purchases.
- **FR-21.04:** Keep fixture values separate from business logic; allow tests to introduce new records and variations to verify generalization.

## 3. Technical implementation requirements

- Seed through existing repository loader or migrations into isolated test/demo storage. Deterministic IDs, fixed seeds and controlled clock where necessary.
- Provide local-only reset command or protected endpoint; refuse reset outside demo environment.
- Golden-path integration test spans search, X-Ray, optimizer, ripple preview/apply and reset. Record input context and computed output, not static JSON chosen solely for presentation.
- Keep sample and live credentials/configs separate; explicitly document mode startup and limitations.

## 4. Example user or system scenario

Four-day Bali scenario with two adults; repeat search, compare offers, switch hotel and reset. Replaying same fixture context reproduces totals except deliberately time-dependent fields.

## 5. Acceptance criteria

- [ ] **AC-21.01:** Same seed/context produces same stable results.
- [ ] **AC-21.02:** Reset restores baseline without touching other data.
- [ ] **AC-21.03:** No paid booking, real supplier side effects or hidden live calls during demo.

## 6. Integration and dependencies

- [Supplier Ingestion and Normalization](01_SUPPLIER_INGESTION_AND_NORMALIZATION.md)
- [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md)
- [Personalized Search and Discovery](09_PERSONALIZED_SEARCH_AND_DISCOVERY.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
