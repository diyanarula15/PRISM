# PRISM: three-minute demo

## Before recording

From the repository root run `./start.sh` (run `./setup.sh` first on a fresh checkout). Open `http://localhost:5173/?demo=prism` at a normal laptop resolution, ideally 1366×768 or larger. Use **Skip to planner →** to reach the existing holiday form, or scroll through the original opening animation. Click **Reset demo** and **Edit trip** if you have previously changed anything.

Say once: “These are clearly labeled sample supplier offers, not live quotes or real bookings. The demonstration covers accommodation, activities and estimated local transport; flights and meals outside the listed inclusions are excluded.”

## 0:00–0:35 — Personalized discovery

1. Show **Plan a Bali holiday**: 10 April 2027, four days, two adults, ₹65,000, balanced pace, nature/culture/relaxation and flexible cancellation.
2. Click **Find Bali holidays**.
3. Show the recommended **Balanced** plan and its day-by-day itinerary. Open **Why this plan fits** to show the weighted score breakdown.

Expected: a feasible three-night/four-day ground itinerary with accommodation, activities, local transport, travel time and fit score. Default sample total is ₹18,809. Recommendations depend on the entered preferences and constraints, and do not treat an over-budget result as eligible.

Technical point: “Ranking uses normalized, explainable factors; budget and scheduling are hard constraints.”

## 0:35–1:15 — Supplier X-Ray

1. Click **Compare hotel offers** beside **Ubud Teak Boutique Hotel**.
2. Show the **Deluxe Garden King** room comparison. Hotel Direct is ₹4,140 per room/night. Orbit Sample has a lower ₹3,100 base price but ₹465 tax and ₹990 mandatory charges, giving ₹4,555 total. Compare breakfast, cancellation and payment terms.
3. Show that incomplete fields say **Not provided** and the incomplete quote cannot be selected.
4. Use the room buttons to briefly show **Deluxe Garden Twin** and **Family Garden Suite** as different room groups, then close with **✕** or Escape.
5. Click **Browse experiences**, then **Uluwatu Temple**. Compare basic admission with **Uluwatu Sunset, Kecak & Dinner**. Point to **Same core experience, different inclusions**, transfers, guide, duration and access. Close.

Technical point: “Property identity, room compatibility and rate conditions are separate. A bundle is not an identical ticket.”

## 1:15–2:15 — Trip Ripple Effect

1. Click **Browse hotels**, then **Fern Garden Lodge**.
2. On the Hotel Direct offer click **Preview hotel change**.
3. Show the animated changed-metric tiles in **Ripple Preview**. The cheaper stay adds transport cost and driving time; the net trip change is calculated from all components.
4. Open **View detailed impact** for the exact **Before and after** table, then **Why these metrics changed** and **Schedule comparison · Bali local time**.
5. Click **Apply change**. The itinerary's hotel, total, transport and travel time update together.
6. Optionally click **Lock hotel**, then reopen hotel comparison: replacement is disabled until the current hotel is unlocked. Close and click **Reset demo**.

Technical point: “The preview evaluates the real proposed selection. Only feasible changes can be applied, and alternatives retain locked offers.”

## 2:15–2:45 — Conflict and recovery

1. From the reset baseline click **Browse experiences** → **Uluwatu Temple**.
2. Click **Preview addition** for **Uluwatu Sunset, Kecak & Dinner**.
3. Show the conflict: the evening outing cannot return to the Ubud hotel within the sample 20:00 limit. **Apply change** is disabled. Feasible alternatives show a reschedule or another stay/selection where available.
4. Close the drawer without applying.

Technical point: “A high preference score cannot override time windows or hard feasibility. Duplicate admissions included in a bundle are checked too.”

## 2:45–3:00 — Parallel Universes

Show the three **Feasible plans** cards: **Budget Optimized**, **Balanced**, **Experience First**. Highlight different hotel/activity inclusions and cost-versus-fit trade-offs. Select **Experience First** to show private/guided activity upgrades, then **Balanced** to finish.

Technical point: “The options are distinct feasible packages. The demo evaluates a small, deterministic supplier inventory; the original full-package planner remains available through Original planner.”

## Reset and boundaries

**Reset demo** or a page refresh restores the same baseline. **Original planner** returns to the existing flights/stays/transfers/reservations flow. No PRISM sample operation purchases, confirms or persists a supplier booking. Road estimates use synthetic sample pins, a fixed distance uplift, speed and per-kilometre rate; traffic, actual check-in/flight timing and live supplier availability are outside this demo.
