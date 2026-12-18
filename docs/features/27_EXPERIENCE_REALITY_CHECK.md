# 27 — Experience Reality Check

**Area:** User-facing intelligence  
**Priority / stage:** P2  
**Status evidence:** Planned in submitted pitch; weather/crowd capability depends on reliable external data.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Identify experiences or combinations that look appealing in isolation but may be impractical or uncomfortable for the actual traveler.

## 2. Functional requirements and expected behavior

- **FR-27.01:** Flag excessive transfers, unrealistic schedules, demanding walking/activity levels, unsuitable time slots and conflicting bookings using available data.
- **FR-27.02:** Where authorized reliable data exists, incorporate weather sensitivity, forecast and crowd indicators with timestamps, uncertainty and coverage.
- **FR-27.03:** Explain the concrete reason and suggest feasible alternatives or schedule changes; distinguish hard infeasibility from softer comfort warning.
- **FR-27.04:** Allow travelers to override soft warnings, never conceal hard constraint violations. Do not present predicted weather/crowds as guarantees.

## 3. Technical implementation requirements

- Rule engine consumes itinerary schedule, route estimates, structured activity demands and Travel DNA. Configurable thresholds must be inspectable.
- External forecast/crowd adapters provide source, observation/forecast horizon and confidence; unavailable inputs remain unknown.
- Warnings carry stable reason codes, severity, affected IDs and grounded alternatives. Recompute on scenario or itinerary updates.
- Use existing timeline/cards and concise warnings; avoid alarming or unsupported health/accessibility judgments.

## 4. Example user or system scenario

A relaxed traveler selects multiple distant tours on the same day. PRISM flags the high travel burden and offers a better-paced alternative; a weather-sensitive outdoor activity may receive a forecast-dependent warning if data is available.

## 5. Acceptance criteria

- [ ] **AC-27.01:** Hard schedule conflict distinguished from soft fatigue concern.
- [ ] **AC-27.02:** Missing weather data produces no fabricated forecast.
- [ ] **AC-27.03:** Warnings disappear/update when the underlying schedule changes; suggested alternatives are feasible.

## 6. Integration and dependencies

- [Travel DNA](12_TRAVEL_DNA.md)
- [Stay Gravity](13_STAY_GRAVITY.md)
- [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md)
- [Travel Logistics, Maps and Schedule Validation](20_TRAVEL_LOGISTICS_MAPS_AND_SCHEDULE_VALIDATION.md)
- [What-If Simulator](23_WHAT_IF_SIMULATOR.md)
- [Live Multi-Supplier Connectivity](26_LIVE_MULTI_SUPPLIER_CONNECTIVITY.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
