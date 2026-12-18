# 19 — Trip Ripple Effect and Impact Engine

**Area:** User-facing intelligence  
**Priority / stage:** P0  
**Status evidence:** Live in demo per pitch; exact current behavior needs repository verification.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Preview how a change to one booking affects the entire itinerary, and make the consequences visible rather than hiding them in a text report.

## 2. Functional requirements and expected behavior

- **FR-19.01:** From existing hotel or activity control, request an impact preview. Preserve confirmed plan and locked selections while processing; show existing pending feedback.
- **FR-19.02:** Recalculate accommodation, activities, included services, transport, timing, budget, fit and feasibility; repair/reoptimize dependent selections if necessary. Return explicit reasons when no feasible alternative exists.
- **FR-19.03:** Compare immutable before and after snapshots using stable IDs, typed values and exact deltas. List changed schedules, activities and routes separately from aggregate metrics; count distinct affected targets using a documented rule.
- **FR-19.04:** Show preview, concise trade-offs, warnings and apply/cancel action. Apply only accepted valid revision; cancel keeps original. Handle activity replacements as well as hotel and rate-plan changes.
- **FR-19.05:** Animate a circular wave from the triggering element using existing accent token; illuminate only changed cards when the wave reaches them, animate counters, display compact deltas, highlight changed timeline times/routes. Keep unchanged cards stable and detailed impact expandable.

## 3. Technical implementation requirements

- Backend owns amounts, schedule and feasibility. Preview request carries itinerary ID, expected revision, changed offer ID, locks and request ID. Return candidate snapshot, impact.changes and affected IDs, feasibility, warnings and summary. Apply atomically checks revision and quote status; no mutation during preview.
- Use pure diff keyed by entity ID and metric; integer money/minutes, explicit unknown, exact new − old values. Do not count the same target twice; distinguish changed targets and changed fields.
- Frontend orchestrator state: idle → pending → valid preview → ripple/propagate → settled → apply/cancel. If new request supersedes old, cancel stale animation/response; handle resize, scroll and unmount.
- Motion target ~1–1.5s after response; accent means changed, existing warning/error means negative/conflict. Reduced motion substitutes static highlights, labels and exact final values.
- Keep old/new/delta synchronized during counter transition; avoid misleading transient arithmetic. Use existing cards, timeline, map and modals; no UI redesign or fabricated map updates.

## 4. Example user or system scenario

Historical pitch demo: accommodation −₹3,150, transport +₹362, net ground-trip change −₹2,788, travel +28 minutes. The result was shown as feasible. These recorded figures are illustrative evidence of that particular scenario, not hardcoded acceptance outputs.

## 5. Acceptance criteria

- [ ] **AC-19.01:** Every delta equals after minus before; all subtotals reconcile.
- [ ] **AC-19.02:** Changed activity times/order and routes highlight only when genuinely affected; no-change case does not animate success.
- [ ] **AC-19.03:** Preview cancel preserves old plan; stale apply fails safely; rapid switching shows latest accepted response.
- [ ] **AC-19.04:** Backend error preserves old state; reduced-motion users see same information; offscreen targets show changes when revealed.
- [ ] **AC-19.05:** The affected count matches visible/expandable distinct targets and is not a fixed number.

## 6. Integration and dependencies

- [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md)
- [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Stay Gravity](13_STAY_GRAVITY.md)
- [Matching Evidence and Recommendation Explanations](17_MATCHING_EVIDENCE_AND_RECOMMENDATION_EXPLANATIONS.md)
- [Travel Logistics, Maps and Schedule Validation](20_TRAVEL_LOGISTICS_MAPS_AND_SCHEDULE_VALIDATION.md)
- [What-If Simulator](23_WHAT_IF_SIMULATOR.md)
- [Change-Aware Reoptimization](28_CHANGE_AWARE_REOPTIMIZATION.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
