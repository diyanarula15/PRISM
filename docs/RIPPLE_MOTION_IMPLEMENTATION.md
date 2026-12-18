# Opening-transition repair and interactive Trip Ripple Effect

## What changed

The [shared interface](RIPPLE_MOTION_CONTRACT.md) connects camera movement, backend change detection and ripple counters to the store, drawer and itinerary.

The existing palette, typography, cards, sidebar, timeline, buttons, camera keyframes and navigation remain. Motion uses React, CSS keyframes and `requestAnimationFrame`, not a new animation framework.

## Opening animation fixes

- `scene/choreography.js`: replace uniformly parameterized camera splines with timestamp-aware, shape-preserving curves. The old path had abrupt velocity changes at keyframes; the new path shares derivatives and holds constant target coordinates without overshoot. Initialize from actual restored/debug scroll position, cache track bounds outside the frame loop, and add a small stage-exit margin so trackpad jitter does not restart HUD transitions.
- `scene/SceneCanvas.jsx`: establish cabin/reduced-motion visibility before paint; defer construction one animation frame so Strict Mode cancels its first disposable effect instead of building the GPU scene twice. A lost WebGL context reveals the usable static planner instead of trapping the user in a broken intro.
- `scene/createScene.js`: use a separate camera for layout, blend wide/portrait composition around square aspect ratios, cap drawing to approximately two million pixels, compile materials before starting flight, skip rendering in hidden tabs/below the intro, and release shared GPU resources once during cleanup.
- `scene/actors/planeWindow.js`: keep the fading cabin on one transparency shader variant instead of switching opaque/transparent programs mid-flight.
- `features/DateField.jsx`: keep the portalled calendar anchored while either the page or nested form scrolls; do not close it because Edit trip's smooth scroll is still settling. Outside click/Escape and focus restoration remain.

Deterministic tests reproduce the previous speed discontinuities, initial HUD mismatch and portrait breakpoint jump. Real Chromium checks exercise forward/reverse normal-motion scrolling at a Retina pixel ratio. These fixes do not claim a fixed frame rate on every GPU or under unrelated machine load.

## Ripple data flow

1. A real supplier control provides its `getBoundingClientRect()` center to `previewPrismChange`. The request starts immediately through the existing API client. Loading and failures preserve the last valid plan and never create a success wave.
2. After the backend response, `buildRippleChangeSet(before, after, preferences)` compares stable offer IDs, room/rate/terms, activity inclusion, schedule/day/order, per-activity transport/time, integer INR metrics, feasibility and hundredth-point fit. Missing values stay unknown. Known budget remaining/mandatory fees are derived from the same authoritative integer inputs. No fabricated delta or array-position matching is used.
3. `RippleImpact` shows only changed metric tiles, actual affected-part count, arrows, previous/final values, context-aware deltas and one concise summary. Conflicts remain prominent. The full exact table, detailed explanation and schedule comparison are under **View detailed impact**.
4. A feasible result triggers three staggered viewport-clipped accent rings from the actual clicked control. Changed numeric values tween to the exact response. Infeasible or identical results do not play a success ripple. Reduced-motion users receive immediate exact values and static highlights.
5. **Apply change** still requires feasibility and preserved locks. The store records a temporary before/after motion snapshot; only genuinely affected hotel/activity cards and metrics highlight or count. Unchanged activity cards remain stable. A new selection cancels previous animation work; reset, navigation and unmount cancel timers, frames and overlays. The concise impact summary remains after the transient highlight settles.

Rings and counters finish in roughly one second; itinerary highlights settle within 1.85 seconds and their snapshot clears after 2.2 seconds. The overlay is fixed, viewport-clipped, and `pointer-events: none`. It does not add scroll dimensions or reserve layout space. Temporary badges are positioned outside card flow.

## Files

New: `rippleChanges.js`/tests; `RippleMotion.jsx`, `RippleMotion.css`/tests; `scene/choreography.test.js`; `scene/SceneCanvas.test.jsx`; `features/DateField.test.jsx`; `scripts/prism_motion_smoke.mjs`.

Integrated existing files: `prismState.js`, `PrismDrawer.jsx`, `PrismDemo.jsx`, `PrismPlan.jsx`, `Prism.css`, `scene/choreography.js`, `scene/SceneCanvas.jsx`, `scene/createScene.js`, `scene/actors/planeWindow.js`, `features/DateField.jsx`, PRISM journey tests and existing browser smoke assertions. Backend pricing, feasibility and optimization are unchanged by this phase.

## Verification

```sh
cd frontend
npm test -- --maxWorkers=2 --minWorkers=1
npm run build
```

The final complete frontend suite passed **218 tests in 25 files** in 12.32 seconds, including an additional restored-scroll startup regression. Six initial focused files passed **39 tests**. The two new date-picker regressions first failed against the old behavior, then passed with the fix. The final build passed in 2.98 seconds with the existing large-chunk warning; no new build error or motion library was introduced. See `audit/ripple-frontend-final.log`, `audit/ripple-integration-tests.log`, and `audit/ripple-build-final.log`.

With a running local app:

```sh
PLAYWRIGHT_MODULE=/private/tmp/faultline-browser/node_modules/playwright/index.mjs \
PRISM_URL=http://127.0.0.1:5283 node scripts/prism_motion_smoke.mjs
```

The normal-motion browser regression passed cabin/hero/reverse transitions, bounded Retina pixels, scroll-safe calendar, real response/trigger origin, non-blocking rings, exact final counters, price-only affected-card checks and cleanup. `audit/motion-browser-final.log` records the result.

The expanded original browser script runs real desktop/mobile hotel/activity previews, Apply, reversions, locked alternatives, refresh/reset, original navigation and injected failures. It now opens the relocated **View detailed impact** section and reads primary numbers separately from adjacent deltas. An initial run passed both complete viewports but failed the outage console assertion on an additional `ERR_CONNECTION_CLOSED`; the final rerun passed desktop, mobile, outage recovery and original planner with only the two deliberately injected request-failure entries. It is recorded separately in `audit/ripple-browser-final.log`. Errors were not silently ignored or reclassified as successful application tests.

## Best recording sequence

1. Run `./start.sh`; open `http://localhost:5173/?demo=prism` and choose **Reset demo**. Use the regular motion setting to demonstrate the repaired opening, then **Skip to planner**.
2. Leave the default four-day Bali, two-adult, ₹65,000 preferences. The Balanced ground trip is ₹18,809.
3. Choose **Browse hotels** → **Fern Garden Lodge** → **Preview hotel change** for the **Maple Sample** Superior Queen rate (₹3,090 per room/night).
4. Watch the expanding rings and changed-only tiles. Accommodation drops ₹3,150; estimated transport rises ₹362; driving rises 28 minutes; net cost drops ₹2,788 to ₹16,021; fit changes by −3.06 points. These are actual sample-backend results.
5. Click **Apply change**. The selected stay, affected activity travel cards and cost/time/fit summary react together; unchanged facts remain still.
6. On **Monkey Forest Entry**, choose **Change experience** and preview/apply the **Maple Sample** guided walk. The tiles show the real activity/transport/total effects. Expand **View detailed impact** only if you want the complete table.
7. For a selective effect, compare a different supplier rate at the same Ubud Teak property. Only hotel/price/fit effects animate when activity routes and times do not change. For conflict handling, preview the Uluwatu sunset bundle from the default Ubud plan: conflicts show immediately and Apply remains disabled.

## Boundaries

No new map or SVG connection-path network was added; the optional ripple-path embellishment was omitted. PRISM's ground itinerary does not contain an integrated route map to update. Cards can rise/highlight and changed times count, but displaced timeline cards do not receive a full FLIP layout animation. The existing fixture-backed, stateless ground-trip scope remains: no live supplier booking, backend persistence of Apply or new optimization algorithm is implied.
