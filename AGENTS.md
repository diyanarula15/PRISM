# Project Instructions — Wanderline & PRISM (`/Users/apple/Desktop/TBO`)

These rules apply to **every chat and task** in this workspace.

## 1. Mandatory Knowledge Graph Prerequisite (`docs/COMPONENT_GRAPH.md`)

`docs/COMPONENT_GRAPH.md` is the authoritative **Connected-Components Knowledge Graph** for this repository (frontend, 3D scene/HUD, FastAPI routes, services, planning/NLP/PRISM engines, shared utilities, repositories, and SQLite tables).

- **Before making any plan, refactor, bug fix, or new feature:** You **MUST read `docs/COMPONENT_GRAPH.md`** first so you know which component calls what, where shared primitives live, what invariants hold, and where new features plug in.
- Do not guess call chains, API contracts, database tables, or state stores when they are documented in `docs/COMPONENT_GRAPH.md`; verify against the graph and then inspect the referenced source files directly.

## 2. Mandatory Update Rule for Major Changes

Whenever you complete a **major change**, you **MUST update `docs/COMPONENT_GRAPH.md`** before finishing your task. A change is considered major if it adds, removes, renames, or rewires any of the following:

- Backend or frontend modules/files or cross-layer call relationships
- FastAPI routes/endpoints (`backend/app/routes/`) or frontend API clients (`frontend/src/services/`)
- Services (`backend/app/services/`), domain engines (`backend/app/engine/`, `backend/app/prism/`, `backend/app/nlp/`), or state stores (`frontend/src/state/`, `prismState.js`)
- SQLite tables, columns, foreign keys, triggers, or indexes (`backend/app/db.py`, `backend/app/prism/schema_sql.py`)
- Scalability fast paths, caching layers, adapters, or extension points for upcoming PRISM features

When updating `docs/COMPONENT_GRAPH.md`, update **all** affected sections:
1. Section 1 — End-to-End System Topology Mermaid diagram
2. Sections 2 & 3 — Backend / Frontend Connected-Components Call Matrices
3. Section 4 — Database Tables & Constraints
4. Section 5 — Scalability Fast Paths & Extension Points
5. Section 6 — Append a concise entry to the Change Log

## 3. Core Engineering & Integration Standards

- **Integrate, don't patchwork:** Build directly into the existing layered architecture (`routes → services → domain (engine/prism/nlp/rules) → repositories → db/lib`, and `features → state stores → services/*Api.js → apiClient.js`).
- **Reuse existing primitives — no duplicated utilities:**
  - Shared hashing/money/time/refs live in `backend/app/lib/` (`catalog_identity.py`, `money.py`, `time.py`, `ref.py`).
  - Shared PRISM normalization, geo/Haversine math, safe-integer guards, blocking keys, and 3-way hashes live in `backend/app/prism/normalize.py`.
  - Shared SQLite transactions (`connect(immediate=True)`) and atomic DDL live in `backend/app/db.py`.
  - Frontend HTTP transport lives in `frontend/src/services/apiClient.js`; reactive stores use `frontend/src/state/store.js`; UI styling uses `frontend/src/theme/tokens.css` and existing component patterns.
- **Design for scale & performance:** Avoid O(N²) full-catalogue scans on hot reads or re-ingestion. Use indexed blocking (`prism_blocking_keys`), 3-way hashes (`payload_hash`, `identity_hash`, `commercial_hash`), and revision-cached snapshots (`catalogue_revision`).
- **Protect existing invariants:**
  - Keep legacy Wanderline (`packages`, `reservations`, `saved_trips` + its 4 immutability triggers) and PRISM (`prism_*`) isolated so PRISM demo resets never affect legacy data or non-demo saved itineraries (`is_demo = 0`).
  - Backend owns all authoritative integer-INR pricing, availability, schedule validation, and revisions; unknown values remain `None` (never coerced to `False` or `0`).
  - Never mutate `backend/app.db` during tests; always isolate SQLite via `HOLIDAY_DB_PATH` (already enforced automatically in `backend/tests/conftest.py`).

## 4. Standard Verification Commands

- Backend tests: `PYTHONPATH=backend .venv/bin/python -m pytest backend/tests -q`
- Frontend tests: `npm --prefix frontend test -- --maxWorkers=2 --minWorkers=1`
- Frontend production build: `npm --prefix frontend run build`
- Hygiene check: `git diff --check`
