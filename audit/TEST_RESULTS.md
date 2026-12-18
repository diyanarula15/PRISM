# Executed verification and failures

The later [extended reliability review](SMOOTHNESS_REVIEW.md) supersedes the totals below: **1,043 backend tests and 263 frontend tests passed**, with successful production build and expanded browser checks. The earlier runs below remain as audit history.

Audit date: 18 November 2026. Runtime: macOS 26.5.1 arm64, eight reported logical CPUs, Python 3.14.0, SQLite 3.50.4, Node 26.7.0, npm 11.19.0. The supplied virtual environment and frontend dependencies were used. Machine context is recorded in `runtime_context.json` and benchmark JSON files. Results below are executions during this audit, not copied from the earlier implementation report.

## Final integrated results

Commands run from the repository root unless a directory is shown.

| Command | Actual result | Evidence |
|---|---|---|
| `PYTHONPATH=backend .venv/bin/python -m pytest backend/tests -q` | **1,014 passed**, one existing Starlette/httpx TestClient deprecation warning, 110.78 s; exit 0 | [backend-final.log](backend-final.log) |
| `cd frontend && npm test -- --reporter=dot` | **185 passed**, 20 files, 11.12 s; exit 0 | [frontend-final.log](frontend-final.log) |
| `cd frontend && npm run build` | **Passed**, 137 modules, 7.46 s; main JS 923.79 kB / 260.19 kB gzip. Vite warns that a chunk exceeds 500 kB; exit 0 | [build-final.log](build-final.log) |
| `PYTHONPATH=backend .venv/bin/python -m pytest backend/tests/test_audit_integration.py -q` | **1 passed**, one existing warning, 1.82 s; default scoped comparison and unrestricted/date-price equality verified | [integration-scope.log](integration-scope.log) |
| `.venv/bin/python scripts/prism_smoke.py http://127.0.0.1:8018` | **Passed** actual search, nine priced hotel previews, experience replacement, delta arithmetic, reset; exit 0 | [http-smoke.log](http-smoke.log) |
| `.venv/bin/python scripts/audit_http.py http://127.0.0.1:8018` | **Passed** 35 measured warm local requests after baseline warm-up; every request returned 200 and checked ripple arithmetic | [http-final.log](http-final.log), [HTTP samples](http_measurements.json) |
| `.venv/bin/python scripts/audit_local.py` | **Passed offline checks**; installed Python requirements consistent. No credential-pattern matches in the scanned source files. No advisory vulnerability clearance implied | [security-local.log](security-local.log), [local findings](security_local.json) |
| `cd frontend && npm ls --all --json` | Exit 0; installed dependency tree resolves | [npm-tree.json](npm-tree.json) |
| `git diff --check` | Exit 0; no whitespace errors | Integrator final check |

Fresh initial baselines before hardening were 969 backend tests passed in 59.43 s and 182 frontend tests passed in 13.98 s: [backend-baseline.log](backend-baseline.log), [frontend-baseline.log](frontend-baseline.log). Different elapsed times reflect different test counts and concurrent audit work, not a controlled performance comparison.

Final idle warm localhost medians (seven sequential samples per operation): health 0.714 ms, metadata 0.915 ms, default discovery 74.434 ms, personalized search 90.537 ms and hotel ripple 21.436 ms. The last HTTP run also asserted `FOUND/search_complete=true` for the default and `INFEASIBLE/search_complete=true` for the exhaustively empty ₹1,000-budget request after a final clean restart. These HTTP measurements differ in method/load from the in-process multi-size algorithm benchmark; neither is a concurrency test.

## Actual launch and browser execution

The existing `backend/app.db` was not used for the running audit app. The documented launcher started both services successfully, waited for backend health and frontend readiness, and was stopped/restarted to load the hardened backend:

```sh
HOLIDAY_DB_PATH=/private/tmp/prism-audit.6H4j0A/audit.db \
BACKEND_PORT=8018 FRONTEND_PORT=5183 ./start.sh
```

Final browser command (the auditor enabled shell `pipefail` so `tee` did not conceal a Node failure):

```sh
set -o pipefail
PLAYWRIGHT_MODULE=/private/tmp/faultline-browser/node_modules/playwright/index.mjs \
PRISM_URL=http://127.0.0.1:5183 \
PRISM_SCREENSHOT_DIR=/private/tmp/prism-audit.6H4j0A/screenshots \
PRISM_VERIFY_ORIGINAL=1 \
node scripts/prism_browser_smoke.mjs 2>&1 | tee audit/browser-final.log
```

**Exit 0, wall time 2:02.50.** [Browser log](browser-final.log) contains desktop, mobile, outage-recovery and original-planner PASS markers. Both 1366×768 and 390×844 real-API journeys verify fixture-to-cell prices/policies, rooms, exact before/after/delta rows, dates/times, actual hotel and experience Apply, reversions, locks, feasible alternatives, refresh and repeat reset. Integer `BigInt` sums independently check financial amounts. Happy paths had no unexpected console errors. The two `net::ERR_FAILED` entries are intentional request-abortion fault injection; interception was removed before real-API retry.

The last additive capped-empty-result UI handling was added after this browser execution. It passed its component regression and the final 185-test suite/build; the shipped 21-offer dataset does not hit that cap. No physical-device, Safari, screen-reader, real supplier or real payment test was performed.

## Database, ingestion and API targeted executions

The final data/API command was:

```sh
PYTHONPATH=backend .venv/bin/python -m pytest -q \
backend/tests/test_audit_data.py backend/tests/test_prism_api.py \
backend/tests/test_prism_matching.py backend/tests/test_prism_planning.py \
backend/tests/test_package_store.py backend/tests/test_saved_trips.py \
backend/tests/test_reservation_transactions.py backend/tests/test_reservation_api.py \
backend/tests/test_change_api.py
```

**160 passed**, one existing TestClient warning, 44.29 s. New tests start two independent app processes on the same temporary SQLite file, create/read/preview/apply a real price-changing original package, rename a bookmark, restart and verify the exact saved package/export. They check orphan/duplicate rejection, rollback, integrity and failed-schema atomicity. PRISM routes run under a guard that rejects any SQLite connection after startup; observed SQL count is zero. Existing reservation tests simulate local records in disposable databases, never contact suppliers or payment services. The original database SHA-256 stayed unchanged; see `runtime_context.json` and [DATABASE_AUDIT.md](DATABASE_AUDIT.md).

All 31 registered API operations were enumerated and cross-checked with generated [openapi.json](openapi.json). The data auditor directly exercised all except confirmation in disposable TestClient state; confirmation behavior is covered by the isolated existing simulator suite. CORS preflight returned 405 without an allow-origin header, consistent with the actual same-origin-only setup. A first naïve route enumeration failed on FastAPI's included-router wrapper; recursive enumeration corrected the inspection procedure.

The first post-hardening focused run had **82 passed / 1 failed**: an existing price-only arithmetic fixture lacked the newly required supplier identities. The test was supplied with valid unique identities, keeping its amount assertions unchanged. The expanded run then had **159 passed**. Adding invalid UTF-8 and foreign-currency display coverage produced **160 passed**. This was a test-input compatibility correction, not weakening runtime validation.

## Algorithm executions and recorded failures

Reproducible commands:

```sh
PYTHONPATH=backend:backend/tests .venv/bin/python scripts/audit_algorithms.py
cd backend
../.venv/bin/python -m pytest -q \
tests/test_audit_algorithms.py tests/test_prism_matching.py \
tests/test_prism_planning.py tests/test_budget_search.py \
tests/test_package_options.py tests/test_g4_recommendations.py --tb=short
```

The final focused six-file run passed **113 tests** with one existing warning in 78.27 s. After the final additive status/city handling, `cd backend && ../.venv/bin/python -m pytest -q tests/test_audit_algorithms.py -k 'not generated' --tb=short` passed **8 tests** in 0.14 s. All of these tests are also in the final 1,014-test run.

The labeled 37-pair evaluation and performance script ran and wrote [matching_evaluation.json](matching_evaluation.json) and [algorithm_measurements.json](algorithm_measurements.json). Hotel/room/exact sightseeing-inclusion precision was 1.000 on this deliberately small synthetic set; recall .7143/.8000/.6000 and F1 .8333/.8889/.7500. This is not real-feed model quality. Sixteen generated catalogues and two timing witnesses matched independent exhaustive enumeration; the validator decides legality while the oracle independently enumerates selections and computes prices.

Audit history deliberately retains failures:

| Execution/probe | Failure and interpretation | Follow-up |
|---|---|---|
| Root-cwd pytest without `PYTHONPATH=backend` for matching/planning/budget/options | Four collection errors: `ModuleNotFoundError: app` | Correct backend cwd/environment; baseline 74 passed, one warning, 5.73 s |
| Initial new algorithm audit fixture run | 22 failures; 16 generated cases still had orphan availability/empty transfer catalogues, mixed with genuine product defects | Correct fixtures/oracle domain before interpreting algorithm results |
| Corrected pre-fix `tests/test_audit_algorithms.py --tb=short` | **6 failed / 16 passed**, 436.05 s | Reproduced city false merge, fabricated unknown-transfer fare, false cap infeasibility, incomplete reliability explanation, omitted cheaper overnight arrival and omitted feasible earlier intercity service |
| First combined fix run before scope/fixture reconciliation | **4 failed / 92 passed** | One old incomplete identity fixture plus three G4 expectations conflicted with newly unrestricted arrival candidates |
| First G4 scope reconciliation run | **1 failed / 46 passed / 16 deselected** | Price-landscape test still compared default comfort-domain card to unrestricted minimum; changed it to request explicit `MINIMUM_COST` |
| Interim final focused suite | **2 failed / 111 passed** | Old exact-note assertions did not allow the new required scope disclosure; retained cap-message assertions while checking the scope |
| Completed focused suite | **113 passed** | Default comfort remains; unrestricted minimum and scope claims are tested separately |
| Controlled original cap=0 probe against original and revised source | Original counted one candidate it had not evaluated; revised count is zero with incomplete status | Check-before-increment regression fix |

The original discrete minimum on the real six-night BLR–Japan request changed from ₹219,324 to ₹215,544 after the verified omitted-candidate fixes. No universal optimality or worst-case runtime proof follows from these finite tests.

## Frontend targeted failures and corrections

Initial PRISM component tests passed six cases, then **184 tests** in the first full frontend run. The final cap-empty-state regression brings this to **185**. Added coverage verifies hundredth-point fit/delta display, stale search responses, dismissed previews and incomplete-search retry/reset. New assertions did not replace the existing feasibility and lock tests.

Browser harness failures observed before the successful final execution were recorded rather than reclassified as passes: a 15-second startup response/DOM wait, a five-second standalone local-response probe, a keyboard assertion initialized at the wrong room button instead of the first focus stop, a calendar click racing the shared close-on-scroll behavior, and a 15-second injected-outage render wait. The DOM/error state and later local responses were inspected; the harness now waits for settled scroll, initializes keyboard position explicitly and allows 60 seconds for headless startup. No fabricated API or mock happy-path data was substituted.

## Security/tooling verification limits

`cd frontend && npm audit --json` **failed, exit 1**, because the sandbox could not resolve `registry.npmjs.org`; [npm-audit.json](npm-audit.json) records that failure. The proposed escalated command targeting the npm advisory endpoint was **rejected before execution by automatic approval review** because it would send dependency-tree metadata externally without specific export approval. It was not retried or bypassed. `pip_audit` is not installed; no Python advisory scan was claimed. Offline `pip check`, `npm ls`, SQL/path checks and source credential heuristics are separate checks, not substitutes for vulnerability advisories.

Socket/browser startup runs through the sandbox's normal reviewed local-execution permissions. Local test servers use loopback and a disposable database. Unrelated user presentation and `.DS_Store` changes were not modified or cleaned. Raw benchmark timings and headless elapsed times are measurements of this machine and workload only.
