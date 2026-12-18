# 20 — Travel Logistics, Maps and Schedule Validation

**Area:** Decision intelligence  
**Priority / stage:** P0  
**Status evidence:** Existing itinerary/maps integration; exact routing source not independently verified.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Ensure the relationship between accommodation and activities is grounded in location, travel estimates, and feasible time windows.

## 2. Functional requirements and expected behavior

- **FR-20.01:** Build daily ordered itineraries with activity start/end, duration, transfers, buffers, opening windows and arrival/departure where in scope.
- **FR-20.02:** Calculate travel time and estimated cost between relevant locations, accounting for included transfers so they are not charged twice.
- **FR-20.03:** Display existing interactive map pins and route lines when supported; align map and itinerary selection state.
- **FR-20.04:** When hotel or activity changes, validate schedule feasibility, highlight updated legs and explain conflicts or missing route information.

## 3. Technical implementation requirements

- Route records contain origin/destination, mode, duration, cost, source, freshness and estimate flag. Use directed matrix and relevant time assumptions; do not assume symmetric legs.
- Use destination-local time and timezone-aware timestamps; independent constraint validator checks no overlaps, required buffers and opening windows.
- Prefer permitted route provider or reproducible fixture matrix; straight-line fallback labeled as estimate with documented method. Unknown is not zero.
- Reuse map components and style; routes must derive from current plan, not decorative hardcoded geometry.

## 4. Example user or system scenario

An activity at 09:00 becomes unreachable from a new hotel with the current buffer. PRISM moves it only if an eligible time slot exists; otherwise it marks the proposed plan infeasible or suggests an alternative.

## 5. Acceptance criteria

- [ ] **AC-20.01:** Travel time and activity duration fit each daily window.
- [ ] **AC-20.02:** Included transport is not double-counted; missing legs flagged.
- [ ] **AC-20.03:** Map pins and highlighted routes follow accepted itinerary, and timezone/date boundary cases pass.

## 6. Integration and dependencies

- [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Stay Gravity](13_STAY_GRAVITY.md)
- [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
