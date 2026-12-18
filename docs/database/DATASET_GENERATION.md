# PRISM Dataset Generation Pipeline

The dataset generator (`backend/app/prism/generator/`) builds deterministic, realistic, multi-supplier travel worlds and ingests them through PRISM's **actual supplier adapters, normalization pipeline, and operational entity resolution** — never by shortcutting clean rows directly into canonical tables.

---

## 1. Profiles & CLI Commands

Run from the repository root (`/Users/apple/Desktop/TBO`):

```bash
# Quick local demo profile (3 destinations: Bali, Bangkok, Singapore)
.venv/bin/python scripts/prism_db.py seed --profile demo --seed 42 --reference-date 2027-04-01

# Full multi-destination profile (all 6 destinations; active in backend/app.db)
.venv/bin/python scripts/prism_db.py seed --profile full --seed 42 --reference-date 2027-04-01

# Scale / Stress profile (1M+ dated quotes; defaults to isolated backend/prism_stress.db)
.venv/bin/python scripts/prism_db.py seed --profile stress --seed 42 --reference-date 2027-04-01 --db backend/prism_stress.db
```

### Profile Configuration Matrix

| Parameter | `demo` | `full` | `stress` |
|---|---:|---:|---:|
| Active destinations | 3 (Bali, Bangkok, Singapore) | 6 (Bali, Bangkok, Singapore, Dubai, Kyoto, Jaipur) | 6 (all) |
| Hotels / destination (synthetic) | 6 | 24 (+ 2 Bali baseline fixture hotels = 158 canonical) | 24 (+ Bali fixture = 158 canonical) |
| Experiences / destination | 8 | 30 (180 canonical) | 30 (180 canonical) |
| Nightly quote horizon (days) | 15 | 30 | **365** |
| Experience quote horizon (days) | 15 | 30 | **280** |
| Operational Trust Radar events | 1,800 | 12,500 | 15,000 |
| Traveler DNA profiles | 24 | 72 | 72 |
| Matching eval examples (target) | 400 | 4,000+ (4,187 generated) | 4,000+ (4,187 generated) |

### Determinism
All randomness uses an explicit `random.Random(seed)` instance (`--seed 42`) and explicit `--reference-date 2027-04-01`. Repeated runs with identical flags produce identical worlds, supplier payloads, and counts.

---

## 2. Six Destinations & World Blueprints (`world_blueprints.py`)

Each destination blueprint defines:
- Real country code, IANA timezone, local currency, center coordinates, and **6 distinct neighborhoods** with realistic geographic offsets (labeled `coordinate_source = 'synthetic'`).
- **8 hotel categories:** `budget`, `boutique`, `business`, `mid_range`, `luxury`, `resort`, `family`, `apartment`.
- **14 experience categories** spanning all 11 traveler interest tags (`nature`, `adventure`, `food`, `history`, `culture`, `shopping`, `relaxation`, `nightlife`, `family`, `architecture`, `wellness`).
- **4 local transport modes** per destination (`walking`, `car_taxi`, `transit`, plus local `shuttle`/`boat`/`auto_rickshaw`) stored in `prism_transport_options`.
- **7 contextual observations** per destination (weather forecasts, seasonal crowds, accessibility notices, temporary closures) stored in `prism_contextual_observations` with `is_synthetic = 1`.

---

## 3. Six Heterogeneous Supplier Schemas & Adapters (`supplier_feeds.py` + `adapters.py`)

Every synthetic offer is serialized into a supplier-native schema and parsed by a dedicated `SupplierAdapter`:

| Supplier | Adapter | Native Currency | Structural Schema & Noise Characteristics |
|---|---|---|---|
| **AtlasBed Wholesale** | `atlas_nested` | `USD` (FX -> INR) | Deep nested `{property, accommodation, pricing, policy}` payload; **hidden mandatory resort/service fees** (`fee_basis = 'payable_at_property'`), abbreviations (`Htl`, `Res`, `Stes`), occasional `expired` and `sold_out` quotes |
| **BazaarStays Direct** | `bazaar_flat` | `INR` | Flat snake_case fields (`hotel_nm`, `rm_cat`, `base_inr`, `tax_inr`); frequent typos/transpositions and strict non-refundable promotional rates |
| **Meridian Rooms & Tours** | `meridian_text` | `INR` | Free-text descriptive policies (`"Free cancellation up to 48 hours prior; 50% penalty thereafter"`), mixed hotel + experience inventory, deliberate **low-sample slice in Jaipur (12 events)** to exercise Bayesian Trust Radar shrinkage |
| **Horizon GDS Connect** | `horizon_gds` | `INR` | GDS code-driven payload (`prop_code`, `room_code`, `rate_code`, `meal_code` like `RO`/`BB`/`HB`, `cxl_code`); **held-out supplier** in matching evaluation |
| **Kaleido Experiences** | `kaleido_exp` | `INR` | Experience specialist with explicit inclusion matrices, morning/afternoon/evening departures, self-guided vs guided + transfer vs private dinner variants, per-person and per-group pricing |
| **Nomad Local Direct** | `nomad_direct` | `INR` | Transparent tax-inclusive direct contracts (0 hidden fees), highest operational reliability, flexible cancellation policies, both boutique stays and curated experiences |

In addition, the original 21-offer Bali sample fixture (`data/prism/bali.json` — `Maple Sample`, `Orbit Sample`, `Hotel Direct`, `Attraction Desk`) is preserved via the `canonical` adapter so all existing Bali demos and regression tests continue to work identically.

---

## 4. Controlled Hard Cases Injected Into Raw Feeds

1. **Hidden-Fee Pricing Traps:** Wholesale offers with lower headline `base_price` + high `mandatory_fees` that cost more all-in than direct flexible offers with higher headline `base_price` + ₹0 fees.
2. **Hard-Negative Hotel Twins:** Different physical properties in different neighborhoods sharing similar roots (e.g., `Frangipani Inn` in Ubud vs `Grand Palace Hotel Seminyak Frangipani` in Seminyak; `Siam Inn` vs `Siam Grand Palace Hotel Sukhumvti`).
3. **Room Occupancy & Bed Traps:** Same hotel, distinct beds (`1 king` vs `2 twins`) or occupancy (`2` vs `4` guests) that must never collapse into one `prism_room_groups` row.
4. **Experience Variant Differentiation:** Same attraction offered as `Self-Guided Pass` vs `Guided Tour & Hotel Transfer` vs `Private Sunset & Dinner` — grouped under one `prism_experience_groups` row while preserved as distinct `prism_experience_variants`.
5. **Availability & Expiry Patterns:** `available`, `limited`, `sold_out` (with `available_inventory = 0`), `closed`, and `expired` quotes (with `expires_at < reference_date`).
6. **Isolated Evaluation Ground Truth:** Generated separately into `prism_eval_match_examples` with entity-disjoint `train` / `validation` / `test` splits plus `held_out_destination` (**Jaipur**) and `held_out_supplier` (**Horizon GDS Connect**). Blueprint IDs are never written to raw feeds or operational offers.

---

## 5. Synthetic Data Limitations

- **Not real commercial inventory:** Prices, availability calendars, operational reliability histories, and coordinates are deterministically synthesized for engineering, optimization, and UX verification.
- **Matching benchmark ceiling:** Because noise patterns (abbreviations, transpositions, coordinate jitter, hard-negative twins) are generated by code, high evaluation F1 on synthetic pairs validates algorithm invariants and regression safety — it does **not** prove identical accuracy on unseen third-party production feeds.
- **Route estimates:** Point-to-point travel times in `prism_route_estimates` use Haversine road-uplift estimation (`is_estimated = 1`), not live traffic routing APIs.
