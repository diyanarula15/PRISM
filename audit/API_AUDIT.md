# API and integration audit

## PRISM contract and observed behavior

The three PRISM handlers in `backend/app/routes/prism.py` load and normalize the Bali fixture on every valid request. They invoke matching, scoring and planning in `backend/app/prism/planning.py`. They make zero SQL statements after startup. Each route ran with a test guard that failed on opening any SQLite connection. There is no PRISM booking, write or session endpoint.

| Method and path | Input and business logic | Response and tested status |
|---|---|---|
| `GET /api/prism/demo` | No body. Runs discovery with the default Bali preferences. | `200` with demo disclosure, normalized preferences, ranked hotel and experience groups, feasible `plans`, nullable `recommended` and diagnostics. Repeated responses were equal. Missing fixture returned `503 {message}`. |
| `POST /api/prism/discover` | `Preferences` JSON object. Destination must be Bali. Calendar date `YYYY-MM-DD` from 2000 through 2100, 3–7 days, 1–4 adults, 1,000–10,000,000 INR, allowed interest and pace values, Boolean flexible cancellation and finite minimum quality in [0, 5]. `{}` uses defaults. | Same `200` shape as demo. Tiny budget and empty catalogue yield empty plans and null recommendation. Unknown fields, invalid type, malformed body, impossible dates and nonfinite numeric values returned `422 {message}`. Invalid catalogue shape returned `503 {message}`. |
| `POST /api/prism/ripple` | `RippleRequest` with preferences, selected hotel offer ID, 1–12 selected experience IDs, optional lock IDs, hotel or experience change kind, proposed offer ID and optional replaced offer ID. It evaluates the current and attempted selection, changes local logistics and pricing, computes deltas and suggests alternatives. | `200` with `before`, `after`, `delta`, `explanations`, `alternatives`. An attempted infeasible plan has structured violations. Unknown IDs and invalid replacement or lock references return `422 {message}`. Malformed fixture JSON returned `503 {message}`. |

Schema annotations expose `Preferences` and `RippleRequest` in OpenAPI. Success payloads are returned as dictionaries. Their nested response models are established by the engine and regression checks, without typed FastAPI response validation. Unavailable inventory responses omit server paths and raw records. Malformed request failures omit the rejected raw values. IDs reported as unknown come from the caller's bounded selection fields.

Baseline checks found that invalid JSON syntax used FastAPI's unrelated `detail` envelope, invalid UTF-8 used `400 detail`, numeric strings were coerced, and malformed sample records or nonfinite extension values could give `500`. Route-specific handling now applies the documented `422 {message}` shape to invalid bodies and `503 {message}` to an unavailable inventory file. The fixture loader removes structural failures and makes invalid optional values unknown. Valid sample values remain readable in the supplier groups.

## Endpoint inventory

Enumerated from `app.routes`, descending through FastAPI 0.162.5's included routers and adding their prefix. Cross-checked against `app.openapi()['paths']`. There were 31 `/api` operations and four framework documentation paths. The table describes implemented response behavior and storage dependencies. The direct probe sampled all 31 except `confirm`, which was covered by the isolated simulator tests. The directly sampled status can be one of several documented branch outcomes.

| Method and route | Input and response | Runtime dependencies and status behavior |
|---|---|---|
| `GET /api/health` | No input. Catalogue health and collection counts. | Cached original catalogue. `200` observed. `503` on catalogue exception if handler runs. The lifespan usually rejects a missing original catalogue before serving. |
| `GET /api/meta` | No input. Airports, destinations, allowed dates, night limits and traveler cap. | Cached original catalogue. `200` observed. |
| `POST /api/validate` | Trip JSON, `mode=INITIAL` or `EDITED`. Returns `{valid,violations}`. | Catalogue and trip rules, no database. `200` for a structurally valid trip with optional rule failures. `422` with schema violations or request validation errors. The invalid empty trip was verified. |
| `POST /api/packages` | Original trip fields `departure`, `country`, `start_date`, `nights`, `adults`, `child_ages`, `budget`, optional objective. Returns planning status, reasons and a package view when found. | Legacy planner, catalogue, SQLite write for accepted package. `201` observed for a valid trip, `200` with no package for infeasible or incomplete searches, `422` invalid request, `500` invalid planner result. |
| `GET /api/packages/{package_id}` | ID to saved package envelope. | SQLite read and catalogue description lookup. `200` and `404` observed, `500` for unreadable saved package. |
| `GET /api/packages/{package_id}/export` | ID to trip JSON attachment with validation headers for a planned package. | Reads saved package or booked snapshot, validates planned exports against catalogue. `200` observed, `404` unknown and `500` unreadable. |
| `GET /api/packages/{package_id}/options` | ID and query `kind`, `stay_id` or `item_id` as needed, optional `date`. Returns alternatives, command and applicability information. | Reads package and original inventory. `200` observed, including some results with no usable options. `404` unknown ID, `409` locked package or `422` invalid query. |
| `POST /api/packages/{package_id}/delay-scenarios` | ID and `base_version`. Response is a sweep over simulated delays. | Reads package and original catalogue. `200` observed, `404` unknown, `409` stale version or `422` invalid request. |
| `POST /api/packages/{package_id}/preview-change` | ID and versioned change command. Returns validity, proposed package, cost change, reasons and preview token. | Reads package, computes through change engine. `200` for a preview including structured infeasibility, `404` unknown, `409` stale or locked except read-only booked delay, `422` malformed. Malformed and successful cases tested. |
| `POST /api/packages/{package_id}/apply-change` | ID and versioned change command with optional preview token. Returns edited package and change summary. | Catalogue and immediate SQLite update transaction. `200` increments version, `404` unknown, `409` stale/outdated/locked, `422` invalid data or change. Malformed and successful cases tested. |
| `POST /api/packages/{package_id}/confirm` | ID and positive integer `base_version`. Returns booked package ID, reference, total, timestamp and trip snapshot. | Catalogue checks and immediate SQLite transaction for simulated confirmation. `200`, `404` unknown package, `409` package or catalogue conflict, `422` invalid request or candidate, `503` storage or reference allocation failure and catch-all `500`. Existing isolated tests exercise local simulation. |
| `GET /api/reservations/{reference}` | Ten ASCII digits. Returns booking envelope with immutable trip. | SQLite lookup. `200` for a simulated reservation. `422` invalid and `404` unknown were directly observed. |
| `GET /api/reservations/{reference}/export` | Same reference, returns trip JSON attachment. | SQLite lookup. `200` for a simulated reservation, `422` invalid and `404` unknown. Valid and invalid paths covered by simulator tests, unknown directly probed. |
| `POST /api/date-prices` | Original trip fields with optional start and end range. Returns date cells with feasible, infeasible or incomplete outcomes and proven-price fields. | Original planner, catalogue, process-local price cache, no DB. `200` observed for a one-day range, `422` invalid trip or range and `503` concurrent calculation busy. |
| `POST /api/trip-alternatives` | Original trip fields. Returns proposed request changes and proven minimum information where available. | Catalogue and original planner, no DB. `200` observed, `422` invalid and `503` concurrent search busy. |
| `GET /api/attractions/{attraction_id}` | Attraction ID to description, hours, admission, image and map links. | Catalogue and image metadata. `200` and `404` observed. |
| `GET /api/attractions/{attraction_id}/image` | Attraction ID to JPEG. | Catalogue and path-confined local file. `200` and `404` observed. |
| `GET /api/hotels/{hotel_id}` | Hotel ID to detail, rooms, sample photo and map links. | Catalogue and local image metadata. `200` and `404` observed. |
| `GET /api/hotels/{hotel_id}/image` | Hotel ID to JPEG. | Catalogue and path-confined local file. `200` and `404` observed. |
| `GET /api/photo-credits` | No input. Credits rows or empty array. | Parses local attribution file. `200` observed. |
| `POST /api/packages/{package_id}/save` | Existing planned package ID and optional name. Returns bookmark card. | Immediate SQLite write. `201` first save observed, `200` repeated save, `404` missing package, `409` already booked and `422` malformed name/body. |
| `GET /api/saved-trips` | No input. `{trips:[...]}` including empty list. | SQLite join of bookmarks, packages and reservations. `200` observed. |
| `PATCH /api/saved-trips/{package_id}` | Existing bookmark and printable name. Returns updated card. | Immediate SQLite write. `200` observed, `404` missing, `409` already booked, `422` invalid name/body. |
| `DELETE /api/saved-trips/{package_id}` | Existing bookmark ID. Empty response. | SQLite delete limited to bookmark. `204` observed, `404` missing. |
| `POST /api/package-options` | Original trip fields and optional objective. Returns option summaries and search ID when found. | Catalogue and original multi-option planner, process-local search store. `200` OPTIONS observed. Fallback uses package planning response, including a possible `201` persisted over-budget package and `422` invalid input. |
| `POST /api/package-options/{search_id}/select` | Search ID, option ID, optional over-budget acceptance. Returns saved package envelope. | Process-local option store and SQLite write. `201` first selection, `200` retry, `404` expired search or missing option, `409` missing over-budget acceptance, `422` invalid input and `500` invalid planner result. Expired search observed directly. |
| `GET /api/packages/{package_id}/city-plan-options` | Planned package ID. Returns city and night-split editor data. | SQLite read and catalogue. `200` observed, `404` missing, `409` already booked and `500` unreadable. |
| `POST /api/parse-trip-request` | Travel text, optional ISO reference date and timezone. Returns extracted fields, ambiguities and missing-field diagnostics. | Catalogue and rule-based language parser, no DB. `200` observed, `422` invalid request. |
| `GET /api/prism/demo` | Default sample preferences → discovery. | Sample fixture and planner. `200` and `503` observed. |
| `POST /api/prism/discover` | Preferences → discovery. | Sample fixture and planner. `200`, `422` and `503` observed. |
| `POST /api/prism/ripple` | Current selection and requested change → priced plan comparison. | Sample fixture and planner. `200`, `422` and `503` observed. |

FastAPI also exposes `GET` and `HEAD` for `/openapi.json`, `/docs`, `/docs/oauth2-redirect` and `/redoc`. The health and shared-trip validation routes have no production frontend call sites in the inspected source. Health supports service checks, and the validator is available to export consumers and tests.

## Browser wiring and error paths

- `frontend/src/features/prism/prismState.js` calls each PRISM endpoint by its relative `/api` path using the real shared `request()` helper in `frontend/src/services/apiClient.js`. Request cancellation guards against stale search and preview responses. Response-backed comparisons feed the browser state. Applying a feasible PRISM preview updates that state. The next preview sends its current selection and locks back to the server. Refresh clears this browser store and reset re-fetches the default.
- Vite's development and preview server both proxy `/api` to loopback using `BACKEND_PORT`, with 8000 as the default. `VITE_API_BASE_URL` exists in the shared client for cross-origin deployments. The FastAPI app configures no CORS middleware. A supplied cross-origin preflight was observed at `405` without `Access-Control-Allow-Origin`. The same-origin demo path uses the proxy and requires no CORS configuration.
- The client translates connection failure to a status-0 `ApiError` and shows an error with a retry. A structured PRISM inventory failure is shown from the server's `message`. Other 5xx failures use the shared generic fallback. There is no client fallback to an invented itinerary.
- SQL repository queries bind IDs and payloads as parameters. Photo handlers resolve IDs through the local catalogue and constrain resolved files to the image directory. PRISM loads only its fixed file path. Legacy accountless package, reservation and bookmark APIs have no per-user authorization or rate limiting. Access should stay local during this demo. No supplier credentials or payment information are part of the PRISM request contract or sample responses. Data supplied as sample extension metadata is returned to the caller.

## API timings and observed test runs

Five successful serial requests per route after a warm-up on the 11-hotel, 10-experience fixture. Recorded with Python 3.14.0, macOS 26.5.1 arm64, SQLite 3.50.4 and FastAPI `TestClient`. This includes server handling and response serialization without a network hop. Ripple input changed a valid selected hotel to another available priced offer.

| Operation | Median | Range | Response size |
|---|---:|---:|---:|
| `GET /api/prism/demo` | 155.90 ms | 148.67–161.61 ms | 52,454 bytes |
| `POST /api/prism/discover` | 172.88 ms | 166.63–201.85 ms | 52,454 bytes |
| `POST /api/prism/ripple` | 29.10 ms | 28.50–30.85 ms | 30,329 bytes |

See [database evidence](DATABASE_AUDIT.md) for the independent process restart test and [test command results](TEST_RESULTS.md) for integrated runs. The initial direct `app.routes` enumeration errored on FastAPI's `_IncludedRouter`. The recursive enumeration and OpenAPI cross-check both succeeded afterward. The first post-hardening focused regression run passed 82 tests and failed one arithmetic unit test whose synthetic rows lacked offer identity. Supplying valid unique identities preserved the assertions and the expanded run passed 159 tests. With malformed UTF-8 and the INR-only component display covered, the final focused run passed 160 tests with one existing Starlette TestClient deprecation warning in 44.29 seconds.
