# 09 — Personalized Search and Discovery

**Area:** User-facing intelligence  
**Priority / stage:** P0  
**Status evidence:** Demo flow shown in prior video; exact current repository not verified.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Provide one coherent search for relevant consolidated hotels and sightseeing inventory, tailored to the traveler or travel agent.

## 2. Functional requirements and expected behavior

- **FR-09.01:** Reuse existing search fields for destination, dates, travelers, budget, pace, interests and flexibility. Validate dates, occupancy and budget.
- **FR-09.02:** Search canonical inventory instead of raw duplicate records; support relevant filters and show matching offer counts.
- **FR-09.03:** Rank products using eligibility and preference context, with concise reasons. Allow user to inspect offers or generate itineraries.
- **FR-09.04:** Handle no results by identifying restrictive constraints and offering explicit relaxations, not silently changing user requirements.

## 3. Technical implementation requirements

- Search API accepts structured context and returns stable canonical IDs, relevant offers, ranking metadata and request ID.
- Use indexed canonical catalogue and normalized text, geospatial candidates where supported; cache keyed by full context.
- Preserve search parameters and preferences while navigating X-Ray and itinerary screens. Label demo data, unknown availability and stale prices.
- Natural-language text-to-trip can be retained if existing Build My Holiday support is present; parse into inspectable structured fields and require confirmation for ambiguous values.

## 4. Example user or system scenario

Bali, four days/three nights, two adults, nature/culture interests and flexible cancellation yields consolidated property and experience results from the fixture catalogue.

## 5. Acceptance criteria

- [ ] **AC-09.01:** Duplicate source listings do not produce duplicate property cards.
- [ ] **AC-09.02:** Changed preferences alter relevant rankings; invalid dates rejected.
- [ ] **AC-09.03:** Empty results offer actionable explanation; text parsing cannot silently invent dates.

## 6. Integration and dependencies

- [Supplier Ingestion and Normalization](01_SUPPLIER_INGESTION_AND_NORMALIZATION.md)
- [Canonical Hotel Identity and Deduplication](02_CANONICAL_HOTEL_IDENTITY_AND_DEDUPLICATION.md)
- [Experience Fingerprint](04_EXPERIENCE_FINGERPRINT.md)
- [Supplier Selection and Explainable Ranking](08_SUPPLIER_SELECTION_AND_EXPLAINABLE_RANKING.md)
- [Travel DNA](12_TRAVEL_DNA.md)
- [Deterministic Demo Mode and Reset](21_DETERMINISTIC_DEMO_MODE_AND_RESET.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
