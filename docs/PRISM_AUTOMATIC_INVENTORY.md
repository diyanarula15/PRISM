# PRISM automatic supplier checks

## Local demo

Start both processes with `./start.sh`. PRISM needs the backend and its local data to run. Internet access is optional. The app never asks travelers to pick a data source.

| Action | Online behavior | If unavailable |
|---|---|---|
| Submit **Hotels & stays** | Check the exact destination, dates and adults against TBO staging. Rank the combined catalogue with the existing planner. | Plan with local inventory. |
| Open **Change flight** on a full trip | List every one-way TBO Air fare for the saved route and date, best pick first. A fare can be put into the holiday through the normal preview. | Keep the sample flights and previews. |
| Open a saved trip, reset a form, or explore Delay Rescue | Read local data. Delay Rescue simulates delays of one to four hours. | Same behavior. |

The full-trip engine inherited from Wanderline still handles Atlas routes, personalization, package edits, exports and saved reservations. The multi-supplier engine owns hotel discovery, Travel DNA and ground itineraries. Both sit under PRISM. The two persistence models remain separate. Avoid converting saved packages to ground itineraries because the latter cannot represent every package component.

## Configuration

The backend launcher reads the gitignored `.env.tbo.local` at the repository root. Exported values take precedence. Only the backend receives the supplier settings. Direct uvicorn deployments must provide their own environment. Without configuration the app uses local data.

- The existing server authorization flag is `PRISM_ENABLE_LIVE_CONNECTORS=true`.
- Hotels use `PRISM_TBO_STAGING_BASE_URL` and either `PRISM_TBO_STAGING_USERNAME` with `PRISM_TBO_STAGING_PASSWORD`, or `PRISM_TBO_STAGING_API_KEY`. The launcher upgrades old HTTP hotel URLs to HTTPS. The transport requires HTTPS.
- Air uses `TBO_AIR_AUTH_URL`, `TBO_AIR_USERNAME` and `TBO_AIR_PASSWORD`. Only the HTTPS ValidateAgency endpoint on xmloutapi.tboair.com is accepted. Credentials and tokens stay on the server.
- Automatic checks are scoped to the loopback demo. Forwarded requests, disabled operator access and token-protected deployments use local inventory on traveler routes. The operator console retains its protected sync controls.

## Contract and limits

The UI sends `X-PRISM-Search: 1` on explicit searches. This signals user intent. The backend separately checks local access and configuration. No search is triggered by page load, URL hydration, autocomplete, voice drafts or background itinerary revalidation.

**Stays.** `POST /api/prism/discover` retains the existing preferences body. It returns `X-PRISM-Stay-Source` (live, cached or local) and a timestamp in `X-PRISM-Stay-Checked-At` when known. The label covers the supplier check. Individual plans can still select sample offers. Only the destination country, city or hotel codes, dates and occupancy reach the hotel supplier. The demo assumes Indian nationality, one room, adults only and arrival within 365 days. It uses an exact city name match and checks the first ten distinct hotel codes. A three-day plan prices two nights. Live quotes are filtered by guest count before the planner picks a price.

The existing [TBO connector](PRISM_TBO_INGESTION.md) checks unexpired matching responses before spending quota. The default directory and rate cache lifetimes are seven days and one day respectively. Automatic searches exclude fixture replays, never use the finale reserve and make at most one attempt per step. Matching concurrent requests share work. A different request while busy uses local data. After eight seconds a pending check can finish warming the next search while the current search proceeds locally. Repeated failures for the same request cool down for 20 seconds.

**Flights.** Change flight lists live TBO fares with the best pick on top, sorting, a nonstop filter and flight details in a dropdown. Fares that cannot work with the holiday are at the bottom with one short reason. Sample flights follow. The browser stops waiting for a slow answer and offers a manual retry.

`POST /api/packages/{id}/flight-options` accepts only `direction` (arrival or return) and `base_version`. The backend reads the saved leg, verifies the version, and sends airport codes, travel date and passenger counts with an Indian point of sale. The local demo supplies the IPv4 loopback address and PRISM client label. Forwarded addresses and browser fingerprints are excluded. [TBO Air Search](https://xmloutapi.tboair.com/Help/ApiDetails/POST-api-apiVersion-Search-Search) results show airport-local times and the supplier's party fare and currency. The login takes about a minute, so it runs at start-up and is reused until TBO refuses it. Answers are kept in memory for 15 minutes, and the last good answer per search is saved for a day. The per-process allowance is 60 calls per rolling hour including the login. When there are no fares, the response says why. Multiple backend workers would need a shared Air quota before public deployment.

The [Air API directory](https://xmloutapi.tboair.com/Help) does not establish an operational delay feed. A missing flight in a search cannot establish a delay or cancellation. A fare chosen by the traveller joins the holiday at the price TBO returned, converted to INR. It is not quoted again before the local confirmation, and nothing is ticketed. All confirmations stay local.
