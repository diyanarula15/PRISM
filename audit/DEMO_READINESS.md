# PRISM demo readiness

**Demo ready with limitations.** The Bali workflow uses real backend calculations over a deterministic sample inventory. Its changes apply to the current browser session and reset on refresh. Supplier bookings and date-specific live prices are outside this workflow.

## Launch from a clean state

Run from the repository root. Run `./setup.sh` first on a fresh checkout. The temporary SQLite path is for the original planner startup and keeps the audit isolated from existing trips. PRISM reads the sample offers directly from `data/prism/bali.json` when the backend receives a request.

```sh
PRISM_AUDIT_DIR="$(mktemp -d /private/tmp/prism-demo.XXXXXX)"
HOLIDAY_DB_PATH="$PRISM_AUDIT_DIR/demo.db" BACKEND_PORT=8018 FRONTEND_PORT=5183 ./start.sh
```

Open [the PRISM demo on port 5183](http://127.0.0.1:5183/?demo=prism). The browser uses Vite's same-origin `/api` proxy to FastAPI on port 8018. The existing application also starts on ports 8000 and 5173 when those overrides are omitted. Use a 1366 × 768 laptop viewport for recording and **Skip to planner** or **Edit trip** to reach the form.

## Recording walkthrough

1. Start with **Reset demo**. The default 10–13 April 2027, two-adult Balanced itinerary displays ₹18,809. Show the sample ground trip label and explain that the quotes and transport estimates are illustrative.
2. Click **Edit trip**, select **14 April 2027**, set the budget to ₹55,000, deselect **Relaxation** and select **Adventure**. Keep two adults, four days, Balanced pace, Nature, Culture and flexible cancellation. Click **Find Bali holidays**. Select **Budget Optimized**, **Experience First**, and then **Balanced**. Open **Why this plan fits** to show the computed score and weighting.
3. Open **Compare hotel offers** on Ubud Teak Boutique Hotel. In **Deluxe Garden King**, compare Hotel Direct's ₹3,600 base plus ₹540 tax with Orbit Sample's ₹3,100 base plus ₹465 tax and ₹990 mandatory fees. The respective ₹4,140 and ₹4,555 totals are per room per night. Point out the cancellation and payment rows, the incomplete Orbit rate, and the separate Twin and Suite room groups.
4. Open **Browse experiences**, then **Uluwatu Temple**. Compare basic admission with **Uluwatu Sunset, Kecak & Dinner**, including the guide, access, transfers, duration, meal and cancellation. Close the drawer.
5. Lock **Ubud Royal Palace Courtyard**. Open **Browse hotels** → **Fern Garden Lodge**, then preview the **Maple Sample** Superior Queen rate at ₹3,090 per room/night. Open the before-and-after explanations and schedule, then apply. The itinerary shows **Fern Lodge Ubud**.
6. Find **Monkey Forest Entry** in the day-by-day plan and click its **Change experience**. Preview **Monkey Forest Guided Walk**, then apply. This removes the original entry and selects the guided product. The hotel and locked palace visit stay selected.
7. Use the same comparison actions to switch the experience back to **Monkey Forest Entry** and the hotel back to the **Hotel Direct** Deluxe Garden King. Show the restored Balanced totals.
8. From **Browse experiences** → **Uluwatu Temple**, preview adding **Uluwatu Sunset, Kecak & Dinner**. The requested plan misses the sample 20:00 return limit. **Apply change** is disabled. Show a feasible alternative and use **Apply plan** to apply it while retaining the locked palace visit.
9. Refresh. The default dates, ₹65,000 budget and baseline plan return, and locks clear. **Reset demo** fetches the same baseline. Close the recording on the three feasible scenario cards.

## Expected personalized plan and changes

These values apply to the specific preferences and offers above. All amounts are whole INR. The experience transfer is included in the supplier price, so it changes the separate transport estimate while driving time remains in the schedule.

| Step | Accommodation | Experiences | Ground transport | Total | Driving | Fit |
|---|---:|---:|---:|---:|---:|---:|
| Personalized Balanced | ₹12,420 | ₹9,110 | ₹1,400 | ₹22,930 | 164 min | 88.25 |
| Fern Maple applied | ₹9,270 | ₹9,110 | ₹2,077 | ₹20,457 | 192 min | 85.22 |
| Guided Monkey Forest applied | ₹9,270 | ₹11,410 | ₹1,774 | ₹22,454 | 192 min | 84.91 |
| Both changes reverted | ₹12,420 | ₹9,110 | ₹1,400 | ₹22,930 | 164 min | 88.25 |

The hotel switch saves ₹3,150 on rooms, adds ₹677 and 28 minutes of ground travel and saves ₹2,473 overall. The guided replacement adds ₹2,300 in experience charges and removes ₹303 of separate transport charges, increasing the trip total by ₹1,997.

## Reproduce the browser checks

With the servers above running and Playwright Chromium installed, run from the repository root. Set `PLAYWRIGHT_MODULE` to the module path when Playwright is installed outside this repository. Set `PRISM_SCREENSHOT_DIR` to retain screenshots. The original planner regression uses parsing and package options without making a booking.

```sh
PLAYWRIGHT_MODULE=/private/tmp/faultline-browser/node_modules/playwright/index.mjs \
PRISM_URL=http://127.0.0.1:5183 \
PRISM_SCREENSHOT_DIR=/private/tmp/prism-audit.6H4j0A/screenshots \
PRISM_VERIFY_ORIGINAL=1 \
node scripts/prism_browser_smoke.mjs
```

The browser script checks response payloads against the rendered UI, traces offer amounts and policy fields to the JSON source, verifies six before/after metrics including signed deltas, and recomputes all-in hotel and experience prices with integer arithmetic. It also verifies individual schedule dates, event order and travel values. Its two successful journeys use the actual API. The separate outage scene aborts startup and preview requests at the browser layer, then removes the interception so retries use the real API.

## Scene checklist

| Scene | Chromium 1366 × 768 | Chromium 390 × 844 | Evidence |
|---|---|---|---|
| Clean sample startup and baseline | Pass | Pass | The shared `./start.sh` run used a fresh SQLite file. `GET /api/prism/demo` returned the fixture baseline rendered at ₹18,809. |
| Four-day search with traveler preferences | Pass | Pass | Verified the calendar and interests change, the exact discovery request and normalized preferences, and the dates and price for the rendered plan. |
| Scenario selection and fit explanation | Pass | Pass | All three scenario buttons displayed the corresponding feasible backend itinerary. Revealed fit factor values and explanations matched the response. |
| Hotel Supplier X-Ray | Pass | Pass | Compared Deluxe Garden King, Deluxe Garden Twin and Family Garden Suite against supplier fields in the response and fixture. Verified unknown prices, the unavailable selection, keyboard focus trap and focus restoration. |
| Experience Supplier X-Ray | Pass | Pass | Compared the two Uluwatu offers and matched the individual price, fees, policies, duration, transport, guide and access cells against the fixture. The experience bundle carries a different-inclusions classification. |
| Cheaper hotel preview and apply | Pass | Pass | Checked six signed deltas, explanations, dated schedule, preserved experiences, and the newly selected hotel and total. |
| Experience replacement preview and apply | Pass | Pass | Verified the request carried the previous experience ID. Checked removed and selected products, schedule, unchanged hotel and palace lock, and new exact metrics. |
| Consecutive changes and reversion | Pass | Pass | Each new request used the prior applied selection. Reverting both choices restored the selection, metrics and schedule. |
| Locked choices and feasible alternatives | Pass | Pass | Selecting a scenario that changed the locked hotel was disabled. An infeasible evening outing stayed a preview. All three returned alternatives retained the palace lock, and applying the first preserved it. |
| Refresh and repeatable reset | Pass | Pass | Refresh restored baseline preferences, plan and unlocked state. Two more resets returned the identical response in each viewport. |
| Layout and console | Pass | Pass | No unexpected browser errors or page-level horizontal overflow. The screenshot review confirmed the shared card, form, drawer and button styling. The mobile form scrolls vertically inside its panel and the supplier table scrolls horizontally within the drawer. |
| Transport failure and retry | Pass | — | Browser request abortion triggered the startup and preview alerts. After interception was removed, both retries used the real API and Back restored focus to the offer. The two network errors were expected. |
| Return to the original planner | Pass | — | Navigated through **Original planner**, parsed a Japan request, applied the extracted fields and loaded real package options. |

The browser command exited 0 in 2 minutes 2.50 seconds. See [browser results](browser-final.log). Each complete viewport run observed one discovery POST, five Ripple POSTs and six baseline GET attempts, including the requests aborted during development Strict Mode mount and reload. This run occurred before the final empty search status handling. The capped empty search is covered by the frontend regression test.
