# 28 — Change-Aware Reoptimization

**Area:** Decision intelligence  
**Priority / stage:** P2  
**Status evidence:** Advanced planned performance enhancement; full recomputation is acceptable baseline.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Reduce recalculation cost by recomputing only affected dependencies when it is provably safe, while preserving feasibility and objective quality.

## 2. Functional requirements and expected behavior

- **FR-28.01:** Identify changed offer, route, timing, budget and preference dependencies. Keep independent computations reusable only when context unchanged.
- **FR-28.02:** Recompute affected schedule segments and dependent selections; invalidate cache entries that depend on changed inputs.
- **FR-28.03:** Fall back to full solve when a change has global consequences or correctness cannot be proven. Preserve user locks and validation.
- **FR-28.04:** Expose whether result was full or incremental for engineering observability; user-facing ripple behavior remains the same.

## 3. Technical implementation requirements

- Represent dependencies between offer context, cost components, route legs, schedule nodes, constraints and objectives. Version cached results by input fingerprint.
- Reuse branch-and-bound bounds only if still admissible for new problem; changes in global budget/objective can invalidate entire search.
- Compare incremental results with full solve on randomized and adversarial fixtures; validate both feasibility and objective equivalence under defined tie rules.
- Benchmark cold/warm latency, memory and fallback rate. Do not introduce graph infrastructure solely for this optimization.

## 4. Example user or system scenario

A change in cancellation terms may affect ranking but not travel geometry; a change in hotel location can invalidate multiple legs, schedules and global budget. The latter may require full reoptimization.

## 5. Acceptance criteria

- [ ] **AC-28.01:** Incremental and full solve agree on objective and feasibility where claimed.
- [ ] **AC-28.02:** Budget/lock/objective changes invalidate relevant caches.
- [ ] **AC-28.03:** Fallback handles global changes correctly; measured speedup reported with dataset context.

## 6. Integration and dependencies

- [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md)
- [Travel Logistics, Maps and Schedule Validation](20_TRAVEL_LOGISTICS_MAPS_AND_SCHEDULE_VALIDATION.md)
- [What-If Simulator](23_WHAT_IF_SIMULATOR.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
