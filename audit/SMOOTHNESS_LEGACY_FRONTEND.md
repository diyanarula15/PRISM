# Legacy frontend follow-up

The review added 20 regressions across package navigation, saved trips, reservation confirmation and lookup, Atlas, and flexible dates. The targeted run passed 185 tests in 18 files. Network timing tests use deferred API responses. The integrator separately exercised the browser against a disposable local database.

## Findings and verification

| Reproduction | Before | After |
| --- | --- | --- |
| Start Find Holidays, then open a saved package while the search is pending. Resolve the old search or reject it with a 422. | A success left the form indefinitely busy. A validation error populated the form after navigation. | The new package owns the active view and the form can search again. Both delayed outcomes are ignored. |
| Start a replacement search from a package and use browser Back before the search returns. | The old search took over the planner when it finished. | URL synchronization leaves the package immediately. Search completion respects the browser location. |
| Pick an option, start a new search, and simulate a search failure. | The old package returned with its Back to all options action missing. | Option history survives a failed replacement and clears on a successful new search. |
| Start saving an option, navigate to an earlier choice, return to the same list, and pick another option. Reject the old save afterward. | The older failure cleared the newer card's loading state and displayed an irrelevant error. | Option saves and failures follow the result that initiated them, even when returning to the same search ID. |
| Start loading a change drawer, leave a hotel drawer open, and start a delay batch before changing the package. | Old options, hotel details, or delay state could appear on the next itinerary. | Result transitions invalidate outstanding drawer requests and clear the previous package's details and delay batch. |
| Apply an edit or begin a delay conflict reload on package A, then open package B before the response. | A saved edit replaced B and changed the URL. A delay conflict refresh replaced B's response with A. | The old edit may finish on the server. B keeps its URL and itinerary, and refreshing A later reads the saved state. |
| Request alternatives, then open a saved holiday before the suggestions return. | The old suggestions updated the new result's state. | Suggestions follow the search that requested them. |
| Open a legacy package while the URL has `demo=prism`. | The URL kept the PRISM mode and hid the selected legacy package. | The package URL uses the original planner and retains unrelated query values. The application shell handles the browser history transition. |
| Open saved package A with a blank planner, then open saved package B before editing anything. | The planner retained A's automatic prefill. | B replaces the automatic prefill. Once the traveler changes a field, opening package C preserves the edited form. |
| Open flexible dates and select another tile while generation is pending. | The tile change cleared the busy state and changed the date displayed as generating. | The submitted date and busy state stay fixed while the request runs. |
| Change planner inputs after flexible dates captured a price snapshot, then generate from that snapshot. | Generation used the latest inputs and could plan a different trip from the quoted one. | The handoff detects the changed inputs and asks the traveler to reopen flexible dates. |
| From the last April tile, press Right into May. Use Tab or Shift+Tab at the dialog edges. | Arrow navigation changed months and lost focus. Tab could leave the modal. | Focus follows the target date across months and Page Up/Down. Tab cycles within the modal and closing restores the opener. |
| Edit an Atlas route on mobile, return to the map, and preview an over-budget replacement. | The comparison and required acknowledgment stayed hidden inside the closed editor. | The editor reopens when the preview completes so the price and acknowledgment are visible. |
| Remove the currently open holiday's bookmark in Saved Trips. | The itinerary still showed the saved state and an unusable rename action. | The itinerary re-reads the saved trips list after a list mutation and offers Save trip again. |
| Submit a confirmation for A and navigate to B while it is pending. Separately, confirm a version changed in another session. | The old response reopened A. A version conflict offered only another attempt with the obsolete version. | Navigation stays on B. A conflict offers a reload and returns to the itinerary for a fresh review. |
| Start downloading booking A, then look up booking B before the download fails. | The export failure appeared on booking B. | Export and clipboard feedback stay with the lookup that initiated the action. |

Primary implementation paths are [bookingStore.js](../frontend/src/state/bookingStore.js), [PriceLandscape.jsx](../frontend/src/features/price-landscape/PriceLandscape.jsx), [ExploreDatesButton.jsx](../frontend/src/features/price-landscape/ExploreDatesButton.jsx), [ExplorerAtlas.jsx](../frontend/src/features/atlas/ExplorerAtlas.jsx), [SavedTrips.jsx](../frontend/src/features/saved-trips/SavedTrips.jsx), and the [reservation components](../frontend/src/features/reservations/).

## Commands and coverage

```sh
npm --prefix frontend test -- --maxWorkers=2 --minWorkers=1 src/state/bookingStore.test.js src/features/reservations src/features/atlas src/features/saved-trips src/features/package-options src/features/price-landscape src/features/quick-request src/services/datePricesApi.test.js
git diff --check
```

- The store initially failed nine added tests. The late delay-conflict refresh also failed in isolation with B displaying A's content. The PRISM-mode URL and automatic prefill tests each failed before their fixes. The final store run passed 14 tests.
- Three price-landscape tests and one Atlas test failed before their fixes. Their combined run then passed 41 tests. The date handoff regression separately failed before the snapshot check and passed after it.
- The confirmation suite initially failed both added tests. The active bookmark removal and stale reservation export each failed before their fixes. Saved Trips, confirmation, and lookup passed all 13 tests in the final run.
- Quick Request passed its 10 component and integration tests, including stale text response handling, explicit review and preservation of manual edits. Package Options passed 10 component tests. The follow-up found no additional reproducible defects in those two components.

The browser integration results are recorded in [followup-browser-final.log](followup-browser-final.log). The timing regressions use jsdom with controlled completion ordering. Mobile Atlas verification checks the editor's rendered state and existing narrow-screen CSS. Physical devices and assistive technologies remain outside this follow-up. Requests sent server-side before navigation may still commit. The browser suppresses superseded presentation updates and reads the persisted state when a package is reopened.
