# First-time user think-aloud review: booking a hotel and booking a package

**Date:** 13 Dec 2026 · **Build:** `main` @ `3321731` plus the uncommitted working tree · **Tester:** simulated first-time user

## How this was run

- **App:** this repo's backend on port 8010, run against a *copy* of `backend/app.db` (via `HOLIDAY_DB_PATH`), so the test booking never touched real data. Frontend: Vite dev server on port 5180.
- **Screens:** desktop at 1024×768 in the in-app browser. Mobile emulated at 375×812.
- **Method:** think-aloud. Every step below is narrated in the first person (*"I'm thinking…"*) as it happened. Timings come from the browser's Resource Timing API (what the user actually waited for), plus direct API timing.
- **Parser:** 85 English, Hinglish and Hindi sentences sent to `/api/parse-trip-request`, and 9 sent to `/api/prism/parse-request`.
- **Latency:** 8 trip scenarios run against the planner endpoints, cold and warm, plus a production bundle build.

**Severity scale:** 🔴 Blocker (stops the task or breaks trust) · 🟠 Major (costs time or confidence) · 🟡 Minor (polish).

---

## 1. Executive summary: the 12 frictions that matter most

| # | Sev | Friction | Where it bites |
|---|---|---|---|
| 1 | 🔴 | **There is no way to book only a hotel.** The bookable planner forces a departure city and flights; "I just need a hotel" is ignored. The hotel was ₹6,951 of a ₹93,265 package, and flights were 89% of it. | Hotel persona |
| 2 | 🔴 | **The flight-free, hotel-centric planner (PRISM) can't book at all.** It only offers "Save trip". It also sits behind a nav link called "PRISM **demo**", next to "Operator console" and "Reset demo". | Hotel persona |
| 3 | 🔴 | **"Skip to planner" does nothing when clicked or tapped**, on desktop (1024×768) and on mobile (375×812). The invisible planner form sits on top of it and swallows the click. | Everyone, first 10 seconds |
| 4 | 🔴 | **Clara applies changes without asking.** "Find me a cheaper hotel in Dubai with a pool" immediately swapped a 5★ hotel for a 2★ "Budget Stay" (−₹68,700). It ignored "pool", offered no undo, and started talking out loud. | Package persona |
| 5 | 🟠 | **The cheapest plan leaves the family at the airport overnight**, from a 21:45 landing to a 05:30 bus, with no warning. A night of hotel is paid but unused. Avoiding it costs ₹735. | Both personas |
| 6 | 🟠 | **Only 1–17 April 2027 can be booked** (today is 13 Dec 2026), and the form never says so. "Next Friday" produces raw validator text: `start_date must be a YYYY-MM-DD date on or after 2027-04-01, got '2026-12-18'`. | Everyone |
| 7 | 🟠 | **After "Confirm Holiday" the success card renders off-screen.** The user sees buttons vanish and nothing else. The page still says "OVER BUDGET → Edit the trip" above the locked booking. | Booking moment |
| 8 | 🟠 | **The booking record describes the trip wrongly.** The 02:01 ride *to* the airport is stored as "taxi **to** Riverside", flights carry the destination city, and internal IDs are shown to the customer. | After booking |
| 9 | 🟠 | **The PRISM parser fails silently.** "Paris for 4 days" comes back READY and keeps **Bali**. Kids, "5 star", "wheelchair accessible" and dates are dropped with no warning. | NLP |
| 10 | 🟠 | **Placeholders look like filled values.** Adults "2" and Budget "3,50,000" are grey placeholders. The user thinks they're set, then hits "Enter a positive whole INR budget." | Form |
| 11 | 🟠 | **The intro takes about 18 scroll-wheel ticks** before any text or form appears, opens on an "EMERGENCY EXIT" safety card, and replays on every fresh visit. | Landing |
| 12 | 🟠 | **The parser shares the "heavy" rate limit** with the planner and speech: 30 requests, then 3 per second. 55 of 85 rapid parses got HTTP 429. Live voice fill plus searching plus Clara all drain one bucket. | Latency / robustness |

**The good news:** the backend is fast everywhere (package search 79–161 ms cold, parse about 7 ms). The legacy parser is strong on the realistic family sentence. Change previews show price impact before you commit. Nearly all perceived slowness is front-end choreography, not computation.

---

## 2. Persona A: "I just want to book a hotel in Bangkok"

> Goal: 3 nights in Bangkok from 5 April 2027, 2 adults, roughly ₹40,000. I already have flights (or I'll book them elsewhere).

### A1. Landing on the home page
- **What I see:** a big "EMERGENCY EXIT: Pull handle down / Push hatch out / Exit over wing" card next to a plane window. Small text at the bottom: "SCROLL TO TAKE OFF · SKIP TO PLANNER →".
- **Thinking aloud:** *"Emergency exit? Did I land on an airline safety page? Where's the search box? There's no logo, no menu, no headline. Is it still loading?"*
- The DOM already contains the headline and nav, but they're invisible (nav opacity 0.04).
- 🔴 **I click "SKIP TO PLANNER →". Nothing happens.** *"Did my click miss? I'll try again… still nothing."*
  - Instrumented: the click lands on `FORM.planner`, which is invisible but still clickable.
  - Cause: `hud.css:365` sets `.slot--preferences > * { pointer-events: auto }`, which overrides the hidden-stage `pointer-events: none` at `hud.css:377-383`.
  - On mobile, the element on top is `DIV.planner__head-actions`.
- *"Fine, I'll scroll."*
  - After 3 wheel ticks the window just zooms slightly. After 8 it's a blank sky with a plane. After 13 there's a world map and a floating island hotel, but still no words.
  - After **18 ticks** the headline and the "Build my holiday" form finally appear.
  - *"That was a lot of scrolling just to find a search box."*
- **First impression of the planner:** "FROM / Departure city · TO / Country · FIRST DAY · NIGHTS · ADULTS · CHILDREN'S AGES · BUDGET". *"I don't want to depart from anywhere, I want a hotel. And it asks for a country, not a city. Is this even the right site for me?"*
- 🟠 The tab title and logo say **PRISM**, the README says **Wanderline**, and the nav has "PRISM demo". *"Which product am I using? What's a 'demo', and is the rest real?"*
- 🟠 The big headline "choreographed" is sliced in half by the planner card at 1024×768. On the PRISM page, "suppliers" is sliced the same way.

### A2. "Describe your trip" (NLP)
- *"There's 'Speak to fill', 'Describe your trip' and 'Explore flexible dates'. Then inside 'Describe' there's 'Dictate' and 'Understand My Trip'. That's two microphone buttons. What's the difference?"* 🟡
- I type: *"I just need a hotel in Bangkok for 3 nights from 5 April 2027, 2 adults"* and press **Understand My Trip**. **121 ms.** Fast.
- **Result:** Destination **Thailand**, 5 Apr 2027, 3 nights, 2 adults. Leaving from and Budget are "Not understood yet · Needs your choice".
- *"It turned Bangkok into Thailand?"* The note says: "City mentions identify the destination country. They are preferences, not a locked route; the planner still chooses the cities."
- 🔴 *"So I might not even get Bangkok? And 'hotel only' was ignored completely."*
- 🟡 "Which supported city are you departing from?" and "What is the total INR budget?" look like questions, but they're plain text, not inputs.
- I press **Use Extracted Details**. Fields fill, and red errors appear: "Select a departure city." and "Enter a positive whole INR budget."
  - 🟠 *"But the budget already says 3,50,000!"* It's a placeholder. So is Adults "2".
- 🟡 "Find Holidays" and "Explore flexible dates" sat disabled with no visible reason. The hint "Fill in from, to, nights and adults…" exists, but only for screen readers (a 1×1 px element).
- *"OK, I'll pretend I'm flying from Mumbai, and ₹40,000 for the hotel."* The budget hint says **"≈ 3★ stays · Value fares"**. *"Great, 3★ for 40k."*

### A3. Results
- **Find Holidays → 127 ms.** The page auto-scrolls to "3 nights in Thailand".
- 🟠 **OVER BUDGET.** "The cheapest valid holiday… costs ₹93,265, ₹53,265 over your budget."
  - Breakdown: **Flights ₹82,640**, Hotels ₹6,951, transfers ₹3,674.
  - *"I asked for a hotel. 89% of this is flights I don't want."*
- 🟠 The hint promised 3★. The actual stay is a **2★ hostel** ("Silom Sunrise Hostel"). The hint is a fixed per-person-per-night tier table (`features/format.js:60`), not based on the catalog.
- 🟡 "Cheaper searches nearby" only offers "Fly from Chennai / Delhi instead of Mumbai". *"I live in Mumbai. That's not a real option."*
- 🟠 **Day timeline:**
  - Day 1: land **21:45**.
  - Day 2: "05:30 Suvarnabhumi airport bus".
  - *"Wait, I sit in the airport from 21:45 to 05:30? And Day 1 says 'Night at Silom Sunrise Hostel', which I'm paying for and not using?"*
  - No warning anywhere on the page (I searched the DOM for "wait", "overnight" and "layover").
  - Code: the "no overnight airport wait" comfort pass only runs in `within_budget()` (`engine/build.py:557-583`), not in `minimum()`, which serves Cheapest and the over-budget fallback.
  - The hotel drawer later showed that a taxi removes the wait for **+₹735**.
- 🟡 Jargon on the page: "Clara / LIVE ITINERARY AGENT / Velvet UK", "Delay resilience", "Package ID f3bc9e7b… · Copy ID", "Export JSON". *"Velvet UK? Is that a hotel?"* (It's the voice name.)

### A4. Changing the hotel
- **Change hotel → options in 107 ms**, but thumbnails only start loading about 770 ms later.
- 🟠 *"Where are the filters? Stars, price, area, pool, breakfast, a map?"* None of them exist. It's one long list.
- 🟠 Every row carries 3–5 lines like *"also changes: Arrival airport transfer: Suvarnabhumi airport bus to Bangkok city centre → Suvarnabhumi airport taxi to Sukhumvit, now Mon 05 Apr 22:45 (+₹735)…"*. *"I can't scan this list."*
- 🟠 **Photos:**
  - Different hotels show the same photo: HTL-BKK-017 and HTL-BKK-001 return the identical 149,175-byte JPEG (labelled "sample rooms" in the footer).
  - Each 72 px thumbnail downloads a full 1280×960 image of 150–220 KB.
- 🟡 Name oddities like "Riverside Riverside Inn".
- 🟡 Every button just says "Choose", with no hotel name in its accessible label, so a screen reader hears "Choose, Choose, Choose…".
- I pick **Riverside Lagoon Hotel (4★)**.
  - Choose → preview: **68 ms**.
  - Apply change: **64 ms**.
  - New total ₹1,11,982. The airport wait disappears.
  - Toast: 🟡 *"Saved. Your holiday is now version 2."* *"Version 2? I didn't know I was editing a document."*
- 🟡 The suggestions now include "Stay 4 nights instead of 3, from ₹1,02,024" as a *cheaper* option. *"Longer is cheaper?"* It's only cheaper because it silently drops my chosen 4★ hotel.

### A5. Confirming
- **Final review modal.**
  - Good: travelers, total, budget, an "over budget by" line, and a required checkbox: "I understand this package is over my budget".
  - 🟠 Missing: **which hotel**, room type, flight times, cancellation terms. It also never asks for traveler names, contact details or payment. *"What exactly am I confirming, and what happens next?"* ("Simulated reservation" is printed in small type.)
  - 🟡 At 1024×768 the modal's buttons sit below the fold; you have to scroll inside the modal.
- **Confirm → 67 ms.** The modal closes and I'm at the **bottom** of the timeline.
  - 🟠 *"Did it work? The Confirm and Save buttons just disappeared."*
  - The "RESERVATION CONFIRMED · 3356601843" card rendered far above, out of view.
- 🟠 Scrolling up, the "OVER BUDGET: Raise the budget… **Edit the trip**" card still sits above the confirmed booking. "Edit the trip" just scrolls to the search form.
- 🟡 "Confirmed **2026-12-12T20:57:39+00:00**" is raw UTC. For me in India it was 13 Dec, 02:27.

### A6. Finding the booking later
- Nav → **Find booking**. I type the reference the way people read it aloud: "335 660 1843". 🟡 Result: "Enter a valid 10-digit reservation reference." Spaces aren't stripped.
- Without spaces it works. But:
  - 🟠 The departure transfer reads **"Suvarnabhumi airport taxi to Riverside"**, which is the wrong direction (the timeline says "from Riverside").
  - 🟠 The outbound flight is labelled "Bangkok · 15:30" although it departs Mumbai at 15:30.
  - Cause: `export/to_trip.py:_fill` uses the catalog's one-way transfer name and the *arrival* airport's city.
  - 🟡 Internal IDs are shown (FL-1492, TR-BKK-RIV-TAXI, HTL-BKK-013 · RM-BKK-013-A), plus the trip UUID, a "Traveler" placeholder name, and the reference repeated on every line. The room type is missing.
  - The only download is "Download JSON". There's no PDF, print or email.
- 🟡 Lookup needs only the 10-digit number, with no surname or email check.

### A7. Second attempt: the PRISM page ("Smarter stays, verified suppliers")
- *"This is what I wanted: 'Sample ground trip only. Flights… are excluded.'"* Nothing on the home page told me it existed. The only route in is a nav button labelled "PRISM demo".
- I type the same sentence into Talk-or-type and press **Fill**. **9 ms**, and it fills the form directly with an Undo button. Better than the 3-step legacy flow.
- 🟡 The text I typed vanished from the box after Fill.
- **Find Bangkok holidays → 106 ms.** Three plans: Budget Optimized ₹17,644, Balanced ₹25,679 (Recommended), Experience First ₹31,475.
- 🟠 Jargon wall:
  - "51.86 / 100 fit", "(… −31.47 fit pts.)", "Travel DNA", "Stay Gravity: avg 5.6 km (11.5m)… 91.4/100 location score (stored + estimated routes)", "Swap & preview ripple", "Lock hotel", "Trust Radar 87%", "Supplier X-Ray", "Catalogue provenance & storage", "Dated quote".
  - A supplier name ("AtlasBed Wholesale") is shown to the customer.
  - "Plannable dates: 2026-12-12 to 2028-04-29. Sample prices outside 2027-04-01 to 2027-04-30 are projected from that calendar (same weekday)."
- **Browse hotels** opens a 28-property list. The **"Verified Pool" filter works (11 ms → 17 hotels).** *"Finally."*
  - But there are no stars, photos or ratings in the list.
  - 🟡 Typos in names: "Sukhumvti Rama Resort", "Riversied Klong".
- 🔴 *"Now let me book it."* There is **no Book or Confirm button anywhere**, only "Save trip". Task cannot be completed.
- 🟠 No children field. "Days" here versus "Nights" on the other planner. "Operator console" and "Reset demo" are in the customer's nav.

---

## 3. Persona B: "Family package to Dubai"

> Goal: me, my wife and 2 kids (4 and 9), from Delhi, 5 nights from 8 April, about ₹2.5 lakh.

### B1. Getting to the form again
- Fresh visit: 🟠 the intro plays again from the emergency-exit card.
- On reload, there's a 🟡 flash of the half-faded planner overlapping the "SCROLL TO TAKE OFF" text before the intro takes over.
- Skip still doesn't respond to a click.
- Keyboard: 🟡 the first five Tab stops land on **invisible** nav links. Then "Skip to planner" gets focus, and pressing Enter does work.
- 🟠 Even after skipping, the form fades in only after the camera move finishes.
  - By design that's about 1 s.
  - But the animation clamps each frame step to 0.05 s (`scene/choreography.js:82`), so on any device rendering below 20 fps the intro slows down proportionally.
  - In my (throttled) pane it took **6–9 s** from Skip to a usable form. After jump-scrolling to the end, the form was blank for about 4–6 s.
  - *Caveat:* my pane was rendering at about 2 fps, so these exact numbers overstate a normal laptop. The risk on low-end phones running Three.js is real.

### B2. Describing the trip
- *"Family holiday to Dubai from Delhi, 5 nights starting 8th April, me, my wife and 2 kids aged 4 and 9, budget around 2.5 lakhs"* → **19 ms**. Every field correct: DEL, UAE, 8 Apr 2027, 5 nights, 2 adults ("me, my wife"), kids 4 and 9, ₹2,50,000. *"Impressive."*
- 🟡 It still takes three clicks after typing: Understand My Trip → Use Extracted Details → Find Holidays.

### B3. Comparing options
- **Find Holidays → 109 ms.** "Cheapest, fastest and best rated: three holidays for your trip."
- 🟠 Each card opens with the same engineer-speak, repeated three times: *"Lowest verified total price among compared complete valid holidays for your request. Comparison prefers same-day airport pickup where available for each compatible flight pair."* *"I don't know what a 'compatible flight pair' is."*
- 🟡 Cards are text-only, with no hotel photos.
- 🟡 Chips like "Different city mix · Fewer city changes" don't say what they're compared against. "2.0★ avg per night" reads oddly.
- 🟠 With kids aged 4 and 9 and a budget hint of "≈ 3–4★ stays", the Cheapest and Fastest options both put the family in **2★ "Budget Inn" / "Budget Stay"** hotels.
- 🟡 **View details** versus **Explore trip**: *"Which one opens the trip?"*
  - "View details" opens a drawer instantly (client-side): "PREVIEW · NOT SAVED YET… Nothing is saved until you click 'Explore trip'."
  - So "Explore trip" actually means **select**. *"Why would I need to save before booking?"*
- **Explore trip (Best rated, ₹2,40,376) → 117 ms.**
- 🟡 `/api/saved-trips` fires twice after every search or select.

### B4. Asking Clara
- I type: *"find me a cheaper hotel in Dubai with a pool"*.
- After about 500 ms of choreography, Clara runs options (88 ms), then preview (60 ms), then **apply (75 ms)**, then starts **speaking out loud** (TTS request 1.9 s).
- 🔴 *"Done, I've switched your stay to Barsha Budget Stay (−₹68,700)."*
  - 5★ Marina Sail became a 2★ Budget Stay.
  - *"I said **find**, not switch! And with a pool!"*
  - The legacy catalog has **no amenity data at all** (0 of 279 hotels mention a pool), so "pool" can never be honored.
  - There's **no Undo** (the follow-ups are "Try another hotel" and "Save this trip").
  - *"And it just talked to me out loud. I'm in an office."*

### B5. Flexible dates and the atlas
- **Explore flexible dates → 100 ms.**
  - The calendar shows 1–15 April. 16–30 say "Outside the travel window", and the month arrows are disabled with no explanation.
  - 🟡 The "best date" tile (1 April) has a dashed coral border that looks like the legend's "Price not verified" swatch.
  - 🟡 It shows "Original start: 8 April ₹1,58,624" while my current package costs ₹1,71,676. *"Which price is mine?"*
- **Explore & Change Cities → about 270 ms** (lazy chunk plus a 311 KB country-shapes file in dev).
  - +1 night in Abu Dhabi gives "Allocate exactly 5 nights; currently 6". 🟡 Nothing rebalances automatically, and you can't lengthen the trip here.
  - Preview **71 ms**, with a clear current-versus-proposed comparison. 👍

### B6. Mobile (375×812)
- 🔴 "Skip to planner" is covered by an invisible element (`DIV.planner__head-actions`). Its label also crowds the right edge.
- 🟠 Once settled, the illustration fills about 70% of the screen. The form lives in a **237 px-tall box that scrolls inside the page** while holding 756 px of fields. Nested scrolling on a phone is error-prone.

---

## 4. NLP parser stress test

**Legacy parser (`/api/parse-trip-request`), 85 cases:** 66 matched my expectation. Server time is about 7 ms median, 10 ms p95.

### What it does well ✅
- The README sentence, compact "BLR to Japan…" style, Bombay/Madras/New Delhi, and typos ("banglore", "Mumbia").
- "Delhi se Bangkok", and Devanagari departure, destination and nights.
- "Apr 5-10", "3 to 9 April 2027", DD/MM dates.
- "3.5L", "Rs 3,50,000", "350k", "1 crore", "under 2 lakhs".
- "$3000" → asks for INR. "Maldives" and "Paris" → not supported. "Japan or Thailand" → asks you to choose.
- "family of four" → asks how many adults and children. "me and my wife", "my parents and I", "solo".
- Self-correction "from Delhi, sorry, Mumbai" → BOM. Hostile input (SQL, script tags, emoji, 1,800 characters) is handled safely.

### What it gets wrong ❌
| Input | Got | Problem | Sev |
|---|---|---|---|
| "BLR to Japan, 10 Apr 2027, 6 nights, 2 adults, **child 6, 350000**" | `CHILD_AGE_OUT_OF_RANGE`, child ages dropped | Reads 350000 as a second child age | 🟠 |
| "2 adults, **wait make it 3**" | adults = 2, no warning | Correction silently ignored | 🟠 |
| "Japan 6 nights, **no actually 5** nights" | "Would you prefer 6 or 5?" | Correction cue not applied (it is for departure) | 🟡 |
| "Japan for 7 / 8 / 10 days" | "Do you mean five or six nights **for six days**?" | Hardcoded text at `nlp/duration.py:65`, wrong number | 🟡 |
| "Japan for a week" | asks for nights | "A week" usually means 7 nights | 🟡 |
| "Japan **next Friday**" / "**tomorrow**" | Dec 2026 date + `start_date must be a YYYY-MM-DD date on or after 2027-04-01, got '2026-12-18'.` | Developer error text shown to users | 🟠 |
| "Japan 2 nights" | `nights must be a whole number from 3 to 10, got 2.` | Same: raw validator copy | 🟡 |
| "**3 friends**", "**for 2** from Delhi", "**2+2**, kids 4 and 7", "**hum do**", "2 **log**" | adults missing | Common ways of saying party size not understood | 🟡 |
| "pachas hazaar" | budget missing | Hinglish number words | 🟡 |
| "2 adults with a **6 month old** baby" | refuses: "months are not converted" | Parents have to work out that an infant is age 0 | 🟡 |
| "budget **5**" | ₹5 accepted | No sanity floor | 🟡 |
| "**Yogyakarta temples**" | `UNSUPPORTED_INTENT` | Classifier misfire ("Bali temples" and "Yogyakarta" alone both work) | 🟡 |
| "2 adults, 1 child" | "You mentioned 1 **children**" | Grammar | 🟡 |
| "I only need a hotel in Bangkok" | asks for departure city | Hotel-only intent not recognised | 🔴 (product gap) |

**PRISM parser (`/api/prism/parse-request`), 9 cases:** about 5–10 ms each. Every result came back `READY` with no issues, including the wrong ones.

| Input | Patch | Problem | Sev |
|---|---|---|---|
| "**Paris** for 4 days" | `{days: 4, interests: [family]}`; reply "I've updated 4 days for **Bali**" | Unsupported city silently replaced by the default destination; "family" invented | 🔴 |
| "family trip to Singapore **with 2 kids**…" / "…2 adults **and a 5 year old**" | no children, no adults | Kids silently dropped (PRISM has no child field) | 🟠 |
| "Dubai 3 nights **luxury 5 star**" | `interests: [shopping]` | Hotel-quality selector exists but isn't set; "shopping" invented | 🟠 |
| "**wheelchair accessible** hotel in Singapore" | destination only | The "Verified Wheelchair Access" filter exists but isn't used; an accessibility need silently dropped | 🟠 |
| "Kyoto **next weekend**" | destination only | Date ignored, no follow-up question | 🟡 |
| "Bali honeymoon with spa **and pool**" | wellness | "pool" ignored | 🟡 |
| Replies | "Kyoto for Kyoto", "a active pace", "Bangkok, 4 days… for Bangkok" | Grammar and duplication | 🟡 |

There's also an inconsistency between the two parsers: the legacy one refuses "10 days" and asks for nights, while PRISM silently turns "3 nights" into "4 days".

---

## 5. Latency

### What the user waited for
| User action | Network | Felt like |
|---|---|---|
| Home page first paint (dev server) | FCP 632 ms, 108 module requests | OK, but then the intro starts |
| Understand My Trip | 19–121 ms | Instant |
| Find Holidays | 109–127 ms (+ alternatives 65 ms) | Instant |
| Change hotel list | 107 ms; thumbnails start about 770 ms later | Slight pop-in |
| Choose → preview / Apply | 68 ms / 64 ms | Instant |
| Confirm Holiday | 67 ms | Instant, but success is off-screen |
| Explore flexible dates | 100 ms | Instant |
| Explore & Change Cities | about 270 ms (lazy JS + data) | Fine |
| Clara command | about 500 ms choreography delay, then 3 calls of about 70 ms, then TTS **1.9 s** | Theatrical, slower than it needs to be |
| PRISM discover / Fill / amenity filter | 106 ms / 9 ms / 11 ms | Instant |
| **Skip to planner → form usable** | none | **Broken by click.** About 1 s by design, slower below 20 fps (6–9 s in my throttled pane) |

### Backend, 8 scenarios, cold (unique) vs warm (repeat)
| Scenario | `package-options` cold / warm | `trip-alternatives` | `date-prices` | Outcome |
|---|---|---|---|---|
| Thailand 3n couple, low budget | 113 / 75 ms | 37 ms | 46 ms | OVER_BUDGET |
| UAE 5n family | 115 / 74 | 40 | 5 | 2 options |
| Japan 6n (README) | 119 / 75 | 141 | 331 | 3 options |
| Japan 10n, 9 travelers | 10 / 9 | 228 | 17 | INFEASIBLE (seats) |
| Vietnam 10n solo | 161 / 90 | **504** | 367 | 2 options |
| Malaysia 8n group | 105 / 75 | 75 | 64 | 2 options |
| Indonesia 7n, ₹50 lakh | 9 / 9 | 69 | 50 | INFEASIBLE: "10 of 11 possible city plan(s) fail…" (technical wording) |
| Singapore 3n, ₹1,000 | 79 / 76 | 34 | 49 | OVER_BUDGET |

### Front-end weight (production build)
- First load of `/` is roughly **300 KB gzipped**: three-vendor 131 KB, react-vendor 45 KB, SceneCanvas 33 KB, PackagePanel 30 KB, RequestForm 20 KB, index 16 KB, CSS about 20 KB. About 165 KB of that exists only to drive the intro animation.
- Explorer Atlas chunk: 50 KB gzipped, plus a 311 KB (dev) world-shapes file to draw one country.
- Duplicate requests: `/api/saved-trips` fires twice after each search or select, `/api/prism/demo` twice on load, and `city-plan-options` twice when the atlas opens.

### Rate limiting (latent friction)
`/api/parse-trip-request` and `/api/prism/parse-request` are in the **heavy** tier (`backend/app/http_guards.py:35`), together with the solver and speech: 30-request burst, refilling at 3 per second per client. Parsing takes about 7 ms, so it doesn't need that protection. Live voice fill, auto search, alternatives, previews and Clara's sentence-by-sentence TTS all draw from the same bucket. My unthrottled probe got **55 of 85 responses as HTTP 429**.

---

## 6. Full friction register

| ID | Sev | Area | Friction | Evidence / pointer |
|---|---|---|---|---|
| F01 | 🔴 | Landing | "Skip to planner" doesn't respond to click or tap (desktop and mobile) | `hud.css:365` vs `:377-383`; click target `FORM.planner` |
| F02 | 🔴 | Product | No hotel-only booking; flights forced | §A3 |
| F03 | 🔴 | Product | PRISM can't book; only "Save trip" | §A7 |
| F04 | 🔴 | Clara | Auto-applies a large downgrade without confirmation; no undo; ignores amenity; speaks unprompted | §B4; no "undo" in `ItineraryConcierge.jsx` |
| F05 | 🔴 | NLP (PRISM) | Unsupported destination silently becomes Bali, status READY | §4 |
| F06 | 🟠 | Itinerary | Overnight airport wait in Cheapest / over-budget plans, unflagged | `engine/build.py:557-583` |
| F07 | 🟠 | Form | Only 1–17 Apr 2027 bookable, never explained; raw validator copy | §A2, §4 |
| F08 | 🟠 | Form | Placeholders mimic values (Adults 2, Budget 3,50,000) | §A2 |
| F09 | 🟠 | Landing | About 18 wheel ticks to the form; emergency-exit card; replays every visit | §A1 |
| F10 | 🟠 | Landing | Intro clamped at 0.05 s per frame, so it slows below 20 fps | `scene/choreography.js:82` |
| F11 | 🟠 | Brand | PRISM vs Wanderline vs "PRISM demo" vs "Original planner" | §A1 |
| F12 | 🟠 | Layout | Headline sliced behind the planner card at 1024×768 | §A1 |
| F13 | 🟠 | Budget | Tier hint promises 3★ when even the cheapest trip is a 2★ hostel and 2.3× over budget | `features/format.js:60` |
| F14 | 🟠 | Hotels | No filters, sort or map; verbose "also changes"; reused sample photos; heavy thumbnails | §A4 |
| F15 | 🟠 | Confirm | Final review lacks hotel, room, flights, cancellation; no traveler or contact step | §A5 |
| F16 | 🟠 | Confirm | Success card off-screen; over-budget card and "Edit the trip" persist after booking | §A5 |
| F17 | 🟠 | Booking record | Return transfer stored as "to Riverside"; flights labelled with the arrival city | `export/to_trip.py:_fill` |
| F18 | 🟠 | Options | Engineer-speak option descriptions, repeated three times | §B3 |
| F19 | 🟠 | PRISM | Jargon wall; supplier names shown; no child field; Days vs Nights | §A7 |
| F20 | 🟠 | NLP (PRISM) | Kids, quality, accessibility and dates dropped silently | §4 |
| F21 | 🟠 | NLP | "wait make it 3" silently ignored; "child 6, 350000" misparsed | §4 |
| F22 | 🟠 | Infra | Parse endpoints share the heavy rate-limit bucket; 429s under burst | `http_guards.py:35` |
| F23 | 🟠 | Mobile | Form inside a 237 px nested scroll box; illustration takes about 70% of the screen | §B6 |
| F24 | 🟡 | Form | Two mic buttons + Describe + Understand + Use Extracted = confusing, 3 clicks | §A2 |
| F25 | 🟡 | Form | Disabled buttons show no visible reason (hint is screen-reader-only) | §A2 |
| F26 | 🟡 | Form | Stale "Details added to the form…" message persists | §A5 |
| F27 | 🟡 | Copy | "version 2", "Velvet UK", "Delay resilience", "Copy ID", "Export JSON" | §A3–A4 |
| F28 | 🟡 | Suggestions | "Fly from another city" for a local; "4 nights is cheaper" after a hotel upgrade | §A3–A4 |
| F29 | 🟡 | Confirm | Raw UTC timestamp | §A5 |
| F30 | 🟡 | Lookup | Spaces rejected; internal IDs and UUID shown; JSON-only download; no surname check | §A6 |
| F31 | 🟡 | Options | View details vs Explore trip; "not saved yet"; no photos; unexplained diff chips | §B3 |
| F32 | 🟡 | Calendar | Best-date tile resembles "not verified"; disabled month arrows unexplained; mixed price references | §B5 |
| F33 | 🟡 | Atlas | No auto-rebalance of nights; can't extend the trip | §B5 |
| F34 | 🟡 | A11y | Invisible nav and form focusable during intro; "Choose" buttons unlabeled | §A4, §B1 |
| F35 | 🟡 | Landing | Planner flash (FOUC) on load overlapping the cue text | §B1 |
| F36 | 🟡 | NLP | Hardcoded "six days"; missed party-size phrasings; months→0; ₹5 budget; grammar | §4 |
| F37 | 🟡 | Perf | Duplicate requests; 150–220 KB images for 72 px thumbnails; 300 KB gz first load | §5 |
| F38 | 🟡 | Data | Hotel name typos in PRISM ("Sukhumvti", "Riversied"); "Riverside Riverside Inn" | §A4, §A7 |
| F39 | 🟡 | Kids | 4-year-old counted as a full seat or ticket ("4 seats", "4 tickets"); is child pricing modelled? | §B3 (question, not verified) |

## 7. What felt good (keep it)
- A real family sentence parsed perfectly in 19 ms, including "me, my wife" → 2 adults.
- Every change is previewed with its price delta and knock-on effects before it's applied (hotel drawer, atlas).
- The over-budget path is honest: it shows the real minimum, the gap, and an explicit acknowledgement checkbox at confirmation.
- PRISM's one-step Fill with Undo, and its verified-amenity filter.
- The backend never made me wait: almost everything returned in under 170 ms.

## 8. Limits of this test
- No real microphone, so "Speak to fill", "Dictate" and Clara voice input were not exercised. Only their network side (the speech status and speak calls) was observed.
- No screen-reader session. Accessibility findings come from DOM and accessibility-tree inspection.
- Animation timings were taken in an embedded pane rendering at about 2 fps, so treat the 6–9 s figures as a low-end-device indication. The code-level cause (frame clamp) is verified.
- Frontend timings come from the Vite dev server. Production weight was measured from a build, not served over a throttled network.
- One booking was made, in a copied database. Saved-trips management and Delay Rescue were only glanced at.

## 9. Reproducing
- The probes live in the session scratchpad, which is temporary: `nlp_probe.py` and `latency_probe.py`, with results in `nlp_results.json` and `latency_results.json`. Run them against a backend you can afford to rate-limit, keeping under 3 requests per second.
- **Setup notes found along the way:**
  - `local launcher configuration` "backend" starts `/Users/apple/Desktop/HackCellence`, a different copy of the project.
  - This repo's `.venv/bin/uvicorn` shebang also points at `HackCellence/.venv`, so `./start.sh` and the launch config can silently run the wrong code. Use `.venv/bin/python -m uvicorn` instead.
