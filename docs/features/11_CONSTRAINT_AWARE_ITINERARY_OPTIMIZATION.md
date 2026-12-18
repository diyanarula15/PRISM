# 11 — Constraint-Aware Itinerary Optimization

**Area:** Decision intelligence  
**Priority / stage:** P0  
**Status evidence:** Existing Build My Holiday optimizer intended for reuse; verify actual algorithm before claiming branch-and-bound.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Generate complete feasible ground-trip combinations rather than independently recommending attractive but incompatible bookings.

## 2. Functional requirements and expected behavior

- **FR-11.01:** Select eligible hotel and activities subject to dates, occupancy, budget, timing, travel buffers and user locks.
- **FR-11.02:** Calculate known hotel/activity/mandatory fees and estimated transport, with scope clearly labeled ground trip where flights are excluded.
- **FR-11.03:** Support objective modes and return actual selected offers, schedule, costs, travel legs, feasibility and explanations.
- **FR-11.04:** If no feasible solution exists, return reasons and explicit possible relaxations; never silently drop hard constraints.

## 3. Technical implementation requirements

- Reuse existing proven optimizer. If best-first branch-and-bound is present, define search states, priority queue, safe optimistic lower bounds and deterministic ties.
- For minimization prune only when a valid lower bound cannot beat incumbent (respect tie/alternative requirements). For weighted objectives use a safe bound in the same objective units.
- Cache candidate sets and context-sensitive route estimates; do not reuse incompatible quote or constraint state.
- Compare tiny instances with exhaustive oracle. If timeout returns best found, do not claim certified optimality.

## 4. Example user or system scenario

Pitch reported 740 evaluated combinations and three feasible displayed plans. This is an illustrative recorded scenario count; it does not prove all possible plans were searched or optimal.

## 5. Acceptance criteria

- [ ] **AC-11.01:** All returned feasible plans pass an independent constraint validator.
- [ ] **AC-11.02:** Tiny randomized instances agree with exhaustive objective optimum when optimality claimed.
- [ ] **AC-11.03:** Locks survive recalculation; impossible budget yields honest failure.

## 6. Integration and dependencies

- [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md)
- [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md)
- [Personalized Search and Discovery](09_PERSONALIZED_SEARCH_AND_DISCOVERY.md)
- [Stay Gravity](13_STAY_GRAVITY.md)
- [Parallel Universes](14_PARALLEL_UNIVERSES.md)
- [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
