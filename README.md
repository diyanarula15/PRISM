# Wanderline

### Complete journeys, effortlessly choreographed.

**Wanderline** is a constraint-aware holiday planner that brings flights, stays, transfers, and attractions into one connected itinerary. Search in natural language or with a structured form, compare optimized trips, customize the route, and confirm a persistent reservation—all with catalog-backed pricing and validation.

![React](https://img.shields.io/badge/Frontend-React-20232A?logo=react&logoColor=61DAFB) ![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi&logoColor=white) ![SQLite](https://img.shields.io/badge/Database-SQLite-003B57?logo=sqlite&logoColor=white) ![NLP](https://img.shields.io/badge/NLP-Rule--based-343A40) ![Planner](https://img.shields.io/badge/Planning-Constraint--aware-343A40)

![Wanderline homepage](assets/homepage.png)

## Features

- **Smart trip search:** A rule-based NLP parser extracts departure, destination, arrival date, nights, adults, children's ages, and INR budget from everyday language. Missing or conflicting details can be corrected in the form before searching—no LLM or external AI service is required.
- **Complete itineraries:** Builds valid multi-city holidays with flights, room allocations, airport and intercity transfers, and day-by-day attractions using the provided travel catalog.
- **Three ways to travel (G4):** Compare **Cheapest** (minimum complete-trip cost), **Fastest** (minimum combined flight and intercity-transfer duration), and **Best Rated** (highest night-weighted hotel-star rating within budget).
- **Interactive Explorer's Atlas:** Explore a monochrome country map, click city pins, edit city order and nights, and preview a rebuilt route before applying it.
- **Flexible changes:** Preview and apply flight, hotel, transfer, and attraction changes with dependency checks, itinerary revalidation, and updated pricing.
- **Delay Rescue:** Simulate arrival delays and preview feasible repairs to pickup times and affected activities.
- **Price Landscape:** Browse flexible dates with catalog-derived complete-trip prices, then generate an itinerary for the selected date.
- **Saved trips, confirmation & export:** Reopen planned holidays, confirm a package with a unique 10-digit reference, retrieve it later, and export the itinerary as JSON.

## Quick start

**Requirements:** Python 3.11+, Node.js 18+, and a Bash-compatible terminal.

```bash
# From the project root
./setup.sh
./start.sh
```

The first `./start.sh` loads sample PRISM inventory for all six destinations into `backend/app.db` (about 10 seconds). Later starts skip this.

Open the frontend URL displayed in the terminal. The setup script installs dependencies; the start script launches the application. No paid maps API or LLM API key is needed.

## Try it

The opt-in **PRISM** multi-supplier travel intelligence experience is available at `http://localhost:5173/?demo=prism` after startup (or through **PRISM demo** in the navigation), with the **Inventory Operator Console** at `http://localhost:5173/?demo=prism&view=operator`. It adds 6-destination discovery (Bali, Bangkok, Singapore, Dubai, Kyoto, Jaipur), canonical entity resolution, Supplier X-Ray, Stay Gravity, Bayesian Supplier Trust Radar, Travel DNA presets, saved itinerary persistence (`Save` / `Revalidate` / `Revert`), calculated Trip Ripple previews, and operator match review using clearly labeled sample supplier data. The original planner remains at `/`. See [PRISM implementation and verification](docs/PRISM_IMPLEMENTATION.md), [PRISM Feature Completion Record](docs/FEATURE_COMPLETION_RECORD.md), and the [3-minute walkthrough](DEMO_WALKTHROUGH.md).

The independent [technical audit](audit/IMPLEMENTATION_AUDIT.md) records the actual architecture, database restart/rollback checks, algorithm evaluation, defect fixes, API inventory and desktop/mobile verification. Its [test results](audit/TEST_RESULTS.md) supersede the earlier implementation-phase counts and explicitly retain failed probes and remaining verification limits.

The follow-up [interactive Ripple Effect and opening-motion repair](docs/RIPPLE_MOTION_IMPLEMENTATION.md) adds data-driven rings, counters and selective itinerary highlights, with exact demo steps and newer frontend verification.

Paste this into **Describe your trip**, or enter the same details in **Build my holiday**:

> Plan a 6-night holiday in Japan from Bangalore starting 10 April 2027 for 2 adults and our 6-year-old child, with a budget of ₹3.5 lakh.

Review the seven extracted fields, then select **Find Holidays**. Compare available packages, choose one, inspect the day-by-day plan, and try changing a hotel or city before confirming.

**Example request:** `BLR → Japan · 10 Apr 2027 · 6 nights · 2 adults · child age 6 · ₹3,50,000`

## How it works

```text
Natural language / seven-field form
                ↓
    Parsing + request validation
                ↓
    Catalog-backed trip planner
                ↓
   Constraints + objective ranking
                ↓
     Complete-trip validation
                ↓
  Compare → Customize → Confirm
                ↓
       SQLite + JSON export
```

The **FastAPI backend** owns planning, pricing, and validation; React renders the interactive experience. It checks flight-seat and room capacity, minimum city stays, directed transfers, airport timing buffers, attraction schedules, and the complete budget. A modification is previewed and revalidated before it is saved; confirmed reservations remain immutable.

Travel inventory and prices come from the supplied JSON catalog, not fabricated bookings or live third-party travel APIs. **Confirmation creates an in-app reservation record; it does not purchase real-world tickets or rooms.**

## Stack

| Layer | Technology |
| --- | --- |
| Frontend | React, Vite, JavaScript/CSS |
| API and planning | Python, FastAPI |
| Persistence | SQLite |
| Travel data | JSON catalog |
| Trip input | Deterministic, rule-based NLP |
| Maps and interactions | SVG-based geographic UI and CSS effects |

## Project layout

```text
assets/            README homepage screenshot
frontend/          React interface
backend/           API, planner, validation, persistence
data/catalog/      Travel inventory and prices
images/            Attraction imagery and attributions
scripts/           Setup checks and export verification
docs/              Architecture and demo notes
setup.sh           Dependency setup
start.sh           Local application startup
```

The homepage preview is stored at `assets/homepage.png`, next to the root `README.md`. Keep both paths unchanged so GitHub displays the image.

See `docs/ARCHITECTURE.md` for the implementation overview, `docs/DEMO.md` for the judging flow, `docs/COMPONENT_GRAPH.md` for the connected-components map, and `images/ATTRIBUTIONS.md` for image credits.

### PRISM database & multi-destination datasets

PRISM stores normalized multi-supplier inventory across 6 destinations (Bali, Bangkok, Singapore, Dubai, Kyoto, Jaipur) in the existing SQLite database (`backend/app.db`, schema v7, 71 tables, 1 derived Knowledge Graph view + materialized indexed `prism_kg_edges`, 57 composite indexes, and exact 4 legacy triggers) while preserving all legacy Build My Holiday tables, triggers, and saved reservations untouched. Manage migrations, backups, dataset profiles (`demo`, `full`, `stress`), validation, matching evaluation, and benchmarks with `scripts/prism_db.py`:

- [PRISM Feature Specifications (`01`–`30`)](docs/features/README.md) & [30-Feature Database Mapping](docs/FEATURE_DATA_MAPPING.md)
- [Database Architecture](docs/database/DATABASE_ARCHITECTURE.md) & [Schema Reference](docs/database/DATABASE_SCHEMA.md)
- [PRISM Data Dictionary](docs/database/DATA_DICTIONARY.md) & [Dataset Generation](docs/database/DATASET_GENERATION.md)
- [Dataset Report](docs/database/DATASET_REPORT.md), [Migration & Recovery Guide](docs/database/MIGRATION_GUIDE.md) & [Validation & Benchmarks](docs/database/DATABASE_VALIDATION.md)
<img width="1672" height="941" alt="image" src="https://github.com/user-attachments/assets/a5906217-c666-47a1-bb16-3a255b9ca21f" />


## Verification

The project includes **1,236** backend pytest checks, **328** frontend Vitest checks (42 test files), **25** automated SQLite data-integrity checks (`scripts/prism_db.py validate-data`), an independent 252-pair + 8-cluster adversarial matching benchmark (`scripts/prism_db.py evaluate-adversarial`), and a JSON export checker (`scripts/check_trip_export.py`). Key checks cover itinerary constraints, modification safety, optimizer objectives, per-date activity pricing, canonical entity resolution, operator RBAC & lock governance, reservation persistence, and judge-compatible exports.

Earlier verification baselines are archived in the [reliability and smoothness review](audit/SMOOTHNESS_REVIEW.md) and [feature completion record](docs/FEATURE_COMPLETION_RECORD.md).

## Contributing & license

Bug reports and focused pull requests are welcome through the project's repository. Check for a `LICENSE` file before reusing or redistributing the code; if none is provided, permission is not implied.
