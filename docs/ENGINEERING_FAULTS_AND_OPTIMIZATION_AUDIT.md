# Engineering Faults, Bad Optimizations & Latency Audit — Wanderline & PRISM

**Audit Date:** 2026-12-12  
**Scope:** Full-stack audit of `/Users/apple/Desktop/TBO` — PRISM multi-supplier engine (`backend/app/prism/`, `backend/app/services/`, `backend/app/repositories/`, `backend/app/routes/prism.py`), Original Wanderline multi-city planner (`backend/app/engine/`, `backend/app/routes/packages.py`), SQLite schema & `FULL` database (`backend/app.db`, 111 MB, 72 tables), Live TBO Staging integration, and React/Vite/Three.js frontend (`frontend/src/`).  
**Methodology:** Every fault, line number, database count, and latency figure below was **directly measured and code-verified** against an isolated copy of the real `FULL` `backend/app.db` (`HOLIDAY_DB_PATH` pointed to a copy so `backend/app.db` was never mutated), `cProfile` call-level profiling, live `TBOHolidays_HotelAPI` staging probes, and automated pytest/Vitest test runs.

---

## 1. Executive Summary

| Severity | Count | Category |
|---|---:|---|
| **P0 — Critical Faults / Correctness Bugs** | **6** | Broken constraint enforcement in X-Ray, Travel DNA sort divergence, JS fee drift, replay duplicate quarantine, static FX, missing TBO live UI/Air/Sightseeing |
| **P1 — Severe Bad Optimizations & Latency Bottlenecks** | **10** | `887–915 ms` Ripple regression (11.5× slower than discover), `12,958×` OTel spans in inner DP loop, unpruned bitmask DP (`15 ms`/call), `2.77 MB` full / `270 KB` compact payload bloat, `1.72 s` Wanderline complex holiday, `586 KB` Three.js downloaded on PRISM |
| **P2 — Millions-Scale Architecture Ceilings** | **7** | Single-node SQLite WAL, unbounded `_SNAPSHOT_CACHE`, O(B²) dense blocking cell blowup, global full-table scans on incremental writes, ~86.8% match recall with zero LLM Tier-2, process-local caches, 12 dead/write-only tables + 2× quote duplication |
| **P3 — Security, UX & Maintainability Debt** | **6** | Reverse-proxy loopback bypass + unauthenticated admin/user reads, zero CORS/rate-limit/payload caps, buried Ripple Effect UX, 2,000–4,000-line monolith modules, `1.5 MB` frontend assets, hardcoded `30 km/h` transport constants |
| **Total Verified Issues** | **29** | Actionable backlog ordered by severity & ROI |

---

## 2. Ripple Effect Verification Report

> **Question:** *"Is the ripple effect working properly? I haven't seen that name in a while."*

### Verdict: **Functionally Working, But Visually Buried & Suffering a 11.5× Latency Regression**

1. **Automated & Live Functional Checks (PASSING):**
   - Backend pytest (`test_ten_plus_reproducible_ripple_effect_scenarios`, `test_h5_h6_m1_m3_m5_trust_routes_canonical_names_and_ripple_supplier_switch`): **2/2 PASSED**.
   - Frontend Vitest (`RippleMotion.test.jsx` 10 tests + `PrismDemo.test.jsx` 12 tests): **22/22 PASSED**.
   - Live `POST /api/prism/ripple` end-to-end probes on real `FULL` `backend/app.db` across 7 scenarios (Bali hotel switch, Bali same-hotel supplier switch, Kyoto 7-day hotel switch, Kyoto 7-day experience swap with locked hotel, Kyoto 7-day locked-hotel violation, Bangkok 7-day luxury hotel switch, Bangkok 7-day budget overrun): **All 7 returned accurate `before`, `after`, `delta`, `impact_deltas`, `explanations`, `alternatives`, and 100% lock preservation (`locks_ok=True`)**.
2. **Why You Haven't Seen the Name "Ripple":**
   - On the main PRISM screen ([PrismDemo.jsx](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/PrismDemo.jsx) and [PrismPlan.jsx](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/PrismPlan.jsx)), the word **"Ripple" does not appear anywhere**. The header button says `"What-If Simulator"`, the directory heading says `"Supplier X-Ray"`, and card actions say `"Compare hotel offers"`, `"Change experience"`, `"Browse hotels"`, `"Browse experiences"`.
   - Inside Supplier X-Ray ([PrismSupplier.jsx](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/PrismSupplier.jsx#L323)), action buttons say `"Preview hotel change"` / `"Preview replacement"` / `"Preview addition"`.
   - The label **`Ripple Preview`** ([PrismDrawer.jsx](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/PrismDrawer.jsx#L236)) only appears **3 clicks deep** (Open Supplier X-Ray → wait for lazy group offers → click Preview change).
   - Inside Ripple Preview ([PrismDrawer.jsx](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/PrismDrawer.jsx#L139-L168)), the backend metrics table, structured `impact_deltas`, explanations, and side-by-side schedule comparison are **collapsed behind `<details><summary>View detailed impact</summary>`**.
   - After clicking `"Apply change"`, the visual `RippleWave` + `AnimatedMetric` animation only renders for `2,200 ms` ([prismState.js](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/prismState.js#L1086-L1088)) before disappearing.
3. **Real Ripple Bugs / Regressions Found:**
   - **Severe Latency Regression (`P1-1`):** A simple 3-day Bali hotel swap takes **`887–915 ms`** (and **`842–892 ms`** on repeat!) — **11.5× slower than full discovery (`77.2 ms`)** — because `ripple()` still calls brute-force `planner.search()` (`_search_impl`) instead of lazy branch-and-bound, runs it unconditionally even when `after["feasible"] == True`, fires `12,958` OpenTelemetry context managers inside the DP loop, and has zero caching.
   - **Client-Side Fee Calculation Drift (`P0-3`):** [rippleChanges.js](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/rippleChanges.js#L93-L106) recomputes fees in JS instead of trusting backend deltas, ignoring `per_group` experience fees and dated per-night fee variations.
   - **Dead Persistence Tables (`P2-7`):** `prism_change_requests`, `prism_impact_previews`, and `prism_impact_deltas` exist in SQLite schema but are never written or read at runtime.

---

## 3. Measured User-Perspective Holiday Fetch Times

All HTTP timings were measured end-to-end through FastAPI ASGI (`TestClient(app)` with `Accept-Encoding: gzip`) against a read-only copy of the real `FULL` `111 MB` `backend/app.db` (`6` destinations, `162` canonical properties, `2,375` hotel offers, `182` experience groups, `743` experience offers, `70,740` hotel dated quotes, `21,930` experience dated quotes).

### 3A. PRISM Multi-Supplier Holiday Discovery (`POST /api/prism/discover`)

| Scenario | Payload Mode | Cold Server (No Snap + No Cache) | Warm Snapshot + New User Params | Warm Repeat (`REOPT_CACHE` Hit) | Uncompressed JSON Size | Scope & Work |
|---|---|---:|---:|---:|---:|---|
| **Simple:** Bali 3d, 2 adults, relaxed, ₹65K | `compact=true` *(UI default)* | **181.8 ms** *(snap 50.9 ms)* | **77.2 ms** | **8.39 ms** | 114.5 KB | `restricted_candidate_set` (3 sched) |
| **Simple:** Bali 3d, 2 adults, relaxed, ₹65K | `compact=false` | **161.0 ms** *(snap 50.7 ms)* | **125.0 ms** | **8.13 ms** | **1,970.1 KB** | `restricted_candidate_set` (3 sched) |
| **Medium:** Dubai 4d, 2 adults, balanced, ₹1.2L | `compact=true` | **133.9 ms** *(snap 60.1 ms)* | **95.0 ms** | **8.39 ms** | 160.5 KB | `restricted_candidate_set` (35 sched) |
| **Complex #1:** Kyoto 7d, 4 adults, **active** + 5 interests + Travel DNA (hard refundable + 150m transit cap + soft weights), ₹4.5L | `compact=true` *(UI default)* | **162.6 ms** *(snap 72.7 ms)* | **124.5 ms** | **9.20 ms** | 251.3 KB | `restricted_candidate_set` (10 sched) |
| **Complex #1:** Kyoto 7d, 4 adults, **active** + DNA | `compact=false` | **244.6 ms** *(snap 73.2 ms)* | **193.6 ms** | **9.32 ms** | **2,774.8 KB** | `restricted_candidate_set` (10 sched) |
| **Complex #2 (Heaviest):** Bangkok 7d, 4 adults, **active** + 6 interests + Travel DNA, ₹3.8L | `compact=true` *(UI default)* | **264.5 ms** *(snap 69.6 ms)* | **222.3 ms** | **7.93 ms** | 270.2 KB | `restricted_candidate_set` (20 sched) |
| **Complex #2:** Bangkok 7d, 4 adults, **active** + 6 interests | `compact=false` | **334.2 ms** *(snap 76.1 ms)* | **309.7 ms** | **10.29 ms** | **2,757.3 KB** | `restricted_candidate_set` (20 sched) |
| **Complex #3:** Singapore 7d, 4 adults, **active**, 4★+, 5 interests, ₹4.8L | `compact=true` | **165.3 ms** *(snap 70.4 ms)* | **129.1 ms** | **7.87 ms** | 272.4 KB | `restricted_candidate_set` (5 sched) |
| **Worst-case Tight Infeasible:** Bangkok 7d, 4 adults, active, ₹18K | `compact=true` | **110.7 ms** *(snap 72.1 ms)* | **73.2 ms** | **8.41 ms** | 40.2 KB | 0 plans (fast budget prune) |
| **70-Supplier + 150-Burj Stress Fixture:** Dubai 5d, 2 adults, active *(in-process)* | `compact=true` / `false` | **48.4 ms** *(39.8 snap + 8.6 opt)* | **8.6 ms** *(compact)* / **18.5 ms** *(full)* | — | 79.1 KB / 1,901.9 KB | `restricted_candidate_set` (260H, 150E) |

### 3B. PRISM Interactive User Flows (Ripple Effect, X-Ray, What-If)

| User Action | Endpoint | 1st Call (Warm Snapshot) | Repeat Call (Identical) | Notes |
|---|---|---:|---:|---|
| **Ripple — Simple Bali 3d hotel switch** | `POST /api/prism/ripple` | **915.2 ms** | **892.7 ms** | **BAD:** Brute-forces 6,048 combos (below 12K prefilter cliff!) |
| **Ripple — Simple Bali 3d same-hotel supplier switch** | `POST /api/prism/ripple` | **887.4 ms** | **842.5 ms** | **BAD:** Feasible swap still runs brute-force search + zero cache |
| **Ripple — Complex Bangkok 7d luxury hotel swap** | `POST /api/prism/ripple` | **642.2 ms** | **95.3 ms** | 1st call builds DP schedule cache; repeat still re-runs route |
| **Ripple — Complex Bangkok 7d budget overrun** | `POST /api/prism/ripple` | **486.4 ms** | **91.2 ms** | Infeasible + 3 repair alternatives |
| **Ripple — Complex Bangkok 7d feasible exp swap (locked hotel)** | `POST /api/prism/ripple` | **288.0 ms** | — | In-process `ripple()` timing |
| **Ripple — Complex Kyoto 7d hotel switch** | `POST /api/prism/ripple` | **139.6 ms** | **81.1 ms** | Faster only because prefilter crushed choices |
| **Ripple — Complex Bangkok 7d feasible hotel swap** | `POST /api/prism/ripple` | **90.1 ms** | — | In-process `ripple()` timing |
| **Lazy Supplier X-Ray (Kyoto hotel group, 16 offers)** | `GET /api/prism/groups/{id}/offers` | **81.7 ms** *(63.1 KB)* | **5.02 ms** *(HTTP 304 ETag)* | Drops `travel_dna` (`P0-1`)! |
| **What-If — Complex Kyoto 7d budget tweak** | `POST /api/prism/what-if` | **188.0 ms** | — | `mode=incremental` |
| **What-If — Complex Kyoto 7d → Dubai 6d cross-dest** | `POST /api/prism/what-if` | **462.3 ms** | — | `mode=fallback_full` (cold Dubai snap + full solve) |

### 3C. Live TBO Staging Hotel API (Dubai — Measured Against `http://api.tbotechnology.in/TBOHolidays_HotelAPI`)

| Operation | Live TBO Staging Call | SQLite Replay Cache Hit | Notes |
|---|---:|---:|---|
| `POST /CityList` (AE, 29 cities) | **1,433 ms** | ~5 ms | 1 live call |
| `POST /TBOHotelCodeList` (5,338 Dubai hotels, 1.45 MB → 220 KB zlib) | **1,904–2,269 ms** | **37.7 ms** *(60× faster)* | 7-day static TTL |
| `POST /Search` (35 Dubai hotels → 20–23 hotels, 94–130 rooms) | **3,134–5,752 ms** | — | Dominant bottleneck is upstream TBO HTTP |
| PRISM Ingest + FX + Matching on live TBO Search batch | **173.9–228.7 ms** | **103.4 ms** *(still re-ingests! `P0-4`)* | Should be `<2 ms` on unchanged replay |
| PRISM Discovery over Live Dubai + 150 Burj variants | **57.9 ms** *(37.8 snap + 20.1 opt)* | **2.87 ms** *(REOPT_CACHE)* | Total cold live TBO holiday fetch = **~3.4–6.1 seconds** |

### 3D. Original Wanderline Multi-City Holiday Planner (Flights + Multi-City Hotels + Transfers + Attractions)

| Scenario | Endpoint | 1st Call | 2nd Call (Identical) | Payload / Notes |
|---|---|---:|---:|---|
| **Simple:** 4n UAE (`DEL`, 2 adults, ₹2.5L) | `POST /api/package-options` | **101.8 ms** | **77.2 ms** | 2 options, 17.1 KB (zero HTTP cache) |
| **Medium:** 7n Japan (`DEL`, 2 adults, ₹4.5L) | `POST /api/package-options` | **210.6 ms** | **233.5 ms** | 2 options, 23.1 KB |
| **Complex #1:** 10n multi-city Japan (`DEL`, 2A + 2C, ₹9.0L) | `POST /api/package-options` | **1,724.6 ms** | **1,261.6 ms** | **3 options, 41.4 KB — >1.2 s even on repeat!** |
| **Complex #1:** Save & build primary package | `POST /api/packages` | **254–410.6 ms** | — | Persists to SQLite `packages` |
| **Complex #1:** List hotel alternatives (Stay 1, 34 alts) | `GET /api/packages/{id}/options` | **98.4–123.8 ms** | — | Evaluates all 34 hotel alternatives |
| **Complex #1:** Preview hotel swap | `POST /api/packages/{id}/preview-change` | **67.7 ms** | — | Fast incremental swap |
| **Complex #1:** 4× Arrival delay rescue scenarios | `POST /api/packages/{id}/delay-scenarios` | **83.3 ms** | — | Evaluates 60/120/180/240 min delays |
| **Complex #2:** 10n tight-budget multi-city Japan (`DEL`, 2A + 1C, ₹4.2L) | `POST /api/package-options` | **1,223.3 ms** | **871.1 ms** | 3 options, 42.6 KB |
| **Complex #3:** 10n multi-city UAE (`DEL`, 2A + 2C, ₹9.0L) | `POST /api/package-options` | **205.2 ms** | — | 3 options (fewer city splits than 3-city Japan) |

### 3E. What the Real User Actually Waits (End-to-End Browser Perspective)

- **PRISM Complex 7-day Holiday (local seeded catalogue, warm server):** `125–222 ms` API + `~10–30 ms` gzip transfer (`~40 KB` gzipped of `270 KB` JSON) + `~15–25 ms` React render = **~160–280 ms** (**0.16–0.28 s**). On a truly cold first-ever browser load of `/?demo=prism`, add **`~400–900 ms`** to download & parse the unnecessary **`586 KB` Three.js bundle** (`P1-9`).
- **PRISM Complex Holiday Backed by Live TBO Staging Search (cache miss):** `3,134–5,752 ms` upstream TBO HTTP + `~200 ms` PRISM ingest + `~125–222 ms` optimize = **~3.5–6.2 seconds** (drops to **~110–150 ms** on SQLite replay cache hit, and would drop to **<25 ms** after fixing `P0-4`).
- **PRISM Simple Bali 3-day Ripple Preview Click:** **`887–915 ms`** (~0.9 seconds!) — should be **`<30 ms`** after fixing `P1-1` & `P1-2`.
- **Wanderline Complex 10-night Multi-City Family Holiday (Japan 2A+2C):** **`1,260–1,725 ms`** (**1.3–1.7 seconds** on EVERY search, cold or repeat!).

---

## 4. Complete Catalogue of Faults & Bad Optimizations

### P0 — Critical Functional Bugs & Correctness Faults

#### `P0-1` — Lazy Supplier X-Ray (`GET /api/prism/groups/{id}/offers`) Completely Drops `travel_dna`
- **Where:** [prism.py](file:///Users/apple/Desktop/TBO/backend/app/routes/prism.py#L283-L326), [prismApi.js](file:///Users/apple/Desktop/TBO/frontend/src/services/prismApi.js#L24-L40)
- **Fault:** `getPrismGroupOffers()` sends only 9 flat query params (`destination`, `start_date`, `days`, `adults`, `budget`, `pace`, `flexible_cancellation`, `min_quality`, `interests`) and **completely omits `preferences.travel_dna`**. The backend route does not even accept `travel_dna`.
- **Impact:** When a traveler activates Travel DNA hard constraints (e.g., `require_refundable: true`, `wheelchair_accessible_only: true`, `max_walking_distance_m`, `max_daily_travel_minutes`) or custom soft weights, Supplier X-Ray ranks offers with neutral non-DNA weights and marks **non-refundable or non-wheelchair offers as `eligible: true` and `Recommended`**. Clicking `"Preview hotel change"` then immediately fails Ripple with a hard constraint violation!
- **Future Fix:** Accept a canonical JSON/base64 `travel_dna` query param (or switch to `POST /api/prism/groups/{group_id}/offers` / pass `travel_dna_profile_id` + inline overrides), include it in the ETag seed, and forward `preferences.travel_dna` from `prismApi.js`.

#### `P0-2` — `compact_groups()` Ignores Travel DNA Soft Weights (Directory Order Diverges from Full Ranking)
- **Where:** [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L1490-L1508)
- **Fault:** Even when `self.dna.soft_active` is `True`, `compact_groups()` hardcodes static non-DNA weights (`30/35/20/15` for hotels, `25/25/15/10/25` for experiences), completely ignoring `budget_flexibility`, `comfort_preference`, `interest_weights`, and `mobility_crowd` that `ranked_groups()` ([planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L1309-L1346)) uses.
- **Impact:** Because the UI calls `discover?compact=true` by default ([prismApi.js](file:///Users/apple/Desktop/TBO/frontend/src/services/prismApi.js#L15-L22)), the hotel/experience directory order shown to a traveler with Travel DNA active does not match the actual backend ranking order or `best_score`.
- **Future Fix:** Extract a single shared `_compute_offer_weights_and_score(offer, ...)` helper used identically by both `ranked_groups()` and `compact_groups()`.

#### `P0-3` — Client-Side Fee Recomputation Drift in Ripple UI (`rippleChanges.js`)
- **Where:** [rippleChanges.js](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/rippleChanges.js#L93-L106)
- **Fault:** `requiredFees()` recalculates mandatory fees in JavaScript as `hotelFee * rooms * (days - 1) + adults * sum(expFees)`. It ignores `pricing_unit === "per_group"` on experience offers (multiplying group fees by `adults`!) and ignores dated nightly hotel fee variations (`stay_total_per_room` vs average `mandatory_fees`).
- **Impact:** Violates the core invariant that backend owns all authoritative integer-INR pricing; the Ripple Preview summary card can display a different fee delta than the backend's `delta` and `impact_deltas`.
- **Future Fix:** Compute `mandatory_fees_total` authoritatively in `backend/app/prism/planning.py` (`metrics` / `impact_deltas`) and have `rippleChanges.js` read backend-computed values directly instead of doing arithmetic in JS.

#### `P0-4` — TBO Replay Cache Re-Runs Full Ingestion & Duplicates Quarantine Rows on Every Repeat Click
- **Where:** [prism_connectivity.py](file:///Users/apple/Desktop/TBO/backend/app/services/prism_connectivity.py#L1395-L1450) (replay path) & [prism_connectivity.py](file:///Users/apple/Desktop/TBO/backend/app/services/prism_connectivity.py#L1651)
- **Fault:** On every `replay_only` or `cache_first` hit, `_sync_tbo_staging()` decompresses the cached JSON, runs `ingest_batch()`, acquires SQLite `BEGIN IMMEDIATE`, and re-validates every record — even when the exact `(cache_key, payload_hash)` was already ingested!
- **Measured Impact:**
  - Wastes **`103.4–104.5 ms`** on every replay hit (should be `<2 ms`).
  - **Real Data-Corruption Bug:** Re-ingesting a payload containing quarantined records (such as the 4 traps in `shadow_fixture`) **inserts 4 brand-new duplicate rows into `prism_quarantine` on every single replay click**, polluting the operator quarantine queue!
- **Future Fix:** Store `last_ingested_run_id` and `last_ingested_payload_hash` on `prism_connector_replay_cache` (or verify against `prism_ingestion_runs.source_fingerprint`). If already ingested at the current `catalogue_revision` (and `force_reingest=False`), short-circuit in `<2 ms` with `reingest_skipped: true`, zero DB writes, and zero duplicate quarantine rows.

#### `P0-5` — Hardcoded Static Fixture FX Rates Used Even for Live TBO Multi-Currency Quotes
- **Where:** [policies.py](file:///Users/apple/Desktop/TBO/backend/app/prism/policies.py#L18-L60)
- **Fault:** `CURRENCY_SPECS` hardcodes static fixture FX rates (`USD = ₹84.50`, `AED = ₹23.01`, `EUR = ₹91.40`, stamped `FIXTURE_FX_EFFECTIVE_AT = "2027-04-01T00:00:00Z"`). Although `prism_exchange_rates` exists in SQLite and is populated at startup, **zero queries ever read from `prism_exchange_rates`** (verified by codebase grep).
- **Impact:** Real live TBO Staging responses return `USD` base rates plus `AED` `AtProperty` supplements (`TboStagingAdapter`); converting live commercial quotes with hardcoded 2027 fixture rates causes real INR pricing drift in production.
- **Future Fix:** Add a live/refreshable FX rate provider writing to `prism_exchange_rates` (with effective timestamp + staleness guard) and have `convert_to_inr()` read active rates from a revision-cached DB lookup instead of hardcoded constants.

#### `P0-6` — Incomplete Live TBO Surface (No UI Search Form, No Live Sightseeing API, Unwired TBO Air)
- **Where:** [SupplierConnectivityPanel.jsx](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/SupplierConnectivityPanel.jsx#L290-L297), [prism_connectivity.py](file:///Users/apple/Desktop/TBO/backend/app/services/prism_connectivity.py#L1050-L1200)
- **Faults:**
  1. Clicking **`Run TBO (live_refresh)`** or **`Run TBO (cache_first)`** in the Operator Console calls `handleSync('tbo-staging-api', { mode: tboMode, endpoint: tboEndpoint })` with **empty `search_params`** — there are no UI inputs for `CityCode`, `CheckIn`, `CheckOut`, `HotelCodes`, or `GuestNationality`, so live TBO staging fetches cannot be configured from the UI.
  2. Live TBO Sightseeing API is not yet provided/wired (`sightseeing_search` only runs against `shadow_fixture` or replay data).
  3. TBO Air (`https://xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency`) returned `Code 26: Please enter valid booking mode` (and timed out when passed string `'API'`) and is completely unwired; Wanderline flights remain static JSON (`data/catalog/flights.json`).
- **Future Fix:** Add a compact `search_params` form (city selector, check-in/out dates, max hotels batch size) inside `SupplierConnectivityPanel.jsx`; confirm TBO Air `BookingMode` integer enum + TBO Sightseeing endpoint spec with TBO engineering and wire dedicated adapters behind the same quota/replay guard.

---

### P1 — Severe Bad Optimizations & Latency Bottlenecks

#### `P1-1` — `ripple()` Uses Brute-Force `_search_impl()`, Runs Even When Feasible, and Has Zero Cache (**11.5× Slower Than Discover**)
- **Where:** [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L2404-L2465), [prism.py](file:///Users/apple/Desktop/TBO/backend/app/routes/prism.py#L357-L372)
- **Bad Optimization:**
  1. `discover()` was upgraded in Wave 2 O5 to lazy branch-and-bound (`_search_top_options_lazy`), solving Bali 3d in **`77.2 ms` (`3` schedules)**.
  2. `ripple()` was **left behind** calling brute-force `planner.search(...)` (`_search_impl`, line 2423), which enumerates up to `MAX_SEARCH_PLANS = 12,000` combinations calling `_schedule()` on **every single one**!
  3. When a hotel swap locks `len(hotel_options) == 1` on Bali 3d, `estimated_space = 1 × C(32, 2) × 3.5² = 6,076 <= 12,000`, so `_prefilter_for_large_catalogue()` does **not** trigger, and `ripple()` brute-forces **`6,048` full DP schedules**!
  4. It runs this full search **even when `after["feasible"] == True`** (just to render 3 optional alternative cards) and runs `planner.search()` a **second time** if `candidates` is empty (line 2425).
  5. `_attempt()` calls `planner.from_selection(proposed)` **twice** when feasible (lines 2169 & 2172 — both fully hydrated!).
  6. `POST /api/prism/ripple` has **zero `REOPT_CACHE` HTTP/response caching**, so repeat previews burn another **`842–892 ms`**.
- **Measured Impact:** Simple 3-day Bali hotel Ripple = **`887.4–915.2 ms`** (1st) / **`842.5–892.7 ms`** (repeat) vs `77.2 ms` for full discovery (`8.39 ms` cached).
- **Future Fix:**
  - Port `ripple()` alternative search onto `_search_top_options_lazy()` (branch-and-bound on similarity distance + cost/travel/fit) with `top_k=3`.
  - When `after["feasible"] == True`, make alternatives opt-in (`include_alternatives=false` by default or cap search budget to `<25 ms`).
  - Add `REOPT_CACHE` keying `(db_key, dest_rev, prefs, selection, change_kind, offer_id, replace_offer_id)`.
  - Pass `search=True` on the pinned check in `_attempt()` so `direct` is hydrated only once. **Expected gain: `915 ms → <25 ms` (35× speedup).**

#### `P1-2` — OpenTelemetry `prism_span()` Context Manager Called Inside Hot Inner DP Loop (`12,958×` per Request!)
- **Where:** [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L571-L576)
- **Bad Optimization:** `_solve_dp()` wraps every single DP invocation in `with prism_span("prism.planner.dp", ...)`.
- **Measured Impact:** `cProfile` on Bali 3d Ripple showed `prism_span` was invoked **`12,958` times**, spending **`249 ms` (`11.4%` of total CPU time)** purely entering/exiting Python `@contextmanager` objects and allocating dict attributes!
- **Future Fix:** Move telemetry spans strictly to coarse boundaries (`prism.http.discover`, `prism.http.ripple`, `prism.planner.search`) and record DP call count + total DP milliseconds as span attributes instead of per-call child spans.

#### `P1-3` — Unpruned Bitmask Schedule DP (`_solve_dp_inner`) Takes **`15 ms` per Single 8-Outing Schedule**
- **Where:** [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L578-L640)
- **Bad Optimization:** For each day, `_solve_dp_inner` runs a nested loop over **every** `day_layout` (up to `1 + C(8,1) + C(8,2) + C(8,3) = 93` masks) × **every** `state` (up to `2^8 = 256` masks), checking `if used & mask: continue` and allocating new nested tuples `(*rank, (*scheduled, layout))` on every improving transition.
- **Measured Impact:** `cProfile` on complex 7-day Bangkok discovery showed **just `15` calls to `_solve_dp_inner` consumed `225 ms` (`15 ms` each; `313,513` dict `.get()` lookups!)** — accounting for **76% of the entire discovery latency**. At `k = 10` outings (if max days expands from 7 → 10–14), `2^10 = 1,024` states × `176` day layouts would blow past `100+ ms` **per single candidate**!
- **Future Fix:**
  1. Prune unreachable masks at day `d`: skip any state where `used.bit_count() + (n_days - d) * max_day_size < target_outings`.
  2. Store lightweight integer backpointers `(prev_mask, layout_idx)` per day instead of copying `(*scheduled, layout)` tuples inside the inner loop, reconstructing the winning tuple only once at the end.
  3. Group `day_layouts` by bitmask compatibility (or iterate submasks of `remaining = all_bits ^ used` when `remaining.bit_count()` is small), and for `k > 8` switch to greedy+2-opt / CP-SAT / MILP scheduling. **Expected gain: 5–10× faster scheduling (`225 ms → ~25 ms`).**

#### `P1-4` — Arbitrary Candidate Prefilter (`10` Hotels / `8` Groups) Silently Abandons Global Optimality on 100% of Real Searches
- **Where:** [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L1538-L1638), [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L1812-L1814)
- **Bad Optimization:** Whenever `estimated_space > MAX_SEARCH_PLANS (12,000)`, `_prefilter_for_large_catalogue()` slices the destination to hardcoded magic caps (**top 10 hotel offers** = 4 cheapest + 4 quality + 4 Stay Gravity, and **top 8 experience groups** with `per_core_cap = 1`).
- **Measured Impact:** On `FULL` `backend/app.db`, **100% of searches — even simple 3-day Bali — hit `optimality_scope = "restricted_candidate_set"`**. A hotel that is #5 in cost, #5 in quality, and #5 in gravity (yet #1 globally in combined balanced fit!) is silently discarded before the optimizer ever sees it.
- **Future Fix:** Replace arbitrary top-4 slices with exact **Pareto Skyline Dominance Filtering** over `(hotel_cost, -quality, -refundable, -trust, avg_gravity_km)` per hotel group and `(exp_cost, -interest_fit, -quality, -transfers)` per experience group, keeping all non-dominated Pareto-frontier offers before branch-and-bound.

#### `P1-5` — `_search_top_options_lazy_impl()` Still Materializes Up to `12,000` Eager Tuples Before Sorting
- **Where:** [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L1825-L1899)
- **Bad Optimization:** Despite being named "lazy", `_search_top_options_lazy_impl()` eagerly loops over `combinations(choices.values(), size) × product(...) × hotel_costs` up to `12,000` iterations, calling `_route()` and `_fit()` upfront for every candidate and appending all tuples to a Python list `entries`, then sorting `entries` 3 times.
- **Impact:** Wastes memory and CPU computing `_fit()` / `_route()` on thousands of dominated candidates that branch-and-bound never needs to touch. Compare with Wanderline's true lazy min-heap `_product_in_cost_order()` ([build.py](file:///Users/apple/Desktop/TBO/backend/app/engine/build.py#L131-L147)).
- **Future Fix:** Generate hotel × experience-set candidates lazily via a priority queue (`heapq`) ordered by `(lower_bound_cost, -upper_bound_fit)` so dominated combinations are never even instantiated.

#### `P1-6` — What-If `_compute_relaxations()` Calls Brute-Force `probe.search()` Up to 8 Times Sequentially
- **Where:** [prism_what_if.py](file:///Users/apple/Desktop/TBO/backend/app/services/prism_what_if.py#L170-L264)
- **Bad Optimization:** When a What-If scenario is infeasible, `_compute_relaxations()` probes releasing locks, raising budget, relaxing each of 4 Travel DNA hard constraints, lowering `min_quality`, and switching `pace` to relaxed — calling brute-force `planner.search()` (`_search_impl`) **up to 8 times in sequence** on a single HTTP request!
- **Impact:** Infeasible complex What-If scenarios can stall for **1–4+ seconds** on a single click.
- **Future Fix:** Replace every `probe.search(...)` in `_compute_relaxations()` with a fast lazy feasibility probe (`_search_top_options_lazy(..., stop_at_first=True)` or budget-only min-cost search) and short-circuit once 3 actionable relaxations are found.

#### `P1-7` — Severe JSON Payload Bloat Even in `compact=true` Mode (**`270 KB` Compact / `2.77 MB` Full**)
- **Where:** [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L964-L974), [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L2085)
- **Measured Payload Breakdown (Bangkok 7d `compact=true` = `270.2 KB`):**
  - `hotel_groups`: `21.2 KB` (clean)
  - `experience_groups`: `13.4 KB` (clean)
  - `plans` (3 plans): **`186.0 KB`** (`61.4 KB` **per plan**!)
  - `recommended`: **`61.6 KB`** — **100% duplicate copy** of one of the 3 plans already present inside `plans[]`!
  - Inside each `plan`: `plan["experiences"]` alone is **`34.2 KB`** because every experience object ships its entire **30-day `dated_quotes` map (`1.8 KB × 8 = 14.4 KB`)** and full `operating_hours` (`0.6 KB × 8 = 4.8 KB`) — even though the plan only uses **1 scheduled date**!
  - In `compact=false` mode, Kyoto 7d explodes to **`2,774.8 KB` (`2.77 MB`)** raw JSON per request.
- **Future Fix:**
  1. Strip `dated_quotes` and raw `operating_hours` maps from serialized `plan["hotel"]` and `plan["experiences"]` (keep only `scheduled_date`, `scheduled_unit_price`, `scheduled_total_price`).
  2. Return `recommended_plan_id` (or keep `recommended` slim) instead of duplicating a `62 KB` object.
  3. **Expected gain: `270 KB → ~55 KB` uncompressed (`~8–10 KB` gzipped) — 5× smaller wire payload and faster JSON encode/parse.**

#### `P1-8` — Original Wanderline `POST /api/package-options` Takes **`1.72 s` Cold / `1.26 s` Repeat** With Zero Caching & Repeated Full JSON Validation
- **Where:** [options.py](file:///Users/apple/Desktop/TBO/backend/app/engine/options.py#L139-L194), [options.py](file:///Users/apple/Desktop/TBO/backend/app/engine/options.py#L218-L305), [build.py](file:///Users/apple/Desktop/TBO/backend/app/engine/build.py#L72)
- **Bad Optimization:**
  1. **Zero HTTP/engine result caching** across identical requests (`1,724.6 ms` on 1st call, `1,261.6 ms` on identical 2nd call for 10n multi-city Japan family trip!).
  2. `find_package_options()` runs `build_package(WITHIN_BUDGET)` → `build_package(MINIMUM_COST)` → `_Search.triples()` → `_fastest()` → `_fastest(within_budget)` → `_best_rated()` — rebuilding `_Search` and recomputing hotel/transfer/flight compatibility **3 separate times** instead of sharing ONE `_Search` instance and ONE `triples` list!
  3. Inside hot candidate loops, `s.validated(pkg)` exports the entire package via `to_trip_json(pkg, catalog)` and runs the full Phase-2 `validate_trip()` validator on every candidate!
- **Future Fix:** Reuse a single `_Search` + precomputed `triples` across `primary`, `Cheapest`, `Fastest`, and `Best rated`; add an LRU cache keyed by `(catalog_fingerprint, canonical_request)`; only run `to_trip_json` + `validate_trip` on improving best candidates (already guarded by bound check) rather than redundant calls. **Expected gain: `1,725 ms → ~250 ms` cold, `<5 ms` warm.**

#### `P1-9` — `App.jsx` Downloads **`586 KB` of Three.js** & Calls Legacy `/api/meta` on Every PRISM Page Load
- **Where:** [App.jsx](file:///Users/apple/Desktop/TBO/frontend/src/App.jsx#L40-L61)
- **Bad Optimization:**
  - `if (!operatorView)` renders `<SceneCanvas startAtHero={prismDemo} />` even when `prismDemo === true`, downloading `three-vendor` (`504 KB`) + `SceneCanvas` (`82 KB`) = **`586 KB` of 3D WebGL JS** on every `/?demo=prism` load even though PRISM is a commercial hotel/sightseeing workbench.
  - `if (!operatorView) loadMeta()` fires a wasted `GET /api/meta` request on `/?demo=prism` for the legacy Wanderline form that isn't even mounted.
- **Future Fix:** Gate `<SceneCanvas>` and `loadMeta()` behind `!operatorView && !prismDemo` (or offer an explicit opt-in ambient background toggle for PRISM) so PRISM initial load drops by **`586 KB` JS** and 1 unnecessary HTTP round-trip.

#### `P1-10` — Startup Only Pre-Warms `"Bali"` + Cold Snapshot Runs O(E²) `compute_catalogue_indices`
- **Where:** [main.py](file:///Users/apple/Desktop/TBO/backend/app/main.py#L43-L44), [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L173-L182)
- **Bad Optimization:**
  - Server startup only warms `"Bali"`, leaving `Bangkok`, `Dubai`, `Kyoto`, `Singapore`, and `Jaipur` cold (`60–76 ms` snapshot load penalty on first user request).
  - Inside `compute_catalogue_indices()`, `for a, b in combinations(experiences_by_id, 2):` executes **O(E²) pairwise Haversine + coverage intersection** across all experiences in a destination on every cold snapshot! At `E = 150` Burj variants that is `11,175` pairs; at `E = 2,000` real TBO city sightseeing products that explodes to **`2,000,000` pure-Python pairs (~4–8 seconds per cold load!)**.
- **Future Fix:** Replace O(E²) `combinations(experiences_by_id, 2)` with inverted index maps (`by_core_id`, `by_admission`, `by_catalog_id`, `by_primary_name`) so duplicate coverage pairs are built in **O(E)** time! Warm top active destinations asynchronously after startup.

---

### P2 — Millions-Scale Architecture Ceilings (TBO Finale Judging Focus)

#### `P2-1` — Single-Node SQLite WAL Ceiling & Unbounded `_SNAPSHOT_CACHE` RAM Growth
- **Where:** [prism_catalogue.py](file:///Users/apple/Desktop/TBO/backend/app/repositories/prism_catalogue.py#L119), [prism_catalogue.py](file:///Users/apple/Desktop/TBO/backend/app/repositories/prism_catalogue.py#L2938-L3150), [db.py](file:///Users/apple/Desktop/TBO/backend/app/db.py)
- **Fault / Ceiling:**
  - `_SNAPSHOT_CACHE` is an **unbounded Python `dict`** with zero LRU max-entries or memory cap. In a global TBO catalogue (10,000+ cities), caching every queried destination snapshot in RAM causes guaranteed OOM.
  - `load_persisted_snapshot()` loads **every active hotel offer, every experience offer, and every dated quote** for a destination into Python dicts before optimization (`_attach_dated_quotes` then copies every dict on every uncached date query). At TBO scale (5,338 live Dubai hotels × 10–30 room offers = `50,000–150,000` offers in one city), hydrating all offers into Python per request fails completely.
  - SQLite `BEGIN IMMEDIATE` allows only **one concurrent writer globally**, capping sustained multi-supplier ingestion throughput.
- **Future Fix:**
  - Short-term: Convert `_SNAPSHOT_CACHE` to a bounded `OrderedDict` LRU (`max_destinations=16`) and push hard pre-filters (`budget`, `min_quality`, `refundable`, `wheelchair`, `available`, `date_window`) into indexed SQL `WHERE` clauses before Python hydration.
  - Production TBO scale: Partition by `destination_id` / geo-shard on **PostgreSQL + PostGIS** (read replicas + partitioned quote tables) + **Redis** shared snapshot/reopt cache + **Kafka/SQS** ingestion workers.

#### `P2-2` — Dense Blocking Cell O(B²) Explosion in Entity Matching
- **Where:** [matching.py](file:///Users/apple/Desktop/TBO/backend/app/prism/matching.py#L1527-L1557)
- **Fault / Ceiling:** `generate_hotel_candidate_pairs()` and `generate_experience_candidate_pairs()` emit every pair `(oid, other)` inside every blocking bucket with **no bucket-size cap / IDF stop-word pruning**.
- **Impact at TBO Scale:** In Dubai's real `5,338` TBO hotels, frequent tokens (`"marina"`, `"jumeirah"`, `"creek"`, `"al"`, `"barsha"`) or dense `~1.1 km` geo cells in Downtown Dubai / Deira easily contain `300–800` hotels → `45,000–320,000` pairwise comparisons **per single bucket**. Likewise, `("exp_anchor", "dubai", "burj khalifa")` puts `150` Burj variants into 1 bucket (`11,175` pairs); at `1,500` variants across 70 suppliers, that is **`1,124,250` pairs**!
- **Future Fix:**
  1. Add **bucket-size caps** (e.g., skip generic token buckets with `len(bucket) > 150` unless corroborated by geo cell, or intersect geo+token composite keys `("geo_tok", dest, gkey, tok)`).
  2. For experiences, partition directly by `(canonical_attraction, variant_signature)` in **O(N)** hash grouping (already computed by `sightseeing_parser.py`!) instead of O(B²) pairwise comparisons inside the same landmark!
  3. At millions scale, add **MinHash LSH / HNSW embedding ANN** (top-K nearest neighbors, K=20) so candidate generation is strictly **O(N log N)**.

#### `P2-3` — Global Full-Table Scans During Incremental Ingestion & Operator Mutations
- **Where:** [prism_catalogue.py](file:///Users/apple/Desktop/TBO/backend/app/repositories/prism_catalogue.py#L476-L490), [prism_catalogue.py](file:///Users/apple/Desktop/TBO/backend/app/repositories/prism_catalogue.py#L540-L544), [prism_catalogue.py](file:///Users/apple/Desktop/TBO/backend/app/repositories/prism_catalogue.py#L611-L614), [prism_operator.py](file:///Users/apple/Desktop/TBO/backend/app/services/prism_operator.py#L191-L193)
- **Faults:**
  - `_recluster_hotels_impl()` executes `SELECT canonical_id FROM prism_canonical_properties` (**every property across all destinations!**) and loads ALL locked `prism_supplier_links` and ALL human-separate decisions globally on every incremental ingestion.
  - `_find_itineraries_requiring_revalidation()` scans **every row in `prism_itineraries`** and parses `selection_json` in Python on every operator merge/split/relink — completely ignoring the indexed `prism_itinerary_items(offer_id)` table that is already populated!
- **Future Fix:** Scope `all_existing`, `locked_rows`, and `forbidden_pairs` strictly by `destination` / `candidate_ids` (`WHERE canonical_id IN (...)` or `WHERE destination_id = ?`); query `prism_itinerary_items WHERE offer_id IN (...)` via index instead of scanning `prism_itineraries`.

#### `P2-4` — Entity Matching Recall Ceiling (~86.8% Hotel / ~90.0% Room), No Selective LLM Tier-2, & Curated Landmark List Fragility
- **Where:** [matching.py](file:///Users/apple/Desktop/TBO/backend/app/prism/matching.py), [sightseeing_parser.py](file:///Users/apple/Desktop/TBO/backend/app/prism/sightseeing_parser.py#L29-L66)
- **Faults:**
  - Deterministic rules maintain ~99–100% precision (zero false merges), but leave **~13–18% `uncertain` gray-zone pairs** (transliterations, missing addresses, branded renames, unusual room jargon) routed to the manual operator queue with **no automated Tier-2 selective LLM adjudicator** and **no LLM token-spend / cost-per-1,000-offers telemetry** (an explicit TBO finale engineering metric).
  - `_LANDMARK_PATTERNS` and `_COMBO_PATTERNS` in `sightseeing_parser.py` cover 23 curated landmarks (Dubai, Bali, Kyoto, Jaipur, Bangkok, Swiss Alps). Unseen global cities (Paris, London, Rome, Istanbul) fall back to generic token stripping, which is weaker on alias equivalences like `"Louvre"` vs `"Musée du Louvre"`.
- **Future Fix:** Add an optional **Tier-2 Selective LLM Adjudicator** invoked strictly on the gray-zone `uncertain` band (`0.45 <= score < 0.85`), caching `(left_identity_hash, right_identity_hash) → decision` permanently in SQLite with strict token/USD budget accounting, and load landmark synonyms from a data-driven multilingual gazetteer table (Wikidata/OSM POI dump) instead of hardcoded Python regexes.

#### `P2-5` — Process-Local Caches & Rate Limiters Break Under Multi-Worker / Horizontal Scaling
- **Where:** [reoptimization.py](file:///Users/apple/Desktop/TBO/backend/app/prism/reoptimization.py#L224), [prism_catalogue.py](file:///Users/apple/Desktop/TBO/backend/app/repositories/prism_catalogue.py#L119), [prism_connectivity.py](file:///Users/apple/Desktop/TBO/backend/app/services/prism_connectivity.py#L146-L247)
- **Fault:** `REOPT_CACHE`, `_SNAPSHOT_CACHE`, `_FIXTURE_SYNC_CACHE`, and in-memory `TokenBucketRateLimiter` / `CircuitBreaker` live in Python process globals. Running `uvicorn --workers 4` or multiple containers causes cache inconsistency, stale invalidations across workers (only the worker that handled `/ingest` clears its `_SNAPSHOT_CACHE`!), and `4×` rate-limit overshoot.
- **Future Fix:** Move `REOPT_CACHE`, rate limiters, circuit breakers, and revision pub/sub invalidation to **Redis** (`redis-py` with Lua atomic token bucket & destination revision keys).

#### `P2-6` — Synchronous Blocking HTTP (`urllib.request`) & Heavy Sync Work on Request Threads
- **Where:** [prism_connectivity.py](file:///Users/apple/Desktop/TBO/backend/app/services/prism_connectivity.py#L1140-L1240), [prism.py](file:///Users/apple/Desktop/TBO/backend/app/routes/prism.py#L529-L558)
- **Fault:** Live TBO HTTP calls (`3.1–5.7 s` per `/Search`) use blocking `urllib.request.urlopen()` inside synchronous FastAPI endpoints, holding a worker thread for the entire upstream round-trip. Likewise, `/api/prism/ingest` and `/api/prism/bulk-import` execute full ingestion synchronously inside HTTP request handlers rather than returning `202 Accepted` + job polling.
- **Future Fix:** Use `httpx.AsyncClient` with connection pooling + bounded concurrency (`asyncio.Semaphore`) for multi-supplier fan-out, and move large bulk imports / Tier-2 clustering to a dedicated background worker queue (Celery/ARQ/dramatiq/Temporal).

#### `P2-7` — 12 Dead / Write-Only Tables & 100% Quote Table Duplication Inflating SQLite to `111 MB`
- **Where:** [schema_sql.py](file:///Users/apple/Desktop/TBO/backend/app/prism/schema_sql.py), [prism_intelligence.py](file:///Users/apple/Desktop/TBO/backend/app/repositories/prism_intelligence.py#L2168-L2275), [prism_relational_sync.py](file:///Users/apple/Desktop/TBO/backend/app/repositories/prism_relational_sync.py#L1184-L1440)
- **Verified Codebase Audit (all 70 `prism_*` tables):**
  - **4 Completely Dead Tables (0 writes, 0 reads anywhere):** `prism_change_requests`, `prism_impact_previews`, `prism_impact_deltas`, `prism_itinerary_alternatives`.
  - **8 Write-Only Tables (actively written, 0 `SELECT` queries anywhere in `backend/app/`):**
    1. `prism_experience_departures` (**20,880 rows** in `app.db` — never read)
    2. `prism_exchange_rates` (hardcoded `CURRENCY_SPECS` used instead)
    3. `prism_supplier_reliability_snapshots` (Trust Radar recomputes from `prism_supplier_operational_events`)
    4. `prism_search_requests` (written via `BackgroundTasks` on **every** `/discover`, never queried!)
    5. `prism_optimization_runs` (written via `BackgroundTasks` on **every** `/discover` and `/what-if`, never queried!)
    6. `prism_itinerary_days`, 7. `prism_itinerary_items`, 8. `prism_itinerary_transport_legs` (written on save, never read — `get_itinerary()` reads JSON blob and `prism_operator.py` scans `prism_itineraries` JSON instead of `prism_itinerary_items`!)
  - **2× Quote Duplication:** `prism_hotel_rate_quotes` (`70,740` rows) and `prism_hotel_rate_quotes_current` (`70,740` rows) store identical snapshots side by side, doubling DB size (`111 MB`) and write amplification.
- **Future Fix:** Either wire the tables that have genuine value (`prism_exchange_rates` for live FX, `prism_itinerary_items` for indexed operator revalidation, `prism_optimization_runs` for an Observability Dashboard) or drop truly dead tables; replace duplicate `prism_hotel_rate_quotes_current` with a single table + partial index `WHERE is_current = 1`.

---

### P3 — Security, Production Hardening, UX & Maintainability Debt

#### `P3-1` — Authentication, Reverse-Proxy Loopback Bypass & Unprotected Read Endpoints
- **Where:** [prism_operator.py](file:///Users/apple/Desktop/TBO/backend/app/services/prism_operator.py#L75-L157), [prism.py](file:///Users/apple/Desktop/TBO/backend/app/routes/prism.py#L632-L750), [prism.py](file:///Users/apple/Desktop/TBO/backend/app/routes/prism.py#L1069-L1140), [prismApi.js](file:///Users/apple/Desktop/TBO/frontend/src/services/prismApi.js#L62-L65)
- **Faults:**
  1. `authorize_operator()` skips token authentication when `PRISM_OPERATOR_MODE=demo_local`, `PRISM_OPERATOR_TOKEN` is unset, and `client_host` is loopback (`127.0.0.1`). Behind any local reverse proxy (Nginx/Caddy/Docker/ALB) where `request.client.host == "127.0.0.1"`, **any remote attacker** can spoof `X-PRISM-Operator-Role: inventory_operator`!
  2. Read endpoints exposing internal operational data (`/api/prism/operator/overview`, `/api/prism/match-review`, `/api/prism/quarantine`, `/api/prism/connectors`, `/api/prism/connectors/{id}/replay-cache`, `/api/prism/catalogue/ingestion-runs`) and user data (`/api/prism/itineraries`, `/api/prism/traveler-profiles`) have **zero authentication and zero user/tenant scoping**.
  3. `DEMO_OPERATOR_HEADERS` (`X-PRISM-Operator-Role: inventory_operator`) are hardcoded in the production JS bundle ([prismApi.js](file:///Users/apple/Desktop/TBO/frontend/src/services/prismApi.js#L62-L65)).
- **Future Fix:** Enforce JWT/OIDC session middleware with real user `tenant_id` / `user_id` ownership on itineraries & Travel DNA profiles, protect all operator read & write routes behind RBAC, check `X-Forwarded-For` / require explicit `PRISM_OPERATOR_TOKEN` outside `ENV=local_dev`, and remove hardcoded operator headers from production builds.

#### `P3-2` — Zero CORS Configuration, Zero HTTP Rate Limiting, & Zero Request Size Limits
- **Where:** [main.py](file:///Users/apple/Desktop/TBO/backend/app/main.py#L50-L72), [prism.py](file:///Users/apple/Desktop/TBO/backend/app/routes/prism.py#L529-L558)
- **Fault:** `FastAPI` has no `CORSMiddleware` (breaks any split frontend/API deployment without reverse proxy), no per-IP/user rate limiter on CPU-heavy endpoints (`/api/prism/discover`, `/api/prism/ripple`, `/api/prism/what-if`, `/api/package-options`), and no max body size limit on `/api/prism/ingest` (an attacker can POST a 500 MB JSON body and OOM the server).
- **Future Fix:** Add explicit allowlisted `CORSMiddleware`, reverse-proxy/ASGI body-size guard (e.g., 10 MB cap), and token-bucket API rate limiting per client IP/key.

#### `P3-3` — Ripple Effect UX Discoverability & Information Architecture
- **Where:** [PrismDemo.jsx](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/PrismDemo.jsx), [PrismPlan.jsx](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/PrismPlan.jsx#L403-L419), [PrismDrawer.jsx](file:///Users/apple/Desktop/TBO/frontend/src/features/prism/PrismDrawer.jsx#L139-L168)
- **Fault:** Ripple Effect is one of PRISM's strongest interactive features, yet it is invisible on the main trip view (0 mentions), takes 3 clicks to trigger, and hides its structured delta table + schedule diff inside a collapsed `<details>` tag.
- **Future Fix:** Label swap triggers clearly (e.g., `"Swap & preview ripple"` on hotel/experience cards), auto-expand the compact before/after delta bar + schedule-shift callouts inside `Ripple Preview`, and keep an expandable `"Last ripple impact"` chip visible after applying a change (instead of vanishing after `2.2 s`).

#### `P3-4` — Oversized Monolith Modules & Unmigrated Local `backend/app.db` (V7 vs V8)
- **Where:** `prism_catalogue.py` (**3,992 lines**), `planning.py` (**2,472 lines**), `prism_operator.py` (**2,147 lines**), `matching.py` (**2,084 lines**), `prism_connectivity.py` (**1,889 lines**), `prism_intelligence.py` (**2,280+ lines**), `prismState.js` (**1,296 lines**), `routes/prism.py` (**1,297 lines**).
- **Fault:** Core backend modules exceed 2,000–4,000 lines each, mixing SQL repositories, caching, clustering orchestration, and serialization in single files. Also, the committed local `backend/app.db` (`111 MB`) is still at Schema V7 (will auto-migrate to V8 on first server start).
- **Future Fix:** Split `prism_catalogue.py` into `prism_ingest_repo.py`, `prism_snapshot_repo.py`, `prism_recluster_repo.py`, and `prism_itinerary_repo.py`; split `planning.py` into `scheduler_dp.py`, `branch_and_bound.py`, `scorer.py`, `ripple_engine.py`, and `hydration.py`; split `routes/prism.py` into sub-routers (`discovery`, `operator`, `connectors`, `itineraries`, `travel_dna`).

#### `P3-5` — Heavy Frontend Asset Footprint (`~1.5 MB` Uncompressed JS/CSS)
- **Where:** `frontend/dist/assets/`
- **Measured Chunk Sizes:** `three-vendor` (`504 KB`), `ExplorerAtlas` (`294 KB`), `react-vendor` (`138 KB`), `PackagePanel` (`102 KB`), `PrismDemo` (`97 KB`), `SceneCanvas` (`82 KB`), `RequestForm` (`59 KB`), `index.js` (`47 KB`), `index.css` (`47 KB`).
- **Future Fix:** Fix `P1-9` first (instantly saves `586 KB` on PRISM); tree-shake Three.js imports (`three/src/...` or lightweight WebGL/CSS hero); lazy-load `TravelDnaPanel` & `PrismVoiceFill` out of `PrismDemo.js`.

#### `P3-6` — Transport Physics Simplifications & Dual-Engine Split (Wanderline vs PRISM)
- **Where:** [planning.py](file:///Users/apple/Desktop/TBO/backend/app/prism/planning.py#L58), [main.py](file:///Users/apple/Desktop/TBO/backend/app/main.py)
- **Fault:**
  - PRISM local transit falls back to global constants (`ROAD_UPLIFT = 1.25`, `ROAD_KMH = 30`, `INR_PER_KM = 26`) regardless of city (Tokyo metro vs Bangkok rush hour vs Dubai taxi).
  - PRISM handles single-destination ground packages (`3–7 days`, `1–4 adults` in UI form) while Wanderline handles multi-city flights+hotels+transfers (`3–10 nights`, static JSON) as two disconnected subsystems with separate schemas, UIs, and catalogs.
- **Future Fix:** Add per-destination speed/fare/transit profiles (or OSRM/Google Routes matrix cache) and unify flights + multi-supplier hotels + sightseeing under one multi-city PRISM orchestration graph.

---

## 5. Prioritized Fix Roadmap (Highest ROI First)

| Phase | Items | Effort | Expected Impact |
|---|---|---:|---|
| **Phase 1 — Quick Wins (Immediate Pre-Demo / Finale Polish)** | `P1-1` (lazy Ripple + cache), `P1-2` (remove inner DP `prism_span`), `P0-1` (pass `travel_dna` to X-Ray), `P0-2` (DNA weights in `compact_groups`), `P0-4` (skip replay re-ingest & stop duplicate quarantine), `P1-7` (strip `dated_quotes` + duplicate `recommended`), `P1-9` (don't load Three.js on PRISM), `P3-3` (surface Ripple UI) | 1–2 days | Ripple **`915 ms → <25 ms`** (35× faster); PRISM payload **`270 KB → ~55 KB`**; PRISM initial JS **`-586 KB`**; 0 Travel DNA X-Ray mismatches; 0 duplicate quarantine rows |
| **Phase 2 — Algorithm & Live TBO Polish** | `P1-3` (pruned DP + backpointers), `P1-4` (Pareto Skyline prefilter), `P1-5` (true lazy min-heap), `P1-6` (fast What-If relaxations), `P1-8` (Wanderline shared `_Search` + LRU cache), `P1-10` (O(E) duplicate index), `P0-3` (backend fees in Ripple), `P0-5` (live FX table), `P0-6` (TBO search params UI + Air/Sightseeing) | 3–5 days | Complex 7d PRISM **`222 ms → <40 ms`**; Complex 10n Wanderline **`1.72 s → <250 ms`**; true global Pareto optimality; full live TBO demo flow |
| **Phase 3 — Millions-Scale Production Architecture** | `P2-1` (Postgres+PostGIS + bounded LRU / SQL prefilter), `P2-2` (capped blocking + O(N) sightseeing grouping + ANN), `P2-3` (scoped SQL lookups), `P2-4` (Tier-2 selective LLM + token telemetry + POI gazetteer), `P2-5` (Redis shared cache/rate-limits), `P2-6` (async `httpx` + worker queue), `P2-7` (drop/wire dead tables + deduplicate quotes), `P3-1`/`P3-2` (OIDC/JWT auth + CORS + rate limiting), `P3-4` (split monoliths) | 3–6 weeks | Scales cleanly to **1M–10M+ multi-supplier hotels & sightseeing offers** across multiple workers with full auth, observability, and cost telemetry |
