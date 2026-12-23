# Plan and book a holiday in PRISM

Start with a holiday, a tour or a hotel. The navigation returns you to the most recent selection for the active holiday. You can compare a new destination without losing the package.

```mermaid
flowchart TD
    home([Home]) --> build[Build my holiday]
    home --> tours[Sightseeing or World Heritage]
    home --> hotels[Hotels and stays]
    home -->|Ask Clara for a holiday| build
    build --> options[Review holiday options]
    options -->|Choose a package| trip[Active holiday]
    trip -->|Add attraction on a day| tickets[Compare standard admission and supplier tickets]
    tickets -->|Choose one or several| check[Preview time, terms and party total]
    check -->|Apply after revalidation| trip
    check -->|Change ticket or date| tickets
    trip -->|Choose a stop or day| tours
    trip -->|Change flight| fares[Live TBO fares, best pick first]
    fares -->|Shows what else changes| check
    trip -->|Change hotel| rooms[Every hotel, filters on top]
    rooms --> check
    trip -->|Save more with another supplier| check
    trip -->|City, dates and adults| hotels
    tours -->|Clara or filters| offer[Pick a listing and review its terms]
    offer -->|Add to Day N, fits the day and budget| spot
    offer -->|Another day, or other visits move: asks first| check
    tours -->|Back to the holiday| spot[Highlighted item, coral for 8 s]
    spot --> trip
    tours -.->|Clara answers on this page and offers one link| tours
    offer -->|No holiday yet: Save for holiday| picks[Holiday shortlist]
    picks -->|Add to my holiday| check
    hotels --> compare[Select a feasible stay plan]
    compare -->|Browse tours for this stay| tours
    compare -->|Use this hotel in my holiday| rooms
    compare -->|Keep as separate stay| save[Save a PRISM itinerary]
    save --> picks
    picks -->|No package yet| build
    picks -->|Return to this package| trip
    picks -->|Matching city and catalogue offer| preview[Preview in linked stay]
    preview -->|Approve a feasible change| save
    trip -->|Confirm holiday| packageReceipt[Holiday reference]
    compare -->|Revalidate and confirm stay| stayReceipt[Stay reference]
    offer -->|Book tour only| review[Review a dated offer]
    picks -->|Book separately| review
    review --> source{Which inventory?}
    source -->|Planner catalogue| quote[Verify current quote and spots]
    source -->|Supplier archive| record[Check the exact recorded price]
    quote -->|Valid| confirm[Confirm demo booking]
    record -->|Valid| confirm
    quote -->|Unavailable or changed| review
    record -->|Missing or changed| offer
    confirm --> sg[SG- sightseeing receipt]
    sg --> lookup([Find booking])
    packageReceipt --> lookup
    stayReceipt --> lookup
    classDef core fill:#0f172a,color:#fff,stroke:#0f172a
    classDef action fill:#ffede7,color:#0f172a,stroke:#ff5a36
    class trip,home,lookup core
    class picks,offer,compare,confirm,spot action
```

## What follows you between screens

| Starting point | What happens on return |
| --- | --- |
| Build my holiday | The selected package reopens by ID. An unfinished form and unselected options stay in the current tab. Expired options require a fresh search. |
| Sightseeing | The last destination, filters, inventory and results page reopen. An explicit city or day opens a fresh search instead. |
| Hotels and stays | Opens on the city and dates of the open holiday. A saved itinerary reopens by ID. For an unsaved plan the app tries to restore the offer selection against a fresh search in the same tab. |
| Saved trips | Reopening a bookmarked package also restores the picks associated with that package on this browser. |
| Add a tour to a day | The holiday reopens at that item, lit coral for eight seconds. Clara keeps to the page you are on. |
| Find booking | Use the ten-digit reference for holidays or stays, or the SG- reference for a tour. Recent tour receipts can be reopened or downloaded. |

## Include a supplier ticket in the holiday

Open **Add attraction** on a day and use the filters on top (free cancellation, dinner, transfers and more) to bring matching visits up. Open the tickets under a landmark, select one and choose **Preview ticket**, or tick multiple attractions to preview them together. Check the schedule and the price for everyone before applying. The chosen supplier and terms appear in the itinerary and confirmed reservation. Changing a selection’s date clears its dated quote.

The picker uses dated PRISM catalogue offers for the same attraction and city. It also lists tours that exist only in the sightseeing catalogue. Attractions and tours with a supplier ticket that fits the day are listed first, then standard admission, then anything unavailable that day. If the day is already full, its other visits move to other times that day and none is dropped. The preview lists what moves. Supplier-only tours exist for Singapore, Dubai, Bangkok, Kyoto and Bali only.

A supplier-only tour has no standard admission. Its day is fixed to the dated ticket. The separate archive covers four historical dates and cannot supply April 2027 holiday prices. Standard admission has no listed supplier.

## Clara follows the page

Clara answers with the results of the page you are on. If your words ask for another page, she adds one link there and does not move you. On the home page your words choose the page, and the open tab settles anything unclear.

## How one supplier is chosen

Several suppliers often sell the same ticket or room. One rule chooses for the whole app: the lowest price wins, unless a seller with free cancellation costs at most 5% more. The holiday page, Sightseeing and Hotels & stays all show how many suppliers were compared and what the choice saves against the highest price.

## The demo route

About five minutes. The theme comes up at every step: many suppliers, one best choice, and the holiday still fits together.

| Step | Do this | Say this |
| --- | --- | --- |
| 1. Ask | On the home page ask Clara: “Book a holiday from Bangalore to Singapore for 2 adults, 7 nights from 10 April, under 3.5 lakh”. Choose **Find Holidays**, then **Choose this holiday**. | One sentence becomes a complete holiday that fits the budget. |
| 2. The holiday | Point at the 3D map and at “You save …” above Day 1. | Every ticket and room was compared across suppliers. |
| 3. Sightseeing | On Day 3 choose **Explore tours for this day**. Open a tour. Show the best seller on top and the other sellers under it. Choose **Add to Day 3**. | The same tour from several suppliers, one clear choice. Only days that work are offered. |
| 4. It fits itself in | The holiday reopens on the new visit, lit coral. The map gains a pin. If the day was full, the preview shows which visits move. | Nothing is dropped and the total updates. |
| 5. Hotel | Choose **Change hotel**. Tap **Breakfast included** and **Free cancellation**. Open “more prices for this hotel”. Choose one and show **Also changed automatically**. | One hotel, many sellers. The taxis follow the hotel. |
| 6. Flight | Choose **Change flight**. Show the live TBO list, best pick on top and impossible flights at the bottom. | Live TBO fares, checked against this holiday. |
| 7. Save more | Choose **Save ₹… more** if it shows, then **Apply change**. | The app looks for a better seller after every change. |
| 8. Book | Choose **Confirm Holiday**, then open the reference in **Find booking**. | One reference for everything. |
| 9. Behind it | Choose **How suppliers are matched**. | How the app knows two listings are the same thing. |

Before the demo, start the app with `./start.sh` at least two minutes early, because the TBO login takes about a minute. Open **Change flight** once for your dates so that the fares are saved. Read prices from the screen. They depend on the live fares.

A tour applied from Sightseeing, Clara or Add attraction is included in the holiday total and confirmation. If the sight is already planned, the ticket replaces that visit. Sightseeing offers only the days a tour fits. If it fits as planned and within the budget, it is added at once. If other visits must move, or you pick another day, the app shows the change first. A tour saved to the shortlist stays out of the price until it is added to a day. The package, stay plan and standalone tour have separate confirmations. Linking a stay preserves the package hotel. A shortlisted tour does not reserve a time slot. A PRISM stay plan can already include activities, so check its contents before confirming individual tours. Supplier snapshots supply recorded estimates only. Demo receipts do not charge a payment method, reserve supplier stock or guarantee admission.

Package and stay IDs and sightseeing receipts are backed by the server. The links between those records and unbooked picks live in the browser. Clearing browser storage or opening a package on another device will not transfer that shortlist.
