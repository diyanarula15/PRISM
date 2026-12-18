# 12 — Travel DNA

**Area:** User-facing intelligence  
**Priority / stage:** P1 (basic demo support)  
**Status evidence:** Seeded in demo according to submitted pitch; richer profile planned.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Capture how a traveler prefers to travel and translate it into an editable, transparent preference profile.

## 2. Functional requirements and expected behavior

- **FR-12.01:** Elicit interests, pace, budget flexibility, cancellation preference, walking tolerance, crowd tolerance and convenience priorities only as relevant.
- **FR-12.02:** Offer lightweight controls using current UI; do not force lengthy onboarding. Make each preference inspectable and editable.
- **FR-12.03:** Separate hard constraints from soft preferences, and distinguish explicit answers from inferred values.
- **FR-12.04:** Show fit score and contributions, explaining recommendations in terms of user preferences; allow overrides.

## 3. Technical implementation requirements

- Represent preference vector with bounded values, provenance, optional unknown and version. Normalize components; use defined weights in ranking.
- Use clear scoring denominators and explain what a score out of 100 means. Do not label it as satisfaction probability.
- Support session-only profiles and optional saved preferences with consent. Long-term learning is separate feature 25.
- Missing preferences use transparent neutral defaults rather than pretending the traveler has answered.

## 4. Example user or system scenario

A relaxed culture-focused traveler sees a feasible itinerary with fewer travel legs prioritized over an action-packed tour schedule, while retaining control of budget and cancellation settings.

## 5. Acceptance criteria

- [ ] **AC-12.01:** Changing pace or interest changes relevant recommendations.
- [ ] **AC-12.02:** Hard restrictions never overridden by fit.
- [ ] **AC-12.03:** Reset/override removes inferred preference and recalculates scores.

## 6. Integration and dependencies

- [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md)
- [Personalized Search and Discovery](09_PERSONALIZED_SEARCH_AND_DISCOVERY.md)
- [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md)
- [What-If Simulator](23_WHAT_IF_SIMULATOR.md)
- [Consent-Based Preference Learning](25_CONSENT_BASED_PREFERENCE_LEARNING.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
