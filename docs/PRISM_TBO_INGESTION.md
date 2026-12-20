# TBO directory reuse and hotel ingestion

19 December 2026 · [Previous measurements](PRISM_SEARCH_SCALE.md) · [Component graph](COMPONENT_GRAPH.md)

The earlier Dubai check spent 1,025 ms processing 48 rates. The two directory calls added 4,154 ms. This change addresses repeated directory trips and redundant processing within a hotel. Supplier availability keeps its own refresh policy.

## Operator workflow

In **Operator Console → Connectors**, choose the TBO endpoint and mode before pressing Run. Selecting an endpoint alone sends no supplier requests. All three operations use the existing authorized `POST /api/prism/connectors/tbo-staging-api/sync` route.

| Step | Mode and endpoint | Example `search_params` |
|---|---|---|
| Find Dubai in the UAE | `cache_first`, `city_list` | `{"CountryCode":"AE"}` |
| Select Dubai or enter the city code manually | `cache_first`, `hotel_static` | `{"CityCode":"115936","IsDetailedResponse":"true"}` |
| Check fresh availability for the selected city | `live_refresh`, `hotel_search` | `{"CityCode":"115936","CheckIn":"2027-04-12","CheckOut":"2027-04-14","GuestNationality":"IN","PaxRooms":[{"Adults":2,"Children":0,"ChildrenAges":[]}]}` |

Use the city code returned by the supplier. City results expose only code and name in the new `cities` field. Changing country clears previous selections. Choosing a directory city clears explicit hotel codes. A city-only search takes the first 100 distinct hotel codes in supplier order. Enter a shorter list of codes to narrow a search. The connector removes `CityCode` before sending the Search body.

## What stays fresh

- `cache_first` reuses a matching unexpired live directory. A miss uses the existing guarded supplier path. `live_refresh` explicitly fetches again and uses quota. `replay_only` never calls the supplier and can display an expired entry. With no parameters it can use the latest cached entry for the endpoint. The operator panel starts in replay mode.
- SQLite controls expiry and record identity. The default directory lifetime is seven days via `PRISM_TBO_STATIC_TTL_SEC`. Search has its own `PRISM_TBO_SEARCH_TTL_SEC` setting. Reusing a directory alone certifies no rate or inventory.
- [The connector](../backend/app/services/prism_connectivity.py) shares a hotel-code index between resolving city codes and filling missing hotel details. Its key includes database path and file identity, exact request key and recording timestamp. Each worker holds up to four indexes, each limited to 8 MiB of uncompressed source JSON. Decoded Python memory can be larger. Oversized directories remain usable through SQLite.
- When a city is known, only its latest matching directory is considered. Code-only requests can consult up to five recent directories. Live enrichment excludes expired and fixture entries. Clearing the replay cache drops local decoded indexes. Other workers check SQLite metadata before reuse.

## Ingestion changes

| Area | Behavior |
|---|---|
| [TBO adapter](../backend/app/prism/adapters.py) | Each nested rate keeps its hotel fields, own room and applicable search context. Previously each record also contained every sibling room. This removes quadratic copying of room arrays. The full scrubbed response remains in the connector replay cache. Existing stored records stay readable. The first new ingest can create a new raw version because the envelope changed. |
| [Preparation](../backend/app/services/prism_ingestion.py) | The raw JSON used for hashing goes directly to persistence. The complete batch still receives its own fingerprint. Quarantine replay restores the stay and original fallback offer ID. |
| [Matching](../backend/app/prism/matching.py) | Group candidate rooms by parsed category, bed and positive occupancy. Preserve each group's known property, smoking policy, view and size extremes. Missing critical attributes and ambiguous matches remain separate. Distinct room groups can still require pairwise review. |
| [Persistence](../backend/app/repositories/prism_catalogue.py) | Batch-read existing offer metadata by ID. Keep raw provenance checks for unchanged normalized offers. Reuse mapped rooms for commercial-only TBO rate updates and preserve quote versions. |
| [Relational writes](../backend/app/repositories/prism_relational_sync.py) | Reuse supplier and policy IDs within each property. Leave unchanged mapped neighbors' rate plans alone. Write nightly history and current rows in batches of up to 512, with one watermark update per set of rates inside the same transaction. No schema migration. |

## Verification

```sh
.venv/bin/python scripts/tbo_live_bench.py --search-check --hotels 10 --check-in 2027-04-12
```

This check uses verified HTTPS and an isolated SQLite copy. It requests cache-first directories, searches for two adults for two nights, blocks outbound transport during repeat directory checks, and verifies offline replay plus indexed lookup and nightly-price parity across two budgets. Cold directory calls and the live search consume staging quota. No Air or booking operation is performed. The temporary database and its cache are discarded after the check.

The operator response exposes `ingest_timings_ms.prepare` for adapter extraction, validation and fingerprints and `ingest_timings_ms.persist` for matching and transactional persistence. Total ingestion also includes replay bookkeeping. The timings depend on supplier payload, machine load and cache state.

### Single verification pass on 19 December 2026

The [earlier check](PRISM_SEARCH_SCALE.md) and this pass each searched the first ten Dubai hotel codes for 12–14 April 2027, two adults, and returned eight hotels with availability and 48 room rates. All 48 rates were inserted and none quarantined in the new pass. The supplier listed 29 cities and 5,338 distinct Dubai hotel codes. Only ten codes went to Search.

| Measurement | Earlier observation | Updated observation |
|---|---:|---:|
| Cold city directory | 1,747 ms | 1,199 ms |
| Cold hotel directory | 2,407 ms | 2,520 ms |
| Repeat city directory | Unmeasured | 1 ms, zero supplier calls |
| Repeat hotel directory | Unmeasured | 1 ms, zero supplier calls |
| Live Search round trip to TBO | 3,208 ms | 2,866 ms |
| PRISM work during Search | 1,041 ms | 116 ms |
| Ingestion within PRISM work | 1,025 ms | 96 ms |
| Total live Search excluding directories | 4,249 ms | 2,982 ms |
| Exact offline Search replay | 2 ms | 1 ms, zero supplier calls |

Preparation and fingerprinting took 16.7 ms. Matching and database work took 78.8 ms. Local discovery took 179 ms and 63 ms for ₹200,000 and ₹210,000 respectively. Both budgets produced three plans with identical nightly prices across all 48 available live rates. The indexed lookup returned the expected property ID.

The 91% reduction in observed ingestion time compares two individual runs. Supplier responses, machine load and cache state can vary. These observations do not establish sustained throughput, latency percentiles or the contribution of any one code change. The upstream round trip accounted for about 96% of the updated live Search time.

The same pass completed 19 focused backend tests, nine frontend tests, the production build and `git diff --check`. Coverage includes expiry, fixture isolation, explicit refresh, city scope, independent raw history, repricing, quarantine repair, room compatibility and rollback. Starlette warned about the TestClient transport and Vite flagged the existing 516.12 kB minified Three.js vendor chunk.
