"""Durable SQLite persistence, incremental canonical matching, and revision-cached reads for PRISM.

Integrates directly with backend/app/db.py (same SQLite database & atomic BEGIN IMMEDIATE model),
app/lib/catalog_identity.py (canonical hashing), app/prism/normalize.py (single normalization/blocking
source of truth), app/prism/matching.py (clique-safe clustering), and app/prism/planning.py
(precomputed CatalogueSnapshot indices).
"""

from collections import OrderedDict, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import marshal
import os
import sqlite3
from collections.abc import Iterable
import threading
from typing import Any
import uuid

from app.db import connect, create_tables, db_path
from app.prism.migrations import SCHEMA_VERSION
from app.prism.telemetry import prism_span
from app.lib.catalog_identity import canonical_json
from app.prism.matching import (
    ALGORITHM_VERSION,
    build_experience_group,
    build_hotel_group,
    choose_canonical_hotel_name,
    classify_experiences,
    clean_display_name,
    cluster_hotels_with_diagnostics,
    compare_hotels,
    evaluate_room_pair,
    room_compatible,
    _experience_blocks,
    _group_offers,
    _hotel_blocks,
)
from app.prism.normalize import (
    blocking_keys,
    build_normalized_index,
    commercial_hash,
    coordinates,
    fold_text,
    identity_hash,
    normalize_address,
    normalize_bed,
    offer_destination,
    offer_payload_hash,
)
from app.prism.planning import compute_catalogue_indices
from app.repositories.prism_relational_sync import (
    _persist_match_pair,
    ensure_destination,
    ensure_exchange_rates,
    sync_experience_group_relational,
    sync_experience_quotes,
    sync_hotel_group_relational,
    sync_hotel_rates,
    sync_normalized_itinerary_rows,
)


# ------------------------------------------------------------------ domain exceptions

class OfferNotFound(LookupError):
    pass


class ItineraryNotFound(LookupError):
    pass


class ItineraryRevisionConflict(Exception):
    def __init__(self, itinerary_id: str, expected: int, current: int):
        super().__init__(f"itinerary {itinerary_id} is at revision {current}, not {expected}")
        self.itinerary_id = itinerary_id
        self.expected = expected
        self.current = current


class ItineraryAlreadyBooked(Exception):
    def __init__(self, itinerary_id: str, reference: str):
        super().__init__(f"Itinerary '{itinerary_id}' is already booked under reservation {reference} and cannot be edited.")
        self.itinerary_id = itinerary_id
        self.reference = reference


class DemoResetForbidden(PermissionError):
    """Demo reset is disabled outside demo/local environments."""


# ------------------------------------------------------------------ data transfer records

@dataclass(frozen=True)
class PreparedOffer:
    kind: str  # "hotel" | "experience"
    index: int
    offer_id: str
    supplier: str
    supplier_entity_id: str
    raw_json: str
    raw_hash: str
    normalized: dict
    normalized_index: dict
    payload_hash: str
    identity_hash: str
    commercial_hash: str
    sanitized_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class QuarantinedEntry:
    kind: str  # "hotel" | "experience" | "unknown"
    record_index: int
    external_id: str | None
    supplier: str | None
    disposition: str  # "quarantined" | "sanitized"
    reason_codes: tuple[str, ...]
    messages: tuple[str, ...]
    raw_json: str


# ------------------------------------------------------------------ thread-safe revision snapshot cache

_CACHE_LOCK = threading.RLock()

def _snapshot_cache_max(name: str = "PRISM_SNAPSHOT_CACHE_MAX", minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.environ.get(name, "16")))
    except ValueError:
        return 16


_SNAPSHOT_CACHE_MAX = _snapshot_cache_max()  # read once at import
# LRU: (resolved db_path, dest) -> (rev, snapshot); all access under _CACHE_LOCK.
_SNAPSHOT_CACHE: "OrderedDict[tuple[str, str | None], tuple[str, dict]]" = OrderedDict()
# Set to zero to bypass dated reuse. At the default limit, retain <= 64 MiB of encoded snapshots.
_DATED_SNAPSHOT_CACHE_MAX = _snapshot_cache_max("PRISM_DATED_SNAPSHOT_CACHE_MAX", minimum=0)
_DATED_ENTRY_MAX_BYTES = 4 * 1024 * 1024
_DATED_SNAPSHOT_CACHE: OrderedDict[tuple, bytes] = OrderedDict()
_SCHEMA_VERIFIED_PATHS: set[str] = set()
CLUSTER_COMMIT_CHUNK_SIZE = 8

_TRANSIENT_RELATIONAL_KEYS = frozenset({
    "dated_quotes",
    "price_components",
    "hotel_meta",
    "rate_plan_meta",
    "variant_meta",
    "supplier_code",
})


def _quarantine_source_family(source_name: str) -> str:
    """`connector:<id>` for any connector mode (shadow/replay/live); a bulk file's name for all of its chunks."""
    if source_name.startswith("connector:"):
        return ":".join(source_name.split(":")[:2])
    return source_name.split("#", 1)[0]


def _strip_relational_fields(offer: dict) -> dict:
    """Keep prism_offers.normalized_json compact; dated quotes & policy rows live in normalized tables."""
    if not any(k in offer for k in _TRANSIENT_RELATIONAL_KEYS):
        return offer
    return {k: v for k, v in offer.items() if k not in _TRANSIENT_RELATIONAL_KEYS}


def normalize_destination_key(destination: str) -> str:
    return destination.strip().lower()


def clear_snapshot_cache(destinations: Iterable[str] | None = None) -> None:
    """Clear snapshot & downstream caches globally (`destinations=None`) or only for touched destinations (Wave 3 O7)."""
    norm_dests = (
        {normalize_destination_key(d) for d in destinations if d and str(d).strip()}
        if destinations is not None
        else None
    )
    if norm_dests is not None and not norm_dests:
        norm_dests = None

    with _CACHE_LOCK:
        if norm_dests is None:
            _SNAPSHOT_CACHE.clear()
            _DATED_SNAPSHOT_CACHE.clear()
            _SCHEMA_VERIFIED_PATHS.clear()
        else:
            for cache in (_SNAPSHOT_CACHE, _DATED_SNAPSHOT_CACHE):
                for key in list(cache):
                    if key[1] is None or key[1] in norm_dests:
                        cache.pop(key, None)
    try:
        from app.repositories.prism_intelligence import clear_intelligence_caches

        clear_intelligence_caches(norm_dests)
    except ImportError:
        pass
    try:
        from app.prism.reoptimization import clear_reoptimization_cache

        if norm_dests is None:
            clear_reoptimization_cache()
        else:
            for d in norm_dests:
                clear_reoptimization_cache(destination=d)
    except ImportError:
        pass
    if norm_dests is None:
        try:
            from app.prism.ml_ranking import clear_ml_ranking_cache

            clear_ml_ranking_cache()
        except ImportError:
            pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _db_key() -> str:
    return str(db_path().resolve())


def _has_prism_schema(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'prism_schema_migrations'"
    ).fetchone()
    if row is None:
        return False
    ver_row = conn.execute("SELECT MAX(version) AS v FROM prism_schema_migrations").fetchone()
    return ver_row is not None and (ver_row["v"] or 0) >= SCHEMA_VERSION


def ensure_schema() -> None:
    """Ensure PRISM tables & latest migration version exist without running DDL on every request."""
    key = _db_key()
    with _CACHE_LOCK:
        if key in _SCHEMA_VERIFIED_PATHS and db_path().exists():
            return
    try:
        with connect() as conn:
            if _has_prism_schema(conn):
                with _CACHE_LOCK:
                    _SCHEMA_VERIFIED_PATHS.add(key)
                return
    except sqlite3.OperationalError:
        pass
    create_tables()
    with _CACHE_LOCK:
        _SCHEMA_VERIFIED_PATHS.add(key)


def _get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM prism_catalogue_meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row is not None else None


def _set_meta(conn: sqlite3.Connection, key: str, value: str, now: str) -> None:
    conn.execute(
        """INSERT INTO prism_catalogue_meta (key, value, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
        (key, value, now),
    )


def _bump_revision(conn: sqlite3.Connection, now: str) -> int:
    current = int(_get_meta(conn, "catalogue_revision") or "0")
    nxt = current + 1
    _set_meta(conn, "catalogue_revision", str(nxt), now)
    return nxt


def _bump_destination_revisions(
    conn: sqlite3.Connection,
    destinations: Iterable[str],
    now: str,
    *,
    structural: bool = True,
    price: bool = True,
) -> None:
    """Bump per-destination structural/price revisions without invalidating unrelated destinations (Wave 3 O7)."""
    seen: dict[str, str] = {}
    for d in destinations:
        if d and str(d).strip():
            seen[normalize_destination_key(str(d))] = str(d).strip()
    if not seen:
        return
    s_inc = 1 if structural else 0
    p_inc = 1 if price else 0
    for key, name in sorted(seen.items()):
        conn.execute(
            """INSERT INTO prism_destination_revisions
               (destination_key, destination_name, structural_rev, price_rev, updated_at)
               VALUES (?, ?, 1, 1, ?)
               ON CONFLICT(destination_key) DO UPDATE SET
                   destination_name = excluded.destination_name,
                   structural_rev = prism_destination_revisions.structural_rev + ?,
                   price_rev = prism_destination_revisions.price_rev + ?,
                   updated_at = excluded.updated_at""",
            (key, name, now, s_inc, p_inc),
        )


def get_destination_revision(
    destination: str | None,
    conn: sqlite3.Connection | None = None,
) -> tuple[int, int]:
    """Return `(structural_rev, price_rev)` for a destination, falling back cleanly to global revision."""
    def _read(c: sqlite3.Connection) -> tuple[int, int]:
        if destination and str(destination).strip():
            key = normalize_destination_key(str(destination))
            row = c.execute(
                "SELECT structural_rev, price_rev FROM prism_destination_revisions WHERE destination_key = ?",
                (key,),
            ).fetchone()
            if row is not None:
                return int(row["structural_rev"]), int(row["price_rev"])
        rev = int(_get_meta(c, "catalogue_revision") or "0")
        return rev, rev

    if conn is not None:
        return _read(conn)
    ensure_schema()
    with connect() as c:
        return _read(c)


def destination_revision_token(
    destination: str | None,
    conn: sqlite3.Connection | None = None,
) -> str:
    """Return a deterministic destination-scoped cache revision token (Wave 3 O7)."""
    def _read(c: sqlite3.Connection) -> str:
        if destination and str(destination).strip():
            key = normalize_destination_key(str(destination))
            row = c.execute(
                "SELECT structural_rev, price_rev FROM prism_destination_revisions WHERE destination_key = ?",
                (key,),
            ).fetchone()
            if row is not None:
                return f"d:{key}:{int(row['structural_rev'])}:{int(row['price_rev'])}"
        rev = int(_get_meta(c, "catalogue_revision") or "0")
        return f"g:{rev}"

    if conn is not None:
        return _read(conn)
    ensure_schema()
    with connect() as c:
        return _read(c)


def _audit(
    conn: sqlite3.Connection,
    entity_type: str,
    entity_id: str,
    action: str,
    before: dict | None,
    after: dict | None,
    now: str,
    actor: str = "system",
) -> None:
    conn.execute(
        """INSERT INTO prism_audit_log
           (entity_type, entity_id, action, before_json, after_json, actor, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            entity_type,
            entity_id,
            action,
            canonical_json(before) if before is not None else None,
            canonical_json(after) if after is not None else None,
            actor,
            now,
        ),
    )


def _describe_offer_change(old_row: sqlite3.Row, new_offer: PreparedOffer) -> str:
    parts: list[str] = []
    old_total = old_row["total_price"]
    new_total = new_offer.normalized.get("total_price")
    if old_total != new_total or old_row["currency"] != new_offer.normalized.get("currency"):
        parts.append(f"price_changed: {old_total} -> {new_total}")
    elif old_row["commercial_hash"] != new_offer.commercial_hash:
        parts.append("terms_changed")
    if old_row["identity_hash"] != new_offer.identity_hash:
        parts.append("identity_changed")
    if not parts:
        parts.append("metadata_updated")
    return "; ".join(parts)


# ------------------------------------------------------------------ incremental canonical matching

def _refresh_blocking_keys(conn: sqlite3.Connection, offer_id: str, kind: str, offer: dict | None) -> None:
    conn.execute("DELETE FROM prism_blocking_keys WHERE offer_id = ?", (offer_id,))
    if offer is None:
        return
    keys = blocking_keys(offer, kind, include_geo_neighbors=False)
    if keys:
        conn.executemany(
            "INSERT OR IGNORE INTO prism_blocking_keys (kind, block_key, offer_id) VALUES (?, ?, ?)",
            [(kind, key, offer_id) for key in sorted(keys)],
        )


def _collect_neighborhood(
    conn: sqlite3.Connection,
    kind: str,
    changed_active: dict[str, dict],
    deactivated_old_canonicals: set[str],
    changed_old_canonicals: set[str],
) -> tuple[dict[str, dict], set[str], dict[str, str]]:
    """Expand changed offers through SQLite blocking keys + existing canonical memberships."""
    candidate_ids: set[str] = set(changed_active.keys())
    query_keys: set[str] = set()
    for offer in changed_active.values():
        query_keys |= blocking_keys(offer, kind, include_geo_neighbors=True)

    if query_keys:
        key_list = sorted(query_keys)
        placeholders = ",".join("?" for _ in key_list)
        rows = conn.execute(
            f"SELECT DISTINCT offer_id FROM prism_blocking_keys WHERE kind = ? AND block_key IN ({placeholders})",
            (kind, *key_list),
        ).fetchall()
        candidate_ids.update(row["offer_id"] for row in rows)

    affected_canonicals: set[str] = set(deactivated_old_canonicals) | set(changed_old_canonicals)
    if candidate_ids:
        id_list = sorted(candidate_ids)
        placeholders = ",".join("?" for _ in id_list)
        rows = conn.execute(
            f"SELECT DISTINCT canonical_id FROM prism_offers WHERE kind = ? AND active = 1 AND offer_id IN ({placeholders})",
            (kind, *id_list),
        ).fetchall()
        for row in rows:
            cid = row["canonical_id"]
            if cid and not cid.startswith("pending:"):
                affected_canonicals.add(cid)

    # Pull all active offers currently inside any affected canonical group so clustering is closed.
    if affected_canonicals:
        cid_list = sorted(affected_canonicals)
        placeholders = ",".join("?" for _ in cid_list)
        rows = conn.execute(
            f"SELECT offer_id FROM prism_offers WHERE kind = ? AND active = 1 AND canonical_id IN ({placeholders})",
            (kind, *cid_list),
        ).fetchall()
        candidate_ids.update(row["offer_id"] for row in rows)

    neighborhood_offers: dict[str, dict] = {}
    previous_canonical: dict[str, str] = {}
    if candidate_ids:
        id_list = sorted(candidate_ids)
        placeholders = ",".join("?" for _ in id_list)
        rows = conn.execute(
            f"""SELECT offer_id, canonical_id, normalized_json, data_mode
                FROM prism_offers
                WHERE kind = ? AND active = 1 AND offer_id IN ({placeholders})
                ORDER BY offer_id""",
            (kind, *id_list),
        ).fetchall()
        for row in rows:
            oid = row["offer_id"]
            neighborhood_offers[oid] = changed_active.get(oid) or json.loads(row["normalized_json"])
            cid = row["canonical_id"]
            if cid and not cid.startswith("pending:"):
                previous_canonical[row["offer_id"]] = cid
    return neighborhood_offers, affected_canonicals, previous_canonical


def _choose_stable_canonical_id(
    default_id: str,
    member_ids: list[str],
    previous_canonical: dict[str, str],
    claimed_ids: set[str],
    all_existing_ids: "set[str] | _ExistingIds",
    affected_canonicals: set[str],
) -> str:
    """Preserve existing canonical_id across re-ingestion whenever unambiguous; else deterministic default."""
    member_prev = [
        previous_canonical[oid]
        for oid in member_ids
        if oid in previous_canonical and previous_canonical[oid] not in claimed_ids
    ]
    if default_id in member_prev:
        return default_id
    if member_prev:
        # Prefer the most common (then lexicographically earliest) existing ID among members.
        counts: dict[str, int] = defaultdict(int)
        for cid in member_prev:
            counts[cid] += 1
        return min(counts, key=lambda cid: (-counts[cid], cid))
    if default_id not in claimed_ids and (default_id not in all_existing_ids or default_id in affected_canonicals):
        return default_id
    # Avoid colliding with an unrelated untouched cluster outside this neighborhood.
    suffix = 2
    while f"{default_id}-{suffix}" in claimed_ids or f"{default_id}-{suffix}" in all_existing_ids:
        suffix += 1
    return f"{default_id}-{suffix}"


class _ExistingIds:
    """Existing ids that can collide with ids allocated for this batch, loaded via indexed range probes.

    `_choose_stable_canonical_id` only ever tests `{prefix}-{offer_id}` and `{prefix}-{offer_id}-{n}` for offers in
    the neighborhood, so probing those exact ids plus the `-` suffix range answers every membership test exactly
    (no full-table read; the connection is not retained).
    """

    def __init__(
        self, conn: sqlite3.Connection, table: str, column: str, prefix: str, offer_ids: Iterable[str]
    ) -> None:
        defaults = json.dumps(sorted({f"{prefix}-{oid}" for oid in offer_ids}))
        found = {
            row[0]
            for row in conn.execute(
                f"SELECT {column} FROM {table} WHERE {column} IN (SELECT value FROM json_each(?))", (defaults,)
            ).fetchall()
        }
        # Suffixed variants `<default>-<n>`: '-' (0x2D) < '.' (0x2E) bounds the range.
        found.update(
            row[0]
            for row in conn.execute(
                f"""SELECT t.{column} FROM json_each(?) j
                    JOIN {table} t ON t.{column} >= j.value || '-' AND t.{column} < j.value || '.'""",
                (defaults,),
            ).fetchall()
        )
        self._ids = found

    def __contains__(self, item: object) -> bool:
        return item in self._ids


def _load_locked_links(conn: sqlite3.Connection, kind: str, offer_ids: Iterable[str], columns: str) -> list:
    """Operator-locked supplier links restricted to the given offers (only neighborhood offers are ever consulted)."""
    return conn.execute(
        f"""SELECT {columns} FROM prism_supplier_links
            WHERE kind = ? AND locked_by_operator = 1
              AND offer_id IN (SELECT value FROM json_each(?))""",
        (kind, json.dumps(sorted(set(offer_ids)))),
    ).fetchall()


def _load_human_separate_pairs(
    conn: sqlite3.Connection, entity_type: str, record_ids: Iterable[str] | None = None
) -> set[tuple[str, str]]:
    """Return (left_id, right_id) pairs whose latest human reviewer decision is 'separate'.

    When `record_ids` is given, only pairs with both ends in that set are loaded (pairs are only ever
    consulted between offers inside the recluster neighborhood).
    """
    scope_sql = ""
    params: tuple = (entity_type,)
    if record_ids is not None:
        scope_sql = (
            " AND c.left_record_id IN (SELECT value FROM json_each(?))"
            " AND c.right_record_id IN (SELECT value FROM json_each(?))"
        )
        blob = json.dumps(sorted(set(record_ids)))
        params = (entity_type, blob, blob)
    rows = conn.execute(
        f"""SELECT c.left_record_id, c.right_record_id, d.match_classification
           FROM prism_entity_match_decisions d
           JOIN prism_match_candidates c ON c.candidate_id = d.candidate_id
           WHERE c.entity_type = ? AND d.decision_source = 'human_reviewer'{scope_sql}
           ORDER BY d.decided_at ASC, d.decision_version ASC""",
        params,
    ).fetchall()
    latest: dict[tuple[str, str], str] = {}
    for r in rows:
        pair = tuple(sorted((r["left_record_id"], r["right_record_id"])))
        latest[pair] = r["match_classification"]
    return {pair for pair, cls in latest.items() if cls == "separate"}


def _recluster_hotels(
    conn: sqlite3.Connection,
    changed_active: dict[str, dict],
    deactivated_old_canonicals: set[str],
    changed_old_canonicals: set[str],
    data_mode: str,
    now: str,
    *,
    dataset_profile: str = "fixture",
    rich_offers: dict[str, dict] | None = None,
) -> None:
    with prism_span(
        "prism.matching.recluster_hotels",
        {"prism.changed_count": len(changed_active), "prism.deactivated_canonicals": len(deactivated_old_canonicals)},
    ):
        _recluster_hotels_impl(
            conn,
            changed_active,
            deactivated_old_canonicals,
            changed_old_canonicals,
            data_mode,
            now,
            dataset_profile=dataset_profile,
            rich_offers=rich_offers,
        )


def _recluster_hotels_impl(
    conn: sqlite3.Connection,
    changed_active: dict[str, dict],
    deactivated_old_canonicals: set[str],
    changed_old_canonicals: set[str],
    data_mode: str,
    now: str,
    *,
    dataset_profile: str = "fixture",
    rich_offers: dict[str, dict] | None = None,
) -> None:
    neighborhood, affected_canonicals, previous_canonical = _collect_neighborhood(
        conn, "hotel", changed_active, deactivated_old_canonicals, changed_old_canonicals
    )
    if rich_offers:
        for oid, full_offer in rich_offers.items():
            if oid in neighborhood:
                neighborhood[oid] = full_offer

    # Respect operator-locked links and explicit Keep-Separate decisions (Feature #16).
    locked_rows = _load_locked_links(conn, "hotel", neighborhood, "offer_id, canonical_id, room_group_id")
    locked_by_offer = {row["offer_id"]: (row["canonical_id"], row["room_group_id"]) for row in locked_rows}
    forbidden_pairs = _load_human_separate_pairs(conn, "hotel", neighborhood)

    unlocked_offers = [offer for oid, offer in neighborhood.items() if oid not in locked_by_offer]
    locked_groups: dict[str, list[dict]] = defaultdict(list)
    for oid, offer in neighborhood.items():
        if oid in locked_by_offer:
            locked_groups[locked_by_offer[oid][0]].append(offer)

    # Check if an identity-changing update introduced conflicting evidence inside a locked operator group.
    # NEVER silently overwrite the operator lock; enqueue a high-priority review issue instead!
    for cid, members in locked_groups.items():
        if len(members) > 1 and any(m["id"] in changed_active for m in members):
            for idx_i in range(len(members)):
                for idx_j in range(idx_i + 1, len(members)):
                    cmp = compare_hotels(members[idx_i], members[idx_j])
                    if cmp["conflicting_attributes"]:
                        _persist_match_pair(
                            conn,
                            "hotel",
                            members[idx_i],
                            members[idx_j],
                            "locked_decision_contradiction",
                            now,
                            force_review_reason=(
                                "New supplier evidence contradicts locked operator merge: "
                                + "; ".join(cmp["conflicting_attributes"])
                            ),
                        )

    def same_property(a: dict, b: dict) -> bool:
        pair = tuple(sorted((a["id"], b["id"])))
        if pair in forbidden_pairs:
            return False
        return compare_hotels(a, b)["merge"]

    # Attach unlocked offers to an existing operator-locked group if uniquely compatible with all its members.
    remaining_unlocked: list[dict] = []
    for offer in sorted(unlocked_offers, key=lambda o: o["id"]):
        compatible_locked = [
            cid
            for cid, members in sorted(locked_groups.items())
            if members and all(same_property(offer, member) for member in members)
        ]
        if len(compatible_locked) == 1:
            locked_groups[compatible_locked[0]].append(offer)
        else:
            remaining_unlocked.append(offer)

    raw_clusters, cluster_diagnostics = cluster_hotels_with_diagnostics(
        remaining_unlocked, forbidden_pairs=forbidden_pairs
    )
    # Surface transitive false-merge rejections to the review queue!
    for diag in cluster_diagnostics:
        if "TRANSITIVE_CLUSTER_CONFLICT" in diag.get("reason_codes", []):
            src_offer = neighborhood.get(diag.get("offer_id", ""))
            peer_ids = diag.get("matched_member_ids") or diag.get("conflicting_member_ids") or []
            if src_offer and peer_ids and peer_ids[0] in neighborhood:
                _persist_match_pair(
                    conn,
                    "hotel",
                    src_offer,
                    neighborhood[peer_ids[0]],
                    "transitive_cluster_conflict",
                    now,
                    force_review_reason=diag["reason"],
                )

    all_existing = _ExistingIds(conn, "prism_canonical_properties", "canonical_id", "hotel", neighborhood)
    claimed: set[str] = set(locked_groups.keys())
    final_groups: list[tuple[str, dict]] = []

    for cid, offers in sorted(locked_groups.items()):
        built = build_hotel_group(offers, group_id=cid)
        # Preserve operator-locked room_group_id assignments on locked offers.
        for o in built["offers"]:
            if o["id"] in locked_by_offer and locked_by_offer[o["id"]][1]:
                o["room_group_id"] = locked_by_offer[o["id"]][1]
        final_groups.append((cid, built))

    for offers in raw_clusters:
        ordered = sorted(offers, key=lambda o: o["id"])
        default_id = f"hotel-{ordered[0]['id']}"
        member_ids = [o["id"] for o in ordered]
        cid = _choose_stable_canonical_id(
            default_id, member_ids, previous_canonical, claimed, all_existing, affected_canonicals
        )
        claimed.add(cid)
        final_groups.append((cid, build_hotel_group(ordered, group_id=cid)))

    surviving_canonicals: set[str] = set()
    surviving_room_groups: set[str] = set()

    changed_or_affected_cids = deactivated_old_canonicals | changed_old_canonicals
    changed_offer_ids = set(changed_active)
    for cid, group in final_groups:
        surviving_canonicals.add(cid)
        group_touched = (
            cid in changed_or_affected_cids
            or any(
                (o["id"] in changed_active) or (previous_canonical.get(o["id"]) != cid)
                for o in group["offers"]
            )
        )
        if not group_touched:
            for o in group["offers"]:
                surviving_room_groups.add(o["room_group_id"])
            continue
        anchor = group["offers"][0]
        dest_name = offer_destination(anchor)
        coords = next((pin for o in group["offers"] if (pin := coordinates(o)) is not None), None)
        lat, lng = coords if coords is not None else (None, None)
        conn.execute(
            """INSERT INTO prism_canonical_properties
               (canonical_id, destination, canonical_name, normalized_name, address, normalized_address,
                lat, lng, confidence, evidence_json, reason_codes_json, traveler_explanation,
                room_explanations_json, data_mode, version, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
               ON CONFLICT(canonical_id) DO UPDATE SET
                   destination = excluded.destination,
                   canonical_name = excluded.canonical_name,
                   normalized_name = excluded.normalized_name,
                   address = excluded.address,
                   normalized_address = excluded.normalized_address,
                   lat = excluded.lat,
                   lng = excluded.lng,
                   confidence = excluded.confidence,
                   evidence_json = excluded.evidence_json,
                   reason_codes_json = excluded.reason_codes_json,
                   traveler_explanation = excluded.traveler_explanation,
                   room_explanations_json = excluded.room_explanations_json,
                   version = prism_canonical_properties.version + 1,
                   updated_at = excluded.updated_at""",
            (
                cid,
                dest_name,
                group["name"],
                fold_text(group["name"]),
                anchor.get("address"),
                normalize_address(anchor.get("address")) or None,
                lat,
                lng,
                group["confidence"],
                canonical_json(group["evidence"]),
                canonical_json(group.get("reason_codes") or []),
                group.get("traveler_explanation"),
                canonical_json(group.get("room_explanations") or {}),
                data_mode,
                now,
                now,
            ),
        )

        # Upsert compatible room groups under this canonical property.
        rooms_by_id: dict[str, list[dict]] = defaultdict(list)
        for offer in group["offers"]:
            rooms_by_id[offer["room_group_id"]].append(offer)
        for rg_id, rg_offers in sorted(rooms_by_id.items()):
            surviving_room_groups.add(rg_id)
            rep_room = rg_offers[0].get("room") or {}
            conn.execute(
                """INSERT INTO prism_room_groups
                   (room_group_id, canonical_property_id, category, normalized_bed, occupancy,
                    size_sqm, version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                   ON CONFLICT(room_group_id) DO UPDATE SET
                       canonical_property_id = excluded.canonical_property_id,
                       category = excluded.category,
                       normalized_bed = excluded.normalized_bed,
                       occupancy = excluded.occupancy,
                       size_sqm = excluded.size_sqm,
                       version = prism_room_groups.version + 1,
                       updated_at = excluded.updated_at""",
                (
                    rg_id,
                    cid,
                    rep_room.get("category"),
                    normalize_bed(rep_room.get("bed")) or None,
                    rep_room.get("occupancy"),
                    rep_room.get("size_sqm"),
                    now,
                    now,
                ),
            )

        for offer in group["offers"]:
            oid = offer["id"]
            rg_id = offer["room_group_id"]
            prev_cid = previous_canonical.get(oid)
            conn.execute(
                "UPDATE prism_offers SET canonical_id = ?, room_group_id = ?, updated_at = ? WHERE offer_id = ?",
                (cid, rg_id, now, oid),
            )
            if oid not in locked_by_offer:
                existing_link = conn.execute(
                    "SELECT canonical_id, room_group_id, version FROM prism_supplier_links WHERE kind = 'hotel' AND offer_id = ?",
                    (oid,),
                ).fetchone()
                if existing_link is None:
                    conn.execute(
                        """INSERT INTO prism_supplier_links
                           (kind, supplier, supplier_entity_id, offer_id, canonical_id, room_group_id,
                            match_status, locked_by_operator, confidence, evidence_json, version, created_at, updated_at)
                           VALUES ('hotel', ?, ?, ?, ?, ?, 'confirmed', 0, ?, ?, 1, ?, ?)""",
                        (
                            offer["supplier"],
                            offer["supplier_property_id"],
                            oid,
                            cid,
                            rg_id,
                            group["confidence"],
                            canonical_json(group["evidence"]),
                            now,
                            now,
                        ),
                    )
                    _audit(conn, "supplier_link", oid, "linked", None, {"canonical_id": cid, "room_group_id": rg_id}, now)
                elif existing_link["canonical_id"] != cid or existing_link["room_group_id"] != rg_id:
                    conn.execute(
                        """UPDATE prism_supplier_links
                           SET canonical_id = ?, room_group_id = ?, confidence = ?, evidence_json = ?,
                               version = version + 1, updated_at = ?
                           WHERE kind = 'hotel' AND offer_id = ?""",
                        (cid, rg_id, group["confidence"], canonical_json(group["evidence"]), now, oid),
                    )
                    _audit(
                        conn,
                        "supplier_link",
                        oid,
                        "relinked",
                        {"canonical_id": prev_cid, "room_group_id": existing_link["room_group_id"]},
                        {"canonical_id": cid, "room_group_id": rg_id},
                        now,
                    )

        sync_hotel_group_relational(
            conn,
            canonical_id=cid,
            group=group,
            data_mode=data_mode,
            dataset_profile=dataset_profile,
            now=now,
            changed_offer_ids=changed_offer_ids,
        )

    # Record ambiguous / conflicting non-merged hotel pairs in this blocking neighborhood for operator review.
    if len(final_groups) > 1:
        anchors = [g["offers"][0] for _, g in final_groups]
        for idx_a in range(len(anchors)):
            for idx_b in range(idx_a + 1, min(len(anchors), idx_a + 8)):
                if offer_destination(anchors[idx_a]) == offer_destination(anchors[idx_b]):
                    _persist_match_pair(conn, "hotel", anchors[idx_a], anchors[idx_b], "blocking_key_non_merge", now)

    # Prune canonical properties & room groups in this neighborhood that no longer have active offers.
    stale_canonicals = affected_canonicals - surviving_canonicals
    if stale_canonicals:
        for cid in sorted(stale_canonicals):
            still_used = conn.execute(
                "SELECT 1 FROM prism_offers WHERE kind = 'hotel' AND active = 1 AND canonical_id = ? LIMIT 1",
                (cid,),
            ).fetchone()
            if still_used is None:
                conn.execute("DELETE FROM prism_canonical_properties WHERE canonical_id = ?", (cid,))
    if surviving_canonicals:
        cid_list = sorted(surviving_canonicals)
        placeholders = ",".join("?" for _ in cid_list)
        all_rg = conn.execute(
            f"SELECT room_group_id FROM prism_room_groups WHERE canonical_property_id IN ({placeholders})",
            cid_list,
        ).fetchall()
        for row in all_rg:
            rg_id = row["room_group_id"]
            if rg_id not in surviving_room_groups:
                still_used = conn.execute(
                    "SELECT 1 FROM prism_offers WHERE room_group_id = ? AND active = 1 LIMIT 1",
                    (rg_id,),
                ).fetchone()
                if still_used is None:
                    conn.execute("DELETE FROM prism_room_groups WHERE room_group_id = ?", (rg_id,))


def _recluster_experiences(
    conn: sqlite3.Connection,
    changed_active: dict[str, dict],
    deactivated_old_canonicals: set[str],
    changed_old_canonicals: set[str],
    data_mode: str,
    now: str,
    *,
    dataset_profile: str = "fixture",
    rich_offers: dict[str, dict] | None = None,
) -> None:
    neighborhood, affected_canonicals, previous_canonical = _collect_neighborhood(
        conn, "experience", changed_active, deactivated_old_canonicals, changed_old_canonicals
    )
    if rich_offers:
        for oid, full_offer in rich_offers.items():
            if oid in neighborhood:
                neighborhood[oid] = full_offer

    locked_rows = _load_locked_links(conn, "experience", neighborhood, "offer_id, canonical_id")
    locked_by_offer = {row["offer_id"]: row["canonical_id"] for row in locked_rows}
    forbidden_pairs = _load_human_separate_pairs(conn, "experience", neighborhood)

    unlocked_offers = [offer for oid, offer in neighborhood.items() if oid not in locked_by_offer]
    locked_groups: dict[str, list[dict]] = defaultdict(list)
    for oid, offer in neighborhood.items():
        if oid in locked_by_offer:
            locked_groups[locked_by_offer[oid]].append(offer)

    def same_attraction(a: dict, b: dict) -> bool:
        pair = tuple(sorted((a["id"], b["id"])))
        if pair in forbidden_pairs:
            return False
        return classify_experiences(a, b)["classification"] in {"equivalent", "different_inclusions"}

    remaining_unlocked: list[dict] = []
    for offer in sorted(unlocked_offers, key=lambda o: o["id"]):
        compatible_locked = [
            cid
            for cid, members in sorted(locked_groups.items())
            if members and all(same_attraction(offer, member) for member in members)
        ]
        if len(compatible_locked) == 1:
            locked_groups[compatible_locked[0]].append(offer)
        else:
            remaining_unlocked.append(offer)

    raw_clusters = _group_offers(remaining_unlocked, same_attraction, _experience_blocks, forbidden_pairs=forbidden_pairs)
    all_existing = _ExistingIds(conn, "prism_experience_groups", "experience_group_id", "experience", neighborhood)
    claimed: set[str] = set(locked_groups.keys())
    final_groups: list[tuple[str, dict]] = []

    for cid, offers in sorted(locked_groups.items()):
        final_groups.append((cid, build_experience_group(offers, group_id=cid)))

    for offers in raw_clusters:
        ordered = sorted(offers, key=lambda o: o["id"])
        default_id = f"experience-{ordered[0]['id']}"
        member_ids = [o["id"] for o in ordered]
        cid = _choose_stable_canonical_id(
            default_id, member_ids, previous_canonical, claimed, all_existing, affected_canonicals
        )
        claimed.add(cid)
        final_groups.append((cid, build_experience_group(ordered, group_id=cid)))

    surviving_canonicals: set[str] = set()
    for cid, group in final_groups:
        surviving_canonicals.add(cid)
        anchor = min(group["offers"], key=lambda o: (o.get("duration_minutes") or float("inf"), o["id"]))
        dest_name = offer_destination(anchor)
        coords = next((pin for o in group["offers"] if (pin := coordinates(o)) is not None), None)
        lat, lng = coords if coords is not None else (None, None)
        conn.execute(
            """INSERT INTO prism_experience_groups
               (experience_group_id, destination, canonical_name, normalized_attraction, anchor_offer_id,
                lat, lng, confidence, evidence_json, relations_json, traveler_explanation,
                data_mode, version, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
               ON CONFLICT(experience_group_id) DO UPDATE SET
                   destination = excluded.destination,
                   canonical_name = excluded.canonical_name,
                   normalized_attraction = excluded.normalized_attraction,
                   anchor_offer_id = excluded.anchor_offer_id,
                   lat = excluded.lat,
                   lng = excluded.lng,
                   confidence = excluded.confidence,
                   evidence_json = excluded.evidence_json,
                   relations_json = excluded.relations_json,
                   traveler_explanation = excluded.traveler_explanation,
                   version = prism_experience_groups.version + 1,
                   updated_at = excluded.updated_at""",
            (
                cid,
                dest_name,
                group["name"],
                fold_text(group["name"]),
                anchor["id"],
                lat,
                lng,
                group["confidence"],
                canonical_json(group["evidence"]),
                canonical_json(group["relations"]),
                group.get("traveler_explanation"),
                data_mode,
                now,
                now,
            ),
        )

        for offer in group["offers"]:
            oid = offer["id"]
            prev_cid = previous_canonical.get(oid)
            conn.execute(
                "UPDATE prism_offers SET canonical_id = ?, updated_at = ? WHERE offer_id = ?",
                (cid, now, oid),
            )
            if oid not in locked_by_offer:
                existing_link = conn.execute(
                    "SELECT canonical_id FROM prism_supplier_links WHERE kind = 'experience' AND offer_id = ?",
                    (oid,),
                ).fetchone()
                if existing_link is None:
                    conn.execute(
                        """INSERT INTO prism_supplier_links
                           (kind, supplier, supplier_entity_id, offer_id, canonical_id, room_group_id,
                            match_status, locked_by_operator, confidence, evidence_json, version, created_at, updated_at)
                           VALUES ('experience', ?, ?, ?, ?, NULL, 'confirmed', 0, ?, ?, 1, ?, ?)""",
                        (
                            offer["supplier"],
                            offer["supplier_product_id"],
                            oid,
                            cid,
                            group["confidence"],
                            canonical_json(group["evidence"]),
                            now,
                            now,
                        ),
                    )
                    _audit(conn, "supplier_link", oid, "linked", None, {"canonical_id": cid}, now)
                elif existing_link["canonical_id"] != cid:
                    conn.execute(
                        """UPDATE prism_supplier_links
                           SET canonical_id = ?, confidence = ?, evidence_json = ?,
                               version = version + 1, updated_at = ?
                           WHERE kind = 'experience' AND offer_id = ?""",
                        (cid, group["confidence"], canonical_json(group["evidence"]), now, oid),
                    )
                    _audit(
                        conn,
                        "supplier_link",
                        oid,
                        "relinked",
                        {"canonical_id": prev_cid},
                        {"canonical_id": cid},
                        now,
                    )

        sync_experience_group_relational(
            conn,
            experience_group_id=cid,
            group=group,
            data_mode=data_mode,
            dataset_profile=dataset_profile,
            now=now,
        )

    # Record ambiguous / incomplete non-merged experience pairs in this neighborhood for operator review.
    if len(final_groups) > 1:
        anchors = [g["offers"][0] for _, g in final_groups]
        for idx_a in range(len(anchors)):
            for idx_b in range(idx_a + 1, min(len(anchors), idx_a + 8)):
                if offer_destination(anchors[idx_a]) == offer_destination(anchors[idx_b]):
                    _persist_match_pair(conn, "experience", anchors[idx_a], anchors[idx_b], "blocking_key_non_merge", now)

    stale_canonicals = affected_canonicals - surviving_canonicals
    for cid in sorted(stale_canonicals):
        still_used = conn.execute(
            "SELECT 1 FROM prism_offers WHERE kind = 'experience' AND active = 1 AND canonical_id = ? LIMIT 1",
            (cid,),
        ).fetchone()
        if still_used is None:
            conn.execute("DELETE FROM prism_experience_groups WHERE experience_group_id = ?", (cid,))


# ------------------------------------------------------------------ decoupled Tier-2 clustering outbox (O4)

def _compute_hotel_recluster_plan(
    changed_ids: list[str],
    deactivated_old_canonicals: set[str],
    changed_old_canonicals: set[str],
    *,
    rich_offers: dict[str, dict] | None = None,
) -> dict:
    """Read localized hotel blocking neighborhood and compute clustering 100% OUTSIDE any SQLite write lock."""
    with connect() as conn:
        changed_active: dict[str, dict] = {}
        if changed_ids:
            ph = ",".join("?" for _ in changed_ids)
            for row in conn.execute(
                f"SELECT offer_id, normalized_json FROM prism_offers WHERE kind = 'hotel' AND active = 1 AND offer_id IN ({ph})",
                tuple(changed_ids),
            ).fetchall():
                oid = row["offer_id"]
                changed_active[oid] = (rich_offers or {}).get(oid) or json.loads(row["normalized_json"])

        neighborhood, affected_canonicals, previous_canonical = _collect_neighborhood(
            conn, "hotel", changed_active, deactivated_old_canonicals, changed_old_canonicals
        )
        if rich_offers:
            for oid, full_offer in rich_offers.items():
                if oid in neighborhood:
                    neighborhood[oid] = full_offer

        locked_rows = _load_locked_links(conn, "hotel", neighborhood, "offer_id, canonical_id, room_group_id")
        locked_by_offer = {row["offer_id"]: (row["canonical_id"], row["room_group_id"]) for row in locked_rows}
        forbidden_pairs = _load_human_separate_pairs(conn, "hotel", neighborhood)
        all_existing = _ExistingIds(conn, "prism_canonical_properties", "canonical_id", "hotel", neighborhood)

    unlocked_offers = [offer for oid, offer in neighborhood.items() if oid not in locked_by_offer]
    locked_groups: dict[str, list[dict]] = defaultdict(list)
    for oid, offer in neighborhood.items():
        if oid in locked_by_offer:
            locked_groups[locked_by_offer[oid][0]].append(offer)

    locked_contradictions: list[tuple[dict, dict, str]] = []
    for cid, members in locked_groups.items():
        if len(members) > 1 and any(m["id"] in changed_active for m in members):
            for idx_i in range(len(members)):
                for idx_j in range(idx_i + 1, len(members)):
                    cmp = compare_hotels(members[idx_i], members[idx_j])
                    if cmp["conflicting_attributes"]:
                        locked_contradictions.append((
                            members[idx_i],
                            members[idx_j],
                            "New supplier evidence contradicts locked operator merge: "
                            + "; ".join(cmp["conflicting_attributes"]),
                        ))

    def same_property(a: dict, b: dict) -> bool:
        pair = tuple(sorted((a["id"], b["id"])))
        if pair in forbidden_pairs:
            return False
        return compare_hotels(a, b)["merge"]

    remaining_unlocked: list[dict] = []
    for offer in sorted(unlocked_offers, key=lambda o: o["id"]):
        compatible_locked = [
            cid
            for cid, members in sorted(locked_groups.items())
            if members and all(same_property(offer, member) for member in members)
        ]
        if len(compatible_locked) == 1:
            locked_groups[compatible_locked[0]].append(offer)
        else:
            remaining_unlocked.append(offer)

    raw_clusters, cluster_diagnostics = cluster_hotels_with_diagnostics(
        remaining_unlocked, forbidden_pairs=forbidden_pairs
    )
    transitive_conflicts: list[tuple[dict, dict, str]] = []
    for diag in cluster_diagnostics:
        if "TRANSITIVE_CLUSTER_CONFLICT" in diag.get("reason_codes", []):
            src_offer = neighborhood.get(diag.get("offer_id", ""))
            peer_ids = diag.get("matched_member_ids") or diag.get("conflicting_member_ids") or []
            if src_offer and peer_ids and peer_ids[0] in neighborhood:
                transitive_conflicts.append((src_offer, neighborhood[peer_ids[0]], diag["reason"]))

    claimed: set[str] = set(locked_groups.keys())
    final_groups: list[tuple[str, dict]] = []
    for cid, offers in sorted(locked_groups.items()):
        built = build_hotel_group(offers, group_id=cid)
        for o in built["offers"]:
            if o["id"] in locked_by_offer and locked_by_offer[o["id"]][1]:
                o["room_group_id"] = locked_by_offer[o["id"]][1]
        final_groups.append((cid, built))

    for offers in raw_clusters:
        ordered = sorted(offers, key=lambda o: o["id"])
        default_id = f"hotel-{ordered[0]['id']}"
        member_ids = [o["id"] for o in ordered]
        cid = _choose_stable_canonical_id(
            default_id, member_ids, previous_canonical, claimed, all_existing, affected_canonicals
        )
        claimed.add(cid)
        final_groups.append((cid, build_hotel_group(ordered, group_id=cid)))

    changed_or_affected_cids = deactivated_old_canonicals | changed_old_canonicals
    dirty_groups = [
        (cid, grp)
        for cid, grp in final_groups
        if (
            cid in changed_or_affected_cids
            or any(
                (o["id"] in changed_active) or (previous_canonical.get(o["id"]) != cid)
                for o in grp["offers"]
            )
        )
    ]
    return {
        "final_groups": final_groups,
        "dirty_groups": dirty_groups,
        "locked_by_offer": locked_by_offer,
        "previous_canonical": previous_canonical,
        "affected_canonicals": affected_canonicals,
        "locked_contradictions": locked_contradictions,
        "transitive_conflicts": transitive_conflicts,
    }


def _commit_hotel_recluster_plan(
    plan: dict,
    *,
    data_mode: str,
    dataset_profile: str,
    now: str,
    job_id: str | None = None,
) -> None:
    """Commit computed hotel clusters in bounded short transactions (<= CLUSTER_COMMIT_CHUNK_SIZE groups/tx)."""
    final_groups: list[tuple[str, dict]] = plan["final_groups"]
    locked_by_offer: dict = plan["locked_by_offer"]
    previous_canonical: dict = plan["previous_canonical"]
    affected_canonicals: set[str] = plan["affected_canonicals"]

    surviving_canonicals: set[str] = {cid for cid, _ in final_groups}
    surviving_room_groups: set[str] = {
        offer["room_group_id"] for _, grp in final_groups for offer in grp["offers"]
    }

    dirty_groups: list[tuple[str, dict]] = plan.get("dirty_groups", final_groups)
    chunks = [
        dirty_groups[i : i + CLUSTER_COMMIT_CHUNK_SIZE]
        for i in range(0, len(dirty_groups), CLUSTER_COMMIT_CHUNK_SIZE)
    ] or [[]]

    for chunk_idx, chunk in enumerate(chunks):
        is_last = chunk_idx == len(chunks) - 1
        with connect(immediate=True) as conn:
            for cid, group in chunk:
                anchor = group["offers"][0]
                dest_name = offer_destination(anchor)
                coords = next((pin for o in group["offers"] if (pin := coordinates(o)) is not None), None)
                lat, lng = coords if coords is not None else (None, None)
                conn.execute(
                    """INSERT INTO prism_canonical_properties
                       (canonical_id, destination, canonical_name, normalized_name, address, normalized_address,
                        lat, lng, confidence, evidence_json, reason_codes_json, traveler_explanation,
                        room_explanations_json, data_mode, version, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                       ON CONFLICT(canonical_id) DO UPDATE SET
                           destination = excluded.destination,
                           canonical_name = excluded.canonical_name,
                           normalized_name = excluded.normalized_name,
                           address = excluded.address,
                           normalized_address = excluded.normalized_address,
                           lat = excluded.lat,
                           lng = excluded.lng,
                           confidence = excluded.confidence,
                           evidence_json = excluded.evidence_json,
                           reason_codes_json = excluded.reason_codes_json,
                           traveler_explanation = excluded.traveler_explanation,
                           room_explanations_json = excluded.room_explanations_json,
                           version = prism_canonical_properties.version + 1,
                           updated_at = excluded.updated_at""",
                    (
                        cid,
                        dest_name,
                        group["name"],
                        fold_text(group["name"]),
                        anchor.get("address"),
                        normalize_address(anchor.get("address")) or None,
                        lat,
                        lng,
                        group["confidence"],
                        canonical_json(group["evidence"]),
                        canonical_json(group.get("reason_codes") or []),
                        group.get("traveler_explanation"),
                        canonical_json(group.get("room_explanations") or {}),
                        data_mode,
                        now,
                        now,
                    ),
                )

                rooms_by_id: dict[str, list[dict]] = defaultdict(list)
                for offer in group["offers"]:
                    rooms_by_id[offer["room_group_id"]].append(offer)
                for rg_id, rg_offers in sorted(rooms_by_id.items()):
                    rep_room = rg_offers[0].get("room") or {}
                    conn.execute(
                        """INSERT INTO prism_room_groups
                           (room_group_id, canonical_property_id, category, normalized_bed, occupancy,
                            size_sqm, version, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                           ON CONFLICT(room_group_id) DO UPDATE SET
                               canonical_property_id = excluded.canonical_property_id,
                               category = excluded.category,
                               normalized_bed = excluded.normalized_bed,
                               occupancy = excluded.occupancy,
                               size_sqm = excluded.size_sqm,
                               version = prism_room_groups.version + 1,
                               updated_at = excluded.updated_at""",
                        (
                            rg_id,
                            cid,
                            rep_room.get("category"),
                            normalize_bed(rep_room.get("bed")) or None,
                            rep_room.get("occupancy"),
                            rep_room.get("size_sqm"),
                            now,
                            now,
                        ),
                    )

                for offer in group["offers"]:
                    oid = offer["id"]
                    rg_id = offer["room_group_id"]
                    prev_cid = previous_canonical.get(oid)
                    conn.execute(
                        "UPDATE prism_offers SET canonical_id = ?, room_group_id = ?, updated_at = ? WHERE offer_id = ?",
                        (cid, rg_id, now, oid),
                    )
                    if oid not in locked_by_offer:
                        existing_link = conn.execute(
                            "SELECT canonical_id, room_group_id, version FROM prism_supplier_links WHERE kind = 'hotel' AND offer_id = ?",
                            (oid,),
                        ).fetchone()
                        if existing_link is None:
                            conn.execute(
                                """INSERT INTO prism_supplier_links
                                   (kind, supplier, supplier_entity_id, offer_id, canonical_id, room_group_id,
                                    match_status, locked_by_operator, confidence, evidence_json, version, created_at, updated_at)
                                   VALUES ('hotel', ?, ?, ?, ?, ?, 'confirmed', 0, ?, ?, 1, ?, ?)""",
                                (
                                    offer["supplier"],
                                    offer["supplier_property_id"],
                                    oid,
                                    cid,
                                    rg_id,
                                    group["confidence"],
                                    canonical_json(group["evidence"]),
                                    now,
                                    now,
                                ),
                            )
                            _audit(conn, "supplier_link", oid, "linked", None, {"canonical_id": cid, "room_group_id": rg_id}, now)
                        elif existing_link["canonical_id"] != cid or existing_link["room_group_id"] != rg_id:
                            conn.execute(
                                """UPDATE prism_supplier_links
                                   SET canonical_id = ?, room_group_id = ?, confidence = ?, evidence_json = ?,
                                       version = version + 1, updated_at = ?
                                   WHERE kind = 'hotel' AND offer_id = ?""",
                                (cid, rg_id, group["confidence"], canonical_json(group["evidence"]), now, oid),
                            )
                            _audit(
                                conn,
                                "supplier_link",
                                oid,
                                "relinked",
                                {"canonical_id": prev_cid, "room_group_id": existing_link["room_group_id"]},
                                {"canonical_id": cid, "room_group_id": rg_id},
                                now,
                            )

                sync_hotel_group_relational(
                    conn,
                    canonical_id=cid,
                    group=group,
                    data_mode=data_mode,
                    dataset_profile=dataset_profile,
                    now=now,
                )

            if is_last:
                for left_o, right_o, reason in plan["locked_contradictions"]:
                    _persist_match_pair(conn, "hotel", left_o, right_o, "locked_decision_contradiction", now, force_review_reason=reason)
                for left_o, right_o, reason in plan["transitive_conflicts"]:
                    _persist_match_pair(conn, "hotel", left_o, right_o, "transitive_cluster_conflict", now, force_review_reason=reason)
                if len(final_groups) > 1:
                    anchors = [g["offers"][0] for _, g in final_groups]
                    for idx_a in range(len(anchors)):
                        for idx_b in range(idx_a + 1, min(len(anchors), idx_a + 8)):
                            if offer_destination(anchors[idx_a]) == offer_destination(anchors[idx_b]):
                                _persist_match_pair(conn, "hotel", anchors[idx_a], anchors[idx_b], "blocking_key_non_merge", now)

                stale_canonicals = affected_canonicals - surviving_canonicals
                for cid in sorted(stale_canonicals):
                    still_used = conn.execute(
                        "SELECT 1 FROM prism_offers WHERE kind = 'hotel' AND active = 1 AND canonical_id = ? LIMIT 1",
                        (cid,),
                    ).fetchone()
                    if still_used is None:
                        conn.execute("DELETE FROM prism_canonical_properties WHERE canonical_id = ?", (cid,))
                if surviving_canonicals:
                    cid_list = sorted(surviving_canonicals)
                    placeholders = ",".join("?" for _ in cid_list)
                    all_rg = conn.execute(
                        f"SELECT room_group_id FROM prism_room_groups WHERE canonical_property_id IN ({placeholders})",
                        cid_list,
                    ).fetchall()
                    for row in all_rg:
                        rg_id = row["room_group_id"]
                        if rg_id not in surviving_room_groups:
                            still_used = conn.execute(
                                "SELECT 1 FROM prism_offers WHERE room_group_id = ? AND active = 1 LIMIT 1",
                                (rg_id,),
                            ).fetchone()
                            if still_used is None:
                                conn.execute("DELETE FROM prism_room_groups WHERE room_group_id = ?", (rg_id,))
                if job_id is not None:
                    conn.execute(
                        "UPDATE prism_jobs SET status = 'completed', completed_at = ?, error_message = NULL WHERE job_id = ?",
                        (now, job_id),
                    )


def _compute_experience_recluster_plan(
    changed_ids: list[str],
    deactivated_old_canonicals: set[str],
    changed_old_canonicals: set[str],
    *,
    rich_offers: dict[str, dict] | None = None,
) -> dict:
    """Read localized experience blocking neighborhood and compute clustering 100% OUTSIDE any SQLite write lock."""
    with connect() as conn:
        changed_active: dict[str, dict] = {}
        if changed_ids:
            ph = ",".join("?" for _ in changed_ids)
            for row in conn.execute(
                f"SELECT offer_id, normalized_json FROM prism_offers WHERE kind = 'experience' AND active = 1 AND offer_id IN ({ph})",
                tuple(changed_ids),
            ).fetchall():
                oid = row["offer_id"]
                changed_active[oid] = (rich_offers or {}).get(oid) or json.loads(row["normalized_json"])

        neighborhood, affected_canonicals, previous_canonical = _collect_neighborhood(
            conn, "experience", changed_active, deactivated_old_canonicals, changed_old_canonicals
        )
        if rich_offers:
            for oid, full_offer in rich_offers.items():
                if oid in neighborhood:
                    neighborhood[oid] = full_offer

        locked_rows = _load_locked_links(conn, "experience", neighborhood, "offer_id, canonical_id")
        locked_by_offer = {row["offer_id"]: row["canonical_id"] for row in locked_rows}
        forbidden_pairs = _load_human_separate_pairs(conn, "experience", neighborhood)
        all_existing = _ExistingIds(conn, "prism_experience_groups", "experience_group_id", "experience", neighborhood)

    unlocked_offers = [offer for oid, offer in neighborhood.items() if oid not in locked_by_offer]
    locked_groups: dict[str, list[dict]] = defaultdict(list)
    for oid, offer in neighborhood.items():
        if oid in locked_by_offer:
            locked_groups[locked_by_offer[oid]].append(offer)

    def same_attraction(a: dict, b: dict) -> bool:
        pair = tuple(sorted((a["id"], b["id"])))
        if pair in forbidden_pairs:
            return False
        return classify_experiences(a, b)["classification"] in {"equivalent", "different_inclusions"}

    remaining_unlocked: list[dict] = []
    for offer in sorted(unlocked_offers, key=lambda o: o["id"]):
        compatible_locked = [
            cid
            for cid, members in sorted(locked_groups.items())
            if members and all(same_attraction(offer, member) for member in members)
        ]
        if len(compatible_locked) == 1:
            locked_groups[compatible_locked[0]].append(offer)
        else:
            remaining_unlocked.append(offer)

    raw_clusters = _group_offers(remaining_unlocked, same_attraction, _experience_blocks, forbidden_pairs=forbidden_pairs)
    claimed: set[str] = set(locked_groups.keys())
    final_groups: list[tuple[str, dict]] = []

    for cid, offers in sorted(locked_groups.items()):
        final_groups.append((cid, build_experience_group(offers, group_id=cid)))

    for offers in raw_clusters:
        ordered = sorted(offers, key=lambda o: o["id"])
        default_id = f"experience-{ordered[0]['id']}"
        member_ids = [o["id"] for o in ordered]
        cid = _choose_stable_canonical_id(
            default_id, member_ids, previous_canonical, claimed, all_existing, affected_canonicals
        )
        claimed.add(cid)
        final_groups.append((cid, build_experience_group(ordered, group_id=cid)))

    return {
        "final_groups": final_groups,
        "locked_by_offer": locked_by_offer,
        "previous_canonical": previous_canonical,
        "affected_canonicals": affected_canonicals,
    }


def _commit_experience_recluster_plan(
    plan: dict,
    *,
    data_mode: str,
    dataset_profile: str,
    now: str,
    job_id: str | None = None,
) -> None:
    """Commit computed experience clusters in bounded short transactions (<= CLUSTER_COMMIT_CHUNK_SIZE groups/tx)."""
    final_groups: list[tuple[str, dict]] = plan["final_groups"]
    locked_by_offer: dict = plan["locked_by_offer"]
    previous_canonical: dict = plan["previous_canonical"]
    affected_canonicals: set[str] = plan["affected_canonicals"]
    surviving_canonicals: set[str] = {cid for cid, _ in final_groups}

    chunks = [
        final_groups[i : i + CLUSTER_COMMIT_CHUNK_SIZE]
        for i in range(0, len(final_groups), CLUSTER_COMMIT_CHUNK_SIZE)
    ] or [[]]

    for chunk_idx, chunk in enumerate(chunks):
        is_last = chunk_idx == len(chunks) - 1
        with connect(immediate=True) as conn:
            for cid, group in chunk:
                anchor = min(group["offers"], key=lambda o: (o.get("duration_minutes") or float("inf"), o["id"]))
                dest_name = offer_destination(anchor)
                coords = next((pin for o in group["offers"] if (pin := coordinates(o)) is not None), None)
                lat, lng = coords if coords is not None else (None, None)
                conn.execute(
                    """INSERT INTO prism_experience_groups
                       (experience_group_id, destination, canonical_name, normalized_attraction, anchor_offer_id,
                        lat, lng, confidence, evidence_json, relations_json, traveler_explanation,
                        data_mode, version, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                       ON CONFLICT(experience_group_id) DO UPDATE SET
                           destination = excluded.destination,
                           canonical_name = excluded.canonical_name,
                           normalized_attraction = excluded.normalized_attraction,
                           anchor_offer_id = excluded.anchor_offer_id,
                           lat = excluded.lat,
                           lng = excluded.lng,
                           confidence = excluded.confidence,
                           evidence_json = excluded.evidence_json,
                           relations_json = excluded.relations_json,
                           traveler_explanation = excluded.traveler_explanation,
                           version = prism_experience_groups.version + 1,
                           updated_at = excluded.updated_at""",
                    (
                        cid,
                        dest_name,
                        group["name"],
                        fold_text(group["name"]),
                        anchor["id"],
                        lat,
                        lng,
                        group["confidence"],
                        canonical_json(group["evidence"]),
                        canonical_json(group["relations"]),
                        group.get("traveler_explanation"),
                        data_mode,
                        now,
                        now,
                    ),
                )

                for offer in group["offers"]:
                    oid = offer["id"]
                    prev_cid = previous_canonical.get(oid)
                    conn.execute(
                        "UPDATE prism_offers SET canonical_id = ?, updated_at = ? WHERE offer_id = ?",
                        (cid, now, oid),
                    )
                    if oid not in locked_by_offer:
                        existing_link = conn.execute(
                            "SELECT canonical_id FROM prism_supplier_links WHERE kind = 'experience' AND offer_id = ?",
                            (oid,),
                        ).fetchone()
                        if existing_link is None:
                            conn.execute(
                                """INSERT INTO prism_supplier_links
                                   (kind, supplier, supplier_entity_id, offer_id, canonical_id, room_group_id,
                                    match_status, locked_by_operator, confidence, evidence_json, version, created_at, updated_at)
                                   VALUES ('experience', ?, ?, ?, ?, NULL, 'confirmed', 0, ?, ?, 1, ?, ?)""",
                                (
                                    offer["supplier"],
                                    offer["supplier_product_id"],
                                    oid,
                                    cid,
                                    group["confidence"],
                                    canonical_json(group["evidence"]),
                                    now,
                                    now,
                                ),
                            )
                            _audit(conn, "supplier_link", oid, "linked", None, {"canonical_id": cid}, now)
                        elif existing_link["canonical_id"] != cid:
                            conn.execute(
                                """UPDATE prism_supplier_links
                                   SET canonical_id = ?, confidence = ?, evidence_json = ?,
                                       version = version + 1, updated_at = ?
                                   WHERE kind = 'experience' AND offer_id = ?""",
                                (cid, group["confidence"], canonical_json(group["evidence"]), now, oid),
                            )
                            _audit(
                                conn,
                                "supplier_link",
                                oid,
                                "relinked",
                                {"canonical_id": prev_cid},
                                {"canonical_id": cid},
                                now,
                            )

                sync_experience_group_relational(
                    conn,
                    experience_group_id=cid,
                    group=group,
                    data_mode=data_mode,
                    dataset_profile=dataset_profile,
                    now=now,
                )

            if is_last:
                if len(final_groups) > 1:
                    anchors = [g["offers"][0] for _, g in final_groups]
                    for idx_a in range(len(anchors)):
                        for idx_b in range(idx_a + 1, min(len(anchors), idx_a + 8)):
                            if offer_destination(anchors[idx_a]) == offer_destination(anchors[idx_b]):
                                _persist_match_pair(conn, "experience", anchors[idx_a], anchors[idx_b], "blocking_key_non_merge", now)

                stale_canonicals = affected_canonicals - surviving_canonicals
                for cid in sorted(stale_canonicals):
                    still_used = conn.execute(
                        "SELECT 1 FROM prism_offers WHERE kind = 'experience' AND active = 1 AND canonical_id = ? LIMIT 1",
                        (cid,),
                    ).fetchone()
                    if still_used is None:
                        conn.execute("DELETE FROM prism_experience_groups WHERE experience_group_id = ?", (cid,))
                if job_id is not None:
                    conn.execute(
                        "UPDATE prism_jobs SET status = 'completed', completed_at = ?, error_message = NULL WHERE job_id = ?",
                        (now, job_id),
                    )


def process_pending_prism_jobs(
    *,
    job_ids: list[str] | None = None,
    rich_offers_by_job: dict[str, dict[str, dict]] | None = None,
    bump_revision: bool = True,
    coalesce: bool = False,
) -> list[dict]:
    """Drain pending Tier-2 outbox jobs from `prism_jobs` with lock-free clustering and chunked commits.

    When `coalesce=True` (used by streaming bulk imports), multiple pending jobs of the same
    `job_type` are merged into a single deduplicated pass so N chunks only trigger 1 clustering pass
    instead of N redundant passes.
    """
    ensure_schema()
    with connect() as conn:
        if job_ids is not None:
            if not job_ids:
                return []
            ph = ",".join("?" for _ in job_ids)
            rows = conn.execute(
                f"SELECT * FROM prism_jobs WHERE status = 'pending' AND job_id IN ({ph}) ORDER BY created_at ASC, job_id ASC",
                tuple(job_ids),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM prism_jobs WHERE status = 'pending' ORDER BY created_at ASC, job_id ASC"
            ).fetchall()

    # Optional coalescing of sibling pending jobs by job_type (O(N) bulk-import optimization)
    batches: list[tuple[list[str], str, dict]] = []
    if coalesce and len(rows) > 1:
        by_type: dict[str, list[Any]] = {}
        for r in rows:
            by_type.setdefault(r["job_type"], []).append(r)
        for jtype, group_rows in by_type.items():
            merged_changed: set[str] = set()
            merged_deact: set[str] = set()
            merged_old: set[str] = set()
            merged_dests: set[str] = set()
            last_payload: dict[str, Any] = {}
            group_ids: list[str] = []
            for r in group_rows:
                group_ids.append(r["job_id"])
                p = json.loads(r["payload_json"] or "{}")
                last_payload = p
                merged_changed.update(p.get("changed_ids") or [])
                merged_deact.update(p.get("deactivated_old_canonicals") or [])
                merged_old.update(p.get("changed_old_canonicals") or [])
                merged_dests.update(p.get("touched_destinations") or [])
            merged_payload = {
                "changed_ids": sorted(merged_changed),
                "deactivated_old_canonicals": sorted(merged_deact),
                "changed_old_canonicals": sorted(merged_old),
                "touched_destinations": sorted(merged_dests),
                "data_mode": last_payload.get("data_mode") or "sample_feed",
                "dataset_profile": last_payload.get("dataset_profile") or "fixture",
            }
            batches.append((group_ids, jtype, merged_payload))
    else:
        for r in rows:
            batches.append(([r["job_id"]], r["job_type"], json.loads(r["payload_json"] or "{}")))

    results: list[dict] = []
    any_completed = False
    touched_destinations: set[str] = set()
    for batch_ids, jtype, payload in batches:
        primary_jid = batch_ids[-1]
        superseded_ids = batch_ids[:-1]
        touched_destinations.update(payload.get("touched_destinations") or [])
        now = _now()
        with connect(immediate=True) as conn:
            ph_b = ",".join("?" for _ in batch_ids)
            conn.execute(
                f"UPDATE prism_jobs SET status = 'running', attempts = attempts + 1, started_at = ? WHERE job_id IN ({ph_b})",
                (now, *batch_ids),
            )
        try:
            rich = (rich_offers_by_job or {}).get(primary_jid) if len(batch_ids) == 1 else None
            if jtype == "recluster_hotels":
                plan = _compute_hotel_recluster_plan(
                    payload.get("changed_ids") or [],
                    set(payload.get("deactivated_old_canonicals") or []),
                    set(payload.get("changed_old_canonicals") or []),
                    rich_offers=rich,
                )
                _commit_hotel_recluster_plan(
                    plan,
                    data_mode=payload.get("data_mode") or "sample_feed",
                    dataset_profile=payload.get("dataset_profile") or "fixture",
                    now=now,
                    job_id=primary_jid,
                )
                if superseded_ids:
                    with connect(immediate=True) as conn:
                        ph_s = ",".join("?" for _ in superseded_ids)
                        conn.execute(
                            f"UPDATE prism_jobs SET status = 'completed', completed_at = ? WHERE job_id IN ({ph_s})",
                            (_now(), *superseded_ids),
                        )
                results.append({"job_id": primary_jid, "coalesced_jobs": len(batch_ids), "job_type": jtype, "status": "completed", "groups": len(plan["final_groups"])})
                any_completed = True
            elif jtype == "recluster_experiences":
                plan = _compute_experience_recluster_plan(
                    payload.get("changed_ids") or [],
                    set(payload.get("deactivated_old_canonicals") or []),
                    set(payload.get("changed_old_canonicals") or []),
                    rich_offers=rich,
                )
                _commit_experience_recluster_plan(
                    plan,
                    data_mode=payload.get("data_mode") or "sample_feed",
                    dataset_profile=payload.get("dataset_profile") or "fixture",
                    now=now,
                    job_id=primary_jid,
                )
                if superseded_ids:
                    with connect(immediate=True) as conn:
                        ph_s = ",".join("?" for _ in superseded_ids)
                        conn.execute(
                            f"UPDATE prism_jobs SET status = 'completed', completed_at = ? WHERE job_id IN ({ph_s})",
                            (_now(), *superseded_ids),
                        )
                results.append({"job_id": primary_jid, "coalesced_jobs": len(batch_ids), "job_type": jtype, "status": "completed", "groups": len(plan["final_groups"])})
                any_completed = True
        except Exception as exc:
            with connect(immediate=True) as conn:
                ph_b = ",".join("?" for _ in batch_ids)
                conn.execute(
                    f"UPDATE prism_jobs SET status = 'failed', error_message = ? WHERE job_id IN ({ph_b})",
                    (str(exc)[:1000], *batch_ids),
                )
            raise

    if any_completed:
        now_done = _now()
        if bump_revision:
            with connect(immediate=True) as conn:
                _bump_revision(conn, now_done)
                if touched_destinations:
                    _bump_destination_revisions(conn, touched_destinations, now_done, structural=True, price=True)
        clear_snapshot_cache(destinations=touched_destinations if touched_destinations else None)
    return results


# ------------------------------------------------------------------ transactional ingestion persistence

def persist_ingestion_batch(
    *,
    source_name: str,
    adapter_name: str,
    data_mode: str,
    policy: str,
    source_fingerprint: str,
    total_records: int,
    prepared: list[PreparedOffer],
    quarantined: list[QuarantinedEntry],
    conflict_count: int,
    replace_data_mode: str | None = None,
    fixture_meta: tuple[str, str] | None = None,
    dataset_profile: str = "fixture",
    defer_tier2_jobs: bool = False,
) -> dict:
    """Atomically persist one ingestion batch (raw records, quarantine, offers, versions, links).

    Uses a 3-tier fast path:
      - Tier 0 (payload_hash unchanged): O(1) skip, zero version/matching churn.
      - Tier 1 (identity_hash unchanged, commercial terms changed): O(1) offer update + new version row.
      - Tier 2 (new offer or identity_hash changed): localized blocking-key neighborhood re-clustering.
    """
    ensure_schema()
    now = _now()
    run_id = "run-" + uuid.uuid4().hex[:12]

    reason_counts: dict[str, int] = defaultdict(int)
    for entry in quarantined:
        for code in entry.reason_codes:
            reason_counts[code] += 1

    with connect(immediate=True) as conn:
        ensure_exchange_rates(conn)
        conn.execute(
            """INSERT INTO prism_ingestion_runs
               (run_id, source_name, adapter_name, data_mode, policy, source_fingerprint, status,
                total_records, inserted_count, updated_count, unchanged_count, quarantined_count,
                conflict_count, reason_counts_json, created_at, batch_profile, started_at, completed_at)
               VALUES (?, ?, ?, ?, ?, ?, 'COMPLETED', ?, 0, 0, 0, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                source_name,
                adapter_name,
                data_mode,
                policy,
                source_fingerprint,
                total_records,
                sum(1 for q in quarantined if q.disposition == "quarantined"),
                conflict_count,
                canonical_json(dict(sorted(reason_counts.items()))),
                now,
                dataset_profile,
                now,
                now,
            ),
        )

        # Dedupe: skip a quarantine row when an unresolved row from the same source family (e.g. a connector's
        # shadow seed, replays and live syncs, or one file's chunks) already holds an identical raw record
        # (same kind + raw_json). One query per batch, not per record.
        open_quarantine_keys: set[tuple[str, str]] = set()
        if quarantined:
            family = _quarantine_source_family(source_name)
            like_family = family.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            for row in conn.execute(
                """SELECT q.kind, q.raw_json FROM prism_quarantine q
                   JOIN prism_ingestion_runs r ON r.run_id = q.run_id
                   WHERE (r.source_name = ? OR r.source_name LIKE ? ESCAPE '\\' OR r.source_name LIKE ? ESCAPE '\\')
                     AND q.resolution_status = 'open'""",
                (family, like_family + ":%", like_family + "#%"),
            ).fetchall():
                open_quarantine_keys.add((row["kind"], row["raw_json"]))

        for entry in quarantined:
            dedupe_key = (entry.kind, entry.raw_json)
            if dedupe_key in open_quarantine_keys:
                continue
            open_quarantine_keys.add(dedupe_key)
            conn.execute(
                """INSERT INTO prism_quarantine
                   (run_id, kind, record_index, external_id, supplier, disposition,
                    reason_codes_json, messages_json, raw_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    entry.kind,
                    entry.record_index,
                    entry.external_id,
                    entry.supplier,
                    entry.disposition,
                    canonical_json(list(entry.reason_codes)),
                    canonical_json(list(entry.messages)),
                    entry.raw_json,
                    now,
                ),
            )

        inserted_count = 0
        updated_count = 0
        unchanged_count = 0

        changed_hotels: dict[str, dict] = {}
        refreshed_rates: dict[str, dict] = {}
        refreshed_experiences: dict[str, dict] = {}
        changed_experiences: dict[str, dict] = {}
        changed_hotel_old_canonicals: set[str] = set()
        changed_exp_old_canonicals: set[str] = set()
        deactivated_hotel_canonicals: set[str] = set()
        deactivated_exp_canonicals: set[str] = set()
        touched_destinations: set[str] = set()
        mutated = False

        incoming_ids = {item.offer_id for item in prepared}

        # When syncing a fixture source that changed on disk, deactivate prior fixture rows no longer present.
        if replace_data_mode is not None:
            prior_rows = conn.execute(
                "SELECT offer_id, kind, destination, canonical_id FROM prism_offers WHERE data_mode = ? AND active = 1",
                (replace_data_mode,),
            ).fetchall()
            for row in prior_rows:
                oid = row["offer_id"]
                if oid not in incoming_ids:
                    conn.execute(
                        "UPDATE prism_offers SET active = 0, room_group_id = NULL, updated_at = ? WHERE offer_id = ?",
                        (now, oid),
                    )
                    conn.execute("DELETE FROM prism_blocking_keys WHERE offer_id = ?", (oid,))
                    conn.execute("DELETE FROM prism_supplier_links WHERE offer_id = ?", (oid,))
                    if row["destination"]:
                        touched_destinations.add(row["destination"])
                    if row["kind"] == "hotel":
                        deactivated_hotel_canonicals.add(row["canonical_id"])
                    else:
                        deactivated_exp_canonicals.add(row["canonical_id"])
                    mutated = True

        # prepare_batch has already consolidated IDs. Probe the primary key in one
        # query without fetching large normalized payloads for unchanged offers.
        existing_offers = {row["offer_id"]: row for row in conn.execute(
            """SELECT offer_id, active, kind, payload_hash, identity_hash, commercial_hash,
                      current_version, canonical_id, destination, currency, total_price
               FROM prism_offers WHERE offer_id IN (SELECT value FROM json_each(?))""",
            (canonical_json(sorted(incoming_ids)),),
        )}
        for item in prepared:
            existing = existing_offers.get(item.offer_id)

            # Check raw record dedupe (only insert new raw record version if raw_hash changed).
            latest_raw = conn.execute(
                """SELECT record_version, raw_hash FROM prism_raw_records
                   WHERE kind = ? AND supplier = ? AND external_id = ?
                   ORDER BY record_version DESC LIMIT 1""",
                (item.kind, item.supplier, item.offer_id),
            ).fetchone()
            if latest_raw is None or latest_raw["raw_hash"] != item.raw_hash:
                next_raw_ver = 1 if latest_raw is None else latest_raw["record_version"] + 1
                conn.execute(
                    """INSERT INTO prism_raw_records
                       (run_id, kind, supplier, external_id, supplier_entity_id,
                        raw_hash, record_version, raw_json, ingested_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        run_id,
                        item.kind,
                        item.supplier,
                        item.offer_id,
                        item.supplier_entity_id,
                        item.raw_hash,
                        next_raw_ver,
                        item.raw_json,
                        now,
                    ),
                )

            # Preserve raw provenance above even when normalized fields are identical.
            if (existing is not None and existing["active"] == 1
                    and existing["kind"] == item.kind and existing["payload_hash"] == item.payload_hash):
                unchanged_count += 1
                continue

            compact_offer = _strip_relational_fields(item.normalized)
            norm_json = canonical_json(compact_offer)
            idx_json = canonical_json(item.normalized_index)
            offer = item.normalized
            dest_name = offer_destination(offer)
            avail = None if offer.get("available") is None else int(offer["available"])
            tax_inc = None if offer.get("tax_inclusive") is None else int(offer["tax_inclusive"])

            if existing is None:
                # Brand new offer -> insert with pending canonical_id, schedule Tier 2 matching.
                conn.execute(
                    """INSERT INTO prism_offers
                       (offer_id, kind, destination, supplier, supplier_entity_id, canonical_id,
                        room_group_id, current_version, payload_hash, identity_hash, commercial_hash,
                        normalized_json, normalized_index_json, currency, base_price, taxes,
                        mandatory_fees, total_price, tax_inclusive, fee_basis, available,
                        valid_from, valid_until, verified_at, data_mode, source_run_id, active,
                        created_at, updated_at, dataset_profile)
                       VALUES (?, ?, ?, ?, ?, ?, NULL, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                    (
                        item.offer_id,
                        item.kind,
                        dest_name,
                        item.supplier,
                        item.supplier_entity_id,
                        f"pending:{item.offer_id}",
                        item.payload_hash,
                        item.identity_hash,
                        item.commercial_hash,
                        norm_json,
                        idx_json,
                        offer.get("currency"),
                        offer.get("base_price"),
                        offer.get("taxes"),
                        offer.get("mandatory_fees"),
                        offer.get("total_price"),
                        tax_inc,
                        offer.get("fee_basis"),
                        avail,
                        offer.get("valid_from"),
                        offer.get("valid_until"),
                        offer.get("verified_at"),
                        data_mode,
                        run_id,
                        now,
                        now,
                        dataset_profile,
                    ),
                )
                conn.execute(
                    """INSERT INTO prism_offer_versions
                       (offer_id, version, run_id, payload_hash, identity_hash, commercial_hash,
                        currency, base_price, taxes, mandatory_fees, total_price, normalized_json,
                        change_summary, recorded_at)
                       VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'initial_ingest', ?)""",
                    (
                        item.offer_id,
                        run_id,
                        item.payload_hash,
                        item.identity_hash,
                        item.commercial_hash,
                        offer.get("currency"),
                        offer.get("base_price"),
                        offer.get("taxes"),
                        offer.get("mandatory_fees"),
                        offer.get("total_price"),
                        norm_json,
                        now,
                    ),
                )
                _refresh_blocking_keys(conn, item.offer_id, item.kind, offer)
                if item.kind == "hotel":
                    changed_hotels[item.offer_id] = offer
                else:
                    changed_experiences[item.offer_id] = offer
                touched_destinations.add(dest_name)
                inserted_count += 1
                mutated = True
            else:
                # Tier 1 or Tier 2 update -> increment version and preserve quote history.
                next_ver = existing["current_version"] + 1
                summary = (
                    "reactivated"
                    if existing["active"] == 0 and existing["payload_hash"] == item.payload_hash
                    else _describe_offer_change(existing, item)
                )
                identity_changed = (
                    existing["active"] == 0
                    or existing["kind"] != item.kind
                    or existing["identity_hash"] != item.identity_hash
                )
                if existing["kind"] != item.kind:
                    # Cross-kind replacement: clean old link and canonical membership.
                    conn.execute("DELETE FROM prism_supplier_links WHERE offer_id = ?", (item.offer_id,))
                    if existing["kind"] == "hotel":
                        deactivated_hotel_canonicals.add(existing["canonical_id"])
                    else:
                        deactivated_exp_canonicals.add(existing["canonical_id"])

                conn.execute(
                    """UPDATE prism_offers
                       SET kind = ?, supplier = ?, supplier_entity_id = ?, current_version = ?,
                           payload_hash = ?, identity_hash = ?, commercial_hash = ?,
                           normalized_json = ?, normalized_index_json = ?, currency = ?,
                           base_price = ?, taxes = ?, mandatory_fees = ?, total_price = ?,
                           tax_inclusive = ?, fee_basis = ?, available = ?, valid_from = ?,
                           valid_until = ?, verified_at = ?, data_mode = ?, source_run_id = ?,
                           active = 1, updated_at = ?
                       WHERE offer_id = ?""",
                    (
                        item.kind,
                        item.supplier,
                        item.supplier_entity_id,
                        next_ver,
                        item.payload_hash,
                        item.identity_hash,
                        item.commercial_hash,
                        norm_json,
                        idx_json,
                        offer.get("currency"),
                        offer.get("base_price"),
                        offer.get("taxes"),
                        offer.get("mandatory_fees"),
                        offer.get("total_price"),
                        tax_inc,
                        offer.get("fee_basis"),
                        avail,
                        offer.get("valid_from"),
                        offer.get("valid_until"),
                        offer.get("verified_at"),
                        data_mode,
                        run_id,
                        now,
                        item.offer_id,
                    ),
                )
                conn.execute(
                    """INSERT INTO prism_offer_versions
                       (offer_id, version, run_id, payload_hash, identity_hash, commercial_hash,
                        currency, base_price, taxes, mandatory_fees, total_price, normalized_json,
                        change_summary, recorded_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        item.offer_id,
                        next_ver,
                        run_id,
                        item.payload_hash,
                        item.identity_hash,
                        item.commercial_hash,
                        offer.get("currency"),
                        offer.get("base_price"),
                        offer.get("taxes"),
                        offer.get("mandatory_fees"),
                        offer.get("total_price"),
                        norm_json,
                        summary,
                        now,
                    ),
                )
                _audit(
                    conn,
                    "offer",
                    item.offer_id,
                    "updated",
                    {"version": existing["current_version"], "total_price": existing["total_price"]},
                    {"version": next_ver, "total_price": offer.get("total_price"), "summary": summary},
                    now,
                )
                if adapter_name == "tbo_staging" and item.kind == "hotel" and offer.get("dated_quotes"):
                    # A supplier can return a revised fare with the same booking code.
                    # Version the relational quotes without changing the source hash.
                    offer = {**offer, "dated_quotes": [
                        {**q, "quote_version": next_ver} for q in offer["dated_quotes"]
                    ]}
                    if not identity_changed:
                        refreshed_rates[item.offer_id] = offer
                if not identity_changed and item.kind == "experience" and offer.get("dated_quotes"):
                    refreshed_experiences[item.offer_id] = offer
                if identity_changed:
                    _refresh_blocking_keys(conn, item.offer_id, item.kind, offer)
                    if item.kind == "hotel":
                        changed_hotels[item.offer_id] = offer
                        if existing["canonical_id"] and not existing["canonical_id"].startswith("pending:"):
                            changed_hotel_old_canonicals.add(existing["canonical_id"])
                    else:
                        changed_experiences[item.offer_id] = offer
                        if existing["canonical_id"] and not existing["canonical_id"].startswith("pending:"):
                            changed_exp_old_canonicals.add(existing["canonical_id"])
                touched_destinations.add(dest_name)
                if existing["destination"]:
                    touched_destinations.add(existing["destination"])
                updated_count += 1
                mutated = True

        conn.execute(
            """UPDATE prism_ingestion_runs
               SET inserted_count = ?, updated_count = ?, unchanged_count = ?
               WHERE run_id = ?""",
            (inserted_count, updated_count, unchanged_count, run_id),
        )

        enqueued_job_ids: list[str] = []
        if defer_tier2_jobs:
            # Async transactional outbox mode (O4): enqueue Tier-2 reclustering jobs in Tx 1
            # so SQLite's write lock is released in <20 ms; process_pending_prism_jobs() computes
            # outside any write lock and commits in bounded 8-group chunks!
            if changed_hotels or deactivated_hotel_canonicals:
                h_job_id = "job-h-" + uuid.uuid4().hex[:12]
                conn.execute(
                    """INSERT INTO prism_jobs (job_id, job_type, status, payload_json, attempts, created_at)
                       VALUES (?, 'recluster_hotels', 'pending', ?, 0, ?)""",
                    (
                        h_job_id,
                        canonical_json({
                            "run_id": run_id,
                            "changed_ids": sorted(changed_hotels.keys()),
                            "deactivated_old_canonicals": sorted(deactivated_hotel_canonicals),
                            "changed_old_canonicals": sorted(changed_hotel_old_canonicals),
                            "data_mode": data_mode,
                            "dataset_profile": dataset_profile,
                            "touched_destinations": sorted(touched_destinations),
                        }),
                        now,
                    ),
                )
                enqueued_job_ids.append(h_job_id)
            if changed_experiences or deactivated_exp_canonicals:
                e_job_id = "job-e-" + uuid.uuid4().hex[:12]
                conn.execute(
                    """INSERT INTO prism_jobs (job_id, job_type, status, payload_json, attempts, created_at)
                       VALUES (?, 'recluster_experiences', 'pending', ?, 0, ?)""",
                    (
                        e_job_id,
                        canonical_json({
                            "run_id": run_id,
                            "changed_ids": sorted(changed_experiences.keys()),
                            "deactivated_old_canonicals": sorted(deactivated_exp_canonicals),
                            "changed_old_canonicals": sorted(changed_exp_old_canonicals),
                            "data_mode": data_mode,
                            "dataset_profile": dataset_profile,
                            "touched_destinations": sorted(touched_destinations),
                        }),
                        now,
                    ),
                )
                enqueued_job_ids.append(e_job_id)
        else:
            # Synchronous ACID batch mode (AC-10.02): fast property-level O4 clustering keeps
            # 40-offer Tier-2 lock holds < 150 ms while guaranteeing full atomic rollback on error.
            if changed_hotels or deactivated_hotel_canonicals:
                _recluster_hotels(
                    conn,
                    changed_hotels,
                    deactivated_hotel_canonicals,
                    changed_hotel_old_canonicals,
                    data_mode,
                    now,
                    dataset_profile=dataset_profile,
                    rich_offers=changed_hotels,
                )
            if changed_experiences or deactivated_exp_canonicals:
                _recluster_experiences(
                    conn,
                    changed_experiences,
                    deactivated_exp_canonicals,
                    changed_exp_old_canonicals,
                    data_mode,
                    now,
                    dataset_profile=dataset_profile,
                    rich_offers=changed_experiences,
                )
            # Invariant guard: zero active offers may remain unlinked in synchronous mode.
            orphan = conn.execute(
                """SELECT offer_id FROM prism_offers
                   WHERE kind IN ('hotel','experience') AND canonical_id GLOB 'pending:*' AND active = 1 LIMIT 1"""
            ).fetchone()
            if orphan is not None:
                raise sqlite3.IntegrityError(f"Unlinked offer left in batch: {orphan['offer_id']}")

        if refreshed_rates:
            # A commercial-only refresh must update nightly prices even though it
            # correctly bypassed entity matching. Reuse the current supplier link.
            mapped = conn.execute(
                """SELECT o.offer_id, rp.supplier_room_mapping_id, d.timezone
                   FROM prism_offers o JOIN prism_hotel_rate_plans rp ON rp.rate_plan_id = o.rate_plan_id
                   JOIN prism_destinations d ON d.destination_id = o.destination_id
                   WHERE o.offer_id IN (SELECT value FROM json_each(?))""",
                (canonical_json(list(refreshed_rates)),),
            )
            sync_hotel_rates(conn, [(refreshed_rates[oid], mapping, tz) for oid, mapping, tz in mapped], now)

        if refreshed_experiences:
            # A departure can sell out without changing the product fingerprint.
            # Reuse the current mapping, including operator corrections.
            mapped = conn.execute(
                """SELECT m.offer_id, m.mapping_id, m.variant_id, g.location_id, d.timezone
                   FROM prism_supplier_experience_mappings m
                   JOIN prism_experience_groups g ON g.experience_group_id = m.experience_group_id
                   JOIN prism_destinations d ON d.destination_id = g.destination_id
                   WHERE m.offer_id IN (SELECT value FROM json_each(?)) AND m.variant_id IS NOT NULL""",
                (canonical_json(list(refreshed_experiences)),),
            )
            for oid, mapping, variant, location, tz in mapped:
                sync_experience_quotes(
                    conn, refreshed_experiences[oid], mapping, variant, location, tz, now, refresh=True
                )

        if not enqueued_job_ids:
            if fixture_meta is not None:
                _set_meta(conn, "fixture_path", fixture_meta[0], now)
                _set_meta(conn, "fixture_sha256", fixture_meta[1], now)
            revision = _bump_revision(conn, now) if mutated or _get_meta(conn, "catalogue_revision") is None else int(
                _get_meta(conn, "catalogue_revision") or "0"
            )
            if mutated and touched_destinations:
                structural_changed = bool(
                    changed_hotels or changed_experiences or deactivated_hotel_canonicals or deactivated_exp_canonicals
                )
                _bump_destination_revisions(
                    conn,
                    touched_destinations,
                    now,
                    structural=structural_changed,
                    price=True,
                )
            _audit(
                conn,
                "ingestion_run",
                run_id,
                "completed",
                None,
                {
                    "source_name": source_name,
                    "adapter_name": adapter_name,
                    "data_mode": data_mode,
                    "inserted": inserted_count,
                    "updated": updated_count,
                    "unchanged": unchanged_count,
                    "quarantined": sum(1 for q in quarantined if q.disposition == "quarantined"),
                    "conflicts": conflict_count,
                    "catalogue_revision": revision,
                },
                now,
            )
        else:
            rev_raw = _get_meta(conn, "catalogue_revision")
            revision = int(rev_raw) if rev_raw is not None else 0

        canonical_counts = {
            "properties": conn.execute("SELECT COUNT(*) FROM prism_canonical_properties").fetchone()[0],
            "room_groups": conn.execute("SELECT COUNT(*) FROM prism_room_groups").fetchone()[0],
            "experience_groups": conn.execute("SELECT COUNT(*) FROM prism_experience_groups").fetchone()[0],
            "active_offers": conn.execute("SELECT COUNT(*) FROM prism_offers WHERE active = 1").fetchone()[0],
        }

    if mutated and not enqueued_job_ids:
        clear_snapshot_cache(destinations=touched_destinations if touched_destinations else None)

    return {
        "run_id": run_id,
        "source_name": source_name,
        "adapter": adapter_name,
        "data_mode": data_mode,
        "policy": policy,
        "status": "COMPLETED",
        "catalogue_revision": revision,
        "queued_jobs": enqueued_job_ids,
        "counts": {
            "total": total_records,
            "inserted": inserted_count,
            "updated": updated_count,
            "unchanged": unchanged_count,
            "quarantined": sum(1 for q in quarantined if q.disposition == "quarantined"),
            "sanitized": sum(1 for q in quarantined if q.disposition == "sanitized"),
            "conflicts": conflict_count,
        },
        "reason_counts": dict(sorted(reason_counts.items())),
        "quarantined_records": [
            {
                "kind": q.kind,
                "record_index": q.record_index,
                "external_id": q.external_id,
                "supplier": q.supplier,
                "disposition": q.disposition,
                "reason_codes": list(q.reason_codes),
                "messages": list(q.messages),
            }
            for q in quarantined
            if q.disposition == "quarantined"
        ],
        "canonical_counts": canonical_counts,
    }


# ------------------------------------------------------------------ revision-cached reads

def get_fixture_sync_state() -> tuple[str | None, str | None]:
    ensure_schema()
    with connect() as conn:
        return _get_meta(conn, "fixture_path"), _get_meta(conn, "fixture_sha256")


def get_catalogue_revision() -> int:
    """Return current SQLite catalogue revision cheaply without loading snapshots or dated quotes."""
    ensure_schema()
    with connect() as conn:
        raw = _get_meta(conn, "catalogue_revision")
        return int(raw) if raw is not None else 0


def lookup_group_destination(group_id: str, kind: str = "hotel") -> str | None:
    """Resolve destination name for a canonical hotel property or experience group via PK seek."""
    ensure_schema()
    with connect() as conn:
        if kind == "hotel":
            row = conn.execute(
                "SELECT destination FROM prism_canonical_properties WHERE canonical_id = ?",
                (group_id,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT destination FROM prism_experience_groups WHERE experience_group_id = ?",
                (group_id,),
            ).fetchone()
        return row["destination"] if row is not None else None


# Generated sample calendars (`source_type = 'synthetic'`) are projected onto dates outside their window;
# supplier search quotes ('live', 'sample_fixture') only ever price the exact nights/dates they were quoted for.
PROJECTABLE_QUOTE_SOURCES = frozenset({"synthetic"})
SAMPLE_PROJECTION_HORIZON_DAYS = 365
# db_key -> ((hotel quote max id, experience quote max id, catalogue revision), per-source date ranges)
_QUOTE_CALENDAR_CACHE: dict[str, tuple[tuple, dict]] = {}


def _today() -> str:
    """Real calendar date (UTC); the lower bound of plannable dates. Separate from the sample `reference_clock`."""
    return datetime.now(timezone.utc).date().isoformat()


def _dated_revision(conn, destination_revision: str, reference_time: str | None = None) -> tuple[str, str]:
    """Share the pricing clock and UTC planning day across HTTP, planner and dated inventory caches."""
    clock = _get_meta(conn, "reference_clock") or "2027-04-01T00:00:00Z"
    ref_ts = reference_time or clock
    return canonical_json([destination_revision, clock, ref_ts, _today()]), ref_ts


def dated_revision_token(destination: str | None) -> str:
    ensure_schema()
    with connect() as conn:
        conn.execute("BEGIN")
        return _dated_revision(conn, destination_revision_token(destination, conn))[0]


def _quote_watermarks(conn: sqlite3.Connection) -> tuple[int, int]:
    """O(1) append guards, including quote versions added before the next catalogue revision."""
    row = conn.execute(
        """SELECT (SELECT COALESCE(MAX(id), 0) FROM prism_hotel_rate_quotes),
                  (SELECT COALESCE(MAX(id), 0) FROM prism_experience_quotes)"""
    ).fetchone()
    return row[0], row[1]


def _quote_calendar_on_conn(conn: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """Per-source `(min, max)` dated-quote dates, memoised on O(1) MAX(id) + revision keys (scan only after a write)."""
    key = (*_quote_watermarks(conn), _get_meta(conn, "catalogue_revision"))
    cached = _QUOTE_CALENDAR_CACHE.get(_db_key())
    if cached is not None and cached[0] == key:
        return cached[1]
    ranges: dict[str, tuple[str, str]] = {}
    for sql in (
        "SELECT source_type, MIN(stay_date) AS mn, MAX(stay_date) AS mx FROM prism_hotel_rate_quotes GROUP BY source_type",
        "SELECT source_type, MIN(applicable_date) AS mn, MAX(applicable_date) AS mx FROM prism_experience_quotes GROUP BY source_type",
    ):
        for row in conn.execute(sql).fetchall():
            if not row["mn"]:
                continue
            prev = ranges.get(row["source_type"])
            ranges[row["source_type"]] = (
                (min(prev[0], row["mn"]), max(prev[1], row["mx"])) if prev else (row["mn"], row["mx"])
            )
    _QUOTE_CALENDAR_CACHE[_db_key()] = (key, ranges)
    return ranges


def _span(ranges: list[tuple[str, str]]) -> dict | None:
    return {"min_date": min(r[0] for r in ranges), "max_date": max(r[1] for r in ranges)} if ranges else None


def _supported_date_range_on_conn(conn: sqlite3.Connection) -> dict:
    """Plannable date window plus the dated-quote calendars behind it.

    `min_date`/`max_date` bound what a traveler can plan: from today (or the earliest dated quote, if earlier)
    to the latest dated quote, extended by `SAMPLE_PROJECTION_HORIZON_DAYS` when a generated sample calendar
    exists (its prices are projected onto later/earlier dates, weekday-aligned).
    """
    from datetime import date as _date, timedelta as _td

    calendar = _quote_calendar_on_conn(conn)
    ref_clock = _get_meta(conn, "reference_clock") or "2027-04-01T00:00:00Z"
    manifest = conn.execute("SELECT profile, reference_date FROM prism_dataset_manifests ORDER BY generated_at DESC LIMIT 1").fetchone()
    sample = _span([r for src, r in calendar.items() if src in PROJECTABLE_QUOTE_SOURCES])
    supplier = _span([r for src, r in calendar.items() if src not in PROJECTABLE_QUOTE_SOURCES])
    all_quotes = _span(list(calendar.values()))
    if all_quotes is None:
        min_date, max_date = "2027-04-01", "2027-04-30"
    else:
        today = _today()
        min_date = min(today, all_quotes["min_date"])
        max_date = max(today, all_quotes["max_date"])
        if sample is not None:
            max_date = (_date.fromisoformat(max_date) + _td(days=SAMPLE_PROJECTION_HORIZON_DAYS)).isoformat()
    return {
        "min_date": min_date,
        "max_date": max_date,
        "reference_date": manifest["reference_date"] if manifest else ref_clock[:10],
        "reference_clock": ref_clock,
        "dataset_profile": manifest["profile"] if manifest else "fixture",
        "has_dated_quotes": all_quotes is not None,
        "quote_calendar": all_quotes,
        "sample_calendar": sample,
        "supplier_quote_dates": supplier,
        "sample_calendar_projection": sample is not None,
    }


def _sample_template_date(day: str, sample: dict) -> str:
    """Map a date onto the generated sample calendar, keeping the weekday when the calendar spans >= 7 days."""
    from datetime import date as _date, timedelta as _td

    if sample["min_date"] <= day <= sample["max_date"]:
        return day
    first = _date.fromisoformat(sample["min_date"])
    length = (_date.fromisoformat(sample["max_date"]) - first).days + 1
    cycle = (length // 7) * 7 if length >= 7 else length
    return (first + _td(days=(_date.fromisoformat(day) - first).days % cycle)).isoformat()


def _load_destination_trust_and_logistics(
    conn: sqlite3.Connection,
    destination: str | None,
    prop_rows: list[sqlite3.Row],
    exp_rows: list[sqlite3.Row],
    *,
    dest_id: str | None = None,
    dest_timezone: str | None = None,
) -> dict:
    """Load cached per-destination Supplier Trust Radar scores & persisted logistics tables."""
    if dest_id is None and destination:
        drow = conn.execute(
            "SELECT destination_id, timezone FROM prism_destinations WHERE lower(name) = lower(?) OR lower(slug) = lower(?)",
            (destination, destination),
        ).fetchone()
        if drow:
            dest_id = drow["destination_id"]
            dest_timezone = dest_timezone or drow["timezone"]

    # 1. Dynamic Bayesian Supplier Trust Radar (Playbook §15: single batched GROUP BY query, zero N+1!)
    prior_score, prior_weight = 0.72, 50.0
    trust_by_supplier: dict[str, dict] = {}
    sup_rows = conn.execute(
        "SELECT supplier_id, name, data_source_type FROM prism_suppliers WHERE active = 1"
    ).fetchall()
    if dest_id:
        all_ev_rows = conn.execute(
            """SELECT supplier_id, event_type, COUNT(*) AS cnt, MAX(is_synthetic) AS any_synth
               FROM prism_supplier_operational_events
               WHERE destination_id = ?
               GROUP BY supplier_id, event_type""",
            (dest_id,),
        ).fetchall()
    else:
        all_ev_rows = conn.execute(
            """SELECT supplier_id, event_type, COUNT(*) AS cnt, MAX(is_synthetic) AS any_synth
               FROM prism_supplier_operational_events
               GROUP BY supplier_id, event_type"""
        ).fetchall()
    ev_by_sup: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for r in all_ev_rows:
        ev_by_sup[r["supplier_id"]].append(r)

    for sup in sup_rows:
        ev_rows = ev_by_sup.get(sup["supplier_id"], [])
        counts = {r["event_type"]: r["cnt"] for r in ev_rows}
        total_obs = sum(counts.values())
        if total_obs == 0:
            continue
        quote_den = counts.get("quote_returned", 0) + counts.get("price_changed_revalidation", 0)
        quote_acc = (counts.get("quote_returned", 0) / quote_den) if quote_den else None
        avail_den = counts.get("quote_returned", 0) + counts.get("availability_changed", 0)
        avail_acc = (1.0 - counts.get("availability_changed", 0) / avail_den) if avail_den else None
        search_den = (
            counts.get("search_succeeded", 0) + counts.get("search_failed", 0)
            + counts.get("timeout", 0) + counts.get("malformed_response", 0)
        )
        err_rate = ((counts.get("search_failed", 0) + counts.get("malformed_response", 0)) / search_den) if search_den else None
        timeout_rate = (counts.get("timeout", 0) / search_den) if search_den else None
        conf_den = counts.get("booking_confirmation_succeeded", 0) + counts.get("booking_confirmation_failed", 0)
        conf_rate = (counts.get("booking_confirmation_succeeded", 0) / conf_den) if conf_den else None
        pol_den = counts.get("quote_returned", 0) + counts.get("cancellation_policy_discrepancy", 0)
        pol_disc = (counts.get("cancellation_policy_discrepancy", 0) / pol_den) if pol_den else None
        weighted = []
        if quote_acc is not None:
            weighted.append((0.28, quote_acc))
        if avail_acc is not None:
            weighted.append((0.22, avail_acc))
        if err_rate is not None:
            weighted.append((0.18, 1.0 - err_rate))
        if timeout_rate is not None:
            weighted.append((0.12, 1.0 - timeout_rate))
        if conf_rate is not None:
            weighted.append((0.12, conf_rate))
        if pol_disc is not None:
            weighted.append((0.08, 1.0 - pol_disc))
        if weighted:
            raw_score = sum(w * v for w, v in weighted) / sum(w for w, _ in weighted)
            score = round((total_obs * raw_score + prior_weight * prior_score) / (total_obs + prior_weight), 4)
            trust_by_supplier[sup["name"]] = {
                "supplier": sup["name"],
                "trust_score": score,
                "sample_size": total_obs,
                "low_sample": total_obs < 30,
                "quote_accuracy": round(quote_acc, 4) if quote_acc is not None else None,
                "availability_accuracy": round(avail_acc, 4) if avail_acc is not None else None,
                "confirmation_rate": round(conf_rate, 4) if conf_rate is not None else None,
                "is_synthetic": any(r["any_synth"] == 1 for r in ev_rows) or sup["data_source_type"] != "authorized_live",
            }

    # 2. Stored Route Estimates (Playbook Bottleneck #9: json_each(?) avoids SQLite variable cap)
    prop_loc_to_cid = {r["location_id"]: r["canonical_id"] for r in prop_rows if r["location_id"]}
    exp_loc_to_gid = {r["location_id"]: r["experience_group_id"] for r in exp_rows if r["location_id"]}
    route_estimates: dict[tuple[str, str], dict] = {}
    if prop_loc_to_cid and exp_loc_to_gid:
        origin_ids = list(prop_loc_to_cid.keys())
        rt_rows = conn.execute(
            """SELECT origin_location_id, destination_location_id, transport_mode,
                      distance_meters, estimated_duration_minutes, estimated_cost_inr,
                      estimation_method, is_estimated
               FROM prism_route_estimates
               WHERE origin_location_id IN (SELECT value FROM json_each(?))""",
            (json.dumps(origin_ids),),
        ).fetchall()
        for r in rt_rows:
            cid = prop_loc_to_cid.get(r["origin_location_id"])
            gid = exp_loc_to_gid.get(r["destination_location_id"])
            if cid and gid:
                route_estimates[(cid, gid)] = {
                    "minutes": int(r["estimated_duration_minutes"]),
                    "distance_km": round((r["distance_meters"] or 0) / 1000.0, 2),
                    "one_way_cost_inr": int(r["estimated_cost_inr"] or 0),
                    "mode": r["transport_mode"],
                    "method": r["estimation_method"],
                    "is_estimated": bool(r["is_estimated"]),
                }

    # 3. Stored Operating Hours (prism_operating_hours via json_each)
    operating_hours: dict[str, dict[int, dict]] = defaultdict(dict)
    exp_gids = [r["experience_group_id"] for r in exp_rows]
    if exp_gids:
        exp_gids_json = json.dumps(exp_gids)
        for hr in conn.execute(
            """SELECT entity_id, weekday, open_minute, close_minute, is_closed, seasonal_note
               FROM prism_operating_hours
               WHERE entity_type = 'experience_group'
                 AND entity_id IN (SELECT value FROM json_each(?))""",
            (exp_gids_json,),
        ).fetchall():
            operating_hours[hr["entity_id"]][int(hr["weekday"])] = {
                "open_minute": hr["open_minute"],
                "close_minute": hr["close_minute"],
                "is_closed": bool(hr["is_closed"]),
                "seasonal_note": hr["seasonal_note"],
            }

    # 4. Stored Activity Requirements (prism_activity_requirements via json_each)
    activity_requirements: dict[str, dict] = {}
    if exp_gids:
        for ar in conn.execute(
            """SELECT experience_group_id, physical_intensity, walking_distance_m,
                      stair_requirement, wheelchair_accessible, outdoor_exposure,
                      minimum_age, rest_guidance, notes
               FROM prism_activity_requirements
               WHERE experience_group_id IN (SELECT value FROM json_each(?))""",
            (exp_gids_json,),
        ).fetchall():
            activity_requirements.setdefault(ar["experience_group_id"], {
                "physical_intensity": ar["physical_intensity"],
                "walking_distance_m": ar["walking_distance_m"],
                "stair_requirement": ar["stair_requirement"],
                "wheelchair_accessible": bool(ar["wheelchair_accessible"]) if ar["wheelchair_accessible"] is not None else None,
                "outdoor_exposure": ar["outdoor_exposure"],
                "minimum_age": ar["minimum_age"],
                "rest_guidance": ar["rest_guidance"],
                "notes": ar["notes"],
            })

    # 5. Stored Transport Options & Contextual Observations
    transport_options: list[dict] = []
    contextual_observations: list[dict] = []
    if dest_id:
        for tr in conn.execute(
            "SELECT mode, capacity, pricing_structure, base_fare_inr, per_km_inr, fixed_cost_inr FROM prism_transport_options WHERE destination_id = ? AND active = 1",
            (dest_id,),
        ).fetchall():
            transport_options.append(dict(tr))
        for ob in conn.execute(
            """SELECT experience_group_id, observation_type, valid_from, valid_until,
                      severity, value_json, source, confidence, is_synthetic
               FROM prism_contextual_observations
               WHERE destination_id = ?""",
            (dest_id,),
        ).fetchall():
            val = json.loads(ob["value_json"] or "{}")
            base_msg = (
                val.get("advisory")
                or val.get("tip")
                or val.get("note")
                or val.get("stairs_warning")
                or val.get("condition")
                or ""
            )
            window_hint = val.get("peak_window") or val.get("window")
            if window_hint and window_hint not in base_msg:
                base_msg = f"{base_msg} (window {window_hint})" if base_msg else f"Window {window_hint}"
            if val.get("closed_weekday") and val["closed_weekday"] not in base_msg:
                base_msg = f"Closed {val['closed_weekday']}: {base_msg}" if base_msg else f"Closed {val['closed_weekday']}"
            contextual_observations.append({
                "experience_group_id": ob["experience_group_id"],
                "observation_type": ob["observation_type"],
                "valid_from": ob["valid_from"],
                "valid_until": ob["valid_until"],
                "severity": ob["severity"],
                "advisory": base_msg or None,
                "condition": val.get("condition"),
                "source": ob["source"],
                "confidence": ob["confidence"],
                "is_synthetic": bool(ob["is_synthetic"]),
            })

    return {
        "supplier_trust": trust_by_supplier,
        "route_estimates": route_estimates,
        "operating_hours": dict(operating_hours),
        "activity_requirements": activity_requirements,
        "transport_options": transport_options,
        "contextual_observations": contextual_observations,
    }


def _ensure_current_hotel_quotes_synced(conn: sqlite3.Connection) -> bool:
    """Guarantee hot `prism_hotel_rate_quotes_current` matches `prism_hotel_rate_quotes` via O(1) MAX(id) check (Wave 3 O7)."""
    hist_max = int(conn.execute("SELECT COALESCE(MAX(id), 0) FROM prism_hotel_rate_quotes").fetchone()[0])
    if hist_max == 0:
        return False
    synced_raw = _get_meta(conn, "hot_quotes_synced_max_id")
    if synced_raw is not None and int(synced_raw) == hist_max:
        return False
    now = _now()
    with connect(immediate=True) as wconn:
        w_hist_max = int(wconn.execute("SELECT COALESCE(MAX(id), 0) FROM prism_hotel_rate_quotes").fetchone()[0])
        w_synced_raw = _get_meta(wconn, "hot_quotes_synced_max_id")
        if w_synced_raw is not None and int(w_synced_raw) == w_hist_max:
            return True
        prev_synced = int(w_synced_raw) if w_synced_raw is not None else -1
        if prev_synced < 0 or prev_synced > w_hist_max:
            wconn.execute("DELETE FROM prism_hotel_rate_quotes_current")
            wconn.execute(
                """INSERT INTO prism_hotel_rate_quotes_current
                   (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
                    base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                    currency, available_inventory, availability_status, restrictions_json,
                    quoted_at, expires_at, source_type, quote_version)
                   SELECT q.rate_plan_id, q.stay_date, q.checkout_date, q.guest_occupancy, q.pricing_unit,
                          q.base_amount, q.mandatory_taxes, q.mandatory_fees, q.discount_amount, q.total_payable_amount,
                          q.currency, q.available_inventory, q.availability_status, q.restrictions_json,
                          q.quoted_at, q.expires_at, q.source_type, q.quote_version
                   FROM prism_hotel_rate_quotes q
                   JOIN (
                       SELECT rate_plan_id, stay_date, guest_occupancy, MAX(quote_version) AS max_ver
                       FROM prism_hotel_rate_quotes
                       GROUP BY rate_plan_id, stay_date, guest_occupancy
                   ) latest
                     ON q.rate_plan_id = latest.rate_plan_id
                    AND q.stay_date = latest.stay_date
                    AND q.guest_occupancy = latest.guest_occupancy
                    AND q.quote_version = latest.max_ver"""
            )
        else:
            wconn.execute(
                """INSERT INTO prism_hotel_rate_quotes_current
                   (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
                    base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                    currency, available_inventory, availability_status, restrictions_json,
                    quoted_at, expires_at, source_type, quote_version)
                   SELECT rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
                          base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                          currency, available_inventory, availability_status, restrictions_json,
                          quoted_at, expires_at, source_type, quote_version
                   FROM prism_hotel_rate_quotes
                   WHERE id > ?
                   ORDER BY quote_version ASC, id ASC
                   ON CONFLICT(rate_plan_id, stay_date, guest_occupancy) DO UPDATE SET
                       checkout_date = excluded.checkout_date,
                       pricing_unit = excluded.pricing_unit,
                       base_amount = excluded.base_amount,
                       mandatory_taxes = excluded.mandatory_taxes,
                       mandatory_fees = excluded.mandatory_fees,
                       discount_amount = excluded.discount_amount,
                       total_payable_amount = excluded.total_payable_amount,
                       currency = excluded.currency,
                       available_inventory = excluded.available_inventory,
                       availability_status = excluded.availability_status,
                       restrictions_json = excluded.restrictions_json,
                       quoted_at = excluded.quoted_at,
                       expires_at = excluded.expires_at,
                       source_type = excluded.source_type,
                       quote_version = excluded.quote_version
                   WHERE excluded.quote_version >= prism_hotel_rate_quotes_current.quote_version""",
                (prev_synced,),
            )
        _set_meta(wconn, "hot_quotes_synced_max_id", str(w_hist_max), now)
    return True


def _apply_dated_quotes(
    conn: sqlite3.Connection,
    base_snapshot: dict,
    *,
    start_date: str,
    days: int,
    adults: int = 2,
    reference_time: str | None = None,
    snapshot_key: tuple[str, str | None] | None = None,
) -> dict:
    """Reuse dated inventory across edits to budget, pace, interests and other ranking preferences."""
    with prism_span(
        "prism.quotes.overlay",
        {
            "prism.destination": base_snapshot.get("destination") or "all",
            "prism.start_date": start_date,
            "prism.days": days,
            "prism.adults": adults,
        },
    ) as span:
        # Quote expiry uses the explicit or catalogue reference clock. The UTC day separately
        # controls the plannable window. Neither may cross a freshness boundary on a hit.
        revision, ref_ts = _dated_revision(conn, base_snapshot["destination_revision"], reference_time)
        key = None
        if snapshot_key is not None and _DATED_SNAPSHOT_CACHE_MAX:
            key = (
                *snapshot_key, revision, start_date, days, adults, *_quote_watermarks(conn),
            )
            with _CACHE_LOCK:
                encoded = _DATED_SNAPSHOT_CACHE.get(key)
                if encoded is not None:
                    _DATED_SNAPSHOT_CACHE.move_to_end(key)
            span.set_attribute("prism.dated_snapshot_cache_hit", encoded is not None)
            if encoded is not None:
                return marshal.loads(encoded)

        result = _apply_dated_quotes_impl(
            conn,
            base_snapshot,
            start_date=start_date,
            days=days,
            adults=adults,
            reference_time=ref_ts,
        )
        result["dated_revision"] = revision
        if key is None:
            return result

        # Private in-process bytes only, never persisted or accepted from a caller. Preserve
        # tuple route keys, integer weekday keys and frozensets while isolating nested mutations.
        encoded = marshal.dumps(result)
        if len(encoded) <= _DATED_ENTRY_MAX_BYTES:
            with _CACHE_LOCK:
                # A scoped clear or a newer destination revision can race the overlay.
                current = _SNAPSHOT_CACHE.get(snapshot_key)
                if current is not None and current[1] is base_snapshot:
                    _DATED_SNAPSHOT_CACHE[key] = encoded
                    _DATED_SNAPSHOT_CACHE.move_to_end(key)
                    while len(_DATED_SNAPSHOT_CACHE) > _DATED_SNAPSHOT_CACHE_MAX:
                        _DATED_SNAPSHOT_CACHE.popitem(last=False)
        return marshal.loads(encoded)


def _load_hotel_quotes(
    c: sqlite3.Connection, rp_ids: list[str], lookup_dates: list[str], adults: int
) -> tuple[dict[str, dict[str, sqlite3.Row]], set[str]]:
    """Live searches price one party. Filter it before grouping by plan and day.

    Keep plans with mismatched parties in dated_rps so they cannot fall back to undated prices.
    """
    q_rows = c.execute(
        """SELECT rate_plan_id, stay_date, pricing_unit, base_amount, mandatory_taxes,
                  mandatory_fees, discount_amount, total_payable_amount, currency,
                  available_inventory, availability_status, quoted_at, expires_at, source_type
           FROM prism_hotel_rate_quotes_current
           WHERE rate_plan_id IN (SELECT value FROM json_each(?))
             AND stay_date IN (SELECT value FROM json_each(?))
             AND (source_type <> 'live' OR guest_occupancy = ?)""",
        (json.dumps(rp_ids), json.dumps(lookup_dates), adults),
    ).fetchall()
    quotes_by_rp: dict[str, dict[str, sqlite3.Row]] = defaultdict(dict)
    for q in q_rows:
        quotes_by_rp[q["rate_plan_id"]].setdefault(q["stay_date"], q)
    dated_rps = set(quotes_by_rp.keys())
    if len(dated_rps) < len(rp_ids):
        missing_rps = [rid for rid in rp_ids if rid not in dated_rps]
        any_rows = c.execute(
            "SELECT DISTINCT rate_plan_id FROM prism_hotel_rate_quotes_current WHERE rate_plan_id IN (SELECT value FROM json_each(?))",
            (json.dumps(missing_rps),),
        ).fetchall()
        dated_rps.update(r["rate_plan_id"] for r in any_rows)
    return quotes_by_rp, dated_rps


def _resolve_dated_quote(
    by_date: dict[str, sqlite3.Row], day: str, template: str
) -> tuple[sqlite3.Row | None, str | None]:
    """Exact quote for `day`, else the sample-calendar quote it projects onto (generated sources only)."""
    q = by_date.get(day)
    if q is not None:
        return q, None
    if template != day:
        tq = by_date.get(template)
        if tq is not None and tq["source_type"] in PROJECTABLE_QUOTE_SOURCES:
            return tq, template
    return None, None


def _quote_source_label(sources: set[str]) -> str | None:
    if not sources:
        return None
    return next(iter(sources)) if len(sources) == 1 else "mixed"


def _apply_dated_quotes_impl(
    conn: sqlite3.Connection,
    base_snapshot: dict,
    *,
    start_date: str,
    days: int,
    adults: int = 2,
    reference_time: str | None = None,
) -> dict:
    from app.lib.time import date_range, parse_date

    nights = max(1, days - 1)
    stay_dates = [d.isoformat() for d in date_range(parse_date(start_date), nights)]
    trip_dates = [d.isoformat() for d in date_range(parse_date(start_date), days)]
    ref_ts = reference_time or _get_meta(conn, "reference_clock") or "2027-04-01T00:00:00Z"
    supported_range = _supported_date_range_on_conn(conn)

    # Requested stay outside the plannable window (H2): nothing is bookable.
    out_of_range = bool(
        supported_range["has_dated_quotes"]
        and (start_date < supported_range["min_date"] or stay_dates[-1] > supported_range["max_date"])
    )
    if out_of_range:
        unavail_hotels = [{**h, "available": False} for h in base_snapshot["hotels"]]
        unavail_exps = [{**e, "available": False, "available_dates": [], "dated_quotes": {}} for e in base_snapshot["experiences"]]
        return {
            **base_snapshot,
            "hotels": unavail_hotels,
            "experiences": unavail_exps,
            "hotel_groups": [{**g, "offers": [{**o, "available": False} for o in g["offers"]]} for g in base_snapshot["hotel_groups"]],
            "experience_groups": [{**g, "offers": [{**o, "available": False, "available_dates": [], "dated_quotes": {}} for o in g["offers"]]} for g in base_snapshot["experience_groups"]],
            "supported_date_range": supported_range,
            "date_window_out_of_range": True,
        }

    # Dates outside the generated sample calendar read the weekday-aligned sample date instead (sample sources only).
    sample = supported_range.get("sample_calendar")
    stay_tpl = {d: _sample_template_date(d, sample) if sample else d for d in stay_dates}
    trip_tpl = {d: _sample_template_date(d, sample) if sample else d for d in trip_dates}
    projected_dates: set[str] = set()

    hotel_ids = [h["id"] for h in base_snapshot["hotels"]]
    exp_ids = [e["id"] for e in base_snapshot["experiences"]]

    hotel_dated: dict[str, dict] = {}
    if hotel_ids:
        # Playbook Bottleneck #9: json_each(?) avoids SQLite's 32,766 bound-variable ceiling at scale.
        rp_rows = conn.execute(
            """SELECT offer_id, rate_plan_id, minimum_stay, maximum_stay
               FROM prism_hotel_rate_plans
               WHERE offer_id IN (SELECT value FROM json_each(?)) AND active_status = 'active'""",
            (json.dumps(hotel_ids),),
        ).fetchall()
        rp_by_offer = {r["offer_id"]: r for r in rp_rows}
        if rp_by_offer:
            rp_ids = [r["rate_plan_id"] for r in rp_rows]
            lookup_dates = sorted(set(stay_dates) | set(stay_tpl.values()))
            if _ensure_current_hotel_quotes_synced(conn):
                with connect() as fresh_conn:
                    quotes_by_rp, dated_rps = _load_hotel_quotes(fresh_conn, rp_ids, lookup_dates, adults)
            else:
                quotes_by_rp, dated_rps = _load_hotel_quotes(conn, rp_ids, lookup_dates, adults)

            offer_by_id = {h["id"]: h for h in base_snapshot["hotels"]}
            for oid, rp in rp_by_offer.items():
                rid = rp["rate_plan_id"]
                if rid not in dated_rps:
                    continue
                offer = offer_by_id[oid]
                occ = (offer.get("room") or {}).get("occupancy") or 2
                rooms_needed = (adults + occ - 1) // occ
                by_date = quotes_by_rp.get(rid, {})
                per_night: dict[str, sqlite3.Row] = {}
                projected_from: dict[str, str] = {}
                for dt in stay_dates:
                    q, tpl = _resolve_dated_quote(by_date, dt, stay_tpl[dt])
                    if q is not None:
                        per_night[dt] = q
                    if tpl is not None:
                        projected_from[dt] = tpl
                stay_ok = (rp["minimum_stay"] <= nights <= rp["maximum_stay"])
                all_nights_present = len(per_night) == len(stay_dates)
                expired = False
                avail_ok = stay_ok and all_nights_present
                total_base = total_tax = total_fee = total_disc = total_pay = 0
                min_inv = None
                nightly_totals: dict[str, int] = {}
                quoted_ats: list[str] = []
                expires_ats: list[str] = []
                for dt in stay_dates:
                    q = per_night.get(dt)
                    if q is None:
                        avail_ok = False
                        continue
                    if q["quoted_at"]:
                        quoted_ats.append(q["quoted_at"])
                    if q["expires_at"]:
                        expires_ats.append(q["expires_at"])
                        if q["expires_at"] < ref_ts:
                            expired = True
                            avail_ok = False
                    if q["availability_status"] not in ("available", "limited") or q["available_inventory"] < rooms_needed:
                        avail_ok = False
                    min_inv = q["available_inventory"] if min_inv is None else min(min_inv, q["available_inventory"])
                    if q["total_payable_amount"] is None or q["base_amount"] is None:
                        avail_ok = False
                    else:
                        total_base += q["base_amount"]
                        total_tax += q["mandatory_taxes"] or 0
                        total_fee += q["mandatory_fees"] or 0
                        total_disc += q["discount_amount"] or 0
                        total_pay += q["total_payable_amount"]
                        nightly_totals[dt] = q["total_payable_amount"]
                provenance = {
                    "quote_source": _quote_source_label({q["source_type"] for q in per_night.values()}),
                    "price_basis": "sample_calendar_projection" if projected_from else "dated_quote",
                }
                if projected_from:
                    provenance["projected_from"] = projected_from
                    projected_dates.update(projected_from)
                if all_nights_present and total_pay > 0:
                    # Detect tax-inclusive pricing cleanly from reconciled stay totals (C3).
                    tax_inc = bool(
                        offer.get("tax_inclusive") is True
                        or (total_tax > 0 and (total_base + total_fee - total_disc) == total_pay)
                    )
                    avg_tax = round(total_tax / nights)
                    avg_fee = round(total_fee / nights)
                    avg_disc = round(total_disc / nights)
                    avg_pay = round(total_pay / nights)
                    avg_base = (avg_pay - avg_fee + avg_disc) if tax_inc else (avg_pay - avg_tax - avg_fee + avg_disc)
                    if avg_base < 0:
                        avg_base = round(total_base / nights)
                    hotel_dated[oid] = {
                        "available": avail_ok and not expired,
                        "base_price": avg_base,
                        "taxes": avg_tax,
                        "mandatory_fees": avg_fee,
                        "discount_amount": avg_disc,
                        "total_price": avg_pay,
                        "tax_inclusive": tax_inc,
                        "stay_base_per_room": total_base,
                        "stay_taxes_per_room": total_tax,
                        "stay_fees_per_room": total_fee,
                        "stay_discount_per_room": total_disc,
                        "stay_total_per_room": total_pay,
                        "dated_nights": nights,
                        "nightly_prices": nightly_totals,
                        "price_varies_by_night": len(set(nightly_totals.values())) > 1 or (avg_pay * nights != total_pay),
                        "min_available_inventory": min_inv,
                        "quote_expired": expired,
                        "min_stay_met": stay_ok,
                        "quoted_at": max(quoted_ats) if quoted_ats else offer.get("verified_at"),
                        "expires_at": min(expires_ats) if expires_ats else None,
                        **provenance,
                    }
                else:
                    hotel_dated[oid] = {
                        "available": False,
                        "quote_expired": expired,
                        "min_stay_met": stay_ok,
                        "quoted_at": max(quoted_ats) if quoted_ats else offer.get("verified_at"),
                        "expires_at": min(expires_ats) if expires_ats else None,
                        **provenance,
                    }

            # Supplier search quotes: when several searches priced the same property for this exact stay, only the
            # newest search counts (older rates and rooms it no longer returned are stale), whatever the ingest order.
            def _supersede_key(oid: str, info: dict) -> tuple | None:
                src = info.get("quote_source")
                if not info.get("available") or not info.get("quoted_at") or src in (None, "mixed") or src in PROJECTABLE_QUOTE_SOURCES:
                    return None
                o = offer_by_id[oid]
                return (o.get("supplier"), o.get("supplier_property_id"))

            newest: dict[tuple, str] = {}
            for oid, info in hotel_dated.items():
                k = _supersede_key(oid, info)
                if k is not None and info["quoted_at"] > newest.get(k, ""):
                    newest[k] = info["quoted_at"]
            for oid, info in hotel_dated.items():
                k = _supersede_key(oid, info)
                if k is not None and info["quoted_at"] < newest[k]:
                    info["available"] = False
                    info["superseded_by_newer_quote"] = True

    exp_dated: dict[str, dict] = {}
    if exp_ids:
        sem_rows = conn.execute(
            "SELECT offer_id, mapping_id FROM prism_supplier_experience_mappings WHERE offer_id IN (SELECT value FROM json_each(?))",
            (json.dumps(exp_ids),),
        ).fetchall()
        sem_by_offer = {r["offer_id"]: r["mapping_id"] for r in sem_rows}
        if sem_by_offer:
            sem_ids = list(sem_by_offer.values())
            eq_rows = conn.execute(
                """SELECT supplier_experience_mapping_id, applicable_date, pricing_unit,
                          base_amount, mandatory_taxes, mandatory_fees, total_payable_amount,
                          available_spots, availability_status, quoted_at, expires_at, source_type
                   FROM prism_experience_quotes
                   WHERE supplier_experience_mapping_id IN (SELECT value FROM json_each(?))
                     AND applicable_date IN (SELECT value FROM json_each(?))
                   ORDER BY quote_version DESC""",
                (json.dumps(sem_ids), json.dumps(sorted(set(trip_dates) | set(trip_tpl.values())))),
            ).fetchall()
            eq_by_sem: dict[str, dict[str, sqlite3.Row]] = defaultdict(dict)
            for q in eq_rows:
                eq_by_sem[q["supplier_experience_mapping_id"]].setdefault(q["applicable_date"], q)

            dated_sems = set(eq_by_sem.keys())
            if len(dated_sems) < len(sem_ids):
                missing_sems = [sid for sid in sem_ids if sid not in dated_sems]
                any_e = conn.execute(
                    "SELECT DISTINCT supplier_experience_mapping_id FROM prism_experience_quotes WHERE supplier_experience_mapping_id IN (SELECT value FROM json_each(?))",
                    (json.dumps(missing_sems),),
                ).fetchall()
                dated_sems.update(r["supplier_experience_mapping_id"] for r in any_e)

            for oid, sid in sem_by_offer.items():
                if sid not in dated_sems:
                    continue
                by_date = eq_by_sem.get(sid, {})
                dated_map: dict[str, dict] = {}
                valid_dates: list[str] = []
                sources: set[str] = set()
                exp_projected = False
                for dt in trip_dates:
                    q, tpl = _resolve_dated_quote(by_date, dt, trip_tpl[dt])
                    if q is None:
                        dated_map[dt] = {"available": False, "total_price": None}
                        continue
                    sources.add(q["source_type"])
                    is_exp = bool(q["expires_at"] and q["expires_at"] < ref_ts)
                    is_valid = (
                        q["availability_status"] in ("available", "limited")
                        and q["available_spots"] >= adults
                        and not is_exp
                        and q["total_payable_amount"] is not None
                    )
                    dated_map[dt] = {
                        "available": is_valid,
                        "base_price": q["base_amount"],
                        "taxes": q["mandatory_taxes"],
                        "mandatory_fees": q["mandatory_fees"],
                        "total_price": q["total_payable_amount"],
                        "pricing_unit": q["pricing_unit"],
                        "available_spots": q["available_spots"],
                        "quoted_at": q["quoted_at"],
                        "expires_at": q["expires_at"],
                        "quote_expired": is_exp,
                    }
                    if tpl is not None:
                        dated_map[dt]["projected_from"] = tpl
                        projected_dates.add(dt)
                        exp_projected = True
                    if is_valid:
                        valid_dates.append(dt)

                provenance = {
                    "quote_source": _quote_source_label(sources),
                    "price_basis": "sample_calendar_projection" if exp_projected else "dated_quote",
                }
                if valid_dates:
                    # Reference display price = first available date; planner ALWAYS uses dated_quotes[scheduled_date] (C1)!
                    ref_q = dated_map[valid_dates[0]]
                    valid_prices = [dated_map[d]["total_price"] for d in valid_dates if dated_map[d]["total_price"] is not None]
                    exp_dated[oid] = {
                        "available": True,
                        "base_price": ref_q["base_price"],
                        "taxes": ref_q["taxes"],
                        "mandatory_fees": ref_q["mandatory_fees"],
                        "total_price": ref_q["total_price"],
                        "pricing_unit": ref_q["pricing_unit"],
                        "available_dates": valid_dates,
                        "dated_quotes": dated_map,
                        "min_dated_price": min(valid_prices),
                        "max_dated_price": max(valid_prices),
                        "price_varies_by_date": len(set(valid_prices)) > 1,
                        "quoted_at": ref_q["quoted_at"],
                        "expires_at": ref_q["expires_at"],
                        **provenance,
                    }
                else:
                    exp_dated[oid] = {
                        "available": False,
                        "available_dates": [],
                        "dated_quotes": dated_map,
                        **provenance,
                    }

    # Filter active contextual observations overlapping trip_dates (H6)
    active_obs = [
        ob for ob in (base_snapshot.get("contextual_observations") or [])
        if ob["valid_from"] <= trip_dates[-1] and ob["valid_until"] >= trip_dates[0]
    ]
    calendar_projection = {
        "applied": bool(projected_dates),
        "projected_dates": sorted(projected_dates),
        "sample_calendar": sample,
    }

    if not hotel_dated and not exp_dated:
        return {
            **base_snapshot,
            "supported_date_range": supported_range,
            "date_window_out_of_range": False,
            "contextual_observations": active_obs,
            "calendar_projection": calendar_projection,
        }

    hotels = [{**h, **hotel_dated[h["id"]]} if h["id"] in hotel_dated else h for h in base_snapshot["hotels"]]
    experiences = [{**e, **exp_dated[e["id"]]} if e["id"] in exp_dated else e for e in base_snapshot["experiences"]]
    hotel_groups_list = [
        {**g, "offers": [{**o, **hotel_dated[o["id"]]} if o["id"] in hotel_dated else o for o in g["offers"]]}
        for g in base_snapshot["hotel_groups"]
    ]
    exp_groups_list = [
        {**g, "offers": [{**o, **exp_dated[o["id"]]} if o["id"] in exp_dated else o for o in g["offers"]]}
        for g in base_snapshot["experience_groups"]
    ]
    return {
        **base_snapshot,
        "hotels": hotels,
        "experiences": experiences,
        "hotel_groups": hotel_groups_list,
        "experience_groups": exp_groups_list,
        "supported_date_range": supported_range,
        "date_window_out_of_range": False,
        "contextual_observations": active_obs,
        "calendar_projection": calendar_projection,
    }


def verified_property_amenities(conn: sqlite3.Connection, property_ids: Iterable[str]) -> dict[str, list[str]]:
    """Read only positive property evidence in one indexed batch, including operator decisions."""
    ids = list(property_ids)
    verified = defaultdict(list)
    if ids:
        for row in conn.execute(
            """SELECT canonical_property_id, amenity_code FROM prism_hotel_amenities
               WHERE canonical_property_id IN (SELECT value FROM json_each(?)) AND status = 'available'
               ORDER BY canonical_property_id, amenity_code""",
            (json.dumps(ids),),
        ):
            verified[row["canonical_property_id"]].append(row["amenity_code"])
    return dict(verified)


def load_persisted_snapshot(
    destination: str | None = None,
    *,
    start_date: str | None = None,
    days: int | None = None,
    adults: int | None = None,
    reference_time: str | None = None,
) -> dict:
    """Return pre-matched, pre-indexed PRISM catalogue snapshot from SQLite with per-destination revision caching (Wave 3 O7).

    Filters directly by destination in SQL (never loading unrelated destinations into memory) and
    overlays dated quote pricing/availability when start_date & days are supplied.
    """
    with prism_span(
        "prism.snapshot.load",
        {"prism.destination": destination or "all", "prism.has_dates": bool(start_date and days)},
    ) as span:
        return _load_persisted_snapshot_impl(
            destination,
            start_date=start_date,
            days=days,
            adults=adults,
            reference_time=reference_time,
            span=span,
        )


def _load_persisted_snapshot_impl(
    destination: str | None = None,
    *,
    start_date: str | None = None,
    days: int | None = None,
    adults: int | None = None,
    reference_time: str | None = None,
    span: Any = None,
) -> dict:
    ensure_schema()
    norm_dest = normalize_destination_key(destination) if destination else None
    cache_key = (_db_key(), norm_dest)
    with connect() as conn:
        conn.execute("BEGIN")  # Pin revision, quote watermarks and inventory to the same WAL snapshot.
        rev_raw = _get_meta(conn, "catalogue_revision")
        revision = int(rev_raw) if rev_raw is not None else 0
        dest_rev_token = destination_revision_token(destination, conn)
        snapshot = None
        with _CACHE_LOCK:
            cached = _SNAPSHOT_CACHE.get(cache_key)
            if cached is not None and cached[0] == dest_rev_token:
                snapshot = cached[1]
                _SNAPSHOT_CACHE.move_to_end(cache_key)
        if span is not None:
            span.set_attribute("prism.snapshot_cache_hit", snapshot is not None)

        if snapshot is None:
            dest_id = None
            dest_timezone = None
            if destination is not None:
                # Playbook Bottleneck #8: resolve indexed destination_id once instead of full-table lower(destination) scans.
                drow = conn.execute(
                    "SELECT destination_id, timezone FROM prism_destinations WHERE lower(name) = lower(?) OR lower(slug) = lower(?) LIMIT 1",
                    (destination, destination),
                ).fetchone()
                if drow:
                    dest_id = drow["destination_id"]
                    dest_timezone = drow["timezone"]

                if dest_id is not None:
                    offer_rows = conn.execute(
                        """SELECT offer_id, kind, canonical_id, room_group_id, current_version, normalized_json
                           FROM prism_offers
                           WHERE active = 1 AND destination_id = ? AND canonical_id NOT LIKE 'pending:%'
                           ORDER BY offer_id""",
                        (dest_id,),
                    ).fetchall()
                    prop_rows = conn.execute(
                        """SELECT canonical_id, canonical_name, location_id, confidence, evidence_json,
                                  reason_codes_json, traveler_explanation, room_explanations_json
                           FROM prism_canonical_properties
                           WHERE destination_id = ?
                           ORDER BY canonical_id""",
                        (dest_id,),
                    ).fetchall()
                    exp_rows = conn.execute(
                        """SELECT experience_group_id, canonical_name, location_id, confidence,
                                  evidence_json, relations_json, traveler_explanation
                           FROM prism_experience_groups
                           WHERE destination_id = ?
                           ORDER BY experience_group_id""",
                        (dest_id,),
                    ).fetchall()
                else:
                    offer_rows, prop_rows, exp_rows = [], [], []

                if not offer_rows:
                    offer_rows = conn.execute(
                        """SELECT offer_id, kind, canonical_id, room_group_id, current_version, normalized_json
                           FROM prism_offers
                           WHERE active = 1 AND lower(destination) = lower(?) AND canonical_id NOT LIKE 'pending:%'
                           ORDER BY offer_id""",
                        (destination,),
                    ).fetchall()
                    prop_rows = conn.execute(
                        """SELECT canonical_id, canonical_name, location_id, confidence, evidence_json,
                                  reason_codes_json, traveler_explanation, room_explanations_json
                           FROM prism_canonical_properties
                           WHERE lower(destination) = lower(?)
                           ORDER BY canonical_id""",
                        (destination,),
                    ).fetchall()
                    exp_rows = conn.execute(
                        """SELECT experience_group_id, canonical_name, location_id, confidence,
                                  evidence_json, relations_json, traveler_explanation
                           FROM prism_experience_groups
                           WHERE lower(destination) = lower(?)
                           ORDER BY experience_group_id""",
                        (destination,),
                    ).fetchall()
            else:
                offer_rows = conn.execute(
                    """SELECT offer_id, kind, canonical_id, room_group_id, current_version, normalized_json
                       FROM prism_offers
                       WHERE active = 1 AND canonical_id NOT LIKE 'pending:%'
                       ORDER BY offer_id"""
                ).fetchall()
                prop_rows = conn.execute(
                    """SELECT canonical_id, canonical_name, location_id, confidence, evidence_json,
                              reason_codes_json, traveler_explanation, room_explanations_json
                       FROM prism_canonical_properties
                       ORDER BY canonical_id"""
                ).fetchall()
                exp_rows = conn.execute(
                    """SELECT experience_group_id, canonical_name, location_id, confidence,
                              evidence_json, relations_json, traveler_explanation
                       FROM prism_experience_groups
                       ORDER BY experience_group_id"""
                ).fetchall()

            aux = _load_destination_trust_and_logistics(
                conn, destination, prop_rows, exp_rows, dest_id=dest_id, dest_timezone=dest_timezone
            )
            trust_map = aux["supplier_trust"]
            hours_map = aux["operating_hours"]
            req_map = aux["activity_requirements"]

            # Decode normalized_json ONCE per row (eliminates duplicate json.loads pass on cold snapshot!).
            decoded_rows = [(row, json.loads(row["normalized_json"])) for row in offer_rows]
            raw_hotel_by_cid: dict[str, list[dict]] = defaultdict(list)
            raw_exp_by_gid: dict[str, list[dict]] = defaultdict(list)
            for row, o in decoded_rows:
                if row["kind"] == "hotel":
                    raw_hotel_by_cid[row["canonical_id"]].append(o)
                else:
                    raw_exp_by_gid[row["canonical_id"]].append(o)

            clean_prop_names = {
                p["canonical_id"]: choose_canonical_hotel_name(raw_hotel_by_cid.get(p["canonical_id"], []), p["canonical_name"]) or p["canonical_name"]
                for p in prop_rows
            }
            clean_exp_names = {
                g["experience_group_id"]: clean_display_name(g["canonical_name"]) or g["canonical_name"]
                for g in exp_rows
            }

            hotels: list[dict] = []
            experiences: list[dict] = []
            hotel_offers_by_canonical: dict[str, list[dict]] = defaultdict(list)
            exp_offers_by_canonical: dict[str, list[dict]] = defaultdict(list)

            for row, offer in decoded_rows:
                tinfo = trust_map.get(offer.get("supplier") or "")
                trust_fields = {
                    "trust_score": tinfo["trust_score"],
                    "trust_sample_size": tinfo["sample_size"],
                    "trust_low_sample": tinfo["low_sample"],
                } if tinfo else {}
                if row["kind"] == "hotel":
                    cid = row["canonical_id"]
                    cname = clean_prop_names.get(cid) or clean_display_name(offer.get("name"))
                    enriched = {
                        **offer,
                        **trust_fields,
                        "canonical_id": cid,
                        "canonical_name": cname,
                        "display_name": cname,
                        "room_group_id": row["room_group_id"],
                    }
                    hotels.append(enriched)
                    hotel_offers_by_canonical[cid].append(enriched)
                else:
                    gid = row["canonical_id"]
                    cname = clean_exp_names.get(gid) or clean_display_name(offer.get("attraction") or offer.get("name"))
                    enriched = {
                        **offer,
                        **trust_fields,
                        "canonical_id": gid,
                        "canonical_name": cname,
                        "display_name": clean_display_name(offer.get("name")) or offer.get("name"),
                        **({"operating_hours": hours_map[gid]} if gid in hours_map else {}),
                        **({"activity_requirements": req_map[gid]} if gid in req_map else {}),
                    }
                    experiences.append(enriched)
                    exp_offers_by_canonical[gid].append(enriched)

            hotel_groups_list = []
            for prop in prop_rows:
                cid = prop["canonical_id"]
                offers = hotel_offers_by_canonical.get(cid)
                if not offers:
                    continue
                # Wave 2 O3: Read write-time persisted matching metadata directly (zero O(N^2) matching on read!).
                traveler_exp = prop["traveler_explanation"]
                if traveler_exp is not None:
                    reason_codes = json.loads(prop["reason_codes_json"] or "[]")
                    room_explanations = json.loads(prop["room_explanations_json"] or "{}")
                else:
                    # Graceful read-time fallback for un-backfilled pre-V6 rows only.
                    built_h = build_hotel_group(offers, group_id=cid)
                    reason_codes = built_h.get("reason_codes", [])
                    traveler_exp = built_h.get("traveler_explanation")
                    room_explanations = built_h.get("room_explanations", {})
                hotel_groups_list.append({
                    "id": cid,
                    "name": clean_prop_names.get(cid) or prop["canonical_name"],
                    "offers": offers,
                    "confidence": prop["confidence"],
                    "evidence": json.loads(prop["evidence_json"]),
                    "reason_codes": reason_codes,
                    "traveler_explanation": traveler_exp,
                    "room_explanations": room_explanations,
                    "algorithm_version": ALGORITHM_VERSION,
                    "catalogue_revision": revision,
                })
            hotel_groups_list.sort(key=lambda g: g["offers"][0]["id"])

            experience_groups_list = []
            for grp in exp_rows:
                gid = grp["experience_group_id"]
                offers = exp_offers_by_canonical.get(gid)
                if not offers:
                    continue
                persisted_rels = json.loads(grp["relations_json"])
                traveler_exp = grp["traveler_explanation"]
                rels_complete = (
                    traveler_exp is not None
                    and all(isinstance(r, dict) and r.get("fingerprint") is not None for r in persisted_rels)
                )
                if rels_complete:
                    enriched_rels = persisted_rels
                else:
                    # Graceful read-time fallback for un-backfilled pre-V6 rows only.
                    built_e = build_experience_group(offers, group_id=gid)
                    built_rel_by_id = {r["offer_id"]: r for r in built_e.get("relations", [])}
                    enriched_rels = [
                        {
                            **r,
                            "reason_codes": r.get("reason_codes") or built_rel_by_id.get(r["offer_id"], {}).get("reason_codes", []),
                            "fingerprint": r.get("fingerprint") or built_rel_by_id.get(r["offer_id"], {}).get("fingerprint"),
                        }
                        for r in persisted_rels
                    ]
                    if traveler_exp is None:
                        traveler_exp = built_e.get("traveler_explanation")
                experience_groups_list.append({
                    "id": gid,
                    "name": clean_exp_names.get(gid) or grp["canonical_name"],
                    "offers": offers,
                    "confidence": grp["confidence"],
                    "evidence": json.loads(grp["evidence_json"]),
                    "relations": enriched_rels,
                    "traveler_explanation": traveler_exp,
                    "algorithm_version": ALGORITHM_VERSION,
                    "catalogue_revision": revision,
                })
            experience_groups_list.sort(key=lambda g: g["offers"][0]["id"])

            hotels_by_id = {o["id"]: o for o in hotels}
            experiences_by_id = {o["id"]: o for o in experiences}
            hotel_positions, core, duplicate_pairs = compute_catalogue_indices(
                hotels_by_id, experiences_by_id, hotel_groups_list, experience_groups_list
            )

            snapshot = {
                "hotels": hotels,
                "verified_property_amenities": verified_property_amenities(conn, hotel_offers_by_canonical),
                "experiences": experiences,
                "hotel_groups": hotel_groups_list,
                "experience_groups": experience_groups_list,
                "hotel_positions": hotel_positions,
                "core": core,
                "duplicate_pairs": duplicate_pairs,
                "catalogue_revision": revision,
                "destination_revision": dest_rev_token,
                "destination": destination,
                "destination_timezone": dest_timezone,
                "supplier_trust": aux["supplier_trust"],
                "route_estimates": aux["route_estimates"],
                "transport_options": aux["transport_options"],
                "contextual_observations": aux["contextual_observations"],
                "supported_date_range": _supported_date_range_on_conn(conn),
                "date_window_out_of_range": False,
            }
            with _CACHE_LOCK:
                _SNAPSHOT_CACHE[cache_key] = (dest_rev_token, snapshot)
                _SNAPSHOT_CACHE.move_to_end(cache_key)
                while len(_SNAPSHOT_CACHE) > _SNAPSHOT_CACHE_MAX:
                    _SNAPSHOT_CACHE.popitem(last=False)

        if start_date and days:
            return _apply_dated_quotes(
                conn,
                snapshot,
                snapshot_key=cache_key,
                start_date=start_date,
                days=days,
                adults=adults or 2,
                reference_time=reference_time,
            )
        return snapshot


# ------------------------------------------------------------------ inspection & provenance queries

def get_catalogue_status() -> dict:
    ensure_schema()
    with connect() as conn:
        revision = int(_get_meta(conn, "catalogue_revision") or "0")
        fixture_sha = _get_meta(conn, "fixture_sha256")
        latest_run = conn.execute(
            "SELECT * FROM prism_ingestion_runs ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        modes = [
            row["data_mode"]
            for row in conn.execute(
                "SELECT DISTINCT data_mode FROM prism_offers WHERE active = 1 ORDER BY data_mode"
            ).fetchall()
        ]
        counts = {
            "canonical_properties": conn.execute("SELECT COUNT(*) FROM prism_canonical_properties").fetchone()[0],
            "room_groups": conn.execute("SELECT COUNT(*) FROM prism_room_groups").fetchone()[0],
            "experience_groups": conn.execute("SELECT COUNT(*) FROM prism_experience_groups").fetchone()[0],
            "active_hotel_offers": conn.execute(
                "SELECT COUNT(*) FROM prism_offers WHERE kind = 'hotel' AND active = 1"
            ).fetchone()[0],
            "active_experience_offers": conn.execute(
                "SELECT COUNT(*) FROM prism_offers WHERE kind = 'experience' AND active = 1"
            ).fetchone()[0],
            "offer_versions": conn.execute("SELECT COUNT(*) FROM prism_offer_versions").fetchone()[0],
            "supplier_links": conn.execute("SELECT COUNT(*) FROM prism_supplier_links").fetchone()[0],
            "blocking_keys": conn.execute("SELECT COUNT(*) FROM prism_blocking_keys").fetchone()[0],
            "ingestion_runs": conn.execute("SELECT COUNT(*) FROM prism_ingestion_runs").fetchone()[0],
            "quarantined_records": conn.execute(
                "SELECT COUNT(*) FROM prism_quarantine WHERE disposition = 'quarantined'"
            ).fetchone()[0],
            "saved_itineraries": conn.execute("SELECT COUNT(*) FROM prism_itineraries").fetchone()[0],
            "destinations": conn.execute("SELECT COUNT(*) FROM prism_destinations WHERE active = 1").fetchone()[0],
            "suppliers": conn.execute("SELECT COUNT(*) FROM prism_suppliers WHERE active = 1").fetchone()[0],
            "hotel_rate_plans": conn.execute("SELECT COUNT(*) FROM prism_hotel_rate_plans WHERE active_status = 'active'").fetchone()[0],
            "hotel_rate_quotes": conn.execute("SELECT COUNT(*) FROM prism_hotel_rate_quotes").fetchone()[0],
            "experience_variants": conn.execute("SELECT COUNT(*) FROM prism_experience_variants WHERE active_status = 'active'").fetchone()[0],
            "experience_quotes": conn.execute("SELECT COUNT(*) FROM prism_experience_quotes").fetchone()[0],
            "operational_events": conn.execute("SELECT COUNT(*) FROM prism_supplier_operational_events").fetchone()[0],
            "traveler_profiles": conn.execute("SELECT COUNT(*) FROM prism_traveler_profiles").fetchone()[0],
            "eval_match_examples": conn.execute("SELECT COUNT(*) FROM prism_eval_match_examples").fetchone()[0],
            "match_review_pending": conn.execute("SELECT COUNT(*) FROM prism_match_review_queue WHERE status = 'pending'").fetchone()[0],
        }
        manifests = [
            {
                "profile": m["profile"],
                "dataset_version": m["dataset_version"],
                "seed": m["seed_value"],
                "reference_date": m["reference_date"],
                "generated_at": m["generated_at"],
            }
            for m in conn.execute("SELECT * FROM prism_dataset_manifests ORDER BY generated_at DESC").fetchall()
        ]
        supported_date_range = _supported_date_range_on_conn(conn)
        return {
            "storage": "sqlite",
            "catalogue_revision": revision,
            "data_modes": modes,
            "fixture_fingerprint": fixture_sha,
            "counts": counts,
            "manifests": manifests,
            "supported_date_range": supported_date_range,
            "latest_run": (
                {
                    "run_id": latest_run["run_id"],
                    "source_name": latest_run["source_name"],
                    "adapter": latest_run["adapter_name"],
                    "data_mode": latest_run["data_mode"],
                    "policy": latest_run["policy"],
                    "inserted": latest_run["inserted_count"],
                    "updated": latest_run["updated_count"],
                    "unchanged": latest_run["unchanged_count"],
                    "quarantined": latest_run["quarantined_count"],
                    "conflicts": latest_run["conflict_count"],
                    "created_at": latest_run["created_at"],
                }
                if latest_run is not None
                else None
            ),
        }


def list_ingestion_runs(limit: int = 25, run_id: str | None = None) -> dict:
    ensure_schema()
    with connect() as conn:
        if run_id:
            runs = conn.execute(
                "SELECT * FROM prism_ingestion_runs WHERE run_id = ?",
                (run_id,),
            ).fetchall()
            quarantine = conn.execute(
                "SELECT * FROM prism_quarantine WHERE run_id = ? ORDER BY id",
                (run_id,),
            ).fetchall()
        else:
            runs = conn.execute(
                "SELECT * FROM prism_ingestion_runs ORDER BY rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
            quarantine = conn.execute(
                "SELECT * FROM prism_quarantine ORDER BY id DESC LIMIT ?",
                (limit * 4,),
            ).fetchall()
        return {
            "runs": [
                {
                    "run_id": r["run_id"],
                    "source_name": r["source_name"],
                    "adapter": r["adapter_name"],
                    "data_mode": r["data_mode"],
                    "policy": r["policy"],
                    "source_fingerprint": r["source_fingerprint"],
                    "status": r["status"],
                    "counts": {
                        "total": r["total_records"],
                        "inserted": r["inserted_count"],
                        "updated": r["updated_count"],
                        "unchanged": r["unchanged_count"],
                        "quarantined": r["quarantined_count"],
                        "conflicts": r["conflict_count"],
                    },
                    "reason_counts": json.loads(r["reason_counts_json"]),
                    "created_at": r["created_at"],
                }
                for r in runs
            ],
            "quarantine": [
                {
                    "id": q["id"],
                    "run_id": q["run_id"],
                    "kind": q["kind"],
                    "record_index": q["record_index"],
                    "external_id": q["external_id"],
                    "supplier": q["supplier"],
                    "disposition": q["disposition"],
                    "reason_codes": json.loads(q["reason_codes_json"]),
                    "messages": json.loads(q["messages_json"]),
                    "created_at": q["created_at"],
                }
                for q in quarantine
            ],
        }


def get_offer_history(offer_id: str) -> dict:
    ensure_schema()
    with connect() as conn:
        offer = conn.execute("SELECT * FROM prism_offers WHERE offer_id = ?", (offer_id,)).fetchone()
        if offer is None:
            raise OfferNotFound(f"Unknown PRISM offer '{offer_id}'.")
        versions = conn.execute(
            "SELECT * FROM prism_offer_versions WHERE offer_id = ? ORDER BY version ASC",
            (offer_id,),
        ).fetchall()
        raw_records = conn.execute(
            """SELECT run_id, record_version, raw_hash, raw_json, ingested_at
               FROM prism_raw_records
               WHERE kind = ? AND supplier = ? AND external_id = ?
               ORDER BY record_version ASC""",
            (offer["kind"], offer["supplier"], offer_id),
        ).fetchall()
        link = conn.execute(
            "SELECT * FROM prism_supplier_links WHERE kind = ? AND offer_id = ?",
            (offer["kind"], offer_id),
        ).fetchone()
    return {
        "offer_id": offer["offer_id"],
        "kind": offer["kind"],
        "supplier": offer["supplier"],
        "supplier_entity_id": offer["supplier_entity_id"],
        "canonical_id": offer["canonical_id"],
        "room_group_id": offer["room_group_id"],
        "active": bool(offer["active"]),
        "current_version": offer["current_version"],
        "data_mode": offer["data_mode"],
        "normalized_index": json.loads(offer["normalized_index_json"]),
        "link": (
            {
                "canonical_id": link["canonical_id"],
                "room_group_id": link["room_group_id"],
                "match_status": link["match_status"],
                "locked_by_operator": bool(link["locked_by_operator"]),
                "confidence": link["confidence"],
                "evidence": json.loads(link["evidence_json"]),
                "version": link["version"],
            }
            if link is not None
            else None
        ),
        "versions": [
            {
                "version": v["version"],
                "run_id": v["run_id"],
                "payload_hash": v["payload_hash"],
                "identity_hash": v["identity_hash"],
                "commercial_hash": v["commercial_hash"],
                "currency": v["currency"],
                "base_price": v["base_price"],
                "taxes": v["taxes"],
                "mandatory_fees": v["mandatory_fees"],
                "total_price": v["total_price"],
                "change_summary": v["change_summary"],
                "recorded_at": v["recorded_at"],
            }
            for v in versions
        ],
        "raw_records": [
            {
                "run_id": r["run_id"],
                "record_version": r["record_version"],
                "raw_hash": r["raw_hash"],
                "raw": json.loads(r["raw_json"]),
                "ingested_at": r["ingested_at"],
            }
            for r in raw_records
        ],
    }


# ------------------------------------------------------------------ durable PRISM itineraries

def _collect_offer_versions(conn: sqlite3.Connection, selection: dict) -> dict[str, int]:
    ids = [selection["hotel_offer_id"], *selection["experience_offer_ids"]]
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT offer_id, current_version FROM prism_offers WHERE offer_id IN ({placeholders})",
        ids,
    ).fetchall()
    found = {row["offer_id"]: row["current_version"] for row in rows}
    missing = [oid for oid in ids if oid not in found]
    if missing:
        raise OfferNotFound(f"Unknown persisted PRISM offer id(s): {', '.join(missing)}")
    return found


def _itinerary_view(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    snapshot = json.loads(row["plan_snapshot_json"])
    selection = json.loads(row["selection_json"])
    rev_row = conn.execute(
        "SELECT offer_versions_json FROM prism_itinerary_revisions WHERE itinerary_id = ? AND revision = ?",
        (row["itinerary_id"], row["current_revision"]),
    ).fetchone()
    quoted_versions: dict[str, int] = json.loads(rev_row["offer_versions_json"]) if rev_row else {}
    stale_offers = []
    if quoted_versions:
        ids = sorted(quoted_versions)
        placeholders = ",".join("?" for _ in ids)
        live_rows = {
            r["offer_id"]: r
            for r in conn.execute(
                f"SELECT offer_id, current_version, total_price, active FROM prism_offers WHERE offer_id IN ({placeholders})",
                ids,
            ).fetchall()
        }
        snapshot_prices = {snapshot["hotel"]["id"]: snapshot["hotel"].get("total_price")}
        for exp in snapshot.get("experiences") or []:
            snapshot_prices[exp["id"]] = exp.get("total_price")
        for oid, qver in quoted_versions.items():
            live = live_rows.get(oid)
            if live is None or live["active"] == 0 or live["current_version"] != qver:
                stale_offers.append({
                    "offer_id": oid,
                    "quoted_version": qver,
                    "current_version": live["current_version"] if live else None,
                    "active": bool(live["active"]) if live else False,
                    "quoted_unit_price": snapshot_prices.get(oid),
                    "current_unit_price": live["total_price"] if live else None,
                })
    res_row = conn.execute(
        "SELECT reference, confirmed_at, total_inr, traveler_name, confirmed_revision FROM prism_reservations WHERE itinerary_id = ?",
        (row["itinerary_id"],),
    ).fetchone()
    return {
        "itinerary_id": row["itinerary_id"],
        "name": row["name"],
        "destination": row["destination"],
        "status": "BOOKED" if res_row else row["status"],
        "booking_reference": res_row["reference"] if res_row else None,
        "confirmed_at": res_row["confirmed_at"] if res_row else None,
        "confirmed_total_inr": res_row["total_inr"] if res_row else None,
        "traveler_name": res_row["traveler_name"] if res_row else None,
        "is_demo": bool(row["is_demo"]),
        "revision": row["current_revision"],
        "preferences": json.loads(row["preferences_json"]),
        "selection": selection,
        "quoted_offer_versions": quoted_versions,
        "total_inr": row["total_inr"],
        "plan": snapshot,
        "stale_offers": stale_offers,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def save_itinerary(
    *,
    preferences: dict,
    selection: dict,
    plan_snapshot: dict,
    name: str | None = None,
    is_demo: bool = False,
) -> dict:
    """Persist a PRISM ground itinerary snapshot with pinned offer versions inside BEGIN IMMEDIATE."""
    ensure_schema()
    now = _now()
    itinerary_id = "pitin-" + uuid.uuid4().hex[:12]
    total_inr = plan_snapshot.get("metrics", {}).get("total")
    prefs_json = canonical_json(preferences)
    sel_json = canonical_json(selection)
    snap_json = canonical_json(plan_snapshot)

    dest_name = preferences.get("destination") or "Bali"
    with connect(immediate=True) as conn:
        dest_id, _ = ensure_destination(conn, dest_name, now)
        offer_versions = _collect_offer_versions(conn, selection)
        conn.execute(
            """INSERT INTO prism_itineraries
               (itinerary_id, name, destination, destination_id, status, is_demo, current_revision,
                preferences_json, selection_json, plan_snapshot_json, total_inr, created_at, updated_at)
               VALUES (?, ?, ?, ?, 'SAVED', ?, 1, ?, ?, ?, ?, ?, ?)""",
            (itinerary_id, name, dest_name, dest_id, int(is_demo), prefs_json, sel_json, snap_json, total_inr, now, now),
        )
        conn.execute(
            """INSERT INTO prism_itinerary_revisions
               (itinerary_id, revision, selection_json, offer_versions_json,
                plan_snapshot_json, total_inr, change_reason, created_at,
                parent_revision, selected_objective, preferences_snapshot_json, budget_inr,
                estimated_transport_minutes, feasible, version_status)
               VALUES (?, 1, ?, ?, ?, ?, 'initial_save', ?, NULL, ?, ?, ?, ?, ?, 'accepted')""",
            (
                itinerary_id,
                sel_json,
                canonical_json(offer_versions),
                snap_json,
                total_inr,
                now,
                plan_snapshot.get("label") or "Balanced",
                prefs_json,
                preferences.get("budget"),
                plan_snapshot.get("metrics", {}).get("travel_minutes"),
                int(bool(plan_snapshot.get("feasible", True))),
            ),
        )
        sync_normalized_itinerary_rows(
            conn,
            itinerary_id=itinerary_id,
            revision=1,
            plan_snapshot=plan_snapshot,
            offer_versions=offer_versions,
            selection=selection,
        )
        _audit(
            conn,
            "itinerary",
            itinerary_id,
            "created",
            None,
            {"revision": 1, "total_inr": total_inr, "offer_versions": offer_versions},
            now,
        )
        row = conn.execute("SELECT * FROM prism_itineraries WHERE itinerary_id = ?", (itinerary_id,)).fetchone()
        return _itinerary_view(conn, row)


def get_itinerary(itinerary_id: str) -> dict:
    ensure_schema()
    with connect() as conn:
        row = conn.execute("SELECT * FROM prism_itineraries WHERE itinerary_id = ?", (itinerary_id,)).fetchone()
        if row is None:
            raise ItineraryNotFound(f"Unknown PRISM itinerary '{itinerary_id}'.")
        return _itinerary_view(conn, row)


def list_itineraries() -> list[dict]:
    ensure_schema()
    with connect() as conn:
        rows = conn.execute("SELECT * FROM prism_itineraries ORDER BY updated_at DESC, rowid DESC").fetchall()
        return [_itinerary_view(conn, row) for row in rows]


def update_itinerary(
    itinerary_id: str,
    expected_revision: int,
    *,
    preferences: dict,
    selection: dict,
    plan_snapshot: dict,
    change_reason: str = "manual_update",
) -> dict:
    """Atomically commit a new itinerary revision with optimistic revision check."""
    ensure_schema()
    now = _now()
    total_inr = plan_snapshot.get("metrics", {}).get("total")
    prefs_json = canonical_json(preferences)
    sel_json = canonical_json(selection)
    snap_json = canonical_json(plan_snapshot)

    with connect(immediate=True) as conn:
        existing = conn.execute("SELECT * FROM prism_itineraries WHERE itinerary_id = ?", (itinerary_id,)).fetchone()
        if existing is None:
            raise ItineraryNotFound(f"Unknown PRISM itinerary '{itinerary_id}'.")
        booked = conn.execute(
            "SELECT reference FROM prism_reservations WHERE itinerary_id = ?",
            (itinerary_id,),
        ).fetchone()
        if booked is not None:
            raise ItineraryAlreadyBooked(itinerary_id, booked["reference"])
        if existing["current_revision"] != expected_revision:
            raise ItineraryRevisionConflict(itinerary_id, expected_revision, existing["current_revision"])
        offer_versions = _collect_offer_versions(conn, selection)
        next_rev = existing["current_revision"] + 1
        conn.execute(
            """UPDATE prism_itineraries
               SET current_revision = ?, preferences_json = ?, selection_json = ?,
                   plan_snapshot_json = ?, total_inr = ?, updated_at = ?
               WHERE itinerary_id = ? AND current_revision = ?""",
            (next_rev, prefs_json, sel_json, snap_json, total_inr, now, itinerary_id, expected_revision),
        )
        conn.execute(
            """INSERT INTO prism_itinerary_revisions
               (itinerary_id, revision, selection_json, offer_versions_json,
                plan_snapshot_json, total_inr, change_reason, created_at,
                parent_revision, selected_objective, preferences_snapshot_json, budget_inr,
                estimated_transport_minutes, feasible, version_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'accepted')""",
            (
                itinerary_id,
                next_rev,
                sel_json,
                canonical_json(offer_versions),
                snap_json,
                total_inr,
                change_reason,
                now,
                expected_revision,
                plan_snapshot.get("label") or "Selected Plan",
                prefs_json,
                preferences.get("budget"),
                plan_snapshot.get("metrics", {}).get("travel_minutes"),
                int(bool(plan_snapshot.get("feasible", True))),
            ),
        )
        sync_normalized_itinerary_rows(
            conn,
            itinerary_id=itinerary_id,
            revision=next_rev,
            plan_snapshot=plan_snapshot,
            offer_versions=offer_versions,
            selection=selection,
        )
        _audit(
            conn,
            "itinerary",
            itinerary_id,
            "updated",
            {"revision": expected_revision, "total_inr": existing["total_inr"]},
            {"revision": next_rev, "total_inr": total_inr, "change_reason": change_reason},
            now,
        )
        row = conn.execute("SELECT * FROM prism_itineraries WHERE itinerary_id = ?", (itinerary_id,)).fetchone()
        return _itinerary_view(conn, row)


# ------------------------------------------------------------------ safe isolated demo reset

def demo_reset_allowed() -> bool:
    """Demo reset is OFF by default (C2 safety); requires explicit PRISM_ALLOW_DEMO_RESET=true opt-in."""
    flag = os.environ.get("PRISM_ALLOW_DEMO_RESET", "false").strip().lower()
    return flag in {"1", "true", "yes", "on"}


def get_supported_date_range() -> dict:
    """Return the plannable date window, the dated-quote calendars behind it, and the reference clock."""
    ensure_schema()
    with connect() as conn:
        return _supported_date_range_on_conn(conn)


def reset_demo_state(*, allow_full_reset: bool = False) -> dict:
    """Clear ONLY isolated PRISM demo catalogue & demo itineraries; never touches legacy or saved non-demo data.

    Protects FULL and STRESS seeded datasets from accidental erasure via demo reset unless
    allow_full_reset=True is passed explicitly by the CLI seeding pipeline.
    """
    if not allow_full_reset and not demo_reset_allowed():
        raise DemoResetForbidden("PRISM demo reset is disabled in this environment.")
    ensure_schema()
    now = _now()
    with connect(immediate=True) as conn:
        if not allow_full_reset:
            protected = conn.execute(
                "SELECT profile FROM prism_dataset_manifests WHERE profile IN ('full', 'stress') LIMIT 1"
            ).fetchone()
            if protected is not None:
                raise DemoResetForbidden(
                    f"Demo reset is blocked because this database holds the '{protected['profile']}' dataset. "
                    "Use `scripts/prism_db.py seed` explicitly to re-seed a FULL or STRESS profile."
                )
        demo_itins_deleted = conn.execute(
            "DELETE FROM prism_itineraries WHERE is_demo = 1 AND itinerary_id NOT IN (SELECT itinerary_id FROM prism_reservations)"
        ).rowcount
        # Delete PRISM catalogue & synthetic intelligence tables in strict FK order.
        # NEVER touches legacy Wanderline tables (packages, reservations, saved_trips),
        # user-saved non-demo PRISM itineraries (is_demo = 0), or user-saved Travel DNA profiles (is_synthetic = 0).
        for table in (
            "prism_eval_experiment_results",
            "prism_eval_runs",
            "prism_eval_ranking_cases",
            "prism_eval_match_examples",
            "prism_contextual_observations",
            "prism_supplier_reliability_snapshots",
            "prism_quote_revalidation_events",
            "prism_supplier_operational_events",
            "prism_impact_deltas",
            "prism_impact_previews",
            "prism_change_requests",
            "prism_itinerary_alternatives",
            "prism_optimization_runs",
            "prism_search_requests",
            "prism_route_estimates",
            "prism_operating_hours",
            "prism_transport_options",
        ):
            conn.execute(f"DELETE FROM {table}")
        if allow_full_reset:
            conn.execute("DELETE FROM prism_preference_feedback")
            conn.execute("DELETE FROM prism_traveler_interest_weights")
            conn.execute("DELETE FROM prism_traveler_profiles")
        else:
            conn.execute("DELETE FROM prism_traveler_profiles WHERE is_synthetic = 1")
        for table in (
            "prism_entity_mapping_history",
            "prism_match_review_queue",
            "prism_entity_match_decisions",
            "prism_match_evidence",
            "prism_match_candidates",
            "prism_price_components",
            "prism_experience_quotes",
            "prism_experience_departures",
            "prism_supplier_experience_mappings",
            "prism_activity_requirements",
            "prism_experience_inclusions",
            "prism_kg_edges",
            "prism_destination_revisions",
            "prism_jobs",
            "prism_hotel_rate_quotes_current",
            "prism_hotel_rate_quotes",
            "prism_hotel_rate_plans",
            "prism_supplier_room_mappings",
            "prism_supplier_hotel_mappings",
            "prism_hotel_media",
            "prism_hotel_amenities",
            "prism_hotel_aliases",
            "prism_blocking_keys",
            "prism_supplier_links",
            "prism_offer_versions",
            "prism_offers",
            "prism_experience_variants",
            "prism_room_groups",
            "prism_canonical_properties",
            "prism_experience_groups",
            "prism_quarantine",
            "prism_raw_records",
            "prism_ingestion_runs",
            "prism_cancellation_policies",
            "prism_payment_policies",
            "prism_locations",
            "prism_suppliers",
            "prism_dataset_manifests",
            "prism_catalogue_meta",
        ):
            conn.execute(f"DELETE FROM {table}")
        _audit(
            conn,
            "demo_reset",
            "prism_demo",
            "reset",
            None,
            {"demo_itineraries_removed": demo_itins_deleted},
            now,
        )
    clear_snapshot_cache()
    return {"demo_itineraries_removed": demo_itins_deleted}


# ------------------------------------------------------------------ V8 Dead-Letter Quarantine Triage & Replay (#01)

def list_quarantine_records(
    *,
    run_id: str | None = None,
    kind: str | None = None,
    supplier: str | None = None,
    reason_code: str | None = None,
    resolution_status: str | None = "open",
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """List quarantined/sanitized supplier records with filtering & pagination for operator dead-letter triage."""
    ensure_schema()
    safe_limit = max(1, min(200, int(limit)))
    safe_offset = max(0, int(offset))
    where: list[str] = ["q.disposition = 'quarantined'"]
    params: list = []
    if run_id:
        where.append("q.run_id = ?")
        params.append(run_id)
    if kind:
        where.append("q.kind = ?")
        params.append(kind)
    if supplier:
        where.append("lower(COALESCE(q.supplier, '')) LIKE lower(?)")
        params.append(f"%{supplier}%")
    if reason_code:
        where.append("q.reason_codes_json LIKE ?")
        params.append(f'%"{reason_code}"%')
    if resolution_status and resolution_status != "all":
        where.append("q.resolution_status = ?")
        params.append(resolution_status)
    where_sql = " AND ".join(where)

    with connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM prism_quarantine q WHERE {where_sql}",
            tuple(params),
        ).fetchone()[0]
        rows = conn.execute(
            f"""SELECT q.id, q.run_id, q.kind, q.record_index, q.external_id, q.supplier, q.disposition,
                       q.reason_codes_json, q.messages_json, q.raw_json, q.created_at,
                       q.resolution_status, q.replayed_run_id, q.resolved_at, q.resolved_by,
                       r.adapter_name
                FROM prism_quarantine q
                LEFT JOIN prism_ingestion_runs r ON r.run_id = q.run_id
                WHERE {where_sql}
                ORDER BY q.created_at DESC, q.id DESC
                LIMIT ? OFFSET ?""",
            (*params, safe_limit, safe_offset),
        ).fetchall()
        status_counts = {
            r["resolution_status"]: r["cnt"]
            for r in conn.execute(
                "SELECT resolution_status, COUNT(*) AS cnt FROM prism_quarantine WHERE disposition = 'quarantined' GROUP BY resolution_status"
            ).fetchall()
        }

    items = []
    for r in rows:
        try:
            raw_obj = json.loads(r["raw_json"])
        except Exception:
            raw_obj = {"raw": r["raw_json"]}
        items.append({
            "id": r["id"],
            "run_id": r["run_id"],
            "adapter_name": r["adapter_name"] or "canonical",
            "kind": r["kind"],
            "record_index": r["record_index"],
            "external_id": r["external_id"],
            "supplier": r["supplier"],
            "disposition": r["disposition"],
            "reason_codes": json.loads(r["reason_codes_json"] or "[]"),
            "messages": json.loads(r["messages_json"] or "[]"),
            "raw": raw_obj,
            "created_at": r["created_at"],
            "resolution_status": r["resolution_status"],
            "replayed_run_id": r["replayed_run_id"],
            "resolved_at": r["resolved_at"],
            "resolved_by": r["resolved_by"],
        })
    return {
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
        "status_counts": status_counts,
        "items": items,
    }


def get_quarantine_record(quarantine_id: int) -> dict | None:
    ensure_schema()
    with connect() as conn:
        row = conn.execute(
            """SELECT q.id, q.run_id, q.kind, q.record_index, q.external_id, q.supplier, q.disposition,
                      q.reason_codes_json, q.messages_json, q.raw_json, q.created_at,
                      q.resolution_status, q.replayed_run_id, q.resolved_at, q.resolved_by,
                      r.adapter_name
               FROM prism_quarantine q
               JOIN prism_ingestion_runs r ON r.run_id = q.run_id
               WHERE q.id = ?""",
            (int(quarantine_id),),
        ).fetchone()
    if row is None:
        return None
    try:
        raw_obj = json.loads(row["raw_json"])
    except Exception:
        raw_obj = {}
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "adapter_name": row["adapter_name"],
        "kind": row["kind"],
        "record_index": row["record_index"],
        "external_id": row["external_id"],
        "supplier": row["supplier"],
        "disposition": row["disposition"],
        "reason_codes": json.loads(row["reason_codes_json"] or "[]"),
        "messages": json.loads(row["messages_json"] or "[]"),
        "raw": raw_obj,
        "created_at": row["created_at"],
        "resolution_status": row["resolution_status"],
        "replayed_run_id": row["replayed_run_id"],
        "resolved_at": row["resolved_at"],
        "resolved_by": row["resolved_by"],
    }


def mark_quarantine_resolved(
    quarantine_id: int,
    *,
    resolution_status: str,
    actor: str,
    replayed_run_id: str | None = None,
    reason: str | None = None,
) -> dict:
    ensure_schema()
    if resolution_status not in ("replayed", "dismissed"):
        raise ValueError(f"Unsupported quarantine resolution status '{resolution_status}'.")
    now = _now()
    with connect(immediate=True) as conn:
        cur = conn.execute(
            """UPDATE prism_quarantine
               SET resolution_status = ?, replayed_run_id = COALESCE(?, replayed_run_id),
                   resolved_at = ?, resolved_by = ?
               WHERE id = ?""",
            (resolution_status, replayed_run_id, now, actor, int(quarantine_id)),
        )
        if cur.rowcount == 0:
            raise LookupError(f"Quarantine record #{quarantine_id} not found.")
        _audit(
            conn,
            "quarantine_record",
            str(quarantine_id),
            resolution_status,
            None,
            {"replayed_run_id": replayed_run_id, "reason": reason},
            now,
            actor=actor,
        )
    return {
        "quarantine_id": int(quarantine_id),
        "resolution_status": resolution_status,
        "replayed_run_id": replayed_run_id,
        "resolved_at": now,
        "resolved_by": actor,
    }


def active_heritage_offers(profile: str) -> int:
    """Count the local import without decoding the calendar payloads."""
    with connect() as conn:
        return conn.execute(
            """SELECT count(*) FROM prism_offers
               WHERE offer_id GLOB 'wh-*' AND active = 1 AND dataset_profile = ?""", (profile,)
        ).fetchone()[0]
