# 13 — Stay Gravity

**Area:** User-facing intelligence  
**Priority / stage:** P1 (basic demo support)  
**Status evidence:** Seeded in demo according to submitted pitch; full geospatial implementation planned.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Evaluate a hotel by how well its location fits the actual planned experiences, not only its star rating or nightly rate.

## 2. Functional requirements and expected behavior

- **FR-13.01:** Calculate hotel-to-activity accessibility using weighted travel time and transport burden. Include return legs where appropriate and respect itinerary sequence.
- **FR-13.02:** Show which activities are easy or difficult to reach, expected commute and why a central stay may be better overall.
- **FR-13.03:** Update accessibility when activities, hotel or transportation assumptions change.
- **FR-13.04:** Explain unknown or approximate routing; do not present straight-line distance as exact driving time.

## 3. Technical implementation requirements

- Use route matrix with mode, direction, timestamp, provider/estimation method and destination timezone where relevant.
- Illustrative access cost = sum of importance weights × relevant travel minutes; normalize against defined reference and avoid double-counting if ranking already includes travel time.
- Keep geo calculations backend-owned; use existing map and hotel cards, optionally visualize accessibility zones when supported.
- Cache by endpoints, mode, time window and provider context; invalidate when itinerary changes.

## 4. Example user or system scenario

A cheaper remote hotel may have lower accommodation cost but more transport time. Stay Gravity exposes that cost before the user commits.

## 5. Acceptance criteria

- [ ] **AC-13.01:** Hotel closer to selected activities has better access score all else equal.
- [ ] **AC-13.02:** Switching an activity invalidates relevant route estimates.
- [ ] **AC-13.03:** Missing routes display unknown and cannot falsely appear as zero commute.

## 6. Integration and dependencies

- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Travel DNA](12_TRAVEL_DNA.md)
- [Parallel Universes](14_PARALLEL_UNIVERSES.md)
- [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
