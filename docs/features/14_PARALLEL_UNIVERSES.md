# 14 — Parallel Universes

**Area:** User-facing intelligence  
**Priority / stage:** P1  
**Status evidence:** Live in demo per pitch; three options shown with sample ground-trip totals.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Offer distinct feasible versions of the same holiday so users can choose the trade-off that matters to them.

## 2. Functional requirements and expected behavior

- **FR-14.01:** Generate Budget Optimized, Balanced and Experience First plans with documented objectives, preserving identical hard constraints.
- **FR-14.02:** Compare totals, selected stays, activity quality/fit, travel time, advantages and sacrifices. Avoid claiming that Experience First must have highest overall fit if its objective differs.
- **FR-14.03:** Reuse existing package comparison UI and allow choosing any eligible option. If only one distinct solution exists, explain rather than duplicate it.
- **FR-14.04:** Show objective-specific rationale and allow inspection of chosen supplier offers.

## 3. Technical implementation requirements

- Use existing optimizer with explicit varied weights or multiobjective nondominated candidates; label objective definitions and score normalization.
- Apply diversity rule or deduplicate by meaningful selections; validate feasibility independently for each alternative.
- Cache shared catalogue and route computations. Maintain separate plan IDs/revisions until selection.
- Use objective-aware tie-breaking and no unsupported Pareto-optimality claim.

## 4. Example user or system scenario

Prior video review recorded ₹16,021 Budget, ₹18,809 Balanced, ₹25,197 Experience First in one fixture run; these are historical demo values, not fixed outputs.

## 5. Acceptance criteria

- [ ] **AC-14.01:** All alternatives meet hard constraints and reference actual offers.
- [ ] **AC-14.02:** Distinct objectives produce meaningful differences where dataset permits.
- [ ] **AC-14.03:** Comparison totals equal plan details and selecting a plan does not mutate other plans.

## 6. Integration and dependencies

- [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Travel DNA](12_TRAVEL_DNA.md)
- [Stay Gravity](13_STAY_GRAVITY.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
