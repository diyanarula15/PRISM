# 26 — Live Multi-Supplier Connectivity

**Area:** Platform foundations  
**Priority / stage:** P2 / pilot  
**Status evidence:** Planned after authorized supplier access; no live contracts assumed.

> Product and implementation specification, not a certification of the current repository. Example data is illustrative or explicitly historical. Adapt technical names and interfaces to actual existing code.

## 1. What this feature is

Connect real hotel and sightseeing suppliers to the normalized catalogue while isolating supplier-specific API behavior.

## 2. Functional requirements and expected behavior

- **FR-26.01:** Integrate only authorized supplier endpoints and feeds; start with one hotel and one sightseeing sandbox/pilot where access exists.
- **FR-26.02:** Support ingestion, quote retrieval, availability recheck and supported booking handoff according to contract. Keep sample mode functional independently.
- **FR-26.03:** Handle supplier rate limits, outages, pagination, data freshness and partial responses. Show stale/unknown states with source timestamps.
- **FR-26.04:** Maintain a monitored rollout and operator visibility; reservation/payment processing is not part of current demo and requires separate commercial and security requirements.

## 3. Technical implementation requirements

- Adapter interface for fetch/search/quote/recheck with capabilities declared per supplier. Protect credentials server-side; use strict timeouts, retry/backoff and circuit breakers where appropriate.
- Use idempotent ingestion, raw provenance and versioned mapping. Cache under supplier/context-specific policies; never reuse stale quote as verified.
- Contract tests with sandbox fixtures and explicit simulated vs live metadata; logs avoid secrets/PII.
- Add operational metrics and gradual rollout with feature flags. Do not mandate new infrastructure until scale justifies it.

## 4. Example user or system scenario

One authorized hotel supplier and one activity supplier provide different formats. Adapters map them to PRISM schema; failed supplier refresh does not erase valid independent records.

## 5. Acceptance criteria

- [ ] **AC-26.01:** Contract tests verify mapping, pagination, error and rate-limit behavior.
- [ ] **AC-26.02:** Secrets never appear in frontend or logs; demo has no live side effects.
- [ ] **AC-26.03:** Outage is surfaced with freshness state and fallback, not fake availability.

## 6. Integration and dependencies

- [Supplier Ingestion and Normalization](01_SUPPLIER_INGESTION_AND_NORMALIZATION.md)
- [True Price and Fee Normalization](05_TRUE_PRICE_AND_FEE_NORMALIZATION.md)
- [Inventory Persistence and Catalogue Integrity](10_INVENTORY_PERSISTENCE_AND_CATALOGUE_INTEGRITY.md)
- [Supplier Trust Radar](15_SUPPLIER_TRUST_RADAR.md)
- [Supplier Intelligence Lab and Evaluation](18_SUPPLIER_INTELLIGENCE_LAB_AND_EVALUATION.md)
- [Price and Availability Revalidation](22_PRICE_AND_AVAILABILITY_REVALIDATION.md)

## 7. Implementation boundaries

- Preserve the existing Build My Holiday UI, design tokens and reusable components when a user-facing surface is involved; do not introduce an unrelated design system.
- Validate actual repository architecture, data source and feature status before editing. Reuse working implementations; implement only missing requirements.
- Record actual files/functions, executed test evidence, known limitations and data provenance. Do not report sample values, proposed algorithms or future integrations as verified live results.

[Return to feature index](README.md)
