# PRISM Database Migration & Recovery Guide

This guide documents PRISM's versioned SQLite migration system (`backend/app/prism/migrations.py`), verified backup workflow, zero-data-loss upgrade proof for `backend/app.db`, and rollback procedure.

---

## 1. Pre-Migration Baseline & Verified Backup

Before any schema changes were executed against `backend/app.db`:
- **Original database audited:** `backend/app.db` (163,840 bytes, SHA-256 `507f1562b7628a19417bef01e773f71dd9b7f6a526f8eaf0c1d43ef8711e8d43`, 3 legacy tables, 4 triggers, 28 packages, 4 reservations, 4 saved trips).
- **Consistent SQLite online backup created via `sqlite3.Connection.backup()`:**
  - Backup file: `backups/app_db_pre_migration/app.db`
  - Checksum file: `backups/app_db_pre_migration/SHA256SUMS` (`2da24e952f8d53f107b4ebb2476935bb800d5ccb4fdc337604667e81807ec353`)
  - Verified: `PRAGMA integrity_check = ok`, `PRAGMA foreign_key_check = 0 violations`, exact legacy counts preserved (`28 / 4 / 4`).

Create a fresh verified online backup at any time before upgrading or reseeding:

```bash
.venv/bin/python scripts/prism_db.py backup
```

---

## 2. Versioned Migration Catalog (`prism_schema_migrations`)

All migrations execute inside the single `BEGIN IMMEDIATE` transaction in `backend/app/db.py:create_tables()`, followed by `PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL`.

| Version | Migration Name | Summary |
|---:|---|---|
| **V1** | `legacy_and_prism_v1_baseline` | Legacy Wanderline tables (`packages`, `reservations`, `saved_trips` + 4 triggers) and initial 14 PRISM tables |
| **V2** | `prism_canonical_multi_supplier_and_geo` | Destinations, locations, suppliers, hotel aliases/mappings/amenities/media, composite-FK room mappings, rate plans, dated hotel/experience quotes, experience variants/inclusions/departures, commercial policies, price components, and integer FX rates |
| **V3** | `prism_entity_resolution_and_review_workflow` | Match candidates, structured match evidence, versioned match decisions, operator review queue, and entity mapping history |
| **V4** | `prism_intelligence_trips_trust_eval_and_kg_view` | Travel DNA profiles/weights/feedback, logistics (`route_estimates`, `operating_hours`, `transport_options`), search & optimization runs, normalized itinerary days/items/legs, Ripple Effect tables, Trust Radar events/revalidations/snapshots, contextual observations, isolated evaluation lab tables, 51 composite indexes, and read-only derived VIEW `prism_knowledge_graph_edges` |
| **V5** | `prism_consent_learning_and_reoptimization_observability` | Additive opt-in consent & retention fields on `prism_traveler_profiles` (Feature #25: `learning_consent`, `consent_updated_at`, `retention_policy`) and reoptimization telemetry fields on `prism_optimization_runs` (Feature #28: `solve_mode`, `input_fingerprint`) |

### Additive Column Safety
Pre-existing PRISM v1 tables (`prism_ingestion_runs`, `prism_raw_records`, `prism_canonical_properties`, `prism_room_groups`, `prism_experience_groups`, `prism_offers`, `prism_itineraries`, `prism_itinerary_revisions`) are upgraded in place via `ADDITIVE_COLUMN_MIGRATIONS` (`ALTER TABLE ... ADD COLUMN`) only for columns absent from `PRAGMA table_info(...)`. No table is ever dropped or rebuilt destructively during migration.

---

## 3. Running & Verifying Migrations

```bash
# Apply pending migrations idempotently
.venv/bin/python scripts/prism_db.py migrate

# Inspect current schema version, table/index/trigger counts, and catalogue status
.venv/bin/python scripts/prism_db.py status
```

### Verified Upgrade Outcome on `backend/app.db`
- Tested first against a temporary copy of `backups/app_db_pre_migration/app.db` (also permanently asserted in `backend/tests/test_prism_database_expansion.py::test_migration_on_real_legacy_backup_preserves_data`).
- Upgraded `backend/app.db` from 3 legacy tables -> **67 tables, 1 view, 51 indexes, exact 4 legacy triggers**, schema version **5** (`checksum = 285acb1a4f1ea629`).
- Legacy user rows verified 100% intact before and after FULL seeding: `packages = 28`, `reservations = 4`, `saved_trips = 4`.

---

## 4. Safe Demo Reset vs Full Rollback

### Safe Isolated Demo Reset (Preserves Legacy & Non-Demo Saved Trips)
`reset-demo` clears PRISM demo tables in strict foreign-key order without touching `packages`, `reservations`, `saved_trips`, or `prism_itineraries` rows with `is_demo = 0`:

```bash
# Restore compact Bali 21-offer fixture baseline
.venv/bin/python scripts/prism_db.py reset-demo

# Or restore the 3-destination DEMO profile
.venv/bin/python scripts/prism_db.py reset-demo --full-demo-profile --seed 42
```

### Full Rollback to Pre-Migration Database
If you ever need to revert `backend/app.db` completely to the pre-migration snapshot:

```bash
# 1. Stop any running backend server first
# 2. Verify backup checksum
shasum -a 256 -c backups/app_db_pre_migration/SHA256SUMS

# 3. Remove active WAL/SHM sidecars and restore backup
rm -f backend/app.db-wal backend/app.db-shm
cp backups/app_db_pre_migration/app.db backend/app.db

# 4. Verify restored SQLite integrity
.venv/bin/python -c "import sqlite3; c=sqlite3.connect('backend/app.db'); print(c.execute('PRAGMA integrity_check').fetchone()[0], c.execute('SELECT COUNT(*) FROM packages').fetchone()[0])"
```
