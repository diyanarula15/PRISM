# PRISM implementation and verification

This describes the initial implementation. The subsequent [independent audit](../audit/IMPLEMENTATION_AUDIT.md) and [executed test record](../audit/TEST_RESULTS.md) document additional hardening, corrected optimizer scope, measured limits and newer test results.

## Existing application audit

The repository is the existing Build My Holiday/Wanderline application, not a new project. React 18/Vite 5 mounts `App.jsx`; `Hud` supplies preference, navigation and package slots around the existing Three.js scene. There is no router dependency: the existing application uses URL query state and a custom observable booking store. Shared `features.css`, theme tokens, Bricolage Grotesque/Inter typography, ink/canvas/orange palette, buttons, cards, fields, timeline and attraction-detail drawer styles define the UI.

The original `RequestForm`, natural-language parser, `PackageOptions`, `PackagePanel`, `DayTimeline`, `HotelDetails`, `AttractionDetails`, `ChangeDrawer`, `ExplorerAtlas`, saved trips and reservation flow remain in place. HTTP goes through `services/apiClient.js` and the Vite `/api` proxy. FastAPI owns the catalog, rules, planning and SQLite persistence.

The existing optimizer really implements best-first branch-and-bound (`engine/build.py`), safe bounds, constraints, an exact attraction-assignment scheduler, independent validation and separate objective searches (`engine/options.py`). PRISM preserves those modules and existing endpoints. The supplied catalog is not a live multi-supplier API. Bali's additional normalized supplier rates therefore live in a separate sample fixture.

## Reuse map and scope

- Personalized discovery uses the existing Hud search slot, planner/field/button classes and shared API client.
- Supplier X-Ray extends the same result-card and detail-drawer visual patterns using normalized multi-supplier fixture data.
- Ripple uses the same package slot, price summaries and day timeline patterns. Before/after values come from the backend, and invalid changes remain previews.
- Existing navigation remains available, with an explicit PRISM demo entry and return to the original planner.

PRISM is a stateless, opt-in **ground-holiday sample mode** at `/?demo=prism`. It does not claim to book suppliers or include flights. The new small-data optimizer evaluates sample ground-travel choices; it does not replace or claim incremental integration with the original flight/package optimizer. This boundary prevents sample supplier data from changing production catalog behavior or legacy confirmed reservations.

## Parallel implementation

The schema and API contract define how inventory, matching, planning and the frontend fit together. Unit tests isolate dependencies and integration checks exercise the combined implementation.

## Run and reset

Dependencies are already present in this workspace. On a fresh checkout run `./setup.sh` first. Start both services from the repository root with `./start.sh`, or use separate terminals:

```bash
# Terminal 1, repository root
.venv/bin/uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

```bash
# Terminal 2, repository root
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://localhost:5173/?demo=prism`. The **PRISM demo** navigation action also enters sample mode from the original planner. **Original planner** returns to the existing full-package experience. No environment variable, API key, migration or supplier connection is required.

**Reset demo** fetches `GET /api/prism/demo`, restoring the default preferences and deterministic selection. PRISM state is browser-memory only and does not overwrite saved packages or reservations. Refreshing the demo also restores the baseline. Supplier sample rates remain fixed across selectable demo dates; dates determine the displayed itinerary, not live repricing.

## HTTP surface and models

The stateless endpoints are `GET /api/prism/demo`, `POST /api/prism/discover` and `POST /api/prism/ripple`. Invalid request schemas, dates and unknown selections return HTTP 422 with a user-facing `message`. These endpoints do not write to SQLite.

Normalized hotel offers retain supplier property IDs, room attributes, booking terms and separate base/tax/mandatory-fee values. Property grouping and room grouping are separate; different rate plans remain individually selectable. Experience offers retain structured attraction identity, inclusions, time windows and duration. Both types keep availability, reliability and verification metadata; unknown information stays null and is shown as **Not provided**.

The shared schema and full response contract are in [PRISM_CONTRACT.md](PRISM_CONTRACT.md). No database migration or AI dependency was added.

## Reproduce verification

```bash
PYTHONPATH=backend .venv/bin/python -m pytest backend/tests -q
cd frontend
npm test
npm run build
```

With the backend running, from the repository root:

```bash
.venv/bin/python scripts/prism_smoke.py
```

The HTTP smoke check exercises actual fixture-backed search, multiple hotel previews, an experience preview, arithmetic agreement and fresh reset. It does not mock the network or supplier calculation modules.

Optional browser verification uses an existing Playwright installation (no production dependency was added):

```bash
PRISM_URL=http://127.0.0.1:5173 node scripts/prism_browser_smoke.mjs
```

If Playwright lives outside this checkout, set `PLAYWRIGHT_MODULE` to its importable module path. `PRISM_SCREENSHOT_DIR` optionally saves laptop/mobile screenshots in an existing directory.

## Algorithms and limitations

Hotel matching normalizes Unicode/text/addresses, blocks candidates by names/aliases, supplier IDs and numbered streets, and corroborates exact or conservative fuzzy names with address and geographic evidence. Known conflicting property IDs/streets/locations refuse merging. Groups require compatible evidence with every member to prevent alias-chain false positives. Room groups check category, bed, occupancy and known size; inclusions, refundability and payment stay attached to individual offers.

Experience matching compares attraction and geography separately from duration, access, transfers, guide, meals, equipment and admission coverage. Incomplete structured inclusion data cannot establish exact equivalence. Duplicate-admission checks additionally use known catalog identity and coverage even when offer comparability is uncertain.

Prices are integer INR. Normalization computes base + taxes + mandatory fees; incomplete/invalid totals are ineligible. Missing coordinates, windows, occupancy or quality prevent silently assuming feasibility. Supplier reliability values are illustrative fixture data.

The small-data planner enumerates supplier combinations and schedules outings using finite day-assignment states and daily ordering. It checks availability, minimum quality, rooms needed for the adults, total budget, opening windows, return-to-hotel timing, duplicate admission and daily pace limits. Search stops at 12,000 evaluated candidates and reports the cap. It prioritizes the pace-derived outing count, falling back to fewer outings when necessary; Budget Optimized means lowest cost at the selected outing count, not an empty cheapest trip.

Package fit uses interest coverage (30), quality (20), remaining-budget suitability (15), pace/convenience (15), cancellation flexibility (10) and sample reliability (10). Missing soft-factor data gets no positive evidence points. Offer rankings use separate explicit price/quality/cancellation/reliability/interest weights. Distinct package profiles require a different hotel property or activity inclusions; the additional objective cards explain their diversity constraint. No learned or LLM-generated score is used.

Travel is estimated as Haversine distance × 1.25 road uplift, 30 km/h, ₹26/km for the group. Each outing returns through the hotel. Included transfers remove the separate ride charge but retain driving time. Matching-property rates use one consistent usable pin, avoiding transport changes from supplier pin jitter. Sample hotel pins approximate their named Bali areas and are separate from the original catalog pins.

Outings run 08:00–20:00. Relaxed/balanced/active allow respectively 1/2/3 outings and 360/480/600 activity-and-driving minutes daily. This is a ground itinerary: actual flights, check-in/out timing, supplier-date availability and live traffic are not modeled. The original full flight/constraint optimizer is preserved, but PRISM's supplier offers are not bridged into its persistent package/reservation model.

Ripple fully recalculates the proposed selection, including prices, transport, travel, schedule, fit and delta explanations. It first checks the current day placement so a conflict is visible. A feasible change returns the canonical schedule used by the next calculation, with moved days explained. Infeasible changes stay previews and alternatives undergo fresh constraint checks. Locks preserve offer identities, not particular activity dates/times. PRISM does not claim incremental optimization or live repricing.

## Feature status

| Feature | Status |
| --- | --- |
| Personalized Bali discovery and explainable ranking | Functional with sample data |
| Hotel/room/experience consolidation and Supplier X-Ray | Functional with sample data |
| Hotel/experience ripple, locks, conflicts and alternatives | Functional with sample data |
| Distinct Budget/Balanced/Experience First packages | Functional with sample data |
| Existing full-package planner and reservations | Existing functional flow preserved |
| Live supplier ingestion or real booking | Not implemented / future scope |
| New ground supplier offers in existing flight/package optimizer | Not implemented / documented boundary |
| Incremental optimization, learned ranking, weather replanning | Not implemented / future scope |

## Files changed

| File | Purpose |
| --- | --- |
| `backend/app/prism/__init__.py` | Isolated PRISM module boundary |
| `backend/app/prism/schemas.py` | Shared validated preferences, selections and ripple request |
| `backend/app/prism/inventory.py` | Separate fixture ingestion and all-in price normalization |
| `backend/app/prism/matching.py` | Property, room and experience matching with evidence |
| `backend/app/prism/planning.py` | Preference ranking, scheduling, feasibility, distinct alternatives and ripple calculations |
| `data/prism/bali.json` | Reproducible sample supplier rates and edge cases; existing catalog references where applicable |
| `backend/app/routes/prism.py` | Stateless discovery/reset/ripple HTTP endpoints and useful validation errors |
| `backend/app/main.py` | Register the additional router |
| `backend/tests/test_prism_matching.py` | Matching, unknown fields and price-normalization regressions |
| `backend/tests/test_prism_planning.py` | Injected-fixture scheduling, scoring, costs, locks and duplicate-admission regressions |
| `backend/tests/test_prism_api.py` | Real fixture-to-HTTP integration and original endpoint availability |
| `frontend/src/features/prism/PrismDemo.jsx` | Search/result components mounted into existing Hud slots |
| `frontend/src/features/prism/prismState.js` | Search, preview, apply, locks, reset and request cancellation |
| `frontend/src/features/prism/PrismPlan.jsx` | Existing-style plan cards, cost summary, stay and day timeline |
| `frontend/src/features/prism/PrismSupplier.jsx` | Group directory, room tabs and supplier comparison tables |
| `frontend/src/features/prism/PrismDrawer.jsx` | Accessible X-Ray/ripple drawer, before/after and alternatives |
| `frontend/src/features/prism/prismFormat.js` | Shared money/time/null handling for the demo |
| `frontend/src/features/prism/Prism.css` | Small extensions using the existing design tokens and classes |
| `frontend/src/features/prism/PrismDemo.test.jsx` | Search, rate selection, reset, locks, focus, errors and invalid-change journeys |
| `frontend/src/App.jsx` | Opt-in sample journey in the existing shell |
| `frontend/src/features/NavActions.jsx` | Place the mode navigation link inside the existing action layout |
| `frontend/src/hud/NavBar.jsx` | Minimal centralized PRISM wordmark update |
| `frontend/index.html` | PRISM title and description |
| `scripts/prism_smoke.py` | Actual HTTP search/change/reset smoke check |
| `scripts/prism_browser_smoke.mjs` | Optional real-browser laptop/mobile and legacy-flow check |
| `docs/PRISM_CONTRACT.md` | Locked interfaces and ownership established before delegation |
| `docs/PRISM_IMPLEMENTATION.md` | Audit, implementation, commands, status and verification |
| `DEMO_WALKTHROUGH.md` | Exact click sequence and sample-data caveat for a three-minute video |
| `README.md` | Demo entry point and links |

Pre-existing `.DS_Store` changes and the supplied presentation file were left alone.

## Verification evidence

- Final full backend suite: **969 passed**, one existing Starlette/httpx TestClient deprecation warning, 90.80 seconds.
- Final full frontend suite: **182 passed** across 20 files, including four PRISM journey tests.
- Production build: **passed** (137 modules). Vite reports a main-chunk size warning (approximately 923 kB minified / 260 kB gzip); there is no build error.
- Live HTTP smoke check: **passed**, including all nine priced alternative hotel offers, experience replacement, delta arithmetic and reset.
- Actual Chromium browser walkthrough: **passed** with no console/application errors. It submitted personalized Bali search, compared hotel rates, restored drawer focus, applied a hotel ripple, enforced locks, reset the baseline, distinguished the Uluwatu bundle, blocked an infeasible addition, checked 1366×768 and 390×844 overflow, then navigated to the original planner and submitted a real natural-language Japan package search.
- Independent lower-model review probed ten preference sets and 192 ripple cases. Two issues were returned for correction: supplier pin jitter affecting same-property transport, and uncertain inclusion data allowing duplicate attraction selection. Both have dedicated passing regression tests.

Browser verification uses actual local frontend/API servers and the installed Chromium/Playwright runtime; no API responses are mocked in that check. The test server ports used during implementation were 5183 (frontend) and 8018 (backend), with `BACKEND_PORT=8018` for the Vite proxy. Normal startup defaults remain 5173/8000.
