# 17 — Matching Evidence and Recommendation Explanations

**Area:** Decision intelligence  
**Priority / stage:** P0 / P1 detail  
**Status evidence:** Basic explanations in demo; deeper evidence panels planned.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Make matching, ranking and optimization decisions understandable and traceable to structured facts.

## 2. Functional requirements and expected behavior

- **FR-17.01:** Provide compact reasons on cards and expandable evidence in X-Ray or details panels. Distinguish a match reason from a ranking reason.
- **FR-17.02:** Show price and inclusion differences, confidence evidence, preference contributions and hard constraint outcomes.
- **FR-17.03:** Explain trade-offs with exact before/after data; if evidence is weak or missing, say so.
- **FR-17.04:** Support operators and judges inspecting record IDs, decision version and relevant evidence without overwhelming normal users.

## 3. Technical implementation requirements

- Backend returns typed explanation facts and reason codes, not just prose. Use deterministic templates for amounts and feasibility.
- If an LLM is later used for wording, restrict it to returned facts and preserve deterministic fallback. No LLM arithmetic or invented features.
- Tie explanations to ranking/match/plan version so stale rationales do not survive a new result.
- Keep frontend brief; deeper details use existing disclosure components.

## 4. Example user or system scenario

“Same property: name, address and coordinates agree. This offer is recommended because it includes breakfast and has lower total payable price.” Show only when each statement is supported.

## 5. Acceptance criteria

- [ ] **AC-17.01:** Every numeric explanation reconciles with data.
- [ ] **AC-17.02:** Missing evidence is shown as unknown; no fabricated confidence.
- [ ] **AC-17.03:** Updating ranking or offer data invalidates prior explanation.

## 6. Integration and dependencies

- [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md)
- [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md)
- [Supplier X-Ray](06_SUPPLIER_X_RAY.md)
- [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
