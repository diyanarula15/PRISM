# VoyageHack multi-supplier audit · 18 December 2026

> Follow-up · [Implementation and acceptance criteria for priorities 1 and 2](PRISM_SEARCH_FIXES.md) and [dated reuse and indexed retrieval for priorities 3 and 4](PRISM_SEARCH_SCALE.md). The findings and measurements below describe the original baseline.

**Verdict — strong prototype, conditional demo release.** The most persuasive capability is showing how a seemingly cheaper offer changes the actual trip. The first priority is making the promise in the search box hold through results, comparison and confirmation. Repeating a cached search is already fast.

This review covers the local working tree, including untracked code. It combines source inspection, Chromium interaction, FastAPI requests, automated suites and synthetic evaluation. It does not certify a production deployment or live supplier integration. The [event listing](https://api.unstop.com/competitions/voyagehack-30-tbocom-1617332) describes a jury presentation. Its linked problem PDF was inaccessible. Priorities and proposed targets below are independent engineering judgments.

## Release gates

1. **Ship a reproducible submission.** At review time Git tracked zero files under `backend/app/prism/`. The PRISM frontend, routes, tests, data and CLI were also untracked. Review and include intended sources, model and fixture files explicitly. Exclude database backups, secrets, caches and local artifacts. Verify a clean clone in CI. The README still points to a removed navbar shortcut. Link directly to `/?demo=prism` from the submission and provide a visible multi-supplier entry on the homepage.
2. **Verify the dataset before the pitch.** On a new database, startup supplied only Bali. The hero advertised six destinations. Dubai returned `INFEASIBLE` with zero hotel groups and advice about constraints. Show actual coverage from the catalogue, distinguish “no inventory loaded” from “no eligible trip”, and preflight the six names and one successful search each. Use an isolated seeded demo database. See [startup](../backend/app/main.py), [fixture sync](../backend/app/services/prism_ingestion.py) and [hero](../frontend/src/hud/Hero.jsx).
3. **Decide who sees operator actions.** In the default production preview the visible Operator Console returned 403 on overview and match review. [The client](../frontend/src/services/prismApi.js) intentionally omits demo headers in production. Gate navigation by actual access, show a sign-in or access message, and rehearse the authorized operator path separately. Keep access checks enabled. Label sample data and simulated booking consistently, especially near “verified suppliers” and “live” wording.

## Search correctness comes first

| Priority and observed behavior | Change and acceptance test |
|---|---|
| **P0 · Requested pool is lost during planning.** “Dubai for two adults for 4 days from 10 April 2027 under 1.5 lakh with a pool” parsed correctly. The [store](../frontend/src/features/prism/prismState.js) retains only the first amenity for the directory. The equivalent planner request recommended property `hotel-at-dub-h094-r0-p0`, outside the 15 verified pool matches. This establishes missing verification, not absence of a pool. | Display removable chips for all requested amenities. Distinguish required from preferred. Carry required codes through [Preferences](../backend/app/prism/schemas.py), fingerprints, dated eligibility, X-Ray, changes, save and revalidation. Reuse the existing verified-available rule. Test two simultaneous requirements, conflicting evidence, and zero matches with an explicit relaxation. |
| **P0 · Price shown for unusable options.** Dubai, minimum quality 4.5, ₹150,000. Comparing compact and full results found 18 groups with a numeric starting price and zero eligible offers. Al Maha Inn showed ₹4,753. | In [compact_groups](../backend/app/prism/planning.py), compute the displayed minimum from eligible offers with consistent units. Return null and an exclusion reason otherwise. In [the directory](../frontend/src/features/prism/PrismSupplier.jsx), keep excluded inventory behind a separate toggle. Verify compact and expanded prices against the same offer IDs and stay dates. |
| **P1 · Scores change when opening X-Ray.** Clear all interests in Dubai. Offer `me-dub-e103-v0` scored 97.86 in full discovery and 72.86 in the lazy comparison. `me-dub-e093-v0` moved from 96.86 to 71.86. | [prismApi.js](../frontend/src/services/prismApi.js) omits an empty list, [apiClient.js](../frontend/src/services/apiClient.js) skips empty strings and [group_offers](../backend/app/routes/prism.py) restores defaults. Preserve explicit empty preferences with an unambiguous encoding. Assert identical scores, order and eligibility for missing, empty and populated interests. |
| **P1 · Directory can silently miss matches.** [PrismSupplier.jsx](../frontend/src/features/prism/PrismSupplier.jsx) fetches the first 100 verified results and treats errors as an empty set. It searches local summaries with up to three addresses and six aliases. The input disappears for small directories, including the four-property fresh Bali demo. | Offer search regardless of list size. Use one paginated server query combining destination, name, alias, supplier, neighborhood and amenities. Preserve ranking and dated eligibility. Test match 101, an alias beyond six, a supplier-only query, accents and punctuation, and a failed request with retry. The 100-result issue is a code finding beyond the measured city sizes. |
| **P1 · Wrong destination during waits and errors.** [loadDiscovery](../frontend/src/features/prism/prismState.js) clears discovery. [PrismDemo](../frontend/src/features/prism/PrismDemo.jsx) falls back to Bali when it is missing. | Render the submitted destination while pending or failed. Retain the last successful plan visibly marked as previous until the replacement arrives. Test a delayed Dubai response, failure and retry. |

## Performance evidence

Stress seed 42 produced **1,065,350 dated quotes**, 3,110 active offers, 157 canonical hotels, 10 suppliers and six destinations. The database was about 608 MiB. This tests deep rate histories. The largest observed city had only 27 hotel groups. It cannot establish search performance at a million hotels.

Local FastAPI TestClient elapsed milliseconds including background work. Startup warmed destination snapshots, then a default Bali demo ran. Each city used April 10 2027, four days, two adults, ₹150,000 and otherwise default preferences. Each row has one HTTP result-cache miss, five exact repeats and five distinct ₹1–5 budget increases. Other tests ran concurrently. These are indicative samples, not production percentiles.

| City | First miss | Repeat median | Budget edit median | Hotel groups |
|---|---:|---:|---:|---:|
| Bali | 72.5 | 2.4 | 66.3 | 26 |
| Bangkok | 83.4 | 2.6 | 66.5 | 27 |
| Singapore | 71.0 | 2.4 | 63.2 | 26 |
| Dubai | 124.3 | 2.4 | 76.7 | 25 |
| Kyoto | 105.4 | 2.2 | 70.1 | 26 |
| Jaipur | 80.0 | 2.4 | 63.6 | 27 |

Every city returned a plan under `restricted_candidate_set`. The search can be exact within retained candidates. Avoid promising a global optimum. Show how many suppliers and distinct properties were considered and which filters ruled others out. Compare selected winners against exhaustive solutions on small cases and larger offline candidate pools. Track missed feasible trips and the gap in price and fit.

**First optimization — coalesce identical in-flight searches.** Four synchronized Kyoto requests (seven days, active, ₹175,000) all missed, taking 534–732 ms each. The next hit took 2.9 ms. In a separate process, a single miss took 417 ms, including 31 ms loading the dated snapshot, 378 ms in discovery and 4 ms encoding. Add a bounded per-process in-flight map beside [REOPT_CACHE](../backend/app/prism/reoptimization.py), keyed by the existing HTTP fingerprint. One owner computes, waiters reuse the result. Recheck after acquiring ownership, release on failure, bound waits, and retain per-request telemetry. Test four callers, one solve, equivalent responses, failure recovery and unrelated keys running independently. Measure before adding distributed coordination.

**Second optimization — reuse dated work safely.** Two Kyoto budget edits took 61 ms each, with zero new DP calls and 29–30 ms in snapshot loading. Profile [the dated overlay](../backend/app/repositories/prism_catalogue.py) separately. Trial bounded immutable reuse keyed by database, destination revision, dates, occupancy, reference clock and all pricing inputs. Expire at the earliest freshness boundary. Keep booking revalidation authoritative. A lazy single-group fetch still loads the destination snapshot and constructs a planner. Six Dubai expansion probes took 21–24 ms each. Scope the read further only after demonstrating ranking parity.

**Third optimization — scale property retrieval independently.** The existing [catalogue query](../backend/app/repositories/prism_intelligence.py) uses substring LIKE, correlated alias checks and a count. No-match probes took roughly 0.4 ms on these small cities. Benchmark 1k, 10k and 100k distinct properties in one city with aliases, typos and common names. Compare the current query with a normalized token or FTS5 index, using shared normalization, scoped candidate IDs, stable pagination and exact reranking. Preserve operator merges, splits, rejected aliases and revision invalidation. Keep broad text matching separate from entity merging. Avoid adopting an external search service until measured load warrants it.

**Load test caveat.** A tight single-client loop hit HTTP 429. The timing run disabled throttling only in its isolated process. Rehearse several devices behind the venue proxy with normal limits. Record cache hits, misses, queue time, 429s, CPU, memory per worker, database write waits and browser time to usable results. Suggested initial gates at 10 concurrent users over 1,000 mixed requests on a declared host are p95 under 150 ms for directory search, 500 ms for four-day discovery and 1 second for seven-day discovery, with zero eligibility drift. These targets remain unverified.

## User experience and supplier quality

- Chromium production preview at 1366×768 and 390×844 completed Bali submit and Browse hotels, with no document overflow at those points. Results received focus. On mobile the search button started around y=1,439 on an 844 px screen. Put destination, dates, party and budget first, collapse advanced preferences and keep a reachable search action. Lead with “Compare stays by total trip cost” and show one offer comparison before the technical panels.
- The legacy homepage loaded. The README Japan family request returned package options in 218 ms, then 79 ms. Keep the packages path accessible and distinguish it from ground-only stays. The typed Kyoto request parsed correctly and Paris returned an actionable unsupported-city issue.
- The bundled adversarial suite contained 252 pairs and eight cluster scenarios. Hotel precision was 100% and recall 86.84% with five missed positives. Room precision was 100% and recall 90%. Experience classification accuracy was 96.15%. Overall 17.86% of pairs were uncertain. Keep the review queue, examine missed matches by failure reason and collect independently labeled supplier examples before changing thresholds. These results describe synthetic cases across splits.
- For the pitch, show one property with conflicting supplier names, a cheaper base rate overtaken by fees, a different room kept separate, then a swap whose transport cost changes the winner. Finish with evidence provenance and a simulated confirmation. Re-record exact prices on the chosen seed. The existing walkthrough assumes a particular fixture.

## Reproduction and coverage

Run from the repository root in a fresh shell. The CLI seed command must point to the throwaway file.

```sh
export HOLIDAY_DB_PATH="$(mktemp -d)/voyage.db" PYTHONPATH=backend
.venv/bin/python scripts/prism_db.py seed --profile stress --seed 42 --db "$HOLIDAY_DB_PATH"
.venv/bin/python scripts/prism_db.py validate-data --db "$HOLIDAY_DB_PATH"
.venv/bin/python scripts/prism_db.py evaluate-adversarial
```

For the price check, POST the following body to `/api/prism/discover?compact=true` and then with `compact=false`. Join hotel groups by ID and count numeric compact prices whose expanded offers all fail eligibility.

```json
{"destination":"Dubai","budget":150000,"min_quality":4.5}
```

For score parity, replace min_quality with `"interests":[]`, then GET `/api/prism/groups/{id}/offers?kind=experience&destination=Dubai&budget=150000` as the current client does. Compare scores by offer ID.

**Verification** — 1,205 backend tests passed with a TestClient deprecation warning, 311 frontend tests passed, 25/25 database checks passed, production build and Git whitespace check passed. The build flagged the lazy Three.js vendor chunk at 516 kB raw, 131 kB gzip. Keep its existing reduced-motion and network gates. Browser checks covered selected flows, with automated tests providing broader regression coverage. Live staging, supplier bookings, physical phones, speech hardware, an authenticated production operator session and sustained multi-worker traffic were outside this run.
