# PRISM Data Dictionary

> **Scope note:** This dictionary defines the PRISM SQLite database schema (`prism_*` tables). The root [`DATA_DICTIONARY.md`](../../DATA_DICTIONARY.md) remains untouched and authoritative for the read-only legacy JSON catalog (`data/catalog/*.json`).

---

## 1. Core Semantics & Invariants

### 1.1 Monetary & Exchange-Rate Precision
- **Authoritative currency:** Integer Indian Rupees (`INR`) for all PRISM comparison, optimization, and saved itinerary totals (`base_price`, `taxes`, `mandatory_fees`, `total_price`, `total_payable_amount`, `budget_inr`, `total_inr`).
- **Zero floating-point currency math:** All conversions in `backend/app/prism/policies.py:convert_to_inr()` multiply integer source amounts by integer `rate_micros` (scaled by `1,000,000`) and round half-up using exact integer arithmetic:
  ```text
  inr_amount = (source_amount * rate_micros + 500_000) // 1_000_000
  ```
- **Exact price component signs (`prism_price_components`):**
  - `discount`: `amount_minor <= 0`
  - All other components (`base_price`, `tax`, `mandatory_resort_fee`, `service_charge`, `booking_fee`, `mandatory_equipment_fee`, `optional_extra`): `amount_minor >= 0`
- **Sample FX Rates (`prism_exchange_rates`, `data_origin = 'sample_fixture'`, effective `2027-04-01T00:00:00Z`):**

| Source | Target | `rate_micros` | Effective INR per 1 Unit | Source Label |
|---|---|---:|---:|---|
| `USD` | `INR` | `84,500,000` | 84.50 | `prism_sample_fx_table_v1` |
| `EUR` | `INR` | `91,400,000` | 91.40 | `prism_sample_fx_table_v1` |
| `SGD` | `INR` | `63,200,000` | 63.20 | `prism_sample_fx_table_v1` |
| `AED` | `INR` | `23,010,000` | 23.01 | `prism_sample_fx_table_v1` |
| `THB` | `INR` | `2,480,000` | 2.48 | `prism_sample_fx_table_v1` |
| `JPY` | `INR` | `560,000` | 0.56 | `prism_sample_fx_table_v1` |
| `IDR` | `INR` | `5,350` | 0.00535 | `prism_sample_fx_table_v1` |

### 1.2 Unknown vs False vs Zero Semantics
- Unknown attributes are always persisted as SQL `NULL` (Python `None`) or explicit `'unknown'` enum values — **never coerced to `0` or `False`**.
  - `prism_hotel_amenities.status`: `'available' | 'unavailable' | 'unknown'`
  - `prism_experience_inclusions.status`: `'included' | 'excluded' | 'optional_paid' | 'unknown'`
  - `prism_offers.available`: `1` (available), `0` (unavailable), `NULL` (unverified/unknown)
  - `prism_offers.total_price`: `NULL` when supplier omits required pricing components (offer is preserved in X-Ray as unpriced/unbookable rather than priced as ₹0).

### 1.3 Time, Dates & Timezones
- **Calendar dates:** ISO-8601 `YYYY-MM-DD` (`stay_date`, `checkout_date`, `departure_date`, `applicable_date`, `calendar_date`).
- **Timestamps:** UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SS+00:00` or `Z`).
- **Local schedule minutes:** Integer minutes from local destination midnight (`0..1439` for start, `1..1440` for end) interpreted in the destination's IANA timezone:
  - Bali: `Asia/Makassar` (`IDR`)
  - Bangkok: `Asia/Bangkok` (`THB`)
  - Singapore: `Asia/Singapore` (`SGD`)
  - Dubai: `Asia/Dubai` (`AED`)
  - Kyoto: `Asia/Tokyo` (`JPY`)
  - Jaipur: `Asia/Kolkata` (`INR`)

### 1.4 Provenance & Synthetic Labeling
Every dataset-sourced table explicitly marks provenance so synthetic or fixture records can never be mistaken for live commercial data:
- `data_mode` / `source_type` / `data_origin`: `'sample_fixture' | 'sample_feed' | 'synthetic' | 'live'` (`'authorized_live'` on `prism_suppliers`)
- `coordinate_source`: `'verified_public' | 'supplier_reported' | 'synthetic' | 'unknown'`
- `is_synthetic`: `1` (synthetic) vs `0` (real/user-owned) on operational events, revalidation events, trust snapshots, contextual observations, and traveler profiles.
- `is_demo`: `1` (safe to remove during demo reset) vs `0` (protected user-saved PRISM itinerary).

---

## 2. Key Domain Enumerations

| Domain Field | Allowed Values |
|---|---|
| `prism_locations.location_type` | `hotel`, `attraction`, `meeting_point`, `activity_venue`, `airport`, `transfer_point`, `neighborhood` |
| `prism_canonical_properties.property_type` | `budget`, `boutique`, `business`, `mid_range`, `luxury`, `resort`, `family`, `apartment`, `hotel` |
| `prism_hotel_rate_quotes.pricing_unit` | `per_room_night`, `full_stay` |
| `prism_experience_quotes.pricing_unit` | `per_person`, `per_group`, `tiered_group` |
| `availability_status` (hotel quotes) | `available`, `limited`, `sold_out`, `closed_to_arrival`, `expired`, `unknown` |
| `availability_status` (experience quotes) | `available`, `limited`, `sold_out`, `closed`, `expired`, `unknown` |
| `prism_cancellation_policies.classification` | `free_cancel_flexible`, `moderate_tiered`, `strict_partial`, `non_refundable`, `unknown` |
| `prism_payment_policies.payment_type` | `prepaid`, `pay_at_property`, `partial_deposit`, `pay_later`, `unknown` |
| `prism_experience_variants.guide_type` | `self_guided`, `audio_guide`, `group_guide`, `private_guide`, `unknown` |
| `prism_experience_inclusions.inclusion_type` | `admission`, `hotel_pickup`, `return_transfer`, `guide`, `lunch`, `dinner`, `breakfast`, `equipment`, `photography`, `priority_access` |
| `prism_supplier_experience_mappings.equivalence_class` | `equivalent`, `different_inclusions`, `related`, `different`, `insufficient_evidence` |
| `mapping_status` | `confirmed`, `uncertain`, `operator_override`, `manual_split`, `rejected` |
| `prism_traveler_interest_weights.interest_category` | `nature`, `adventure`, `food`, `history`, `culture`, `shopping`, `relaxation`, `nightlife`, `family`, `architecture`, `wellness` |
| `prism_optimization_runs.optimality_scope` | `exact`, `restricted_candidate_set`, `approximate`, `timeout_limited` |
| `prism_impact_deltas.delta_category` | `accommodation_changed`, `supplier_changed`, `activity_rescheduled`, `activity_replaced`, `activity_added`, `transport_cost_changed`, `transport_duration_changed`, `budget_remaining_changed`, `policy_changed`, `constraint_violation_introduced`, `constraint_violation_resolved` |
| `prism_supplier_operational_events.event_type` | `search_succeeded`, `search_failed`, `quote_returned`, `price_changed_revalidation`, `availability_changed`, `cancellation_policy_discrepancy`, `booking_confirmation_succeeded`, `booking_confirmation_failed`, `timeout`, `malformed_response` |
| `prism_eval_match_examples.dataset_split` | `train`, `validation`, `test`, `held_out_destination`, `held_out_supplier` |

---

## 3. Three-Way Offer Fingerprints (`prism_offers`)

| Hash Column | Inputs | Fast-Path Effect on Re-Ingestion |
|---|---|---|
| `payload_hash` | Complete sanitized offer payload | **Tier 0:** Unchanged -> skip all writes, version bumps, and matching. |
| `identity_hash` | Property/attraction name, address, coordinates, destination, room bed/occupancy/size, variant inclusions | **Tier 1:** Unchanged while `commercial_hash` changed -> O(1) price/terms update + append `prism_offer_versions`; skip clustering. |
| `commercial_hash` | Currency, base/taxes/fees/total, availability, meal plan, cancellation & payment terms | **Tier 2:** When `identity_hash` changes (or offer is new) -> query localized neighborhood via `prism_blocking_keys` and re-evaluate cluster membership. |
