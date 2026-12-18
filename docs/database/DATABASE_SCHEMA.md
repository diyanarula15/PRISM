# PRISM Database Schema Reference

This document inventories the complete SQLite schema at **Schema Version 5** (`backend/app/db.py` + `backend/app/prism/schema_sql.py` + `backend/app/prism/migrations.py`):

- **Total physical tables:** **67** (3 legacy Build My Holiday/Wanderline tables + 64 `prism_*` tables)
- **Derived views:** **1** (`prism_knowledge_graph_edges`)
- **SQLite triggers:** **4** (all legacy; PRISM adds **0 triggers**)
- **Explicit secondary & composite indexes:** **51**

---

## 1. Legacy Wanderline Tables (3 Tables, 4 Triggers — Preserved Unchanged)

| Table | Primary Key / Unique / Foreign Keys | Triggers & Constraints |
|---|---|---|
| `packages` | `id PK` | `status IN ('PLANNED','BOOKED')`, `proven_minimum IN (0,1)`; trigger `booked_package_no_update` |
| `reservations` | `reference PK`, `package_id UNIQUE FK -> packages(id)` | Triggers `reservations_no_update`, `reservations_no_delete`, `reservations_valid_reference` |
| `saved_trips` | `package_id PK FK -> packages(id) ON DELETE CASCADE` | Preserved user bookmarks joined live with `packages` + `reservations` |

---

## 2. PRISM Schema Metadata & Provenance (3 Tables)

| Table | PK / Unique / FKs | Purpose |
|---|---|---|
| `prism_schema_migrations` | `version PK` | Tracks applied migration versions (V1–V5), DDL checksums, and UTC timestamps |
| `prism_catalogue_meta` | `key PK` | Stores `catalogue_revision`, `fixture_path`, `fixture_sha256`, `dataset_profile`, `dataset_seed` for O(1) cache checks |
| `prism_dataset_manifests` | `profile PK` (`fixture`, `demo`, `full`, `stress`) | Version, seed, generator version, reference date, and canonical/quote counts per profile |

---

## 3. Geography & Destinations (2 Tables)

| Table | PK / Unique / FKs | Key Constraints |
|---|---|---|
| `prism_destinations` | `destination_id PK`, `UNIQUE(slug)`, `UNIQUE(name)` | `length(country_code)=2`, `latitude ∈ [-90,90]`, `longitude ∈ [-180,180]`, IANA `timezone`, `length(default_currency)=3` |
| `prism_locations` | `location_id PK`, `FK destination_id -> prism_destinations ON DELETE CASCADE` | `location_type ∈ {hotel, attraction, meeting_point, activity_venue, airport, transfer_point, neighborhood}`, `coordinate_source`, `coordinate_precision` |

---

## 4. Suppliers & Raw Ingestion Layer (4 Tables)

| Table | PK / Unique / FKs | Key Constraints |
|---|---|---|
| `prism_suppliers` | `supplier_id PK`, `UNIQUE(supplier_code)`, `UNIQUE(name)` | `integration_type`, `data_source_type ∈ {sample_fixture, synthetic, authorized_live}`, no secrets stored |
| `prism_ingestion_runs` | `run_id PK`, `FK supplier_id -> prism_suppliers ON DELETE SET NULL` | `data_mode`, `policy ∈ {strict, fixture_compat}`, `status ∈ {COMPLETED, FAILED}`, non-negative counters |
| `prism_raw_records` | `id PK`, `FK run_id -> prism_ingestion_runs ON DELETE RESTRICT`, `UNIQUE(kind, supplier, external_id, record_version)` | Verbatim supplier JSON (`raw_json`), `raw_hash`, `processing_status` |
| `prism_quarantine` | `id PK`, `FK run_id -> prism_ingestion_runs ON DELETE CASCADE` | Per-row malformed/rejected payload quarantine with `disposition ∈ {quarantined, sanitized}` and structured `reason_codes_json` |

---

## 5. Commercial Policies & Exchange Rates (3 Tables)

| Table | PK / Unique / FKs | Key Constraints |
|---|---|---|
| `prism_cancellation_policies` | `policy_id PK`, `UNIQUE(policy_hash)` | `classification`, `refundable_status`, `free_cancellation_hours`, `applicable_timezone`, `penalty_tiers_json`, `interpretation_confidence` |
| `prism_payment_policies` | `policy_id PK`, `UNIQUE(policy_hash)` | `payment_type ∈ {prepaid, pay_at_property, partial_deposit, pay_later, unknown}`, `deposit_percent ∈ [0,100]` |
| `prism_exchange_rates` | `id PK`, `UNIQUE(source_currency, target_currency, effective_at, source)` | Integer `rate_micros > 0` (scaled by $10^6$), explicit `data_origin ∈ {sample_fixture, synthetic, live}` |

---

## 6. Canonical Hotel, Room & Rate-Plan Inventory (9 Tables)

| Table | PK / Unique / FKs | Key Constraints |
|---|---|---|
| `prism_canonical_properties` | `canonical_id PK`, `FK destination_id`, `FK location_id` | Independent canonical hotel ID, `property_type` (8 types + `hotel`), `star_category ∈ [1,5]`, `quality_rating ∈ [0,5]`, `version` |
| `prism_hotel_aliases` | `id PK`, `FK canonical_property_id`, `UNIQUE(canonical_property_id, normalized_alternate_name)` | Abbreviations, transliterations, supplier-specific alternate names with confidence & review status |
| `prism_supplier_hotel_mappings` | `mapping_id PK`, `FK supplier_id`, `FK canonical_property_id`, `UNIQUE(supplier_id, external_hotel_id)`, `UNIQUE(mapping_id, canonical_property_id)` | Supplier listing to canonical property mapping; supports composite FK integrity & `locked_by_operator` |
| `prism_hotel_amenities` | `id PK`, `FK canonical_property_id`, `UNIQUE(canonical_property_id, amenity_code)` | Tri-state `status ∈ {available, unavailable, unknown}` |
| `prism_hotel_media` | `media_id PK`, `FK canonical_property_id` | Local/licensed imagery metadata, `license_info`, `attribution`, `verification_status` |
| `prism_room_groups` | `room_group_id PK`, `FK canonical_property_id`, `UNIQUE(room_group_id, canonical_property_id)` | Canonical room type (`category`, `normalized_bed`, `occupancy`, `max_adults`, `max_children`, `size_sqm`, `view_type`, `smoking_policy`) |
| `prism_supplier_room_mappings` | `mapping_id PK`, `FK supplier_id`, **Composite FK `(supplier_hotel_mapping_id, canonical_property_id)`**, **Composite FK `(room_group_id, canonical_property_id)`**, `UNIQUE(supplier_id, supplier_hotel_mapping_id, external_room_id)` | Engine-level guarantee that supplier room mappings can never point to a room under a different hotel |
| `prism_hotel_rate_plans` | `rate_plan_id PK`, `UNIQUE(offer_id) FK -> prism_offers`, `FK supplier_room_mapping_id`, `FK cancellation_policy_id`, `FK payment_policy_id`, `UNIQUE(supplier_room_mapping_id, external_rate_plan_id)` | Commercial offer terms (`meal_plan`, `minimum_stay <= maximum_stay`, `refundable_status`, `occupancy_conditions_json`) |
| `prism_hotel_rate_quotes` | `id PK`, `FK rate_plan_id ON DELETE CASCADE`, `UNIQUE(rate_plan_id, stay_date, guest_occupancy, quote_version)` | Nightly/dated quotes (`base_amount`, `mandatory_taxes`, `mandatory_fees`, `discount_amount`, `total_payable_amount`, `available_inventory`, `availability_status`, `expires_at`) |

---

## 7. Canonical Experiences, Variants, Departures & Quotes (6 Tables)

| Table | PK / Unique / FKs | Key Constraints |
|---|---|---|
| `prism_experience_groups` | `experience_group_id PK`, `FK destination_id`, `FK location_id` | Canonical attraction/experience identity, `experience_category`, `interest_tags_json`, `physical_intensity`, `indoor_outdoor_type`, `weather_sensitivity` |
| `prism_experience_variants` | `variant_id PK`, `FK experience_group_id ON DELETE CASCADE` | Distinct experience tiers (`access_type`, `duration_minutes`, `guide_type`, `transfer_included`, `meals_included`, `group_size_min/max`, `minimum_age`) |
| `prism_experience_inclusions` | `id PK`, `FK variant_id ON DELETE CASCADE`, `UNIQUE(variant_id, inclusion_type)` | Explicit per-inclusion `status ∈ {included, excluded, optional_paid, unknown}` and optional `extra_cost_minor` |
| `prism_activity_requirements` | `id PK`, `FK experience_group_id`, `FK variant_id` | Experience Reality Check constraints (`physical_intensity`, `walking_distance_m`, `stair_requirement`, `wheelchair_accessible`, `outdoor_exposure`, `minimum_age`) |
| `prism_experience_departures` | `departure_id PK`, `FK variant_id ON DELETE CASCADE`, `FK meeting_location_id` | Scheduled local-time slots (`local_start_minute < local_end_minute`, `remaining_capacity <= capacity`, `operating_status`, IANA `timezone`) |
| `prism_supplier_experience_mappings` & `prism_experience_quotes` | `mapping_id PK`, `UNIQUE(supplier_id, external_product_id)`, `FK experience_group_id`, `FK variant_id`, `FK offer_id`; quotes `UNIQUE(supplier_experience_mapping_id, applicable_date, quote_version)` | Maps supplier product -> canonical group + variant with `equivalence_class`, and stores dated `per_person` / `per_group` / `tiered_group` quotes |

---

## 8. Unified Offer Registry, Versioning, Blocking & Price Components (5 Tables)

| Table | PK / Unique / FKs | Purpose |
|---|---|---|
| `prism_offers` | `offer_id PK`, `FK room_group_id`, `FK source_run_id`, `FK destination_id`, `FK supplier_id`, `FK variant_id` | Active normalized supplier offer fast-path table with 3-way hashes (`payload_hash`, `identity_hash`, `commercial_hash`) |
| `prism_offer_versions` | `PK(offer_id, version)`, `FK offer_id ON DELETE RESTRICT`, `FK run_id` | Immutable quote & price change history |
| `prism_supplier_links` | `id PK`, `FK offer_id ON DELETE CASCADE`, `UNIQUE(kind, offer_id)` | Link table supporting `locked_by_operator=1` protection during re-ingestion |
| `prism_blocking_keys` | `PK(kind, block_key, offer_id)`, `FK offer_id ON DELETE CASCADE` | Indexed destination-scoped blocking keys for $O(\log N)$ incremental clustering |
| `prism_price_components` | `id PK` | Itemized pricing breakdown (`base_price`, `tax`, `mandatory_resort_fee`, `service_charge`, `booking_fee`, `mandatory_equipment_fee`, `discount <= 0`, `optional_extra`) |

---

## 9. Entity Resolution & Operator Review Workflow (5 Tables)

| Table | PK / Unique / FKs | Purpose |
|---|---|---|
| `prism_match_candidates` | `candidate_id PK`, `UNIQUE(entity_type, left_record_id, right_record_id)` | Candidate pairs generated by blocking (`hotel`, `room`, `experience`) |
| `prism_match_evidence` | `id PK`, `FK candidate_id ON DELETE CASCADE` | Structured feature scores (`name_similarity`, `address_similarity`, `geo_distance_m`, compatibility flags, `conflicting_evidence_json`, `decision_score`) |
| `prism_entity_match_decisions` | `decision_id PK`, `FK candidate_id ON DELETE CASCADE` | Versioned algorithm or human reviewer classifications (`merge`, `separate`, `uncertain`, `equivalent`, `different_inclusions`, `related`, `different`, `insufficient_evidence`) |
| `prism_match_review_queue` | `review_id PK`, `FK candidate_id ON DELETE CASCADE` | Operator queue for ambiguous or conflict-blocked matches (`pending`, `approved`, `rejected`, `merged`, `split`) |
| `prism_entity_mapping_history` | `id PK`, `FK supplier_id` | Append-only audit of canonical mapping assignments, relinks, merges, and splits |

---

## 10. Travel DNA, Logistics, Optimization, Trips & Ripple Effect (14 Tables)

| Table | PK / Unique / FKs | Purpose |
|---|---|---|
| `prism_traveler_profiles` | `profile_id PK` | Travel DNA dimensions (`budget_min/max_inr`, `travel_pace`, 8 preference weights in `[0,1]`) + V5 opt-in consent/retention (`learning_consent`, `consent_updated_at`, `retention_policy`) |
| `prism_traveler_interest_weights` | `PK(profile_id, interest_category)`, `FK profile_id` | Explicit per-interest weights across 11 categories |
| `prism_preference_feedback` | `id PK`, `FK profile_id` | Explicit likes, dislikes, rejected recommendations, objective choices |
| `prism_route_estimates` | `id PK`, `FK origin_location_id`, `FK destination_location_id`, `UNIQUE(origin, destination, mode, time_window)` | Cached point-to-point distance, duration, cost, `is_estimated` flag |
| `prism_operating_hours` | `id PK` | Weekday & exception operating windows with IANA timezone |
| `prism_transport_options` | `option_id PK`, `FK destination_id` | Destination transport modes (`walking`, `car_taxi`, `transit`, `shuttle`, `boat`, `auto_rickshaw`) & fare schedules |
| `prism_search_requests` | `search_id PK`, `FK destination_id`, `FK profile_id` | Persisted structured search constraints and traveler context |
| `prism_optimization_runs` | `run_id PK`, `FK search_id` | Solver telemetry (`candidate_count`, `feasible_count`, `pruned_count`, `runtime_ms`, `completion_status`, `optimality_scope`, V5 `solve_mode`, `input_fingerprint`) |
| `prism_itineraries` | `itinerary_id PK`, `FK destination_id`, `FK owner_profile_id` | Durable saved PRISM trips with `is_demo ∈ {0,1}`, `current_revision`, `lifecycle_status` |
| `prism_itinerary_revisions` | `PK(itinerary_id, revision)`, `FK itinerary_id ON DELETE CASCADE` | Immutable version history with `parent_revision`, pinned `offer_versions_json`, `plan_snapshot_json` |
| `prism_itinerary_alternatives` | `alternative_id PK`, `FK optimization_run_id`, `FK itinerary_id` | Parallel Universe plans with objective label & tradeoff explanation |
| `prism_itinerary_days` | `id PK`, `FK(itinerary_id, revision)`, `UNIQUE(itinerary_id, revision, day_number)` | Normalized per-day schedule headers |
| `prism_itinerary_items` | `id PK`, `FK(itinerary_id, revision)`, `FK location_id` | Normalized selected hotel/experience/transfer items with `stable_item_id`, `offer_version`, `snapshot_price_inr`, `locked` |
| `prism_itinerary_transport_legs` | `id PK`, `FK(itinerary_id, revision)`, `FK route_estimate_id` | Inter-item transfer durations, costs, and offer-inclusion flags |
| `prism_change_requests` / `prism_impact_previews` / `prism_impact_deltas` | Chained FKs (`change_id -> preview_id -> delta.id`, `ON DELETE CASCADE`) | Structured Trip Ripple Effect & What-If change inputs, summary deltas, and per-entity diff rows |

*(Note: Section 10 covers 17 physical tables: 3 Travel DNA + 3 Logistics + 8 Search/Optimization/Itinerary + 3 Ripple Effect.)*

---

## 11. Trust Radar, Contextual Observations, Evaluation Lab & Audit (9 Tables)

| Table | PK / Unique / FKs | Purpose |
|---|---|---|
| `prism_supplier_operational_events` | `id PK`, `FK supplier_id`, `FK destination_id` | Event ledger (10 event types, latency, price delta, `is_synthetic` flag) |
| `prism_quote_revalidation_events` | `id PK`, `FK supplier_id` | Revalidation drift ledger (`confirmed_unchanged`, `price_increased`, `price_decreased`, `unavailable`, `policy_changed`, `expired`, `error`) |
| `prism_supplier_reliability_snapshots` | `id PK`, `FK supplier_id`, `FK destination_id` | Periodic Bayesian trust snapshots (`trust_score`, `confidence`, `observation_count`, component rates) |
| `prism_contextual_observations` | `id PK`, `FK destination_id`, `FK location_id`, `FK experience_group_id` | Time-bounded weather, crowd, seasonal, closure, and accessibility notices (`is_synthetic`) |
| `prism_eval_match_examples` | `example_id PK`, `UNIQUE(entity_type, left_record_id, right_record_id)` | Isolated matching benchmark pairs with `difficulty_category` & `dataset_split` (`train`, `validation`, `test`, `held_out_destination`, `held_out_supplier`) |
| `prism_eval_runs` | `eval_run_id PK` | Recorded precision, recall, F1, FP/FN counts, runtime, and per-split metrics |
| `prism_eval_ranking_cases` | `case_id PK`, `FK destination_id` | Ranking evaluation queries & relevance judgments |
| `prism_eval_experiment_results` | `id PK`, `FK eval_run_id ON DELETE CASCADE` | Granular experiment telemetry rows |
| `prism_audit_log` | `id PK` | Append-only audit log for ingestion runs, link overrides, quote updates, itinerary revisions, and demo resets |

---

## 12. Key Composite Indexes (51 Total)

Hot-path indexes verified via `EXPLAIN QUERY PLAN` (`backend/app/prism/schema_sql.py:1269-1327`):
- **Dated hotel quote lookup:** `idx_prism_hotel_quotes_plan_date(rate_plan_id, stay_date, availability_status)` and `idx_prism_hotel_quotes_date_avail(stay_date, availability_status, guest_occupancy, total_payable_amount)`
- **Dated experience quotes & departures:** `idx_prism_exp_departures_var_date(variant_id, departure_date, operating_status)`, `idx_prism_exp_quotes_map_date(supplier_experience_mapping_id, applicable_date, availability_status)`, `idx_prism_exp_quotes_date_avail(applicable_date, availability_status, total_payable_amount)`
- **Incremental entity resolution:** `idx_prism_blocks_lookup(kind, block_key)`, `idx_prism_blocks_offer(offer_id)`
- **Paginated catalogue & X-Ray:** `idx_prism_offers_dest_id(destination_id, kind, active, available)`, `idx_prism_props_dest_id(destination_id, active_status)`, `idx_prism_exp_dest_id(destination_id, active_status)`, `idx_prism_rate_plans_room(supplier_room_mapping_id, active_status)`
- **Trust Radar covering index:** `idx_prism_op_events_sup_dest(supplier_id, destination_id, event_type)` and `idx_prism_op_events_sup_time(supplier_id, occurred_at)`
- **Review queue & itinerary reads:** `idx_prism_review_queue_status(status, priority, entity_type)`, `idx_prism_itin_items_rev(itinerary_id, revision, day_number)`, `idx_prism_itin_legs_rev(itinerary_id, revision, day_number)`
