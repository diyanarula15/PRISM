# PRISM search eligibility and request coalescing

Implemented 18 December 2026 · [Audit findings](VOYAGE_SEARCH_AUDIT.md) · [Component graph](COMPONENT_GRAPH.md)

## 1. A traveler can trust the search results

**Example.** A traveler entering “Dubai for two adults for four days with a pool and a gym” sees both requirements under **Required hotel amenities**. The application treats each parsed amenity as required. Uncheck an item to relax it, or use Undo after voice or text fill. The separate **Verified amenity filter** in Supplier X-Ray narrows the directory only. It never changes the submitted trip.

| Boundary | Contract |
|---|---|
| Form and legacy handoff | `format.js` and `itineraryActions.js` preserve multiple amenities as repeated `amenity` URL parameters. `prismState.js` also accepts comma-separated values. `PrismDemo.jsx` exposes removable requirements, remembers the submitted destination on error and retries the same preferences. |
| Request | `Preferences.required_amenities` accepts up to 16 labels of 1–120 characters. Omission or an empty list means no requirement. `normalize_amenity` folds aliases, then the validator deduplicates and sorts them. For example, gym becomes fitness and swimming pool becomes pool. Empty normalized codes and comma-containing individual labels are invalid. |
| Evidence | `prism_catalogue.verified_property_amenities` batches the canonical IDs through SQLite JSON1 on destination snapshot creation. Only `prism_hotel_amenities.status = 'available'` qualifies. A missing row, unresolved conflict or room-only inclusion cannot prove a property feature. Operator changes bump the property's destination revision. |
| Eligibility | `_Planner._offer_violations` requires all the selected codes. A single line exceeding the trip budget also fails. The final plan still has to pass combined cost, availability and scheduling rules. Ripple, What-If and save/update use the same planner. No automated constraint relaxation occurs. A missing hotel catalogue gets a different diagnostic from a failed requirement. |
| Prices | `_Planner._group_price` chooses the lowest eligible party cost and uses the offer ID as a deterministic tie-breaker. Compact, expanded and lazy groups expose the chosen offer's integer-INR `from_price`, `from_price_unit` and nullable `unavailable_reason`. Hotels show a per-room nightly rate, averaged for a varying stay. Activities use the reference available quote per adult or per group. The final itinerary uses exact stay and scheduled-day totals. |
| Exclusions | With no eligible rate, price and unit are null. The directory retains excluded groups for comparison and explains the exclusion. A null price stays null after expansion. Supplier X-Ray disables changes to ineligible offers. An eligible starting price does not guarantee that every combination with the current itinerary fits. |
| Lazy comparison | `prismApi.getPrismGroupOffers` sends comma-separated `required_amenities` and interests. Omitted interests use defaults. `interests=[]` explicitly clears all interests. Both parameters enter the validated preferences used for ranking and the ETag. New searches cancel pending group reads. Changed saved preferences trigger fresh discovery on revert. |
| Directory | The [indexed directory](PRISM_SEARCH_SCALE.md) retrieves one page of matching IDs for text or verified amenity filters and uses dated discovery prices. Failed lookups offer Retry. Drawer keyboard navigation includes inputs and selects. |
| Booking | Preferences persist with the itinerary. Revalidation resolves the current canonical property for the pinned offer. Lost evidence produces a restricted, unavailable line with `unverified_required_amenities`, null live total and null delta. Confirmation returns 409 `QUOTE_UNAVAILABLE` and checks the evidence again inside the write transaction. Existing confirmed receipts are immutable. |

### API example

Send the following to `POST /api/prism/discover?compact=true`.

```json
{
  "destination": "Dubai",
  "start_date": "2027-04-10",
  "days": 4,
  "adults": 2,
  "budget": 150000,
  "interests": [],
  "required_amenities": ["pool", "gym"]
}
```

The normalized requirement list is `["fitness","pool"]`. To expand a hotel group, use `GET /api/prism/groups/{id}/offers?kind=hotel&destination=Dubai&start_date=2027-04-10&days=4&adults=2&budget=150000&interests=%5B%5D&required_amenities=fitness%2Cpool`. Forward any non-default quality, cancellation, pace and Travel DNA settings too. Dubai requires a catalogue with Dubai inventory.

## 2. Concurrent requests share work

`GET /api/prism/demo` and `POST /api/prism/discover` use `ReoptimizationCache.resolve_http_discovery`. The worker checks the existing response cache and registers a pending result in the same critical section. The owner loads dated quotes, runs discovery and prepares JSON and gzip outside the lock. Callers choose their own encoding. Each successful request schedules its own telemetry, including the originating route and elapsed time.

| Situation | Observable behavior |
|---|---|
| First caller for an uncached fingerprint | `X-PRISM-Cache: MISS` |
| Caller joining a pending result | `X-PRISM-Cache: COALESCED`, same decoded body |
| Later cached response | `X-PRISM-Cache: HIT`, skips snapshot and solver |
| Different fingerprint | Independent work. Database path, destination revision, validated preferences, ranking version, mode, model fingerprint and compact flag participate in the key. |
| Owner fails | Waiting callers receive the exception through the existing route error handling. Cleanup releases the key for retry. |
| Capacity or timeout | Up to 64 distinct pending keys per worker. A new key at capacity or a follower waiting over 10 seconds receives HTTP 503 with `Retry-After: 1`. A timeout leaves the owner running. Existing rate limits still apply. |
| Invalidation | Global or destination-specific clears detach affected pending HTTP entries. Already-joined requests may finish. A late owner cannot overwrite the replacement HTTP entry. |

Inspect `REOPT_CACHE.snapshot_stats()` for `http_discovery_inflight` and cumulative `http_discovery_coalesced` joins, including joins that later time out. The HTTP span records `prism.http_coalesced`. This mechanism is process-local. Separate workers can still solve the same search, and waiting synchronous requests occupy thread-pool slots. No new database objects or external services are required.

## Regression coverage and boundaries

The single focused pass on 18 December 2026 passed 13 backend tests and 21 frontend tests. The production build and `git diff --check` passed. The backend used a temporary `HOLIDAY_DB_PATH`. The build retained the 516 kB Three.js chunk warning. TestClient reported a deprecation warning and Node reported an experimental localStorage warning.

- `test_prism_reaudit_fixes.py` exercises multiple requirements, aliases, operator evidence changes, save rejection, blocked confirmation, compact pricing and empty-interest X-Ray parity.
- `test_prism_wave2_optimizations.py` synchronizes four callers, checks one snapshot load and three joins, and exercises encoding, telemetry scheduling, failure recovery, key isolation, timeout, capacity and invalidation.
- `PrismDemo.test.jsx`, `EnrichmentRealityCheck.test.jsx` and `prismApi.rehydrate.test.js` cover handoff, retry, undo, price exclusions, directory paging and query serialization.

This work targets the first two audit priorities. The audit timings are the original baseline. No new latency or throughput claim follows from functional tests. See [priorities 3 and 4](PRISM_SEARCH_SCALE.md) for dated reuse and indexed retrieval. Distributed coordination and sustained load testing remain separate work.
