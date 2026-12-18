# PRISM Dataset Report

All counts below are **exact measured values** from deterministic runs using `--seed 42 --reference-date 2027-04-01` (`generator_version = prism-gen-2.0.0`, `dataset_version = 2027.04-v2`). Canonical entities, supplier listings, rate plans, and dated quotes are reported separately so figures are never conflated.

---

## 1. Profile Volume Comparison (`DEMO` vs `FULL` vs `STRESS`)

| Metric | `DEMO` | `FULL` (active `backend/app.db`) | `STRESS` (`backend/prism_stress.db`) |
|---|---:|---:|---:|
| SQLite file size | 9.55 MB | 87.36 MB | 403.03 MB |
| Seed wall time | 1,674.92 ms | 19,374.50 ms | 47,879.45 ms |
| Active destinations | 3 | 6 | 6 |
| Locations (`prism_locations`) | 60 | 338 | 338 |
| Suppliers (`prism_suppliers`) | 10 | 10 | 10 |
| **Canonical hotels** (`prism_canonical_properties`) | 20 | 158 | 158 |
| **Canonical room types** (`prism_room_groups`) | 57 | 468 | 468 |
| Supplier hotel listings (`prism_supplier_hotel_mappings`) | 54 | 432 | 432 |
| Supplier room mappings (`prism_supplier_room_mappings`) | 146 | 1,190 | 1,190 |
| **Hotel rate plans** (`prism_hotel_rate_plans`) | 205 | 2,369 | 2,369 |
| **Canonical experiences** (`prism_experience_groups`) | 24 | 180 | 180 |
| **Experience variants** (`prism_experience_variants`) | 48 | 357 | 357 |
| Supplier experience listings (`prism_supplier_experience_mappings`) | 92 | 741 | 741 |
| Active normalized offers (`prism_offers`) | 297 | 3,110 | 3,110 |
| **Hotel nightly quotes** (`prism_hotel_rate_quotes`) | 4,860 | 70,740 | **860,670** |
| **Experience dated quotes** (`prism_experience_quotes`) | 3,420 | 21,930 | **204,680** |
| **Total dated quotes** | 8,280 | 92,670 | **1,065,350** |
| Experience departures (`prism_experience_departures`) | 720 | 20,880 | 20,880 |
| Itemized price components (`prism_price_components`) | 583 | 6,027 | 6,027 |
| Route estimates (`prism_route_estimates`) | 156 | 1,216 | 1,216 |
| Operating hour rules (`prism_operating_hours`) | 168 | 1,260 | 1,260 |
| Operational Trust Radar events | 1,800 | 12,500 | 15,000 |
| Quote revalidation events | 122 | 966 | 966 |
| Contextual observations (`is_synthetic = 1`) | 21 | 42 | 42 |
| Traveler DNA profiles (`is_synthetic = 1`) | 24 | 72 | 72 |
| Isolated matching eval examples | 400 | 4,187 | 4,187 |
| Derived Knowledge Graph edges (VIEW) | 1,073 | 8,918 | 8,918 |
| Legacy Wanderline data (`packages` / `reservations` / `saved_trips`) | Preserved | **28 / 4 / 4** | Isolated DB |

---

## 2. Per-Destination Coverage (`FULL` Profile — `backend/app.db`)

| Destination | Country | IANA Timezone | Local Currency | Canonical Hotels | Canonical Rooms | Supplier Hotel Listings | Rate Plans | Canonical Experiences | Variants | Supplier Exp Listings | Active Offers | Locations |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Bali** | `ID` | `Asia/Makassar` | `IDR` | 26 | 73 | 62 | 313 | 30 | 57 | 111 | 424 | 56 |
| **Bangkok** | `TH` | `Asia/Bangkok` | `THB` | 27 | 81 | 74 | 412 | 30 | 60 | 126 | 538 | 57 |
| **Dubai** | `AE` | `Asia/Dubai` | `AED` | 25 | 75 | 74 | 412 | 30 | 60 | 126 | 538 | 55 |
| **Jaipur** | `IN` | `Asia/Kolkata` | `INR` | 27 | 80 | 74 | 410 | 30 | 60 | 126 | 536 | 57 |
| **Kyoto** | `JP` | `Asia/Tokyo` | `JPY` | 27 | 81 | 74 | 412 | 30 | 60 | 126 | 538 | 57 |
| **Singapore** | `SG` | `Asia/Singapore` | `SGD` | 26 | 78 | 74 | 410 | 30 | 60 | 126 | 536 | 56 |
| **Total** | **6** | **6** | **6** | **158** | **468** | **432** | **2,369** | **180** | **357** | **741** | **3,110** | **338** |

---

## 3. Supplier Offer & Operational Reliability Distribution (`FULL`)

| Supplier | Adapter | Integration | Source Type | Active Offers | Op Events | Global Trust Score | Confidence |
|---|---|---|---|---:|---:|---:|---:|
| **Nomad Local Direct** | `nomad_direct` | `direct_connect` | `synthetic` | 636 | 2,750 | 0.9559 | 0.9821 |
| **Kaleido Experiences** | `kaleido_exp` | `simulated_feed` | `synthetic` | 348 | 2,375 | 0.9364 | 0.9794 |
| **AtlasBed Wholesale** | `atlas_nested` | `simulated_feed` | `synthetic` | 474 | 2,625 | 0.9067 | 0.9813 |
| **Horizon GDS Connect** | `horizon_gds` | `gds` | `synthetic` | 488 | 2,000 | 0.8527 | 0.9756 |
| **Meridian Rooms & Tours** | `meridian_text` | `simulated_feed` | `synthetic` | 705 | 625 | 0.8273 | 0.9259 |
| **BazaarStays Direct** | `bazaar_flat` | `simulated_feed` | `synthetic` | 438 | 2,125 | 0.8223 | 0.9770 |
| **Maple Sample** | `canonical` | `fixture` | `sample_fixture` | 6 | 0 | — | — |
| **Attraction Desk** | `canonical` | `fixture` | `sample_fixture` | 5 | 0 | — | — |
| **Hotel Direct** | `canonical` | `fixture` | `sample_fixture` | 5 | 0 | — | — |
| **Orbit Sample** | `canonical` | `fixture` | `sample_fixture` | 5 | 0 | — | — |

**Bayesian Shrinkage Behavior (Jaipur Low-Sample Slice):** With prior `0.72` and strength `k = 50`, **Meridian Rooms & Tours** has only **12 observations** in Jaipur -> trust score shrinks toward prior (`0.7537`, confidence `0.1935`, `sample_warning` emitted), whereas **Nomad Local Direct** has **458 observations** -> trust score `0.9356`, confidence `0.9016`.

---

## 4. Quote Availability & Knowledge Graph Distributions (`FULL`)

### Dated Quote Statuses
- **Hotel nightly quotes (70,740):** `available` = 61,856 | `limited` = 6,259 | `sold_out` = 2,610 | `expired` = 15
- **Experience quotes (21,930):** `available` = 20,685 | `limited` = 668 | `sold_out` = 535 | `closed` = 42

### Derived Knowledge Graph View Edges (8,918)
`HAS_POLICY` (2,369) | `BOOKS` (2,369) | `INCLUDES` (1,096) | `NEAR` (1,051) | `HAS_ROOM` (468) | `OFFERS` (432) | `HAS_VARIANT` (357) | `REQUIRES` (348) | `PREFERS` (270) | `LOCATED_IN` (158)

---

## 5. Isolated Matching Evaluation (`eval-edbbb687dd36`, `FULL`)

Executed via `.venv/bin/python scripts/prism_db.py evaluate-matching` against `prism_eval_match_examples` (runtime **200.99 ms**, algorithm `prism-match-v2`, **0 skipped** out of 4,173 non-ambiguous pairs; 14 ambiguous pairs excluded from binary scoring):

| Slice | Total | TP | FP | FN | TN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Overall** | **4,173** | **2,796** | **0** | **7** | **1,370** | **1.0000** | **0.9975** | **0.9987** |
| Hotels | 1,078 | 487 | 0 | 7 | 584 | 1.0000 | 0.9858 | 0.9928 |
| Rooms | 1,563 | 1,125 | 0 | 0 | 438 | 1.0000 | 1.0000 | 1.0000 |
| Experiences | 1,532 | 1,184 | 0 | 0 | 348 | 1.0000 | 1.0000 | 1.0000 |
| `train` | 1,510 | 991 | 0 | 3 | 516 | 1.0000 | 0.9970 | 0.9985 |
| `validation` | 566 | 362 | 0 | 0 | 204 | 1.0000 | 1.0000 | 1.0000 |
| `test` | 604 | 437 | 0 | 0 | 167 | 1.0000 | 1.0000 | 1.0000 |
| `held_out_destination` (Jaipur) | 725 | 488 | 0 | 2 | 235 | 1.0000 | 0.9959 | 0.9979 |
| `held_out_supplier` (Horizon GDS) | 768 | 518 | 0 | 2 | 248 | 1.0000 | 0.9962 | 0.9981 |

> **Honest Synthetic Caveat:** These precision/recall/F1 numbers measure PRISM's matcher against **synthetic controlled noise** (48 hard-negative twins, 536 conflicting-coordinate traps, 292 room-bed traps, 146 room-occupancy traps, 269 abbreviation/typo pairs, 112 word-order pairs, 348 experience-variant pairs, 766 bundle pairs, 14 missing-coordinate pairs). They verify that the matcher maintains zero false merges (`FP = 0`) and isolates hard negatives on known adversarial rules, **not** that real-world production hotel feeds would achieve 99.87% F1 without operator review.
