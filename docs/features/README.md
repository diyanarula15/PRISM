# PRISM — Complete Feature Specifications

**Understand every offer. Optimize every decision.**

This pack is the feature-level specification of PRISM, extending Build My Holiday to solve TBO’s Multi-Supplier Optimization problem. Each feature has a dedicated Markdown document describing purpose, behavior, technical requirements, scenario, acceptance criteria and links to dependencies.

## Scope and status

The original engineering roadmap contains 22 feature entries. This pack covers all 22, separates cross-cutting capabilities into their own files, explicitly includes TBO content/image enrichment, and records inherited save/edit/export behavior as a preservation requirement. It contains 30 feature specifications, plus this index. Priorities are carried over or clarified; they are planning choices, not a report of implementation.

The submitted ideation deck labels Supplier X-Ray, Experience Fingerprint, Parallel Universes and Trip Ripple Effect as live in demo; Travel DNA and Stay Gravity as seeded in demo; Experience Reality Check, Supplier Trust Radar, What-If Simulator and Travel Knowledge Graph as planned. “Live in demo” does not mean live supplier inventory. The current repository was not inspected for this pack; no implementation or test status is certified.

## Feature index

| ID | Feature | Area | Priority |
|---|---|---|---|
| 01 | [Supplier Ingestion and Normalization](01_SUPPLIER_INGESTION_AND_NORMALIZATION.md) | Inventory intelligence | P0 |
| 02 | [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md) | Inventory intelligence | P0 |
| 03 | [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md) | Inventory intelligence | P0 |
| 04 | [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md) | Inventory intelligence | P0 |
| 05 | [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md) | Inventory intelligence | P0 |
| 06 | [Supplier X-Ray](06_SUPPLIER_X_RAY.md) | User-facing intelligence | P0 |
| 07 | [Hotel and Experience Content Enrichment](07_HOTEL_AND_EXPERIENCE_CONTENT_ENRICHMENT.md) | Inventory intelligence | Core TBO / P1 expansion |
| 08 | [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md) | Decision intelligence | P0 |
| 09 | [Personalized Search and Discovery](09_PERSONALIZED_SEARCH_AND_DISCOVERY.md) | User-facing intelligence | P0 |
| 10 | [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md) | Platform foundations | P0 |
| 11 | [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md) | Decision intelligence | P0 |
| 12 | [Travel DNA](12_TRAVEL_DNA.md) | User-facing intelligence | P1 (basic demo support) |
| 13 | [Stay Gravity](13_STAY_GRAVITY.md) | User-facing intelligence | P1 (basic demo support) |
| 14 | [Parallel Universes](14_PARALLEL_UNIVERSES.md) | User-facing intelligence | P1 |
| 15 | [Supplier Trust Radar](15_SUPPLIER_TRUST_RADAR.md) | Operations intelligence | P1 |
| 16 | [Inventory Operator Console and Match Review](16_INVENTORY_OPERATOR_CONSOLE_AND_MATCH_REVIEW.md) | Operations intelligence | P1 |
| 17 | [Matching Evidence and Recommendation Explanations](17_MATCHING_EVIDENCE_AND_RECOMMENDATION_EXPLANATIONS.md) | Decision intelligence | P0 / P1 detail |
| 18 | [Supplier Intelligence Lab and Evaluation](18_SUPPLIER_INTELLIGENCE_LAB_AND_EVALUATION.md) | Operations intelligence | P1 |
| 19 | [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md) | User-facing intelligence | P0 |
| 20 | [Travel Logistics, Maps and Schedule Validation](20_TRAVEL_LOGISTICS_MAPS_AND_SCHEDULE_VALIDATION.md) | Decision intelligence | P0 |
| 21 | [Deterministic Demo Mode and Reset](21_DETERMINISTIC_DEMO_MODE_AND_RESET.md) | Platform foundations | P0 |
| 22 | [Price and Availability Revalidation](22_PRICE_AND_AVAILABILITY_REVALIDATION.md) | Operations intelligence | Pilot prerequisite / P2 |
| 23 | [What-If Simulator](23_WHAT_IF_SIMULATOR.md) | User-facing intelligence | P1 |
| 24 | [Advanced Ranking and Machine Learning](24_ADVANCED_RANKING_AND_MACHINE_LEARNING.md) | Decision intelligence | P2 |
| 25 | [Consent-Based Preference Learning](25_CONSENT_BASED_PREFERENCE_LEARNING.md) | Decision intelligence | P2 |
| 26 | [Live Multi-Supplier Connectivity](26_LIVE_MULTI_SUPPLIER_CONNECTIVITY.md) | Platform foundations | P2 / pilot |
| 27 | [Experience Reality Check](27_EXPERIENCE_REALITY_CHECK.md) | User-facing intelligence | P2 |
| 28 | [Change-Aware Reoptimization](28_CHANGE_AWARE_REOPTIMIZATION.md) | Decision intelligence | P2 |
| 29 | [Travel Knowledge Graph](29_TRAVEL_KNOWLEDGE_GRAPH.md) | Decision intelligence | P2 |
| 30 | [Saved Trips, Editing and Export](30_SAVED_TRIPS_EDITING_AND_EXPORT.md) | Platform foundations | Existing-product preservation |

## Product flow

```mermaid
flowchart TD
  A[Supplier feeds and fixtures] --> B[Ingestion and normalization]
  B --> C[Canonical property / room / experience identity]
  C --> D[Catalogue and offer storage]
  D --> E[Price parity and eligibility]
  E --> F[Ranking and personalized search]
  F --> G[Supplier X-Ray and itinerary optimizer]
  G --> H[Parallel Universes and Stay Gravity]
  G --> I[Trip Ripple and What-if]
  I --> J[Validate and apply accepted changes]
  D --> K[Operator review and evaluation]
  K --> C
  L[Live adapters and revalidation] --> E
```

## Original roadmap coverage

| Prior blueprint feature | Dedicated specification |
|---|---|
| Supplier ingestion + schema normalization | [Supplier Ingestion and Normalization](01_SUPPLIER_INGESTION_AND_NORMALIZATION.md) |
| Canonical hotel identity | [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md) |
| Room and rate-plan equivalence | [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md) |
| Experience fingerprints | [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md) |
| Supplier X-Ray | [Supplier X-Ray](06_SUPPLIER_X_RAY.md) |
| Price + fee parity | [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md) |
| Ranking / discovery | [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md) |
| Existing package optimizer | [Constraint-Aware Itinerary Optimization](11_CONSTRAINT_AWARE_ITINERARY_OPTIMIZATION.md) |
| Trip Ripple Effect | [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md) |
| Deterministic demo mode | [Deterministic Demo Mode and Reset](21_DETERMINISTIC_DEMO_MODE_AND_RESET.md) |
| Parallel Universes | [Parallel Universes](14_PARALLEL_UNIVERSES.md) |
| Travel DNA | [Travel DNA](12_TRAVEL_DNA.md) |
| Stay Gravity | [Stay Gravity](13_STAY_GRAVITY.md) |
| Supplier Trust Radar | [Supplier Trust Radar](15_SUPPLIER_TRUST_RADAR.md) |
| What-if simulator | [What-If Simulator](23_WHAT_IF_SIMULATOR.md) |
| Inventory operator console | [Inventory Operator Console and Match Review](16_INVENTORY_OPERATOR_CONSOLE_AND_MATCH_REVIEW.md) |
| Knowledge graph | [Travel Knowledge Graph](29_TRAVEL_KNOWLEDGE_GRAPH.md) |
| Weather/crowd reality check | [Experience Reality Check](27_EXPERIENCE_REALITY_CHECK.md) |
| Preference learning | [Consent-Based Preference Learning](25_CONSENT_BASED_PREFERENCE_LEARNING.md) |
| Live supplier connectivity | [Live Multi-Supplier Connectivity](26_LIVE_MULTI_SUPPLIER_CONNECTIVITY.md) |
| Advanced ranking / ML | [Advanced Ranking and Machine Learning](24_ADVANCED_RANKING_AND_MACHINE_LEARNING.md) |
| Change-aware reoptimization | [Change-Aware Reoptimization](28_CHANGE_AWARE_REOPTIMIZATION.md) |

## Suggested reading / build order

1. P0 data foundation: 01–05, 10, 21. Resolve identity and price correctness before ranking.
2. Demo flow: 06, 08, 09, 11, 17, 19, 20; validate end to end using fixtures.
3. Supporting personalization and decision features: 12–14; preserve existing behavior in 30.
4. Operational and pilot improvements: 07, 15, 16, 18, 22, 23, 26; authorized real integration only.
5. Future intelligence and scaling: 24, 25, 27–29; implement only after data quality and measurement foundations exist.

## Shared non-negotiables

- TBO’s primary goal is multi-supplier inventory quality, product matching, discoverability, ranking and price competitiveness. Itinerary creativity is downstream value, not a substitute for those requirements.
- Preserve source provenance; canonical identity is not bookable equivalence. Do not flatten different rooms, bundles, rate plans, or policies.
- Backend owns authoritative financial arithmetic, eligibility, schedule, plan revisions and impact. Frontend owns presentation and motion.
- Keep actual Build My Holiday visual identity and reusable components. Use the existing accent token for changed states, with accessible semantic warnings.
- Ground-trip scope: do not imply flights, meals outside included offers, live reservations, payment or verified availability in fixture demo.
- Respect data privacy, authorization, quote freshness, unknown values, auditability, and controlled evaluation. Do not invent conversion uplift, measured latency, model accuracy or test counts.
- Implement in existing architecture; diagrams describe logical responsibilities, not a requirement to replace frameworks or add microservices.

## References and provenance

- `Multi Supplier Optimization.pdf`: original TBO brief, particularly hotel and sightseeing consolidation, room mapping, property content/images, comparison, listing ranking and conversion objectives.
- `PRISM_Engineering_Blueprint.zip`: `docs/01_DEMO_REQUIREMENTS.md`, `02_PRODUCT_VISION_AND_ROADMAP.md`, `03_SYSTEM_ARCHITECTURE.md`, `04_DATA_MODEL_AND_SUPPLIER_MATCHING.md`, `05_RANKING_OPTIMIZER_AND_RIPPLE.md`, `06_UI_UX_AND_MOTION.md`, and `07_QUALITY_SECURITY_OBSERVABILITY.md` provide the source specification.
- `CholeBhature_MULTI-SUPPLIER OPTIMIZATION.pdf`, pp. 2–3: six demo innovations, four planned extensions and historical fixture metrics. Status wording follows the submitted deck and is not independently certified.
- Earlier PRISM planning discussion: Supplier Intelligence Lab, existing-product preservation, and detailed motion requirements. Additional breakdowns and acceptance criteria are proposed engineering specifications, not claims that code already exists.
