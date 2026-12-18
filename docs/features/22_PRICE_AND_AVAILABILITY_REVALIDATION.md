# 22 — Price and Availability Revalidation

**Area:** Operations intelligence  
**Priority / stage:** Pilot prerequisite / P2  
**Status evidence:** Planned live safeguards; pitch identifies stale price mitigation.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Protect users from selecting an offer that has changed or become unavailable since search or comparison.

## 2. Functional requirements and expected behavior

- **FR-22.01:** Track quote timestamp, availability status, validity window and source context. Show stale/unknown rather than verified availability when evidence is missing.
- **FR-22.02:** Before live confirmation, recheck selected offer with authorized supplier for same dates, occupancy, currency and inclusions.
- **FR-22.03:** If price, inventory or policy changed, display the difference and require explicit acceptance of revised terms; offer safe alternatives if unavailable.
- **FR-22.04:** Invalidate affected rankings, comparisons and pending previews as needed. Preserve last confirmed plan until replacement accepted.

## 3. Technical implementation requirements

- Implement quote context fingerprint and freshness policy per supplier; TTL is not proof of live bookability.
- Use adapter recheck endpoint with bounded timeout/retries and idempotent request correlation. Normalize returned data and record changes.
- Apply uses expected itinerary revision and current quote version; conflict triggers new preview/recheck, not silent substitution.
- Record trust events for eligible comparable rechecks. Keep fixture revalidation clearly simulated.

## 4. Example user or system scenario

An initially cheapest supplier returns a higher total on recheck. PRISM shows old and new prices, recalculates trip impact and lets user accept or choose another eligible offer.

## 5. Acceptance criteria

- [ ] **AC-22.01:** Stale/unknown quotes cannot be presented as live-confirmed.
- [ ] **AC-22.02:** Price/policy change requires explicit confirmation; unavailable offer cannot commit.
- [ ] **AC-22.03:** Timeout leaves prior state intact and does not fabricate a successful recheck.

## 6. Integration and dependencies

- [Room Matching and Rate-Plan Equivalence](03_ROOM_MATCHING_AND_RATE_PLAN_EQUIVALENCE.md)
- [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md)
- [Supplier X-Ray](06_SUPPLIER_X_RAY.md)
- [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md)
- [Supplier Trust Radar](15_SUPPLIER_TRUST_RADAR.md)
- [Trip Ripple Effect and Impact Engine](19_TRIP_RIPPLE_EFFECT_AND_IMPACT_ENGINE.md)
- [Live Multi-Supplier Connectivity](26_LIVE_MULTI_SUPPLIER_CONNECTIVITY.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
