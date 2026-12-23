"""Versioned, idempotent SQLite schema migrations & verified backup utilities for PRISM.

All schema DDL runs inside a single caller-managed BEGIN IMMEDIATE transaction (via db.create_tables)
so partial failures leave zero schema artifacts on disk and existing legacy rows remain untouched.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sqlite3

from app.prism.schema_sql import (
    ADDITIVE_COLUMN_MIGRATIONS,
    PRISM_INDEXES,
    PRISM_TABLES,
    PRISM_VIEWS,
)


@dataclass(frozen=True)
class MigrationSpec:
    version: int
    name: str
    description: str


MIGRATIONS: tuple[MigrationSpec, ...] = (
    MigrationSpec(
        version=1,
        name="legacy_and_prism_v1_baseline",
        description="Legacy Build My Holiday tables + initial 14 PRISM catalogue/persistence tables and 4 legacy triggers.",
    ),
    MigrationSpec(
        version=2,
        name="prism_canonical_multi_supplier_and_geo",
        description="Destinations, locations, suppliers, hotel aliases/mappings/amenities/media, room mappings, rate plans, dated hotel/experience quotes, experience variants/inclusions/departures, commercial policies, price components, and FX rates.",
    ),
    MigrationSpec(
        version=3,
        name="prism_entity_resolution_and_review_workflow",
        description="Match candidates, structured match evidence, entity match decisions, operator review queue, and immutable entity mapping history.",
    ),
    MigrationSpec(
        version=4,
        name="prism_intelligence_trips_trust_eval_and_kg_view",
        description="Travel DNA profiles, route estimates/operating hours/transport options, optimization runs & alternatives, normalized itinerary days/items/legs, ripple change requests/previews/deltas, Trust Radar events/snapshots, contextual observations, isolated evaluation lab tables, and derived Travel Knowledge Graph SQLite VIEW.",
    ),
    MigrationSpec(
        version=5,
        name="prism_consent_learning_and_reoptimization_observability",
        description="Adds opt-in consent & retention columns on prism_traveler_profiles (Feature #25) and solve_mode / input_fingerprint observability on prism_optimization_runs (Feature #28).",
    ),
    MigrationSpec(
        version=6,
        name="prism_write_time_group_metadata_and_jobs_outbox",
        description="Persists write-time canonical matching metadata (reason_codes_json, traveler_explanation, room_explanations_json) to eliminate matching on cold snapshot reads and adds prism_jobs transactional outbox for chunked/async Tier-2 work.",
    ),
    MigrationSpec(
        version=7,
        name="prism_kg_materialized_dest_revisions_and_hot_quotes",
        description="Materializes indexed prism_kg_edges for zero-scan Knowledge Graph queries, adds prism_destination_revisions for destination-scoped cache isolation, and adds prism_hotel_rate_quotes_current for zero-temp-sort hot dated quote overlays.",
    ),
    MigrationSpec(
        version=8,
        name="prism_tbo_staging_replay_quota_and_quarantine_triage",
        description="Adds zlib-compressed prism_connector_replay_cache and durable prism_connector_quota_ledger for TBO Staging API rate-limit & quota governance (#26), plus dead-letter triage & replay columns on prism_quarantine (#01).",
    ),
    MigrationSpec(
        version=9,
        name="prism_itinerary_items_offer_index",
        description="Adds covering index idx_prism_itin_items_offer(offer_ref_id, itinerary_id, revision) so affected-itinerary lookups by offer seek instead of scanning prism_itinerary_items.",
    ),
    MigrationSpec(
        version=10,
        name="prism_ground_reservations",
        description="Adds prism_reservations table and idx_prism_res_itinerary so travelers can confirm and look up flight-free hotel & activity bookings in PRISM with live quote revalidation.",
    ),
    MigrationSpec(
        version=11,
        name="prism_experience_static_facts",
        description="Adds prism_experience_static_facts (one row of listing-filter facts per sightseeing offer, keyed by content hash) and its two indexes.",
    ),
    MigrationSpec(
        version=12,
        name="prism_sightseeing_bookings",
        description="Standalone demo sightseeing receipts keyed by reference and idempotent request ID.",
    ),
)

SCHEMA_VERSION = MIGRATIONS[-1].version


def _schema_checksum() -> str:
    h = hashlib.sha256()
    for stmt in (*PRISM_TABLES, *PRISM_VIEWS, *PRISM_INDEXES):
        h.update(stmt.encode("utf-8"))
        h.update(b"\n")
    for tbl, col, ddl in ADDITIVE_COLUMN_MIGRATIONS:
        h.update(f"{tbl}.{col}:{ddl}\n".encode("utf-8"))
    return h.hexdigest()[:16]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def apply_prism_migrations(conn: sqlite3.Connection) -> list[int]:
    """Apply all pending PRISM schema migrations inside the active transaction.

    Returns the list of newly recorded migration version numbers.
    """
    # 1. Ensure all tables exist (CREATE TABLE IF NOT EXISTS is safe & idempotent).
    for statement in PRISM_TABLES:
        conn.execute(statement)

    # 2. Apply additive column migrations for pre-existing tables from earlier checkouts.
    existing_cols_cache: dict[str, set[str]] = {}
    for table_name, column_name, column_ddl in ADDITIVE_COLUMN_MIGRATIONS:
        if table_name not in existing_cols_cache:
            existing_cols_cache[table_name] = {
                row["name"] if isinstance(row, sqlite3.Row) else row[1]
                for row in conn.execute(f"PRAGMA table_info({table_name})")
            }
        if column_name not in existing_cols_cache[table_name]:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_ddl}")
            existing_cols_cache[table_name].add(column_name)

    # 3. Create composite indexes and read-only derived views.
    for statement in PRISM_INDEXES:
        conn.execute(statement)
    for statement in PRISM_VIEWS:
        conn.execute(statement)

    # 4. Record applied migration versions idempotently.
    applied = {
        row[0]
        for row in conn.execute("SELECT version FROM prism_schema_migrations").fetchall()
    }
    checksum = _schema_checksum()
    now = _utc_now()
    newly_applied: list[int] = []
    for spec in MIGRATIONS:
        if spec.version not in applied:
            conn.execute(
                """INSERT INTO prism_schema_migrations (version, name, checksum, applied_at)
                   VALUES (?, ?, ?, ?)""",
                (spec.version, spec.name, checksum, now),
            )
            newly_applied.append(spec.version)
    return newly_applied


def get_migration_status(db_file: Path) -> dict:
    """Inspect applied migrations and schema inventory for a SQLite file."""
    if not db_file.exists():
        return {"exists": False, "schema_version": 0, "applied": [], "pending": [m.version for m in MIGRATIONS]}
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'prism_schema_migrations'"
        ).fetchone()
        if not has_table:
            applied = []
        else:
            applied = [
                dict(row)
                for row in conn.execute(
                    "SELECT version, name, checksum, applied_at FROM prism_schema_migrations ORDER BY version"
                ).fetchall()
            ]
        applied_versions = {row["version"] for row in applied}
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        views = [
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'view' ORDER BY name").fetchall()
        ]
        triggers = [
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' ORDER BY name").fetchall()
        ]
        indexes = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        return {
            "exists": True,
            "path": str(db_file),
            "sqlite_version": sqlite3.sqlite_version,
            "schema_version": max(applied_versions, default=0),
            "target_version": SCHEMA_VERSION,
            "applied": applied,
            "pending": [m.version for m in MIGRATIONS if m.version not in applied_versions],
            "table_count": len(tables),
            "view_count": len(views),
            "trigger_count": len(triggers),
            "index_count": len(indexes),
            "tables": tables,
            "views": views,
            "triggers": triggers,
        }
    finally:
        conn.close()


def backup_sqlite_database(source_path: Path, destination_path: Path) -> dict:
    """Create and verify a consistent SQLite online backup using sqlite3.Connection.backup()."""
    if not source_path.is_file():
        raise FileNotFoundError(f"Source database does not exist: {source_path}")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(source_path)
    dst = sqlite3.connect(destination_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    # Verify backup integrity and foreign-key cleanliness.
    chk = sqlite3.connect(destination_path)
    try:
        chk.execute("PRAGMA foreign_keys = ON")
        integrity = chk.execute("PRAGMA integrity_check").fetchone()[0]
        fk_errors = chk.execute("PRAGMA foreign_key_check").fetchall()
        if integrity != "ok" or fk_errors:
            raise sqlite3.DatabaseError(
                f"Backup verification failed (integrity={integrity}, fk_errors={len(fk_errors)})"
            )
    finally:
        chk.close()

    sha256 = hashlib.sha256(destination_path.read_bytes()).hexdigest()
    checksum_file = destination_path.parent / "SHA256SUMS"
    checksum_file.write_text(f"{sha256}  {destination_path.name}\n", encoding="utf-8")
    return {
        "source": str(source_path),
        "backup": str(destination_path),
        "size_bytes": destination_path.stat().st_size,
        "sha256": sha256,
        "integrity": "ok",
    }
