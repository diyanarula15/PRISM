# PRISM and scene follow-up

## Reproduced defects

| Reproduction | Before the fix | Result |
| --- | --- | --- |
| Open a hotel offer, reject its preview request, then focus Retry preview and press Enter. Keep the retry pending. | Removing the Retry button moved focus to the document body. The drawer only focused its title when switching between Supplier X-Ray and Ripple Preview. | Each preview request carries its run ID through loading, error and success. Starting the retry focuses the title. The response preserves focus, Back restores the offer button, and Escape restores the original opener. |
| Submit a PRISM search, leave PRISM after the results receive focus, then remount it. | The shared store retained its previous focus request. Re-entry focused and scrolled to the results again. | Each mount records the focus request it begins with. Subsequent user-triggered searches and resets still focus the results. |
| Start a ripple, enable reduced motion partway through, then disable it again before dismissing the preview. | The same rings appeared again and the counter returned to its old value. | Each interrupted ring and counter run stays settled. New runs follow the latest motion preference. |
| Mount an animated metric, then deliver its first animation frame after its delay and duration have elapsed. | The first frame started the delay and tween from scratch, leaving the previous value visible after the tab or main thread became active. | The deadline starts when the effect runs. An overdue frame settles on the exact target and schedules no further frame. |
| Dispatch `webglcontextlost` after mounting the canvas and before the deferred startup frame. | The HUD entered static mode but the queued callback still built a renderer for the removed canvas. | Context loss cancels startup, removes the listener, disposes the scene once, and preserves the static stage. |
| Throw during shader compilation after layout or while drawing a later frame. | A startup throw abandoned the renderer, observer, and scroll listener. A runtime throw escaped its callback with another frame already queued. | The scene owns teardown as soon as it acquires a resource. Startup unwinds before surfacing the error. Runtime errors stop the loop and put the HUD in static mode through the same failure callback. A disposal exception is logged and remaining resources are released. |
| Jump beyond the intro, hide the tab, then return to the visible intro. | The loop scheduled a frame on every tick even with no scene work. A direct jump could leave the HUD stage at cabin or flight because choreography stopped updating below the intro. | The loop pauses fully and wakes on scroll, visibility change or resize. A jump past the scene settles the hidden choreography so the HUD reflects the scroll position. The first resumed frame excludes time spent paused. |
| Change the scroll track size alone, or change DPR while keeping the canvas dimensions fixed. | The track was unobserved and same-dimension updates returned before refreshing scroll bounds or pixel ratio. | Track and canvas observation refresh the scroll bounds. Viewport resize also checks the effective pixel ratio. An unchanged backing size avoids an unnecessary renderer resize. |
| Enable reduced motion while the scene is active, then restore normal motion at a scrolled position. | The React scene read the media preference only at mount. The 3D loop and HUD stayed on the previous setting. | The preference updates the HUD before paint and restarts the scene for the new mode. Reduced mode draws a static hero on startup and resize without a continuous loop. Returning to normal mode uses the current scroll position. A failed canvas stays in static fallback. |

Touch pointer movement no longer drives scene hover and parallax. Pausing the scene and leaving the viewport clear the hover label and release the pointer offset.

## Verification

Run from `frontend`.

```sh
npm test -- --maxWorkers=2 --minWorkers=1 src/features/prism src/scene
```

The final run passed **52 tests in 6 files**. Regression-first runs reproduced keyboard focus loss, same-run motion replay, early context-loss startup and the live preference issue. The remaining renderer regressions were reproduced with the corrected 2D canvas mocks using `npm test -- --maxWorkers=1 --minWorkers=1 src/scene/createScene.test.js`. That run failed all four assertions for startup cleanup, frame error containment, offscreen frame cancellation and observing the scroll track. The delayed first frame and stale search focus also failed independently before their fixes.

The suite also covers superseded searches and previews, feasible-only Apply and alternatives, preserving offer locks, restoring focus if Apply removes the original opener, restoring body overflow, focus containment, exact decimal metrics, canceling replaced animation work, deduplicating disposal, and resuming from a hidden or resized scene. The camera tests verify keyframes, velocity continuity, scroll reversals and portrait blending. Scoped `git diff --check` passed.

These checks use jsdom, a mocked renderer and 2D context, and mocked PRISM responses. Real browser rendering, touch scrolling, and GPU context-loss integration belong to the consolidated browser run. The HUD remains available after a context loss until a fresh scene mount.
