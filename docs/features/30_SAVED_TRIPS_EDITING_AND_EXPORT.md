# 30 — Saved Trips, Editing and Export

**Area:** Platform foundations  
**Priority / stage:** Existing-product preservation  
**Status evidence:** Inherited Build My Holiday capability; retain if present, not asserted as newly built PRISM feature.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Preserve the existing ability to revisit and edit a planned trip, while making the distinction between a saved plan and a live booking clear.

## 2. Functional requirements and expected behavior

- **FR-30.01:** Allow saving a draft or selected plan with stable ID and reopening it, where existing behavior supports it. Show saved quote timestamp and trip status.
- **FR-30.02:** Keep existing edit controls and locked selections; use impact preview and validation for PRISM-relevant hotel/activity changes.
- **FR-30.03:** Export the selected itinerary using existing export mechanism, with ground-trip scope, supplier details, estimated costs and data-mode/freshness disclosure.
- **FR-30.04:** Keep search-new-trip/reset behavior separate from saved trips; do not delete saved user data inadvertently.

## 3. Technical implementation requirements

- Reuse existing persistence and draft/export APIs after repository audit. Persist plan revision and quote context rather than recomputing historical totals silently.
- Access control for saved trip identifiers where multiuser; optimistic revision checks for edits.
- Render exports from accepted snapshot; distinguish planned or estimated itinerary from confirmation/reservation receipt.
- Legacy flights/arrival-delay rescue and actual booking flows are not new PRISM requirements; retain compatible existing behavior without expanding demo scope.

## 4. Example user or system scenario

A traveler saves a ground-trip plan, restarts the application, reopens it and previews a new hotel. The saved plan is unchanged until explicit apply; export reflects the accepted revision.

## 5. Acceptance criteria

- [ ] **AC-30.01:** Save/reopen survives restart if persistence is promised.
- [ ] **AC-30.02:** Cancel preview leaves saved revision unchanged; export totals match accepted snapshot.
- [ ] **AC-30.03:** New search does not accidentally erase previously saved trips.

## 6. Integration and dependencies

- [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md)
- [Price and Availability Revalidation](22_PRICE_AND_AVAILABILITY_REVALIDATION.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
