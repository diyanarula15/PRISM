# 08 — Supplier Selection and Explainable Ranking

**Area:** Decision intelligence  
**Priority / stage:** P0  
**Status evidence:** Core demo requirement; rule-based weights unless repository proves otherwise.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Choose relevant, eligible supplier offers and rank listing results using explicit price, quality, preference and commercial signals.

## 2. Functional requirements and expected behavior

- **FR-08.01:** Hard-filter unavailable, incompatible or invalid offers before scoring. Unknown availability is not bookable.
- **FR-08.02:** Rank using comparable total price, quality, cancellation flexibility, payment terms, reliability and contextual relevance. Allow objective-dependent weights and deterministic ties.
- **FR-08.03:** Show meaningful score contributions and the reason a higher-priced offer may be recommended. Keep lowest-price and recommended distinctions clear.
- **FR-08.04:** Use neutral missing-value handling and confidence disclosure; do not invent reliability or convert fit scores to conversion probabilities.

## 3. Technical implementation requirements

- Use normalized component values on a consistent scale; e.g., weighted sum with nonnegative weights totaling one, documented per objective.
- Separate offer scoring from canonical product ranking; avoid rewarding properties simply because they have more duplicate suppliers.
- Return score breakdown, eligibility reasons, ranking version and source fields through API. Cache by context and invalidate on material quote/policy changes.
- Evaluate against price-first and nonpersonalized baselines; ML is a later extension, not a current claim.

## 4. Example user or system scenario

A refundable ₹4,465 offer may outrank a cheaper nonrefundable offer for a flexibility-first traveler. The user sees the exact trade-off rather than an unexplained Best badge.

## 5. Acceptance criteria

- [ ] **AC-08.01:** Increasing flexibility preference changes appropriate rankings.
- [ ] **AC-08.02:** Invalid offer never ranks as eligible even with perfect fit.
- [ ] **AC-08.03:** Stable ties and missing values produce reproducible results; explanations match component scores.

## 6. Integration and dependencies

- [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md)
- [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md)
- [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md)
- [Personalized Search and Discovery](09_PERSONALIZED_SEARCH_AND_DISCOVERY.md)
- [Travel DNA](12_TRAVEL_DNA.md)
- [Supplier Trust Radar](15_SUPPLIER_TRUST_RADAR.md)
- [Advanced Ranking and Machine Learning](24_ADVANCED_RANKING_AND_MACHINE_LEARNING.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
