# PRISM sightseeing demo

Run `./start.sh` and open the displayed home URL. Look for **Supplier snapshots** in Sightseeing. See the [local setup](README.md#supplier-sightseeing-and-clara) if the archive is missing.

## Three-minute supplier demo

| Time | Show | What to point out |
|---|---|---|
| 0:00–0:35 | On the home page, click **Ask Clara** and say “Show me the Louvre Museum in Paris”. Typing works too. | Clara changes city and applies the search. The archive contains 8,754 dated prices across 2,664 supplier listings in three cities. |
| 0:35–1:20 | Choose **30 Jan 2027** and open **Louvre Museum**. | Two suppliers list the same small-group highlights title and duration. Check the terms and supplier currency. INR amounts are estimates. |
| 1:20–1:50 | Choose **Show lowest prices instead**. Try another listing and inspect its dates. | The cheapest products can differ. Missing dates give no evidence of a sellout. Refundability and free cancellation are separate claims. |
| 1:50–2:30 | Close the comparison. Ask Clara for “Desert safari in Dubai with dinner and pickup”. Switch between **Supplier listings** and **Grouped**. | All requested features must appear on the same listing. The details show the source text and photographs where available. |
| 2:30–3:00 | Ask for “Kennedy Space Center in Orlando”. Open **How PRISM groups tours**. | Show the relationship between dated observations, unique listings and related groups. Switch to **Hotels & stays** for a separate itinerary simulation. |

Supplier snapshots support comparison only. Verify admission, price basis and availability before quoting a traveler.

## Alternative walkthrough with the synthetic Dubai catalogue

The next walkthrough and booking example apply only when no supplier archive has been installed for the selected database. Use **Sightseeing** from the homepage.

**Opening line** — “Three suppliers list the same desert safari four times. Which offer gives me a Spanish guide, a transfer and lunch?”

### Three-minute sample walkthrough

| Time | Show | What to point out |
|---|---|---|
| 0:00–0:25 | Open **Sightseeing**. Type **safari** and switch to **Supplier listings**. | The seeded Dubai catalogue has 126 listings for 30 attractions. The search narrows that to four listings. Different wording and prices make comparisons hard. |
| 0:25–0:55 | Choose **Grouped** and open **Red Dunes Conservation Desert Safari**. | One attraction has two ticket options. Standard admission and the guided package differ in duration, transport and lunch. Within each option, compare supplier prices and cancellation terms. |
| 0:55–1:25 | Close the comparison. Select **Spanish**, **Transfers included** and **Meal included**. Open the remaining offer. | One supplier must satisfy all three filters. Point to Nomad Local Direct’s guide languages and lunch. The displayed price now belongs to that offer. |
| 1:25–1:55 | Close the offer, open **How PRISM groups tours** and choose **Recheck stored records**. | The counters cover all destinations. An unchanged catalogue should report zero extractions. Browsing reads local records without a supplier detail request for every listing. |
| 1:55–2:40 | Close the explanation, choose **Clear all**, select **10 April 2027**, and open **Burj Khalifa**. Choose **Preview in a trip** for Nomad’s guided option. | The date filter checks that day's stored quotes. The planner checks the selected supplier offer against a multi-day stay. Read the proposed visit date and total aloud. Only choose **Apply change** after reviewing any shift. |
| 2:40–3:00 | Show the updated day plan. Point out **Build my holiday**, **Hotels & stays** and **Operator console**. | The same portal can also plan flights, stays and transfers, review supplier matches and save an in-app reservation. |

The numbers above come from the deterministic full sample. Read the current counts from the screen if the catalogue has changed. Return to **Sightseeing** for a fresh run. No database reset is needed.

### When the requested date sells out

Allow 45 seconds for this example. Start in **Sightseeing** with Dubai selected and clear any previous filters.

1. Search **safari**, choose **Arabic** and set **7 April 2027**. The matching supplier is sold out. The week opens automatically. You can also open **Compare dates** before choosing a day.
2. Choose **Try Thu 8 Apr**. Open the safari and point to Kaleido’s Arabic guide, 16 remaining spots and ₹7,425 per person. The original filters still apply.
3. Close the details and select **7 April** again. Choose **Keep Wed 7 Apr, check other guide languages**. Open the safari to see Nomad’s English or Spanish guide, 11 spots and ₹7,865 per person. The customer chooses which constraint to change.

![Two ways to handle the sold-out Dubai safari](assets/sightseeing-dates.png)

These are stored sample quotes. An **Unverified** day lacks a confirmed match. A supplier can change one departure without changing the attraction’s identity. The importer records a new quote version for the changed date and keeps the other dates intact.

### Optional booking check

For a longer walkthrough, continue from the filtered Nomad safari. Choose **Preview in a trip**, review the schedule, then **Apply change**. In the demo database choose **Book & confirm stay** and **Confirm & book stay**. Copy the reference. Go back to **Sightseeing**, open **Find booking**, and retrieve the reservation. The confirmation locks that simulated itinerary, so use a separate draft if you plan to show more edits.

### Sample catalogue questions

- **How do you decide what belongs together?** The runtime matcher uses attraction names, locations and inclusion evidence. The comparison preserves differences in access, guide service, transfers, duration and bundles. The learned matcher is a separate offline experiment.
- **How do you keep updates cheap?** The static extractor compares stored hashes, group IDs and extractor versions. It reprocesses only changed records and removes inactive ones. Filter changes reuse those facts for the catalogue revision. A recheck still reads the stored identifiers and hashes.
- **Where do dates come from?** The local demo uses synthetic quotes. For an exact visit date the newest stored quote wins, including a closure or sold-out status. The calendar bounds indicate data coverage. Availability can differ inside that range. A recurring live sightseeing feed is outside this demo.
- **What gets booked?** Previewing changes nothing. Applying updates a proposed ground itinerary. A separate confirmation saves an in-app reservation. No external ticket is purchased.

For the original flight-inclusive scenario, open **Build my holiday** at `/?view=trips` and follow the [full-trip demo](docs/DEMO.md).

---


## Optional hotel and itinerary walkthrough

Open **Hotels & stays** at `/?demo=prism`. The following Bali examples describe the small fixture. Available properties and prices vary with the loaded catalogue.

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
6. Optionally click **Lock hotel**, then reopen hotel comparison: replacement is disabled until the current hotel is unlocked. Close and click **Reset search**.

Technical point: “The preview evaluates the real proposed selection. Only feasible changes can be applied, and alternatives retain locked offers.”

## 2:15–2:45 — Conflict and recovery

1. From the reset baseline click **Browse experiences** → **Uluwatu Temple**.
2. Click **Preview addition** for **Uluwatu Sunset, Kecak & Dinner**.
3. Show the conflict: the evening outing cannot return to the Ubud hotel within the sample 20:00 limit. **Apply change** is disabled. Feasible alternatives show a reschedule or another stay/selection where available.
4. Close the drawer without applying.

Technical point: “A high preference score cannot override time windows or hard feasibility. Duplicate admissions included in a bundle are checked too.”

## 2:45–3:00 — Parallel Universes

Show the three **Feasible plans** cards: **Budget Optimized**, **Balanced**, **Experience First**. Highlight different hotel/activity inclusions and cost-versus-fit trade-offs. Select **Experience First** to show private/guided activity upgrades, then **Balanced** to finish.

Technical point: “The options are distinct feasible packages. The demo evaluates a small, deterministic supplier inventory; the original full-package planner remains available through Build my holiday.”

## Reset and boundaries

**Reset search** or a page refresh restores the same baseline. **Build my holiday** returns to the existing flights/stays/transfers/reservations flow. No PRISM sample operation purchases, confirms or persists a supplier booking. Road estimates use synthetic sample pins, a fixed distance uplift, speed and per-kilometre rate; traffic, actual check-in/flight timing and live supplier availability are outside this demo.
