# PRISM

### Compare sightseeing tickets by what they include

**PRISM** brings related sightseeing listings together so you can compare dates, supplier prices and inclusions. Ask Clara by voice or text, then open a tour group to check the exact listings. The separate sample itinerary catalogue supports availability checks, trip previews and simulated reservations.

![React](https://img.shields.io/badge/Frontend-React-20232A?logo=react&logoColor=61DAFB) ![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi&logoColor=white) ![SQLite](https://img.shields.io/badge/Database-SQLite-003B57?logo=sqlite&logoColor=white) ![NLP](https://img.shields.io/badge/NLP-Rule--based-343A40) ![Planner](https://img.shields.io/badge/Planning-Constraint--aware-343A40)

![PRISM sightseeing in Dubai](assets/sightseeing.png)

[Holiday planning and booking flowchart](docs/HOLIDAY_FLOW.md) · [Three-minute demo and technical questions](DEMO_WALKTHROUGH.md)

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

## Supplier sightseeing and Clara

The local hackathon archive belongs at `data/suppliers/hackathon_data.tar.gz`. Keep it compressed. `./start.sh` installs it automatically when present. To import from another path, run `.venv/bin/python scripts/import_sightseeing.py /path/to/hackathon_data.tar.gz`. Import writes an adjacent `.tours.db` file and skips unchanged inputs. The archive and generated database stay outside Git. Without an installed snapshot, the app uses the sample sightseeing catalogue.

The archive contains 8,754 dated prices for 2,664 listings across Dubai, Paris and Orlando. Quotes cover 30 October, 6 November and 30 November 2026 and 30 January 2027. Each supplier retains its original USD or EUR price. INR uses the project's sample exchange rates. Missing dates mean no recorded listing. Refundability alone gives no guarantee of free cancellation. The archive provides no live seat counts, confirmed pricing unit or booking service.

For optional local voice recognition install `.venv/bin/python -m pip install -r backend/requirements-voice.txt` and restart the server. The backend detects cached Systran faster-whisper small or base models, or a local model directory specified by `SPEECH_MODEL_DIR`. Open the site on localhost or HTTPS and allow microphone access. When local recognition is unavailable, Clara tries browser speech recognition. Typed requests work without a microphone.

## Try it

At `/`, choose **Sightseeing** or open `/?view=sightseeing`. With the archive installed, click **Ask Clara** and say “Show me the Louvre Museum in Paris”. You can also type the request. Choose **30 Jan 2027**, open **Louvre Museum**, then compare matching titles and lowest prices. Check the four dates in each supplier column. The sample itinerary flow remains accessible through **Hotels & stays**.

**Build my holiday** at `/?view=trips` includes flights, transfers, the Atlas, personalization and Delay Rescue. **Hotels & stays** at `/?demo=prism` compares supplier offers, plans activities and supports Travel DNA and Trip Ripple. **Operator console** at `/?demo=prism&view=operator` keeps the inventory tools separate from trip planning. Existing links, saved packages and PRISM itineraries remain valid.

Use **Find holidays** in Hotels & stays or **Change flight** on a full itinerary. On the local demo, PRISM checks TBO automatically when configured. It keeps local choices available without supplier access. See the [automatic inventory guide](docs/PRISM_AUTOMATIC_INVENTORY.md) for settings, limits and data sources.

The independent [technical audit](audit/IMPLEMENTATION_AUDIT.md) records the actual architecture, database restart/rollback checks, algorithm evaluation, defect fixes, API inventory and desktop/mobile verification. Its [test results](audit/TEST_RESULTS.md) supersede the earlier implementation-phase counts and explicitly retain failed probes and remaining verification limits.

The follow-up [interactive Ripple Effect and opening-motion repair](docs/RIPPLE_MOTION_IMPLEMENTATION.md) adds data-driven rings, counters and selective itinerary highlights, with exact demo steps and newer frontend verification.

In **Build my holiday**, paste this into **Describe your trip**, or enter the same details in **Build my holiday**:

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

Full-trip pricing uses the local catalog. Hotel searches can include dated TBO staging rates, and flight comparisons are read-only. **Confirmation saves a reservation in PRISM only.** No tickets or rooms are purchased.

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

The [original full-trip planner preview](assets/homepage.png) remains available alongside the sightseeing homepage.

See `docs/ARCHITECTURE.md` for the implementation overview, `docs/DEMO.md` for the judging flow, `docs/COMPONENT_GRAPH.md` for the connected-components map, and `images/ATTRIBUTIONS.md` for image credits.

### PRISM database & multi-destination datasets

PRISM stores normalized multi-supplier inventory across 6 destinations (Bali, Bangkok, Singapore, Dubai, Kyoto, Jaipur) in the existing SQLite database (`backend/app.db`, schema v12, 76 tables, 1 derived Knowledge Graph view + materialized indexed `prism_kg_edges`, 64 explicit indexes, and exact 4 legacy triggers) while preserving all legacy Build My Holiday tables, triggers, and saved reservations untouched. Manage migrations, backups, dataset profiles (`demo`, `full`, `stress`), validation, matching evaluation, and benchmarks with `scripts/prism_db.py`:

- [PRISM Feature Specifications (`01`–`30`)](docs/features/README.md) & [30-Feature Database Mapping](docs/FEATURE_DATA_MAPPING.md)
- [Database Architecture](docs/database/DATABASE_ARCHITECTURE.md) & [Schema Reference](docs/database/DATABASE_SCHEMA.md)
- [PRISM Data Dictionary](docs/database/DATA_DICTIONARY.md) & [Dataset Generation](docs/database/DATASET_GENERATION.md)
- [Dataset Report](docs/database/DATASET_REPORT.md), [Migration & Recovery Guide](docs/database/MIGRATION_GUIDE.md) & [Validation & Benchmarks](docs/database/DATABASE_VALIDATION.md)
<img width="1672" height="941" alt="image" src="https://github.com/user-attachments/assets/a5906217-c666-47a1-bb16-3a255b9ca21f" />


## Sightseeing deduplication research track

Suppliers sell the same tour under different names and inclusion wording. `backend/app/prism/ditto.py` and `scripts/ditto_matcher.py` add a learned matcher beside the rule-based one in `backend/app/prism/matching.py`. It classifies a pair of listings as the same product, the same attraction with different inclusions, or different.

```bash
pip install -r backend/requirements-ml.txt
python scripts/ditto_matcher.py train   # fine-tunes distilroberta-base; weights go to backend/models/ (not committed)
python scripts/ditto_matcher.py eval
```

On the project's synthetic labelled pairs (773 train, 285 test, 264 from a city held out of training) the learned matcher scores 1.000 macro-F1 on both test sets and the rule-based matcher 0.983 and 0.973. Both are near the ceiling because the generated listings are templated and carry clean inclusion fields, so these numbers show the pipeline works and do not predict accuracy on real supplier feeds.

### Sightseeing catalogue

With the archive installed, try `GET /api/prism/sightseeing?destination=Paris&q=louvre&date=2027-01-30`. Use `GET /api/prism/sightseeing/listings/{listing_id}` for details. The following examples use the original synthetic catalogue without a supplier snapshot.

`GET /api/prism/sightseeing` returns a page of attractions with matching ticket options and supplier listings. Try `?destination=Dubai&q=safari&language=spanish&meal=true`. Add `date=2027-04-10` for exact stored availability. Dubai features Burj Khalifa and Desert Safari first, then uses quality ratings. Text searches use relevance. The portal uses the rule-based matcher at runtime.

`GET /api/prism/sightseeing/calendar?destination=Dubai&q=safari&language=arabic&start=2027-04-04&days=7` returns daily totals for the same filters. The calendar uses stored quotes and accepts 1–31 days. Prices appear only for comparable units. See the [sold-out safari example](DEMO_WALKTHROUGH.md#when-the-requested-date-sells-out).

### Static data for listing filters

Free cancellation, transfer, guide, guide language, meals and duration are normally only known after a per-tour detail call to the supplier. `backend/app/prism/static_facts.py` extracts them once from each supplier's static record into `prism_experience_static_facts`. A record is re-extracted only when its content hash changes, so re-sending an unchanged dump costs one indexed lookup. `GET /api/prism/catalogue/experiences` accepts `free_cancellation`, `transfer`, `guided`, `language`, `meal` and `max_duration_minutes`, and `GET /api/prism/catalogue/experiences/facets` returns the counts behind each filter.

Measured on the generated 741-listing dataset: first extraction about 0.1 s, a refresh with nothing changed about 1 ms, a filtered listing query about 1 ms, zero supplier calls. Extraction is rule-based today; a fact the record does not state stays unknown and the listing is left out of that filter.

References:

- Y. Li, J. Li, Y. Suhara, A. Doan, W.-C. Tan. *Deep Entity Matching with Pre-Trained Language Models* (Ditto). PVLDB 14(1), 2021. [arXiv:2004.00584](https://arxiv.org/abs/2004.00584). Implemented: record serialization, domain-knowledge injection, summarization, data augmentation.
- R. Peeters, C. Bizer. *Entity Matching using Large Language Models*. [arXiv:2310.11244](https://arxiv.org/abs/2310.11244). Planned next step: a matcher that needs fewer labelled pairs.
- A. Brinkmann, R. Shraga, C. Bizer. *Product Attribute Value Extraction using Large Language Models*. [arXiv:2310.12537](https://arxiv.org/abs/2310.12537). Planned basis for extracting listing-page filters from supplier static data.
- J. Cho, H. Garcia-Molina. *Synchronizing a Database to Improve Freshness*. SIGMOD 2000. Planned basis for scheduling availability and blackout-date refreshes.
- A. Singh et al. *FreshDiskANN*. [arXiv:2105.09613](https://arxiv.org/abs/2105.09613); Y. Xu et al. *SPFresh*. SOSP 2023, [arXiv:2410.14452](https://arxiv.org/abs/2410.14452). Background on why frequently changing data is kept out of the vector index.

## Verification

The project includes backend pytest and frontend Vitest suites, **25** automated SQLite data-integrity checks (`scripts/prism_db.py validate-data`), an independent 252-pair + 8-cluster adversarial matching benchmark (`scripts/prism_db.py evaluate-adversarial`), and a JSON export checker (`scripts/check_trip_export.py`). Key checks cover itinerary constraints, modification safety, optimizer objectives, per-date activity pricing, canonical entity resolution, operator RBAC & lock governance, reservation persistence, and judge-compatible exports.

Earlier verification baselines are archived in the [reliability and smoothness review](audit/SMOOTHNESS_REVIEW.md) and [feature completion record](docs/FEATURE_COMPLETION_RECORD.md).

## Contributing & license

Bug reports and focused pull requests are welcome through the project's repository. Check for a `LICENSE` file before reusing or redistributing the code; if none is provided, permission is not implied.
