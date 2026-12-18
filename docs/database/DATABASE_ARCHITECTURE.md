# PRISM Database Architecture

## 1. Architectural Decision: Retaining SQLite

PRISM retains **SQLite (3.50.4, Python stdlib `sqlite3`)** as its single embedded database engine rather than migrating to PostgreSQL, PostGIS, or a separate graph database (Neo4j).

### Measured Justification
- **Local operability:** Zero external daemon setup (`./setup.sh && ./start.sh` works out of the box), single-file portability, deterministic test isolation via `$HOLIDAY_DB_PATH`, and native online backups via `sqlite3.Connection.backup()`.
- **Concurrency & integrity:** Configured with `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, `PRAGMA journal_mode = WAL`, `PRAGMA synchronous = NORMAL`, and single-transaction `BEGIN IMMEDIATE` schema DDL (`backend/app/db.py`).
- **Measured workload headroom:** Even on the **STRESS profile (403.03 MB, 1,065,350 dated quotes)** on macOS arm64:
  - Indexed dated quote lookup (`idx_prism_hotel_quotes_date_avail`): **p50 = 0.03 ms, p95 = 0.04 ms**
  - Paginated hotel SQL search across destinations: **p50 = 5.59 ms, p95 = 6.26 ms**
  - Trust Radar aggregation over 15,000 events (`idx_prism_op_events_sup_dest`): **p50 = 18.56 ms, p95 = 19.48 ms**
  - Dated destination discovery + optimization: **p50 = 128.17 ms, p95 = 283.27 ms**
  - Peak traced memory: **4.54 MB**
- **When PostgreSQL would actually be justified:** Multi-node horizontal writers (>100 concurrent write transactions/sec), multi-gigabyte multi-tenant live supplier feeds, or full geospatial polygon queries requiring PostGIS `GIST` indexes. None of those bottlenecks exist in PRISM's development, demonstration, or benchmark workloads.

---

## 2. Five-Layer Data Separation

Every table in the PRISM schema enforces strict separation across five domain layers so raw supplier feeds, resolved identities, bookable dated offers, and versioned trips never collapse into one source of truth:

```text
RAW SUPPLIER RECORDS  (prism_ingestion_runs, prism_raw_records, prism_quarantine)
        │
        ▼
NORMALIZED SUPPLIER PRODUCTS  (prism_supplier_hotel_mappings, prism_supplier_room_mappings,
                               prism_supplier_experience_mappings, prism_supplier_links,
                               prism_match_candidates / evidence / decisions / review_queue)
        │
        ▼
CANONICAL INVENTORY  (prism_destinations, prism_locations, prism_canonical_properties,
                      prism_hotel_aliases, prism_hotel_amenities, prism_hotel_media,
                      prism_room_groups, prism_experience_groups, prism_experience_variants,
                      prism_experience_inclusions, prism_activity_requirements)
        │
        ▼
BOOKABLE OFFERS & DATED QUOTES  (prism_offers, prism_offer_versions, prism_hotel_rate_plans,
                                 prism_hotel_rate_quotes, prism_experience_departures,
                                 prism_experience_quotes, prism_price_components,
                                 prism_cancellation_policies, prism_payment_policies,
                                 prism_exchange_rates)
        │
        ▼
VERSIONED TRIPS & INTELLIGENCE  (prism_search_requests, prism_optimization_runs,
                                 prism_itineraries, prism_itinerary_revisions,
                                 prism_itinerary_alternatives, prism_itinerary_days,
                                 prism_itinerary_items, prism_itinerary_transport_legs,
                                 prism_change_requests, prism_impact_previews,
                                 prism_impact_deltas, prism_supplier_operational_events,
                                 prism_quote_revalidation_events, prism_traveler_profiles)
```

### Core Modeling Invariants
1. **A canonical hotel is never keyed by a supplier hotel ID.** `prism_canonical_properties.canonical_id` is independent of `prism_supplier_hotel_mappings.external_hotel_id`.
2. **A room mapping cannot contradict its property mapping.** Enforced at the SQLite engine level via composite foreign keys on `prism_supplier_room_mappings` referencing both `(supplier_hotel_mapping_id, canonical_property_id)` and `(room_group_id, canonical_property_id)`.
3. **A room type is separate from a rate plan and from a dated quote.** Distinct meal plans, cancellation policies, or payment rules under the same canonical room remain distinct `prism_hotel_rate_plans` rows and distinct `prism_offers` rows, with date-varying pricing and inventory in `prism_hotel_rate_quotes`.
4. **Experience variants are fingerprinted on durable inclusions.** Self-guided admission, guided tour + hotel transfer, and private sunset dinner packages under one attraction stay separate rows in `prism_experience_variants` and `prism_experience_inclusions`.
5. **Itineraries pin immutable quote snapshots.** `prism_itineraries`, `prism_itinerary_revisions`, and `prism_itinerary_items` preserve exact quoted totals and pinned `offer_version` values; explicit revalidation (`POST /api/prism/itineraries/{id}/revalidate`) checks live catalogue drift without mutating historical snapshots.
6. **Legacy Wanderline isolation.** The 3 legacy tables (`packages`, `reservations`, `saved_trips`) and their exact 4 SQLite triggers (`booked_package_no_update`, `reservations_no_update`, `reservations_no_delete`, `reservations_valid_reference`) remain untouched. PRISM adds **0 triggers**.

---

## 3. Entity Relationship Diagrams

### 3.1 Pre-Expansion Baseline (Legacy + PRISM v1)

```mermaid
erDiagram
    packages ||--o| reservations : "confirmed_by"
    packages ||--o| saved_trips : "bookmarked_as"

    prism_ingestion_runs ||--o{ prism_raw_records : "records"
    prism_ingestion_runs ||--o{ prism_quarantine : "quarantines"
    prism_ingestion_runs ||--o{ prism_offers : "sources"
    prism_canonical_properties ||--o{ prism_room_groups : "has_rooms"
    prism_room_groups ||--o{ prism_offers : "groups"
    prism_offers ||--o{ prism_offer_versions : "versions"
    prism_offers ||--o| prism_supplier_links : "links"
    prism_offers ||--o{ prism_blocking_keys : "indexed_by"
    prism_itineraries ||--o{ prism_itinerary_revisions : "revisions"
```

### 3.2 Target Expanded Architecture (Schema v4 — 67 Tables + 1 Derived View)

```mermaid
erDiagram
    prism_destinations ||--o{ prism_locations : "contains"
    prism_destinations ||--o{ prism_canonical_properties : "hosts_hotels"
    prism_destinations ||--o{ prism_experience_groups : "hosts_experiences"
    prism_destinations ||--o{ prism_transport_options : "offers_modes"
    prism_destinations ||--o{ prism_contextual_observations : "observes"

    prism_suppliers ||--o{ prism_ingestion_runs : "ingests"
    prism_suppliers ||--o{ prism_supplier_hotel_mappings : "lists_hotels"
    prism_suppliers ||--o{ prism_supplier_room_mappings : "lists_rooms"
    prism_suppliers ||--o{ prism_supplier_experience_mappings : "lists_experiences"
    prism_suppliers ||--o{ prism_supplier_operational_events : "emits_events"
    prism_suppliers ||--o{ prism_quote_revalidation_events : "revalidates"

    prism_canonical_properties ||--o{ prism_hotel_aliases : "known_as"
    prism_canonical_properties ||--o{ prism_hotel_amenities : "has_amenity"
    prism_canonical_properties ||--o{ prism_hotel_media : "has_media"
    prism_canonical_properties ||--o{ prism_room_groups : "has_room_type"
    prism_canonical_properties ||--o{ prism_supplier_hotel_mappings : "matched_from"

    prism_room_groups ||--o{ prism_supplier_room_mappings : "composite_fk_room"
    prism_supplier_hotel_mappings ||--o{ prism_supplier_room_mappings : "composite_fk_hotel"
    prism_supplier_room_mappings ||--o{ prism_hotel_rate_plans : "sells_plan"
    prism_cancellation_policies ||--o{ prism_hotel_rate_plans : "governs_cancel"
    prism_payment_policies ||--o{ prism_hotel_rate_plans : "governs_payment"
    prism_hotel_rate_plans ||--o{ prism_hotel_rate_quotes : "dated_quotes"

    prism_experience_groups ||--o{ prism_experience_variants : "has_variant"
    prism_experience_groups ||--o{ prism_activity_requirements : "requires"
    prism_experience_variants ||--o{ prism_experience_inclusions : "includes"
    prism_experience_variants ||--o{ prism_experience_departures : "departs_at"
    prism_experience_variants ||--o{ prism_supplier_experience_mappings : "matched_from"
    prism_supplier_experience_mappings ||--o{ prism_experience_quotes : "dated_quotes"

    prism_match_candidates ||--o{ prism_match_evidence : "scored_by"
    prism_match_candidates ||--o{ prism_entity_match_decisions : "decided_as"
    prism_match_candidates ||--o{ prism_match_review_queue : "queued_for"

    prism_traveler_profiles ||--o{ prism_traveler_interest_weights : "weights"
    prism_traveler_profiles ||--o{ prism_preference_feedback : "signals"
    prism_search_requests ||--o{ prism_optimization_runs : "runs"
    prism_optimization_runs ||--o{ prism_itinerary_alternatives : "produces"
    prism_itineraries ||--o{ prism_itinerary_revisions : "versions"
    prism_itinerary_revisions ||--o{ prism_itinerary_days : "days"
    prism_itinerary_revisions ||--o{ prism_itinerary_items : "items"
    prism_itinerary_revisions ||--o{ prism_itinerary_transport_legs : "legs"
    prism_change_requests ||--o{ prism_impact_previews : "previews"
    prism_impact_previews ||--o{ prism_impact_deltas : "deltas"
```

---

## 4. Derived Travel Knowledge Graph View

Instead of duplicating relationships into a mutable physical `knowledge_graph_edges` table that could drift out of sync with canonical tables, PRISM exposes a **read-only derived SQLite VIEW** (`prism_knowledge_graph_edges`) unifying 11 canonical edge types:

`OFFERS`, `HAS_ROOM`, `BOOKS`, `LOCATED_IN`, `HAS_VARIANT`, `INCLUDES`, `NEAR` (cached routes `<= 5000 m`), `REQUIRES`, `HAS_POLICY`, `PREFERS`, and `CONTAINS`.

In the seeded **FULL** database, this view yields **8,918 live edges** with zero storage duplication and zero synchronization drift.

---

## 5. Entities Deliberately NOT Materialized as Physical Tables

| Concept | Decision | Rationale |
|---|---|---|
| Physical `knowledge_graph_edges` table | Replaced by `prism_knowledge_graph_edges` VIEW | Prevents a contradictory second source of truth; always reflects canonical relational rows. |
| `itinerary_dependencies` table | Computed dynamically in `prism/planning.py` | Dependencies depend on current locks, route legs, and schedule windows; storing them risks stale graphs. |
| All-pairs `distance_matrix` table | Replaced by sparse `prism_route_estimates` cache | Avoids $O(N^2)$ storage bloat; stores top nearby hotel-to-attraction routes (1,216 rows in FULL) with Haversine road-uplift fallback. |
| `animation_state` / UI motion state | Frontend-only (`RippleMotion.jsx`, `prismState.js`) | Ephemeral visual choreography belongs in React state, not SQLite. |
| `live_conversion_events` | Omitted | No real booking traffic exists; fabricating conversion metrics would violate data honesty. |

---

## 6. Ground-Truth Isolation for Supplier Intelligence Lab

Synthetic ground truth for entity-resolution benchmarking is stored strictly in `prism_eval_match_examples` and `prism_eval_ranking_cases`. Operational matchers (`backend/app/prism/matching.py`), ingestion adapters (`backend/app/prism/adapters.py`), and offer tables (`prism_raw_records`, `prism_offers`) **never read or contain blueprint IDs** (`bp_hotel_id`, `bp_room_id`, `bp_exp_id`). Automated checks #15 and #16 in `backend/app/prism/validator.py` verify zero ground-truth leakage across every seeded database.
