# 23 — What-If Simulator

**Area:** User-facing intelligence  
**Priority / stage:** P1  
**Status evidence:** Planned in submitted pitch.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Let users explore hypothetical dates, group sizes, budget and policy requirements without changing their chosen trip.

## 2. Functional requirements and expected behavior

- **FR-23.01:** Create independent scenario from current itinerary; allow changing dates, traveler count, budget, flexibility or locks.
- **FR-23.02:** Re-run eligibility, quote context, ranking and optimization for scenario. Show feasible alternatives, costs, travel time and affected decisions against baseline.
- **FR-23.03:** Save or discard hypothetical scenario where supported; apply only through explicit validated commit. Clearly label baseline versus hypothetical state.
- **FR-23.04:** Explain infeasible scenarios and potential relaxations without automatically altering user constraints.

## 3. Technical implementation requirements

- Use immutable scenario snapshots keyed by baseline revision and changed context; reuse route and inventory caches only when valid for new context.
- Scenario API returns plan candidates, constraint violations, objective scores and typed diff; no write to confirmed itinerary during evaluation.
- Date/group changes invalidate old quotes; revalidation required for live acceptance.
- Reuse existing comparison and ripple summary controls. Avoid conflating what-if with ordinary change preview: what-if changes broader search context.

## 4. Example user or system scenario

What if two travelers become four, or all rooms must be refundable? Compare updated room capacity, eligible rate plans and budget before deciding.

## 5. Acceptance criteria

- [ ] **AC-23.01:** Discarding scenario leaves baseline unchanged.
- [ ] **AC-23.02:** Group-size change re-evaluates occupancy and per-person costs.
- [ ] **AC-23.03:** Stale baseline revision or unavailable quote blocks apply until refreshed.

## 6. Integration and dependencies

- [Personalized Search and Discovery](09_PERSONALIZED_SEARCH_AND_DISCOVERY.md)
- [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Travel DNA](12_TRAVEL_DNA.md)
- [Parallel Universes](14_PARALLEL_UNIVERSES.md)
- [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md)
- [Price and Availability Revalidation](22_PRICE_AND_AVAILABILITY_REVALIDATION.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
