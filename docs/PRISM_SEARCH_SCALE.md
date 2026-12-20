# PRISM dated inventory and catalogue search

19 December 2026 · [Original audit](VOYAGE_SEARCH_AUDIT.md) · [Priorities 1 and 2](PRISM_SEARCH_FIXES.md) · [Component graph](COMPONENT_GRAPH.md)

## 3. Reuse the same stay across preference changes

A traveler can change budget, interests, pace or required amenities for the same stay. PRISM can reuse the nightly prices, experience dates and availability while it reapplies eligibility and ranking. A different stay or party size requires a separate lookup. Booking still checks current inventory and evidence in SQLite.

| Boundary | Behavior |
|---|---|
| [Catalogue repository](../backend/app/repositories/prism_catalogue.py) | Read the destination snapshot and quote watermarks in a SQLite read transaction. The existing hot quote repair path opens a fresh reader after it commits. Key the dated snapshot by resolved database path, destination, structural and price revision (global fallback), check-in, days, adults, effective and catalogue reference times, UTC calendar day and maximum IDs of both quote histories. |
| Clock and revisions | [HTTP discovery, group ETags and ripple](../backend/app/routes/prism.py) and [planner discovery and schedules](../backend/app/prism/planning.py) use the same dated revision. Route distances keep their existing base revision. Expiry follows the catalogue or explicit reference time used by the quote evaluator. A wall-clock day change refreshes the planning window. |
| Isolation | Private, in-memory Python marshal bytes retain tuple keys, integer weekdays and frozen sets. Each read decodes a fresh object, including the first response. No uploaded or persisted bytes enter this decoder. An invalidated base snapshot cannot repopulate its dated cache. |
| Limits | Each worker keeps up to 16 dated entries by default, at most 4 MiB per encoded entry. Larger results bypass storage. Set `PRISM_DATED_SNAPSHOT_CACHE_MAX=0` before startup to disable reuse. The `prism.quotes.overlay` span records `prism.dated_snapshot_cache_hit` when enabled. |
| Writes | Ingestion and operator edits must advance the affected revisions and invalidate touched caches. Quote history appends also invalidate the direct overlay by watermark, potentially across cities. Direct SQL edits without revision changes can leave higher-level response caches stale. |

## 4. Search hotels and experiences by name or supplier

Supplier X-Ray keeps the submitted destination and the trip's eligible prices. When the traveler enters text or selects a verified amenity, [PrismSupplier.jsx](../frontend/src/features/prism/PrismSupplier.jsx) requests one page of 10 IDs through [prismApi.js](../frontend/src/services/prismApi.js). The first text page waits 200 ms for typing to stop. A changed filter resets pagination and cancels obsolete requests. Failed reads expose Retry. Missing groups prompt a fresh trip search. Clearing all filters restores discovery order.

Example requests against a seeded PRISM server

```http
GET /api/prism/catalogue/hotels?destination=Bali&q=teak%20ubdu&amenity=pool&ids_only=true&limit=10&offset=0
GET /api/prism/catalogue/experiences?destination=Bali&q=monky%20forest&ids_only=true&limit=10&offset=0
```

- Both routes accept up to 200 query characters. Limit defaults to 20 and accepts 1–100. Offset is nonnegative. Responses include `total`, `limit`, `offset` and `items`. With `ids_only=true`, items contain only `canonical_id` or `experience_group_id`. Default responses retain full catalogue detail. Catalogue minimum prices are independent of the requested stay.
- [The index](../backend/app/prism/search.py) folds case and accents and requires every distinct term. Canonical names score 3, non-rejected hotel aliases and active experience variants score 2, and address, neighborhood, experience description and supplier evidence score 1. Per term, keep the best evidence plus 12 for exact, 8 for prefix, 4 for substring or 0 for a one-edit match. Rank an exact canonical phrase first, then descending total, folded name and stable ID.
- One- and two-character queries match prefixes. Longer terms use trigrams to find substring candidates. Alphabetic terms of 4–32 characters also allow one insertion, deletion, substitution or adjacent transposition after candidate blocking. Decimal tokens must match exactly. Fuzzy retrieval has no authority to merge records or approve an alias.
- [The repository](../backend/app/repositories/prism_intelligence.py) builds an index lazily for each database file, destination scope and entity kind at the current structural revision. Cold builds share 16 striped locks. Each worker retains up to 12 indexes. Unfiltered text searches can select a small ranked prefix with a heap. Combined searches apply SQL filters to the matching IDs before counting and paging. Each required amenity needs verified available evidence. Without text, the API orders by quality, name and ID.
- No schema migration or external search service is required. Cold build time and memory grow with indexed text. A broad query can still touch many postings. Initial discovery still ships group summaries. The audit's large-property and concurrent-load targets remain unmeasured.

## TBO staging and verification

[Follow-up on directory reuse and ingestion](PRISM_TBO_INGESTION.md) covers the updated staging check. The results below describe the earlier pass.

```sh
.venv/bin/python scripts/tbo_live_bench.py --search-check --hotels 10 --check-in 2027-04-12
```

[The check](../scripts/tbo_live_bench.py) reads local connector settings, uses verified HTTPS and discards its temporary SQLite copy. It requests the UAE city list, Dubai hotel codes and one availability search for two adults and two nights. The connector applies its quota checks and may retry a 502 or 503 once. The check makes no Air or booking calls. The copy's local quota counters are temporary. Supplier calls still consume staging quota.

After a successful response the check requires a replay of that exact cache key with zero further supplier calls. It checks the new ingestion run, property code, quoted time and nightly dates through local discovery at ₹200,000 and ₹210,000. The same property must be discoverable by name and the nightly prices must agree. A zero-rate response cannot pass on the strength of existing sample inventory.

Local regression coverage includes [dated quotes and offline supplier replay](../backend/tests/test_prism_dated_rates_and_calendar.py), [clock invalidation and directory search](../backend/tests/test_prism_reaudit_fixes.py) and [Supplier X-Ray paging and cancelled requests](../frontend/src/features/prism/EnrichmentRealityCheck.test.jsx).

### Observations from the single pass on 19 December 2026

| Check | Observed result |
|---|---|
| TBO staging over HTTPS | 29 cities returned. Dubai listed 5,338 codes. The first 10 were searched for 12–14 April 2027. Eight had availability. PRISM inserted 48 rates with zero quarantined. |
| Hotel Search elapsed | 4,249 ms total, including 3,208 ms upstream and 1,041 ms in PRISM. Of the PRISM time, 1,025 ms went to normalization, matching and persistence. City and hotel list requests took another 1,747 ms and 2,407 ms respectively. |
| Replay and local discovery | Exact replay took 2 ms with zero supplier calls. Discovery took 236 ms at ₹200,000 and 67 ms at ₹210,000. Both returned three plans and all 48 available live rates. Nightly prices and IDs matched. An indexed name search returned the selected property's canonical ID. |
| Regression pass | 10 focused backend tests and 19 frontend tests passed. The production build and `git diff --check` passed. Warnings covered Starlette's TestClient transport, Node localStorage configuration and the 516.12 kB minified Three.js vendor chunk. |

These are single observations with multiple caches active. They cannot isolate the dated cache's contribution or establish production latency percentiles. The 5,338 codes describe the supplier directory. The availability check covered ten hotels. For repeat searches the first opportunity is to reuse fresh city and hotel lists through the connector's existing cache policy. For cold searches, profile the 1,025 ms ingestion step before changing matching rules.
