# 25 — Consent-Based Preference Learning

**Area:** Decision intelligence  
**Priority / stage:** P2  
**Status evidence:** Planned future extension; distinct from seeded Travel DNA.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Improve future recommendations from user-approved feedback while keeping users in control of their travel profile.

## 2. Functional requirements and expected behavior

- **FR-25.01:** Allow opt-in learning from explicit likes/dislikes, overrides and saved preferences. Separate observations from declared requirements.
- **FR-25.02:** Update preference suggestions gradually; show why a preference was inferred and allow correction, reset or opt-out.
- **FR-25.03:** Avoid using sensitive or irrelevant personal attributes; support a fully functional session-only experience.
- **FR-25.04:** Evaluate whether learning improves relevance rather than simply increasing clicks; do not optimize away budget or hard requirements.

## 3. Technical implementation requirements

- Store consent state, bounded preference values, source event and timestamp; collect minimal data and define retention/deletion.
- Start with transparent update rules or contextual model only when enough data exists. Decay stale signals and handle contradictory feedback.
- Keep explicit preferences higher priority than inferred ones; do not derive hard constraints from passive behavior.
- Use aggregated privacy-conscious evaluation and deterministic fallback for cold start.

## 4. Example user or system scenario

A traveler repeatedly chooses relaxed itineraries and explicitly likes cultural tours. With consent, PRISM suggests those preferences next time, but the user can edit or disable them.

## 5. Acceptance criteria

- [ ] **AC-25.01:** Opt-out stops collection/updates; reset removes learned values according to policy.
- [ ] **AC-25.02:** Explicit override wins over inferred preference.
- [ ] **AC-25.03:** Cold start works without history; no sensitive attributes or hidden tracking required.

## 6. Integration and dependencies

- [Travel DNA](12_TRAVEL_DNA.md)
- [Supplier Intelligence Lab and Evaluation](18_SUPPLIER_INTELLIGENCE_LAB_AND_EVALUATION.md)
- [Advanced Ranking and Machine Learning](24_ADVANCED_RANKING_AND_MACHINE_LEARNING.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
