# Actual architecture

This diagram describes executable code, including the boundary between two planning paths. No external supplier API or supplier database exists in this repository. The PRISM JSON file is already in the application's canonical field format; it is not a vendor-specific ingestion adapter.

```mermaid
flowchart TD
  subgraph Files[Repository files]
    LC[data/catalog: eight legacy JSON datasets]
    PF[data/prism/bali.json: sample canonical supplier records]
  end
  subgraph Backend[FastAPI backend]
    Startup[main.py lifespan]
    Catalog[catalog/load.py: validate, index, process cache]
    DBInit[db.py: schema and additive migration]
    Ingest[prism/inventory.py: validate identity and metadata, normalize all-in INR, deduplicate]
    Match[prism/matching.py: property / room / experience groups and evidence]
    Ground[prism/planning.py: weighted rank + bounded enumeration + day scheduling]
    Legacy[engine/build.py and options.py: best-first search, bounds and independent validation]
    PAPI[/api/prism/demo, discover, ripple]
    LAPI[Legacy packages, changes, saved trips, lookup and read-only search APIs]
    Store[repositories: package JSON, bookmarks, immutable reservation snapshots]
    Caches[Process-memory search IDs and date-price caches]
  end
  SQLite[(SQLite: packages / saved_trips / reservations)]
  subgraph Browser[React 18 browser application]
    Proxy[Vite same-origin /api proxy]
    HTTP[services/apiClient.js: real fetch and errors]
    PrismState[prismState.js: in-memory selection, locks, previews and Apply]
    Booking[bookingStore.js: legacy requests and persistent package operations]
    UI[Existing Hud slots, search/card/timeline styles and PRISM comparison drawer]
  end
  Startup --> Catalog
  Startup --> DBInit --> SQLite
  LC --> Catalog --> Legacy
  PF --> Ingest --> Match --> Ground --> PAPI
  Ground --> Match
  PAPI --> Ingest
  Legacy --> LAPI
  LAPI <--> Store <--> SQLite
  LAPI <--> Caches
  Catalog --> Caches
  UI --> HTTP --> Proxy
  Proxy <--> PAPI
  Proxy <--> LAPI
  HTTP --> PrismState --> UI
  HTTP --> Booking --> UI
```

## Runtime contracts

- `frontend/src/App.jsx` chooses PRISM only for `?demo=prism`. Both modes use the same `Hud`, `SceneCanvas`, tokens and navigation. The native legacy form and package panel remain available at `/`.
- Vite proxies `/api` to `127.0.0.1:$BACKEND_PORT` (8000 by default). The UI uses the common API client; no production mock transport is present. `VITE_API_BASE_URL` is an explicit optional override; cross-origin deployment would need separately configured CORS.
- FastAPI startup validates/loads the legacy catalogue and initializes SQLite. PRISM requests then read their separate fixture. Sync routes execute in the framework worker pool; CPU-bound Python search is not a scalable asynchronous worker service.
- PRISM search returns actual grouped/ranked supplier objects, a selection and computed schedule/metrics. Hotel/activity preview posts the existing selection and change to `/api/prism/ripple`; the backend returns before/after/deltas/conflicts/alternatives. **Apply** adopts an eligible response in browser memory. It is deliberately not a database write.
- Refresh or Reset restores the PRISM baseline. Persisted legacy packages instead retain serialized items, dates, prices, versions and catalogue identity through SQLite. Original search-choice IDs are process-memory state and expire; choosing a legacy package is the persistence boundary. Legacy change preview tokens are deterministic hashes of version/proposal data, not stored preview records; Apply recomputes inside the database transaction.
- Canonical property/room/experience IDs in PRISM are derived deterministic group IDs. Supplier IDs and individual rate conditions are retained; these are not relational supplier tables or a permanent cross-supplier identity registry.
- No live FX conversion, booking inventory, payment integration, learning model, embedding generation or LLM itinerary service is connected.

## Storage, transactions and caches

`backend/app/db.py` uses the built-in `sqlite3` driver and a per-operation connection. `HOLIDAY_DB_PATH` overrides the default `backend/app.db`; foreign keys are enabled on each connection. Explicit `BEGIN IMMEDIATE` protects read/check/write operations. See [DATABASE_AUDIT.md](DATABASE_AUDIT.md) for the actual schema, migration and restart/rollback results.

The legacy catalogue has a process cache; candidate caches live inside one planner run. Date-price cache keys include catalogue fingerprint, planner version, requirements and date. Search-choice and date-price caches are bounded and transient. PRISM currently rereads/revalidates the small fixture and recomputes matching/ranking per request; it has no embedding or database query workload. Measurements and limits are reported in [ALGORITHM_AUDIT.md](ALGORITHM_AUDIT.md) and `http_measurements.json`.

## Preserved UI boundary

The palette remains canvas `#F8FAFC`, ink `#0F172A`, accent `#FF5A36`, with Bricolage Grotesque/Inter typography and existing radii/spacing/button classes. PRISM adds native-style tables, room tabs and a focus-managed drawer. The original opening animation and shell have not been redesigned during this audit.
