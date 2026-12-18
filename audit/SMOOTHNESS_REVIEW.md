# Extended reliability and interaction review

This follow-up reviewed the current implementation with three parallel lower-model reviewers and a primary integrator. Exclusive file ownership and interface boundaries were set before delegation in [the review plan](SMOOTHNESS_REVIEW_PLAN.md). The integrator inspected the reported changes, requested additional scene/static-mode and invalid-stay checks, repaired shared code, and ran the combined project. Existing worktree content was preserved.

## Changes verified

- **Opening and animation:** cancel deferred startup after early context loss; unwind partial initialization and runtime rendering failures; stop frames offscreen and in hidden tabs; resume without applying the paused time; refresh geometry and DPR correctly; respond to live reduced-motion settings; preserve a static usable fallback. Reduced mode renders a static hero without continuous frames. Ripple runs settle rather than replaying when motion preferences change. Delayed first frames settle expired counters immediately.
- **Navigation and requests:** opening a legacy saved package from PRISM selects the visible legacy view, and Back returns to PRISM. Searches, saves, edits, alternatives, delay checks and reloads ignore responses superseded by navigation. Search failures preserve applicable option history. Automatic form prefill follows a newly opened package until the traveler edits it. PRISM remounts do not replay old scroll/focus requests.
- **Controls and dialogs:** preview retry keeps focus in the drawer; flexible-date arrows/Page Up/Page Down preserve focus across months and Tab stays inside the modal; an in-progress date generation retains its submitted date and snapshot; mobile Atlas exposes its completed preview. The shared calendar rejects impossible restored dates, clamps stale selections into the allowed months, stays anchored through scrolling and receives keyboard focus on opening.
- **Bookmarks and reservations:** removing/renaming the current bookmark refreshes its itinerary control. Late confirmation and export feedback stay with the package or lookup that initiated them. Version conflicts offer a fresh review. Reservation confirmation checks the affected SQLite row count and rolls back its inserted reservation if the package write is ignored.
- **Backend consistency:** reject overflowing trip/relative dates through existing validation responses; safely validate missing transfer end, nonfinite prices, extreme/reversed stay dates and ASCII reservation references. Selected expensive/fastest options retain their actual price without acquiring a false cheapest claim. Minimum claims have persisted provenance. Catalog changes invalidate editable snapshots and unselected cached options. Option acceptance requires a boolean, cache insertion respects capacity, and large prices do not corrupt metric ranking. Overnight visits and next-day arrival display have targeted regressions.
- **Shared transport and PRISM numbers:** interrupted/malformed JSON and disconnected exports produce retryable application errors while preserving cancellation. Non-text error payloads do not become `[object Object]`. Supplier numeric values must survive the Python/JavaScript boundary exactly. Invalid huge room sizes no longer cause HTTP 500; unsafe amounts, all-in sums and multiplied trip totals remain unknown/infeasible instead of becoming rounded quotes.

Detailed reproductions, before/after evidence and scoped limitations are recorded in the [legacy frontend review](SMOOTHNESS_LEGACY_FRONTEND.md), [backend review](SMOOTHNESS_BACKEND.md), and [PRISM/motion review](SMOOTHNESS_PRISM_MOTION.md). Shared regressions are in `App.test.jsx`, `DateField.test.jsx`, `apiClient.test.js`, and `test_prism_followup.py`.

## Combined verification

| Check | Result | Evidence |
|---|---|---|
| Entire backend suite | **1,043 passed**, 115.99 s; one existing TestClient deprecation warning | [Backend log](followup-backend-final.log) |
| Entire frontend suite | **263 passed in 30 files**, 22.58 s | [Frontend log](followup-frontend-final.log) |
| Production build | **Passed**, 4.04 s; bundle warning remains | [Build log](followup-build.log) |
| Desktop/mobile browser flows | **Passed**: personalized discovery, scenarios, supplier grids, exact arithmetic, hotel/activity changes and reversions, locks, conflicts/alternatives, reset/refresh, injected transport failures and retries, original planner | [Browser log](followup-browser-final.log), [script](../scripts/prism_browser_smoke.mjs) |
| Normal-motion browser | **Passed**: forward/reverse intro, bounded Retina canvas pixels, scroll-safe calendar, actual backend ripple origin, exact final counters, selective highlights and cleanup | [Motion log](followup-motion-final.log), [script](../scripts/prism_motion_smoke.mjs) |
| Additional integrated interactions | **Passed**, including the final visible-calendar keyboard-focus assertion | [Interaction log](followup-interactions.log), [script](../scripts/prism_followup_smoke.mjs) |
| Whitespace/error markers | `git diff --check` passed | Local verification |

The additional browser script covers package navigation and Back, keyboard modal containment, 320×568 and 844×390 layouts/calendar bounds, rapid scroll reversals, a dispatched graphics-context-loss event, real saved-trip creation/removal, reopening the saved package from PRISM, simulated confirmation, reference lookup, exact JSON export and booked refresh. Browser runs use Chromium and the actual FastAPI server; deliberate network failures are injected by the test harness. All database writes use a separate disposable database on test ports 8118/5283.

The baseline was 1,014 backend and 218 frontend tests. This follow-up adds **74 regression cases** in total. Intermediate integration runs encountered reviewer regressions while their fixes were in progress; the final complete suite results above supersede those snapshots. A nested locator defect in the new browser harness was corrected without weakening application assertions. The real-browser calendar-focus assertion also caught a timing defect missed by jsdom: focus initially ran while the positioned portal was still hidden. Focus now waits for visible placement and runs once per opening; the final browser run passed.

## Remaining limits

- A successful test suite does not establish the absence of every possible defect. Physical devices, Safari, Firefox, assistive-technology use and real GPU-driver failures were not verified. The context-loss browser check dispatches the lifecycle event; renderer failures are also covered with mocks.
- The main production JS chunk is **945.39 kB / 267.06 kB gzip**, above Vite's warning threshold. No throughput or universal frame-rate guarantee is claimed. Larger synthetic overnight scheduling catalogs remain unbenchmarked.
- Existing sample-data, planner-cap, persistence and local-demo boundaries remain in [known limitations](KNOWN_LIMITATIONS.md). No live supplier reservation or payment takes place. This review does not establish dependency vulnerability clearance; the earlier external advisory scan remains unexecuted.
- The original `backend/app.db` SHA-256 remained `507f1562b7628a19417bef01e773f71dd9b7f6a526f8eaf0c1d43ef8711e8d43`; test writes did not alter it.

Reproduce the local integration with `HOLIDAY_DB_PATH=/private/tmp/prism-review.db BACKEND_PORT=8118 FRONTEND_PORT=5283 ./start.sh`. Set `PRISM_URL=http://127.0.0.1:5283` and `PLAYWRIGHT_MODULE` to an installed Playwright module when running the browser scripts. Run backend tests with `PYTHONPATH=backend .venv/bin/python -m pytest backend/tests -q`; run frontend tests/build with `npm --prefix frontend test -- --maxWorkers=2 --minWorkers=1` and `npm --prefix frontend run build`.
