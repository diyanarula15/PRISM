"""PRISM intelligence & query repository: destinations, paginated search, Trust Radar,
Travel DNA profiles, match review workflow, quote revalidation, itinerary revert,
knowledge graph view queries, ripple persistence, and isolated matching evaluation."""

from __future__ import annotations

from collections import OrderedDict, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import json
from math import sqrt
import threading
import time
from typing import Any
import uuid

from app.db import _file_identity, connect, db_path
from app.lib.catalog_identity import canonical_json
from app.lib.money import CURRENCY
from app.prism import heritage
from app.prism.normalize import MAX_SAFE_INTEGER
from app.prism.search import CatalogueSearchIndex
from app.prism.static_facts import EXTRACTOR_VERSION as STATIC_FACTS_VERSION, extract_static_facts
from app.prism.matching import (
    ALGORITHM_VERSION,
    classify_experiences,
    compare_hotels,
    evaluate_experience_pair,
    evaluate_hotel_pair,
    evaluate_room_pair,
    generate_experience_candidate_pairs,
    generate_hotel_candidate_pairs,
    room_compatible,
)
from app.repositories.prism_catalogue import (
    ItineraryAlreadyBooked,
    ItineraryNotFound,
    ItineraryRevisionConflict,
    _audit,
    _get_meta,
    _itinerary_view,
    ensure_schema,
    verified_property_amenities,
    get_destination_revision,
    normalize_destination_key,
)
from app.repositories.prism_relational_sync import sync_normalized_itinerary_rows

_INTEL_CACHE_LOCK = threading.Lock()
_DESTINATIONS_CACHE: dict[tuple[str, int], list[dict]] = {}


_SEARCH_INDEXES: OrderedDict[tuple, CatalogueSearchIndex] = OrderedDict()
_BUILD_LOCKS = tuple(threading.Lock() for _ in range(16))
_SEARCH_GENERATION = 0


def clear_intelligence_caches(destinations: set[str] | None = None) -> None:
    """Clear revision-keyed intelligence query caches (called when catalogue_revision changes)."""
    global _SEARCH_GENERATION
    with _INTEL_CACHE_LOCK:
        _DESTINATIONS_CACHE.clear()
        _SEARCH_GENERATION += 1
        for key in list(_SEARCH_INDEXES):
            if not destinations or key[2] is None or key[2] in destinations:
                _SEARCH_INDEXES.pop(key)


def _wilson_lower_bound(p: float, n: int, z: float = 1.96) -> float:
    """Conservative Wilson score lower bound for proportion p over n observations (Playbook §15)."""
    if n <= 0:
        return 0.0
    p_clamped = max(0.0, min(1.0, float(p)))
    z2 = z * z
    denom = 1.0 + z2 / n
    center = p_clamped + z2 / (2.0 * n)
    margin = z * sqrt((p_clamped * (1.0 - p_clamped) + z2 / (4.0 * n)) / n)
    return round(max(0.0, (center - margin) / denom), 4)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------ Destinations & paginated catalogue

def list_destinations() -> list[dict]:
    """List active destinations with counts, cached by (db_path, catalogue_revision) (Playbook §09 / §13)."""
    ensure_schema()
    key_db = str(db_path())
    with connect() as conn:
        cat_rev = int(_get_meta(conn, "catalogue_revision") or "0")
        cache_key = (key_db, cat_rev)
        with _INTEL_CACHE_LOCK:
            cached = _DESTINATIONS_CACHE.get(cache_key)
        if cached is not None:
            return deepcopy(cached)

        rows = conn.execute(
            """SELECT d.destination_id, d.slug, d.name, d.country_code, d.city_or_region,
                      d.latitude, d.longitude, d.timezone, d.default_currency, d.description
               FROM prism_destinations d
               WHERE d.active = 1
               ORDER BY CASE d.slug WHEN 'bali' THEN 0 ELSE 1 END, d.name"""
        ).fetchall()

        # Single GROUP BY aggregation per table instead of 18 correlated lower(destination) subqueries (Playbook §13).
        hotel_counts_by_id: dict[str, int] = {}
        hotel_counts_by_name: dict[str, int] = {}
        for hr in conn.execute(
            "SELECT destination_id, lower(destination) AS dname, COUNT(*) AS cnt "
            "FROM prism_canonical_properties WHERE active_status = 'active' GROUP BY destination_id, lower(destination)"
        ).fetchall():
            if hr["destination_id"]:
                hotel_counts_by_id[hr["destination_id"]] = hotel_counts_by_id.get(hr["destination_id"], 0) + hr["cnt"]
            else:
                hotel_counts_by_name[hr["dname"]] = hotel_counts_by_name.get(hr["dname"], 0) + hr["cnt"]

        exp_counts_by_id: dict[str, int] = {}
        exp_counts_by_name: dict[str, int] = {}
        for er in conn.execute(
            "SELECT destination_id, lower(destination) AS dname, COUNT(*) AS cnt "
            "FROM prism_experience_groups WHERE active_status = 'active' GROUP BY destination_id, lower(destination)"
        ).fetchall():
            if er["destination_id"]:
                exp_counts_by_id[er["destination_id"]] = exp_counts_by_id.get(er["destination_id"], 0) + er["cnt"]
            else:
                exp_counts_by_name[er["dname"]] = exp_counts_by_name.get(er["dname"], 0) + er["cnt"]

        offer_counts_by_id: dict[str, int] = {}
        offer_counts_by_name: dict[str, int] = {}
        for orow in conn.execute(
            "SELECT destination_id, lower(destination) AS dname, COUNT(*) AS cnt "
            "FROM prism_offers WHERE active = 1 GROUP BY destination_id, lower(destination)"
        ).fetchall():
            if orow["destination_id"]:
                offer_counts_by_id[orow["destination_id"]] = offer_counts_by_id.get(orow["destination_id"], 0) + orow["cnt"]
            else:
                offer_counts_by_name[orow["dname"]] = offer_counts_by_name.get(orow["dname"], 0) + orow["cnt"]

        hoods_by_dest: dict[str, list[str]] = defaultdict(list)
        for h in conn.execute(
            """SELECT DISTINCT destination_id, neighborhood FROM prism_locations
               WHERE neighborhood IS NOT NULL AND neighborhood != ''
               ORDER BY destination_id, neighborhood"""
        ).fetchall():
            hoods_by_dest[h["destination_id"]].append(h["neighborhood"])

    out = []
    for r in rows:
        did = r["destination_id"]
        dlow = r["name"].lower()
        out.append({
            "destination_id": did,
            "slug": r["slug"],
            "name": r["name"],
            "country_code": r["country_code"],
            "city_or_region": r["city_or_region"],
            "latitude": r["latitude"],
            "longitude": r["longitude"],
            "timezone": r["timezone"],
            "default_currency": r["default_currency"],
            "description": r["description"],
            "neighborhoods": hoods_by_dest.get(did, []),
            "counts": {
                "canonical_hotels": hotel_counts_by_id.get(did, 0) + hotel_counts_by_name.get(dlow, 0),
                "canonical_experiences": exp_counts_by_id.get(did, 0) + exp_counts_by_name.get(dlow, 0),
                "active_offers": offer_counts_by_id.get(did, 0) + offer_counts_by_name.get(dlow, 0),
            },
        })
    with _INTEL_CACHE_LOCK:
        # Keep bounded cache per DB path
        for k in [k for k in _DESTINATIONS_CACHE if k[0] == key_db]:
            _DESTINATIONS_CACHE.pop(k, None)
        _DESTINATIONS_CACHE[cache_key] = deepcopy(out)
    return out


# SQL identifiers are fixed here. Query text and destination always travel as values.
_DIRECTORY = {
    "hotel": ("prism_canonical_properties", "p", "canonical_id"),
    "experience": ("prism_experience_groups", "e", "experience_group_id"),
}


def _directory_scope(conn, alias, destination):
    where = [f"{alias}.active_status = 'active'"]
    destination = destination.strip() if destination else None
    if not destination:
        return None, where, []
    row = conn.execute(
        "SELECT destination_id, name FROM prism_destinations WHERE lower(name) = lower(?) OR lower(slug) = lower(?) LIMIT 1",
        (destination, destination),
    ).fetchone()
    if row:
        where.append(f"({alias}.destination_id = ? OR ({alias}.destination_id IS NULL AND lower({alias}.destination) = lower(?)))")
        return row["name"], where, [row["destination_id"], row["name"]]
    where.append(f"lower({alias}.destination) = lower(?)")
    return destination, where, [destination]


def _search_fields(conn, kind, scope, params):
    """Stream canonical fields, alternate names and suppliers separately to avoid a rates × aliases join."""
    table, alias, pk = _DIRECTORY[kind]
    key = f"{alias}.{pk}"
    source = f"{table} {alias}"
    detail = "p.address" if kind == "hotel" else "e.description"
    for entity, name, description, area, address in conn.execute(
        f"""SELECT {key}, {alias}.canonical_name, {detail}, l.neighborhood, l.address
            FROM {source} LEFT JOIN prism_locations l ON l.location_id = {alias}.location_id
            WHERE {scope}""", params,
    ):
        yield entity, 3, name
        for text in (description, area, address):
            if text:
                yield entity, 1, text
    if kind == "hotel":
        alternate = """SELECT p.canonical_id, a.alternate_name
                       FROM prism_canonical_properties p JOIN prism_hotel_aliases a
                         ON a.canonical_property_id = p.canonical_id AND a.review_status != 'rejected'"""
    else:
        alternate = """SELECT e.experience_group_id, v.variant_name
                       FROM prism_experience_groups e JOIN prism_experience_variants v
                         ON v.experience_group_id = e.experience_group_id AND v.active_status = 'active'"""
    for entity, name in conn.execute(f"{alternate} WHERE {scope}", params):
        yield entity, 2, name
    extra = "json_extract(o.normalized_json, '$.address')" if kind == "hotel" else "NULL"
    for entity, supplier, address in conn.execute(
        f"""SELECT DISTINCT {key}, o.supplier, {extra} FROM {source}
            CROSS JOIN prism_offers o ON o.kind = ? AND o.canonical_id = {key} AND o.active = 1
            WHERE {scope}""", (kind, *params),
    ):
        yield entity, 1, supplier
        if address:
            yield entity, 1, address


def _search_index(conn, kind, destination, scope, params):
    db = db_path()
    revision = get_destination_revision(destination, conn)[0]
    key = (str(db), _file_identity(db), normalize_destination_key(destination) if destination else None, kind, revision)
    # Serialize cold builds for the same key. No global cache lock during SQL or indexing.
    with _BUILD_LOCKS[hash(key) % len(_BUILD_LOCKS)]:
        with _INTEL_CACHE_LOCK:
            cached = _SEARCH_INDEXES.get(key)
            if cached is not None:
                _SEARCH_INDEXES.move_to_end(key)
                return cached
            generation = _SEARCH_GENERATION
        index = CatalogueSearchIndex(_search_fields(conn, kind, scope, params))
        with _INTEL_CACHE_LOCK:
            if generation == _SEARCH_GENERATION:
                _SEARCH_INDEXES[key] = index
                while len(_SEARCH_INDEXES) > 12:
                    _SEARCH_INDEXES.popitem(last=False)
        return index


def _directory_page(conn, kind, destination, q, filters, values, limit, offset):
    """Resolve a stable ID page before loading any detailed offer, amenity or media fields."""
    table, alias, pk = _DIRECTORY[kind]
    key = f"{alias}.{pk}"
    name, where, params = _directory_scope(conn, alias, destination)
    source = f"{table} {alias}"
    order = f"COALESCE({alias}.quality_rating, 0) DESC, {alias}.canonical_name, {key}"
    if q and q.strip():
        scope = " AND ".join(where)
        # A scope with no active entity has nothing to rank. Answering before the index is built keeps
        # an empty or mistyped destination from evicting a warm index out of the bounded cache.
        if conn.execute(f"SELECT 1 FROM {source} WHERE {scope} LIMIT 1", params).fetchone() is None:
            return 0, []
        index = _search_index(conn, kind, name, scope, params)
        total, ranked = index.search(q, take=None if filters else offset + limit)
        if not filters or not ranked:
            return total, ranked[offset:offset + limit]
        # Preserve relevance through SQL predicates. Start from matching IDs, never scan the city again.
        source = f"json_each(?) hits CROSS JOIN {source} ON {key} = hits.value"
        params.insert(0, json.dumps(ranked))
        order = "hits.key"
    where_sql = " AND ".join([*where, *filters])
    args = (*params, *values)
    total = conn.execute(f"SELECT COUNT(*) FROM {source} WHERE {where_sql}", args).fetchone()[0]
    rows = conn.execute(
        f"SELECT {key} FROM {source} WHERE {where_sql} ORDER BY {order} LIMIT ? OFFSET ?",
        (*args, limit, offset),
    )
    return total, [row[0] for row in rows]


def query_paginated_hotels(
    *,
    destination: str | None = None,
    q: str | None = None,
    min_quality: float | None = None,
    property_type: str | None = None,
    refundable: bool | None = None,
    amenity: str | None = None,
    limit: int = 20,
    offset: int = 0,
    ids_only: bool = False,
) -> dict:
    from app.prism.normalize import normalize_amenity

    ensure_schema()
    where = []
    params: list = []
    with connect() as conn:
        conn.execute("BEGIN")  # Read revision, index inputs, total and page in one WAL snapshot.
        if min_quality is not None:
            where.append("(p.quality_rating IS NOT NULL AND p.quality_rating >= ?)")
            params.append(min_quality)
        if property_type:
            where.append("p.property_type = ?")
            params.append(property_type)
        if refundable is True:
            where.append(
                "EXISTS (SELECT 1 FROM prism_offers o JOIN prism_hotel_rate_plans rp ON rp.offer_id = o.offer_id "
                "WHERE o.canonical_id = p.canonical_id AND o.active = 1 AND rp.refundable_status = 'refundable')"
            )
        if amenity:
            # FR-07.04 / AC-07.01: strictly match verified 'available' amenities; NEVER treat unknown/conflicting as available!
            requested_codes = [
                norm for raw in amenity.split(",") if (norm := normalize_amenity(raw))
            ]
            for code in requested_codes:
                where.append(
                    "EXISTS (SELECT 1 FROM prism_hotel_amenities ha "
                    "WHERE ha.canonical_property_id = p.canonical_id AND ha.amenity_code = ? "
                    "AND ha.status = 'available')"
                )
                params.append(code)

        total, ids = _directory_page(conn, "hotel", destination, q, where, params, limit, offset)
        if ids_only or not ids:
            return {"total": total, "limit": limit, "offset": offset, "items": [{"canonical_id": i} for i in ids]}
        rows = conn.execute(
            f"""SELECT p.canonical_id, p.destination, p.canonical_name, p.property_type,
                       p.star_category, p.address, p.lat, p.lng, p.quality_rating, p.confidence,
                       (SELECT COUNT(DISTINCT o.supplier) FROM prism_offers o
                        WHERE o.kind = 'hotel' AND o.canonical_id = p.canonical_id AND o.active = 1) AS supplier_count,
                       (SELECT COUNT(*) FROM prism_offers o
                        WHERE o.kind = 'hotel' AND o.canonical_id = p.canonical_id AND o.active = 1) AS offer_count,
                       (SELECT MIN(o.total_price) FROM prism_offers o
                        WHERE o.kind = 'hotel' AND o.canonical_id = p.canonical_id AND o.active = 1
                          AND o.available = 1 AND o.total_price IS NOT NULL) AS min_price_inr,
                       (SELECT m.media_id FROM prism_hotel_media m
                        WHERE m.canonical_property_id = p.canonical_id AND m.verification_status = 'verified'
                        ORDER BY m.display_order ASC, m.media_id ASC LIMIT 1) AS primary_media_id
                FROM json_each(?) page CROSS JOIN prism_canonical_properties p ON p.canonical_id = page.value
                ORDER BY page.key""",
            (json.dumps(ids),),
        ).fetchall()
        cids = [r["canonical_id"] for r in rows]
        ams_by_cid = verified_property_amenities(conn, cids)

    items = []
    for r in rows:
        item = dict(r)
        mid = item.pop("primary_media_id", None)
        item["verified_amenities"] = ams_by_cid.get(r["canonical_id"], [])
        item["primary_media_url"] = f"/api/prism/media/{mid}/image" if mid else None
        items.append(item)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
    }


_STALE_FACTS_SQL = """SELECT o.offer_id, o.canonical_id, o.destination, o.payload_hash, o.normalized_json,
                             o.data_mode, o.dataset_profile
    FROM prism_offers o
    LEFT JOIN prism_experience_static_facts f ON f.offer_id = o.offer_id
    WHERE o.kind = 'experience' AND o.active = 1
      AND (f.offer_id IS NULL OR f.content_hash != o.payload_hash OR f.extractor_version != ?
           OR f.experience_group_id IS NOT o.canonical_id)"""


def refresh_experience_static_facts() -> dict:
    """Bring listing-filter facts in line with the stored supplier records, touching only what changed.

    A record is re-extracted when it is new, its content hash moved, its attraction group changed or the
    extractor version changed. Everything else is skipped without parsing, so a refresh after a supplier
    re-sends an unchanged dump costs one indexed anti-join. Returns what was scanned, extracted and removed.
    """
    ensure_schema()
    with connect() as conn:
        stale = conn.execute(_STALE_FACTS_SQL, (STATIC_FACTS_VERSION,)).fetchall()
        orphaned = conn.execute(
            """SELECT COUNT(*) FROM prism_experience_static_facts f
               WHERE NOT EXISTS (SELECT 1 FROM prism_offers o WHERE o.offer_id = f.offer_id AND o.active = 1)"""
        ).fetchone()[0]
        scanned = conn.execute("SELECT COUNT(*) FROM prism_offers WHERE kind = 'experience' AND active = 1").fetchone()[0]
    if not stale and not orphaned:
        return {"scanned": scanned, "extracted": 0, "unchanged": scanned, "removed": 0,
                "extractor_version": STATIC_FACTS_VERSION}
    now = _now()
    rows = []
    for record in stale:
        facts = extract_static_facts(
            json.loads(record["normalized_json"]), data_mode=record["data_mode"], dataset_profile=record["dataset_profile"]
        )
        rows.append((
            record["offer_id"], record["canonical_id"], record["destination"], record["payload_hash"],
            STATIC_FACTS_VERSION, facts["free_cancellation"], facts["free_cancel_hours"], facts["transfer_included"],
            facts["guided"], facts["guide_mode"], json.dumps(facts["languages"]), facts["meal_included"],
            json.dumps(facts["meals"]), facts["duration_minutes"], facts["group_mode"], facts["access_tier"], now,
        ))
    with connect(immediate=True) as conn:
        conn.execute(
            """DELETE FROM prism_experience_static_facts
               WHERE NOT EXISTS (SELECT 1 FROM prism_offers o
                                 WHERE o.offer_id = prism_experience_static_facts.offer_id AND o.active = 1)"""
        )
        conn.executemany(
            """INSERT OR REPLACE INTO prism_experience_static_facts
               (offer_id, experience_group_id, destination, content_hash, extractor_version, free_cancellation,
                free_cancel_hours, transfer_included, guided, guide_mode, languages_json, meal_included, meals_json,
                duration_minutes, group_mode, access_tier, extracted_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
    return {"scanned": scanned, "extracted": len(rows), "unchanged": scanned - len(rows), "removed": orphaned,
            "extractor_version": STATIC_FACTS_VERSION}


def _static_fact_clauses(free_cancellation, transfer, guided, language, meal, max_duration_minutes):
    """All predicates must apply to the same supplier listing."""
    clauses, values = [], []
    for column, wanted in (("free_cancellation", free_cancellation), ("transfer_included", transfer),
                           ("guided", guided), ("meal_included", meal)):
        if wanted is not None:
            clauses.append(f"f.{column} = ?")
            values.append(1 if wanted else 0)
    if language:
        clauses.append("EXISTS (SELECT 1 FROM json_each(f.languages_json) spoken WHERE spoken.value = ?)")
        values.append(language.strip().lower())
    if max_duration_minutes is not None:
        clauses.append("f.duration_minutes <= ?")
        values.append(max_duration_minutes)
    return clauses, values


_FACTS_LOCK = threading.Lock()
_FACTS_REVISION = None


def _ensure_sightseeing_facts(*, report=False):
    """Avoid repeating the catalogue-wide change check on every keystroke or page turn."""
    global _FACTS_REVISION
    ensure_schema()
    with _FACTS_LOCK:
        path = db_path()
        with connect() as conn:
            key = (str(path), _file_identity(path), _get_meta(conn, "catalogue_revision"), STATIC_FACTS_VERSION)
        if report or key != _FACTS_REVISION:
            freshness = refresh_experience_static_facts()
            _FACTS_REVISION = key
            return freshness


_LATEST_SIGHTSEEING_QUOTE = """CROSS JOIN prism_experience_quotes d ON d.id = (
                          SELECT id FROM prism_experience_quotes
                          WHERE supplier_experience_mapping_id = m.mapping_id AND applicable_date = ?
                          ORDER BY quote_version DESC LIMIT 1)"""
_QUOTE_CURRENT = """(d.expires_at IS NULL OR julianday(d.expires_at) >= julianday(?))
    AND (o.valid_from IS NULL OR o.valid_from <= d.applicable_date)
    AND (o.valid_until IS NULL OR o.valid_until >= d.applicable_date)"""
_QUOTE_AVAILABLE = """d.currency = ? AND d.total_payable_amount BETWEEN 0 AND ?
    AND d.availability_status IN ('available', 'limited') AND d.available_spots > 0"""


def _quote_params(conn, max_price_inr=None):
    return (_get_meta(conn, "reference_clock") or "2027-04-01T00:00:00Z", CURRENCY, max_price_inr or MAX_SAFE_INTEGER)


def _sightseeing_source(conn, name, where, params, *, q, category, group_id, free_cancellation, transfer,
                        guided, language, meal, max_duration_minutes, country=None, meal_type=None, closest=False):
    """Use the same candidate listings for a dated page and its calendar."""
    scope = " AND ".join(where)
    source = "prism_experience_groups e"
    source_params = []
    # Featured examples for the city and heritage collections. Explicit queries always use search relevance.
    rank = """CASE WHEN e.destination = 'World Heritage' AND e.canonical_name = 'Taj Mahal' THEN -3
                   WHEN e.destination = 'World Heritage' AND e.canonical_name = 'Great Barrier Reef' THEN -2
                   WHEN e.destination = 'World Heritage' AND e.canonical_name = 'Historic Sanctuary of Machu Picchu' THEN -1
                   WHEN lower(e.destination) = 'dubai' AND lower(e.canonical_name) LIKE 'burj khalifa%' THEN 0
                   WHEN lower(e.destination) = 'dubai' AND lower(e.canonical_name) LIKE '%desert safari%' THEN 1
                   ELSE 2 END"""
    if q and q.strip():
        index = _search_index(conn, "experience", name, scope, params)
        _, ranked = index.search(q)
        source = "json_each(?) hits CROSS JOIN prism_experience_groups e ON e.experience_group_id = hits.value"
        source_params.append(json.dumps(ranked))
        rank = "hits.key"
    if country:
        ids = heritage.catalogue()[1].get(country, ()) if name == heritage.DESTINATION else ()
        where.append("f.offer_id IN (SELECT value FROM json_each(?))")
        params.append(canonical_json(ids))
    if group_id:
        where.append("e.experience_group_id = ?")
        params.append(group_id)
    # A specific meal already entails a meal. Count this preference only once.
    clauses, values = _static_fact_clauses(free_cancellation, transfer, guided, language,
                                           None if meal_type and meal else meal, max_duration_minutes)
    if meal_type:
        clauses.append("EXISTS (SELECT 1 FROM json_each(f.meals_json) dish WHERE dish.value = ?)")
        values.append(meal_type)
    if category:
        clauses.append("e.experience_category = ?")
        values.append(category)
    score = "0"
    if closest and clauses:
        # Only soft constraints move into SELECT. Location, search, identity and availability stay mandatory.
        score = " + ".join(f"CASE WHEN {clause} THEN 0 ELSE 1 END" for clause in clauses)
        source_params = values + source_params
    else:
        where.extend(clauses)
        params.extend(values)
    where.extend(["f.content_hash = o.payload_hash", "f.extractor_version = ?", "m.mapping_status != 'rejected'"])
    params.append(STATIC_FACTS_VERSION)
    source += """
        CROSS JOIN prism_experience_static_facts f ON f.experience_group_id = e.experience_group_id
        CROSS JOIN prism_offers o ON o.offer_id = f.offer_id AND o.active = 1 AND o.canonical_id = e.experience_group_id
        CROSS JOIN prism_supplier_experience_mappings m ON m.offer_id = o.offer_id
            AND m.experience_group_id = f.experience_group_id AND m.variant_id IS o.variant_id"""
    return source, source_params, rank, score


def sightseeing_calendar_rows(*, destination, dates, max_price_inr=None, **filters):
    """Seek the newest quote per listing and day without scanning its version history."""
    _ensure_sightseeing_facts()
    with connect() as conn:
        conn.execute("BEGIN")
        name, where, params = _directory_scope(conn, "e", destination)
        source, source_params, _, _ = _sightseeing_source(conn, name, where, params, **filters)
        return conn.execute(
            f"""WITH candidates AS MATERIALIZED (
                    SELECT e.experience_group_id AS id, m.mapping_id, o.valid_from, o.valid_until
                    FROM {source} WHERE {" AND ".join(where)}
                ), latest AS MATERIALIZED (
                    SELECT d.applicable_date AS date, o.id, d.pricing_unit, d.total_payable_amount,
                           CASE WHEN {_QUOTE_CURRENT} THEN
                               CASE WHEN {_QUOTE_AVAILABLE} THEN 'open'
                                    WHEN d.availability_status IN ('closed', 'sold_out') THEN 'blocked' END
                           END AS state
                    FROM candidates o CROSS JOIN json_each(?) days
                    CROSS JOIN prism_experience_quotes d ON d.id = (
                        SELECT id FROM prism_experience_quotes
                        WHERE supplier_experience_mapping_id = o.mapping_id AND applicable_date = days.value
                        ORDER BY quote_version DESC LIMIT 1
                    )
                )
                SELECT date, (SELECT COUNT(*) FROM candidates) AS candidates,
                       COUNT(*) FILTER (WHERE state = 'blocked') AS blocked,
                       COUNT(*) FILTER (WHERE state = 'open') AS listings,
                       COUNT(DISTINCT id) FILTER (WHERE state = 'open') AS attractions,
                       MIN(total_payable_amount) FILTER (WHERE state = 'open') AS min_price_inr,
                       MIN(pricing_unit) FILTER (WHERE state = 'open') AS min_unit,
                       MAX(pricing_unit) FILTER (WHERE state = 'open') AS max_unit
                FROM latest GROUP BY date""",
            (*source_params, *params, *_quote_params(conn, max_price_inr), json.dumps(dates)),
        ).fetchall()


def sightseeing_booking_quote(conn, destination, offer_id, day, travelers=1):
    """Resolve one active supplier mapping and its total for the party, with the dated eligibility rules of browsing."""
    row = conn.execute(
        f"""SELECT o.normalized_json, o.supplier, d.total_payable_amount, d.pricing_unit
            FROM prism_offers o
            JOIN prism_experience_groups e ON e.experience_group_id = o.canonical_id
            JOIN prism_supplier_experience_mappings m ON m.offer_id = o.offer_id
                AND m.experience_group_id = e.experience_group_id AND m.variant_id IS o.variant_id
            {_LATEST_SIGHTSEEING_QUOTE}
            WHERE o.offer_id = ? AND o.active = 1 AND e.active_status = 'active'
                AND e.destination = ? AND m.mapping_status != 'rejected'
                AND {_QUOTE_CURRENT} AND {_QUOTE_AVAILABLE} AND d.available_spots >= ?""",
        (day, offer_id, destination, *_quote_params(conn), travelers),
    ).fetchone()
    if row is None:
        return None
    units = travelers if row["pricing_unit"] == "per_person" else 1
    return json.loads(row["normalized_json"])["name"], row["supplier"], row["total_payable_amount"] * units


def previous_sightseeing_booking(conn, request_id):
    return conn.execute("SELECT * FROM prism_sightseeing_bookings WHERE request_id = ?", (request_id,)).fetchone()


def insert_sightseeing_booking(conn, request, quote):
    from app.lib.ref import generate_reference

    for _ in range(10):
        reference = "SG-" + generate_reference()
        result = conn.execute(
            """INSERT INTO prism_sightseeing_bookings
               (reference, request_id, offer_id, source, destination, date, name, supplier, price_inr, confirmed_at, travelers)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(reference) DO NOTHING""",
            (reference, request.request_id, request.offer_id, request.source, request.destination,
             request.date, *quote, _now(), request.travelers),
        )
        if result.rowcount:
            return previous_sightseeing_booking(conn, request.request_id)
    raise RuntimeError("Could not allocate a sightseeing booking reference.")


def get_sightseeing_booking(reference):
    ensure_schema()
    with connect() as conn:
        return conn.execute("SELECT * FROM prism_sightseeing_bookings WHERE reference = ?", (reference,)).fetchone()


def known_sightseeing_words(destination, words):
    """The words of a request that name a listed attraction in this destination, for Clara."""
    ensure_schema()
    with connect() as conn:
        name, where, params = _directory_scope(conn, "e", destination)
        return _search_index(conn, "experience", name, " AND ".join(where), params).known(words)


def sightseeing_rows(*, destination, date, limit, offset, closest=False, max_price_inr=None, sort=None, **filters):
    """Page attractions and hydrate only matching listings, all in the same read snapshot."""
    lead = "lowest, " if sort == "price" else ""
    _ensure_sightseeing_facts()
    with connect() as conn:
        conn.execute("BEGIN")
        name, where, params = _directory_scope(conn, "e", destination)
        scope = " AND ".join(where)
        # Two indexed boundary seeks per mapping, regardless of calendar length or quote versions.
        span = {} if closest else conn.execute(
            f"""SELECT MIN((SELECT MIN(applicable_date) FROM prism_experience_quotes
                            WHERE supplier_experience_mapping_id = m.mapping_id)) AS start,
                       MAX((SELECT MAX(applicable_date) FROM prism_experience_quotes
                            WHERE supplier_experience_mapping_id = m.mapping_id)) AS end
                FROM prism_experience_groups e
                CROSS JOIN prism_supplier_experience_mappings m ON m.experience_group_id = e.experience_group_id
                JOIN prism_offers o ON o.offer_id = m.offer_id AND o.active = 1
                WHERE {scope} AND m.mapping_status != 'rejected'""", params,
        ).fetchone()
        source, source_params, rank, score = _sightseeing_source(conn, name, where, params, closest=closest, **filters)
        if date:
            # Pick the newest version before checking eligibility. Never revive an old price after a blackout.
            quote = _LATEST_SIGHTSEEING_QUOTE
            source_params.append(date)
            where.extend([_QUOTE_CURRENT, _QUOTE_AVAILABLE])
            params.extend(_quote_params(conn, max_price_inr))
            pricing = "d.total_payable_amount AS price_inr, d.pricing_unit, d.available_spots, d.source_type"
        else:
            quote = ""
            where.extend(["o.available = 1", "o.currency = ?", "o.total_price BETWEEN 0 AND ?"])
            params.extend([CURRENCY, max_price_inr or MAX_SAFE_INTEGER])
            pricing = """o.total_price AS price_inr, NULL AS pricing_unit, NULL AS available_spots,
                         o.data_mode AS source_type"""

        shortlist = ""
        if closest:
            shortlist = "ORDER BY misses, priority, quality DESC, price_inr, e.experience_group_id, o.offer_id LIMIT ?"
            params.append(limit)
        rows = conn.execute(
            f"""WITH matches AS MATERIALIZED (
                    SELECT e.experience_group_id AS id, e.canonical_name AS name, e.quality_rating AS quality,
                           o.offer_id, m.mapping_id, {pricing}, {rank} AS priority, {score} AS misses
                    FROM {source}
                    {quote}
                    WHERE {" AND ".join(where)}
                    {shortlist}
                ), groups_found AS (
                    SELECT id, name, quality, priority, COUNT(*) AS listings, MIN(price_inr) AS lowest FROM matches GROUP BY id
                ), page AS (
                    SELECT id, lowest FROM groups_found ORDER BY {lead}priority, quality DESC, name, id LIMIT ? OFFSET ?
                ), totals AS (
                    SELECT COUNT(*) AS total, COALESCE(SUM(listings), 0) AS matching_offers FROM groups_found
                ), details AS (
                    SELECT h.*, p.lowest, e.experience_category AS category, o.dataset_profile, o.variant_id, o.supplier, o.normalized_json,
                           COALESCE(h.pricing_unit, (
                               SELECT CASE WHEN MIN(pricing_unit) = MAX(pricing_unit) THEN MIN(pricing_unit) END
                               FROM prism_experience_quotes
                               WHERE supplier_experience_mapping_id = h.mapping_id
                                 AND total_payable_amount = h.price_inr AND currency = o.currency
                           )) AS unit,
                           f.free_cancellation, f.guided, f.transfer_included, f.meal_included, f.languages_json,
                           f.meals_json, f.duration_minutes, f.guide_mode, f.access_tier, f.group_mode
                    FROM matches h JOIN page p ON p.id = h.id
                    JOIN prism_experience_groups e ON e.experience_group_id = h.id
                    JOIN prism_offers o ON o.offer_id = h.offer_id
                    JOIN prism_experience_static_facts f ON f.offer_id = h.offer_id
                )
                SELECT * FROM totals LEFT JOIN details ON TRUE
                ORDER BY misses, {lead}priority, quality DESC, name, id, price_inr, offer_id""",
            (*source_params, *params, limit, offset),
        ).fetchall()
    return dict(span), rows[0]["total"], rows[0]["matching_offers"], rows if rows[0]["id"] else []


def experience_filter_facets(destination: str | None = None) -> dict:
    """How many attractions each listing filter would keep, counted from stored facts with no supplier call."""
    freshness = _ensure_sightseeing_facts(report=True)
    scope, params = ("WHERE lower(destination) = ?", [destination.strip().lower()]) if destination else ("", [])
    with connect() as conn:
        row = conn.execute(
            f"""SELECT COUNT(DISTINCT experience_group_id) AS attractions, COUNT(*) AS listings,
                       COUNT(DISTINCT CASE WHEN free_cancellation = 1 THEN experience_group_id END) AS free_cancellation,
                       COUNT(DISTINCT CASE WHEN transfer_included = 1 THEN experience_group_id END) AS transfer,
                       COUNT(DISTINCT CASE WHEN guided = 1 THEN experience_group_id END) AS guided,
                       COUNT(DISTINCT CASE WHEN meal_included = 1 THEN experience_group_id END) AS meal
                FROM prism_experience_static_facts {scope}""",
            params,
        ).fetchone()
        languages = conn.execute(
            f"""SELECT spoken.value AS language, COUNT(DISTINCT f.experience_group_id) AS attractions
                FROM prism_experience_static_facts f, json_each(f.languages_json) spoken
                {scope.replace("destination", "f.destination")} GROUP BY spoken.value ORDER BY attractions DESC, language""",
            params,
        ).fetchall()
        categories = conn.execute(
            f"""SELECT DISTINCT e.experience_category FROM prism_experience_groups e
                JOIN prism_experience_static_facts f USING (experience_group_id)
                WHERE e.active_status = 'active' AND e.experience_category IS NOT NULL
                {"AND lower(f.destination) = ?" if destination else ""}
                ORDER BY e.experience_category""",
            params,
        ).fetchall()
    countries = sorted(heritage.catalogue()[1]) if destination == heritage.DESTINATION else []
    return {"destination": destination, "countries": countries, **dict(row), "languages": [dict(r) for r in languages],
            "categories": [r[0] for r in categories], "freshness": freshness}


def query_paginated_experiences(
    *,
    destination: str | None = None,
    q: str | None = None,
    interest: str | None = None,
    category: str | None = None,
    limit: int = 20,
    offset: int = 0,
    ids_only: bool = False,
    free_cancellation: bool | None = None,
    transfer: bool | None = None,
    guided: bool | None = None,
    language: str | None = None,
    meal: bool | None = None,
    max_duration_minutes: int | None = None,
) -> dict:
    ensure_schema()
    where = []
    params: list = []
    fact_clauses, fact_values = _static_fact_clauses(free_cancellation, transfer, guided, language, meal, max_duration_minutes)
    if fact_clauses:
        refresh_experience_static_facts()
    with connect() as conn:
        conn.execute("BEGIN")  # Read revision, index inputs, total and page in one WAL snapshot.
        if fact_clauses:
            where.append("EXISTS (SELECT 1 FROM prism_experience_static_facts f "
                         "WHERE f.experience_group_id = e.experience_group_id AND " + " AND ".join(fact_clauses) + ")")
            params.extend(fact_values)
        if interest:
            where.append("EXISTS (SELECT 1 FROM json_each(e.interest_tags_json) tag WHERE lower(tag.value) = ?)")
            params.append(interest.strip().lower())
        if category:
            where.append("e.experience_category = ?")
            params.append(category)
        total, ids = _directory_page(conn, "experience", destination, q, where, params, limit, offset)
        if ids_only or not ids:
            return {"total": total, "limit": limit, "offset": offset, "items": [{"experience_group_id": i} for i in ids]}
        rows = conn.execute(
            f"""SELECT e.experience_group_id, e.destination, e.canonical_name, e.experience_category,
                       e.lat, e.lng, e.quality_rating, e.physical_intensity, e.indoor_outdoor_type,
                       e.weather_sensitivity, e.interest_tags_json,
                       (SELECT COUNT(*) FROM prism_experience_variants v
                        WHERE v.experience_group_id = e.experience_group_id AND v.active_status = 'active') AS variant_count,
                       (SELECT COUNT(*) FROM prism_offers o
                        WHERE o.kind = 'experience' AND o.canonical_id = e.experience_group_id AND o.active = 1) AS offer_count,
                       (SELECT MIN(o.total_price) FROM prism_offers o
                        WHERE o.kind = 'experience' AND o.canonical_id = e.experience_group_id AND o.active = 1
                          AND o.available = 1 AND o.total_price IS NOT NULL) AS min_price_inr
                FROM json_each(?) page CROSS JOIN prism_experience_groups e ON e.experience_group_id = page.value
                ORDER BY page.key""",
            (json.dumps(ids),),
        ).fetchall()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [
            {**dict(r), "interests": json.loads(r["interest_tags_json"] or "[]")}
            for r in rows
        ],
    }


# ------------------------------------------------------------------ Supplier Trust Radar (Section 17)

def compute_supplier_trust(
    *,
    destination: str | None = None,
    persist_snapshots: bool = False,
) -> list[dict]:
    """Compute evidence-based supplier reliability using Empirical Bayes shrinkage.

    Small-sample suppliers are shrunk toward a conservative neutral prior (0.72, prior weight k=50)
    so a supplier with 2 successful events never outranks one with thousands of observations.
    All synthetic operational history is explicitly labeled is_synthetic=True.
    """
    ensure_schema()
    prior_score = 0.72
    prior_weight = 50.0
    now = _now()

    with connect(immediate=persist_snapshots) as conn:
        dest_id = None
        if destination:
            drow = conn.execute(
                "SELECT destination_id FROM prism_destinations WHERE lower(name) = lower(?) OR lower(slug) = lower(?)",
                (destination, destination),
            ).fetchone()
            dest_id = drow["destination_id"] if drow else None

        suppliers = conn.execute(
            "SELECT supplier_id, supplier_code, name, adapter_name, data_source_type FROM prism_suppliers WHERE active = 1 ORDER BY name"
        ).fetchall()

        # Playbook §15: Single batched GROUP BY query instead of N+1 per-supplier loop!
        if dest_id:
            all_ev_rows = conn.execute(
                """SELECT supplier_id, event_type, COUNT(*) AS cnt, AVG(latency_ms) AS avg_lat,
                          MIN(occurred_at) AS min_ts, MAX(occurred_at) AS max_ts,
                          MAX(is_synthetic) AS any_synth
                   FROM prism_supplier_operational_events
                   WHERE destination_id = ?
                   GROUP BY supplier_id, event_type""",
                (dest_id,),
            ).fetchall()
        else:
            all_ev_rows = conn.execute(
                """SELECT supplier_id, event_type, COUNT(*) AS cnt, AVG(latency_ms) AS avg_lat,
                          MIN(occurred_at) AS min_ts, MAX(occurred_at) AS max_ts,
                          MAX(is_synthetic) AS any_synth
                   FROM prism_supplier_operational_events
                   GROUP BY supplier_id, event_type"""
            ).fetchall()
        ev_by_supplier: dict[str, list] = defaultdict(list)
        for row in all_ev_rows:
            ev_by_supplier[row["supplier_id"]].append(row)

        # Playbook §15.2: Also fold live quote revalidation outcomes into Trust Radar in a single query
        # (scoped to destination_id when filtering by destination!).
        reval_by_supplier: dict[str, dict[str, int]] = defaultdict(dict)
        if dest_id:
            reval_rows = conn.execute(
                """SELECT r.supplier_id, r.outcome_class, COUNT(*) AS cnt
                   FROM prism_quote_revalidation_events r
                   JOIN prism_offers o ON o.offer_id = r.offer_id
                   WHERE o.destination_id = ?
                   GROUP BY r.supplier_id, r.outcome_class""",
                (dest_id,),
            ).fetchall()
        else:
            reval_rows = conn.execute(
                """SELECT supplier_id, outcome_class, COUNT(*) AS cnt
                   FROM prism_quote_revalidation_events
                   GROUP BY supplier_id, outcome_class"""
            ).fetchall()
        for rrow in reval_rows:
            reval_by_supplier[rrow["supplier_id"]][rrow["outcome_class"]] = rrow["cnt"]

        results: list[dict] = []
        for sup in suppliers:
            sid = sup["supplier_id"]
            ev_rows = ev_by_supplier.get(sid, [])
            counts = {r["event_type"]: r["cnt"] for r in ev_rows}
            reval_counts = reval_by_supplier.get(sid, {})
            if reval_counts:
                counts["quote_returned"] = counts.get("quote_returned", 0) + reval_counts.get("confirmed_unchanged", 0)
                counts["price_changed_revalidation"] = (
                    counts.get("price_changed_revalidation", 0)
                    + reval_counts.get("price_increased", 0)
                    + reval_counts.get("price_decreased", 0)
                )
                counts["availability_changed"] = (
                    counts.get("availability_changed", 0)
                    + reval_counts.get("unavailable", 0)
                    + reval_counts.get("expired", 0)
                )
                counts["cancellation_policy_discrepancy"] = (
                    counts.get("cancellation_policy_discrepancy", 0)
                    + reval_counts.get("policy_changed", 0)
                )
            total_obs = sum(counts.values())
            is_synth = any(r["any_synth"] == 1 for r in ev_rows) or sup["data_source_type"] != "authorized_live"
            win_start = min((r["min_ts"] for r in ev_rows if r["min_ts"]), default=now)
            win_end = max((r["max_ts"] for r in ev_rows if r["max_ts"]), default=now)

            # Component rates (None when relevant event types were never observed).
            quote_den = counts.get("quote_returned", 0) + counts.get("price_changed_revalidation", 0)
            quote_acc = round(counts.get("quote_returned", 0) / quote_den, 4) if quote_den else None

            avail_den = counts.get("quote_returned", 0) + counts.get("availability_changed", 0)
            avail_acc = round(1.0 - (counts.get("availability_changed", 0) / avail_den), 4) if avail_den else None

            search_den = (
                counts.get("search_succeeded", 0)
                + counts.get("search_failed", 0)
                + counts.get("timeout", 0)
                + counts.get("malformed_response", 0)
            )
            err_rate = round(
                (counts.get("search_failed", 0) + counts.get("malformed_response", 0)) / search_den, 4
            ) if search_den else None
            timeout_rate = round(counts.get("timeout", 0) / search_den, 4) if search_den else None

            conf_den = counts.get("booking_confirmation_succeeded", 0) + counts.get("booking_confirmation_failed", 0)
            conf_rate = round(counts.get("booking_confirmation_succeeded", 0) / conf_den, 4) if conf_den else None

            pol_den = counts.get("quote_returned", 0) + counts.get("cancellation_policy_discrepancy", 0)
            pol_disc = round(counts.get("cancellation_policy_discrepancy", 0) / pol_den, 4) if pol_den else None

            # Weighted observed score across observed components only.
            weighted_parts: list[tuple[float, float]] = []
            if quote_acc is not None:
                weighted_parts.append((0.28, quote_acc))
            if avail_acc is not None:
                weighted_parts.append((0.22, avail_acc))
            if err_rate is not None:
                weighted_parts.append((0.18, 1.0 - err_rate))
            if timeout_rate is not None:
                weighted_parts.append((0.12, 1.0 - timeout_rate))
            if conf_rate is not None:
                weighted_parts.append((0.12, conf_rate))
            if pol_disc is not None:
                weighted_parts.append((0.08, 1.0 - pol_disc))

            if weighted_parts and total_obs > 0:
                wsum = sum(w for w, _ in weighted_parts)
                raw_score = sum(w * v for w, v in weighted_parts) / wsum
                trust_score = round((total_obs * raw_score + prior_weight * prior_score) / (total_obs + prior_weight), 4)
                trust_lower_bound = _wilson_lower_bound(raw_score, total_obs)
                confidence = round(total_obs / (total_obs + prior_weight), 4)
            else:
                trust_score = prior_score
                trust_lower_bound = 0.0
                confidence = 0.0

            error_attribution = {
                "timeouts": counts.get("timeout", 0),
                "search_failures": counts.get("search_failed", 0),
                "malformed_responses": counts.get("malformed_response", 0),
                "price_drifts": counts.get("price_changed_revalidation", 0),
                "availability_mismatches": counts.get("availability_changed", 0),
                "policy_discrepancies": counts.get("cancellation_policy_discrepancy", 0),
                "booking_failures": counts.get("booking_confirmation_failed", 0),
                "revalidation_checks": sum(reval_counts.values()),
            }
            anomaly_flags: list[dict[str, str]] = []
            if total_obs == 0:
                anomaly_flags.append({
                    "code": "ZERO_OBSERVATIONS_PRIOR_ONLY",
                    "severity": "info",
                    "label": "No recorded events — conservative prior (0.72) only; never assigned 100%",
                })
            elif total_obs < 50:
                anomaly_flags.append({
                    "code": "LOW_SAMPLE_PRIOR_WEIGHTED",
                    "severity": "info",
                    "label": f"Low sample ({total_obs} obs) — shrunk toward conservative prior",
                })
            if timeout_rate is not None and timeout_rate >= 0.08:
                anomaly_flags.append({
                    "code": "ELEVATED_TIMEOUT_RATE",
                    "severity": "warning",
                    "label": f"Timeout rate {round(timeout_rate * 100, 1)}% exceeds 8% threshold",
                })
            if quote_acc is not None and (1.0 - quote_acc) >= 0.12:
                anomaly_flags.append({
                    "code": "FREQUENT_PRICE_DRIFT",
                    "severity": "warning",
                    "label": f"Quote price drift {round((1.0 - quote_acc) * 100, 1)}% exceeds 12% threshold",
                })
            if avail_acc is not None and (1.0 - avail_acc) >= 0.10:
                anomaly_flags.append({
                    "code": "AVAILABILITY_MISMATCH_ALERT",
                    "severity": "warning",
                    "label": f"Availability mismatch {round((1.0 - avail_acc) * 100, 1)}% exceeds 10% threshold",
                })
            if pol_disc is not None and pol_disc >= 0.05:
                anomaly_flags.append({
                    "code": "POLICY_DISCREPANCY_ALERT",
                    "severity": "warning",
                    "label": f"Cancellation policy discrepancy {round(pol_disc * 100, 1)}% exceeds 5% threshold",
                })

            entry = {
                "supplier_id": sid,
                "supplier_code": sup["supplier_code"],
                "supplier_name": sup["name"],
                "destination": destination,
                "observation_count": total_obs,
                "quote_accuracy": quote_acc,
                "availability_accuracy": avail_acc,
                "error_rate": err_rate,
                "timeout_rate": timeout_rate,
                "confirmation_success_rate": conf_rate,
                "policy_discrepancy_rate": pol_disc,
                "trust_score": trust_score,
                "trust_lower_bound": trust_lower_bound,
                "confidence": confidence,
                "revalidation_events": sum(reval_counts.values()),
                "error_attribution": error_attribution,
                "anomaly_flags": anomaly_flags,
                "data_source_label": "Simulated reliability history" if is_synth else "Measured live history",
                "sample_warning": (
                    "Zero observations — cautious neutral prior applied (AC-15.01)."
                    if total_obs == 0
                    else "Low observation count — score shrunk toward conservative prior."
                    if total_obs < 50
                    else None
                ),
                "algorithm_version": "trust-radar-bayesian-v1",
                "is_synthetic": is_synth,
                "window_start": win_start,
                "window_end": win_end,
            }
            results.append(entry)

            if persist_snapshots and total_obs > 0:
                conn.execute(
                    """INSERT INTO prism_supplier_reliability_snapshots
                       (supplier_id, destination_id, window_start, window_end, observation_count,
                        quote_accuracy, availability_accuracy, error_rate, timeout_rate,
                        confirmation_success_rate, policy_discrepancy_rate, trust_score,
                        confidence, algorithm_version, is_synthetic, computed_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'trust-radar-bayesian-v1', ?, ?)""",
                    (
                        sid, dest_id, win_start, win_end, total_obs,
                        quote_acc, avail_acc, err_rate, timeout_rate,
                        conf_rate, pol_disc, trust_score, confidence,
                        int(is_synth), now,
                    ),
                )

    results.sort(key=lambda item: (-item["trust_score"], -item["observation_count"], item["supplier_name"]))
    return results


def get_supplier_trust_events(
    supplier_id: str,
    *,
    destination: str | None = None,
    event_type: str | None = None,
    limit: int = 40,
) -> dict:
    """Inspect non-PII operational events & retry deduplication for a single supplier (FR-15.03, AC-15.03)."""
    ensure_schema()
    safe_limit = max(1, min(100, int(limit)))
    with connect() as conn:
        sup = conn.execute(
            "SELECT supplier_id, supplier_code, name, adapter_name, data_source_type FROM prism_suppliers WHERE supplier_id = ?",
            (supplier_id,),
        ).fetchone()
        if sup is None:
            raise LookupError(f"Supplier '{supplier_id}' not found.")

        dest_id = None
        if destination:
            drow = conn.execute(
                "SELECT destination_id FROM prism_destinations WHERE lower(name) = lower(?) OR lower(slug) = lower(?)",
                (destination, destination),
            ).fetchone()
            dest_id = drow["destination_id"] if drow else None

        where = ["e.supplier_id = ?"]
        params: list = [supplier_id]
        if dest_id:
            where.append("e.destination_id = ?")
            params.append(dest_id)
        if event_type:
            where.append("e.event_type = ?")
            params.append(event_type)
        where_sql = " AND ".join(where)

        raw_rows = conn.execute(
            f"""SELECT e.id, e.event_type, e.offer_id, e.latency_ms, e.price_delta_inr,
                       e.status_code, e.details_json, e.is_synthetic, e.occurred_at,
                       d.name AS destination_name
                FROM prism_supplier_operational_events e
                LEFT JOIN prism_destinations d ON d.destination_id = e.destination_id
                WHERE {where_sql}
                ORDER BY e.occurred_at DESC, e.id DESC
                LIMIT ?""",
            (*params, safe_limit * 2),
        ).fetchall()

        # AC-15.03: Deduplicate repeated retries sharing (offer_id, event_type, status_code, occurred_at)
        seen_keys: set[tuple] = set()
        deduped_events: list[dict] = []
        duplicate_retries = 0
        type_counts: dict[str, int] = defaultdict(int)
        for r in raw_rows:
            dedup_key = (r["offer_id"], r["event_type"], r["status_code"], r["occurred_at"])
            if dedup_key in seen_keys:
                duplicate_retries += 1
                continue
            seen_keys.add(dedup_key)
            type_counts[r["event_type"]] += 1
            if len(deduped_events) < safe_limit:
                try:
                    parsed_details = json.loads(r["details_json"]) if r["details_json"] else {}
                except Exception:
                    parsed_details = {"raw": str(r["details_json"])}
                deduped_events.append({
                    "id": r["id"],
                    "event_type": r["event_type"],
                    "offer_id": r["offer_id"],
                    "destination": r["destination_name"],
                    "latency_ms": r["latency_ms"],
                    "price_delta_inr": r["price_delta_inr"],
                    "status_code": r["status_code"],
                    "details": parsed_details,
                    "is_synthetic": bool(r["is_synthetic"]),
                    "occurred_at": r["occurred_at"],
                })

        reval_rows = conn.execute(
            """SELECT r.id, r.offer_id, r.outcome_class, r.original_price_inr, r.updated_price_inr,
                      r.availability_result, r.policy_changed, r.is_synthetic, r.revalidated_at
               FROM prism_quote_revalidation_events r
               WHERE r.supplier_id = ?
               ORDER BY r.revalidated_at DESC, r.id DESC
               LIMIT 20""",
            (supplier_id,),
        ).fetchall()

    is_synth = sup["data_source_type"] != "authorized_live"
    return {
        "supplier_id": sup["supplier_id"],
        "supplier_name": sup["name"],
        "supplier_code": sup["supplier_code"],
        "destination": destination,
        "is_synthetic": is_synth,
        "data_source_label": "Simulated reliability history" if is_synth else "Measured live history",
        "raw_event_count": len(raw_rows),
        "deduplicated_event_count": len(seen_keys),
        "duplicate_retry_count": duplicate_retries,
        "event_type_counts": dict(sorted(type_counts.items())),
        "events": deduped_events,
        "revalidation_events": [dict(r) for r in reval_rows],
        "no_pii_stored": True,
    }


# ------------------------------------------------------------------ Travel DNA profiles (Section 12)

class TravelerProfileNotFound(LookupError):
    """Raised when a requested Travel DNA profile_id does not exist."""


_SOFT_DNA_FIELDS = (
    "walking_tolerance",
    "crowd_tolerance",
    "convenience_priority",
    "budget_flexibility",
    "comfort_preference",
    "cancellation_importance",
)


def _serialize_traveler_profile(row, weights_rows) -> dict:
    raw_access = json.loads(row["accessibility_requirements_json"] or "{}")
    dna_meta = raw_access.get("_dna_meta") if isinstance(raw_access, dict) else None
    dna_meta = dna_meta if isinstance(dna_meta, dict) else {}
    clean_access = {k: v for k, v in raw_access.items() if k != "_dna_meta"} if isinstance(raw_access, dict) else {}
    raw_hard = json.loads(row["hard_constraints_json"] or "{}")
    raw_hard = raw_hard if isinstance(raw_hard, dict) else {}
    # Normalize hard constraints cleanly (preserve legacy keys while exposing canonical Travel DNA hard keys).
    hard_constraints = {
        "require_refundable": bool(raw_hard.get("require_refundable") or raw_hard.get("refundable_only")),
        "wheelchair_accessible_only": bool(
            raw_hard.get("wheelchair_accessible_only")
            or raw_hard.get("wheelchair_accessible")
            or clean_access.get("wheelchair_accessible")
        ),
        "max_walking_distance_m": raw_hard.get("max_walking_distance_m"),
        "max_daily_travel_minutes": raw_hard.get("max_daily_travel_minutes"),
    }

    unset = set(dna_meta.get("unset_fields") or [])
    is_synth = bool(row["is_synthetic"])
    default_prov = "preset" if is_synth else "explicit"
    stored_prov = dna_meta.get("provenance") if isinstance(dna_meta.get("provenance"), dict) else {}

    def _soft_val(field: str, fallback: float | None) -> float | None:
        if field in unset:
            return None
        return fallback

    walking_val = _soft_val("walking_tolerance", row["walking_tolerance"])
    crowd_val = _soft_val("crowd_tolerance", row["crowd_tolerance"])
    comfort_val = _soft_val("comfort_preference", row["comfort_preference"])
    budget_flex_val = _soft_val("budget_flexibility", row["flexibility_preference"])
    conv_raw = dna_meta.get("convenience_priority", row["comfort_preference"] if is_synth else None)
    conv_val = _soft_val("convenience_priority", conv_raw)
    cancel_raw = dna_meta.get("cancellation_importance", row["flexibility_preference"] if is_synth else None)
    cancel_val = _soft_val("cancellation_importance", cancel_raw)

    soft_values = {
        "walking_tolerance": walking_val,
        "crowd_tolerance": crowd_val,
        "convenience_priority": conv_val,
        "budget_flexibility": budget_flex_val,
        "comfort_preference": comfort_val,
        "cancellation_importance": cancel_val,
    }
    provenance: dict[str, str] = {}
    for field, val in soft_values.items():
        if val is None:
            provenance[field] = "neutral_default"
        else:
            p = stored_prov.get(field)
            provenance[field] = p if p in ("explicit", "preset", "inferred") else default_prov

    interest_weights: dict[str, float] = {}
    explicit_interest_overrides: dict[str, bool] = {}
    for w in weights_rows:
        cat = w["interest_category"]
        interest_weights[cat] = w["weight"]
        is_exp = bool(w["explicit_override"])
        explicit_interest_overrides[cat] = is_exp
        provenance[f"interest:{cat}"] = "explicit" if (is_exp and not is_synth) else ("preset" if is_synth else "inferred")

    travel_dna_payload = {
        "profile_id": row["profile_id"],
        "profile_version": row["profile_version"],
        **soft_values,
        "interest_weights": interest_weights,
        "hard_constraints": hard_constraints,
        "provenance": provenance,
        "session_only": row["retention_policy"] == "session_only",
    }

    return {
        "profile_id": row["profile_id"],
        "profile_name": row["profile_name"],
        "archetype": row["archetype"],
        "preferred_currency": row["preferred_currency"],
        "budget_min_inr": row["budget_min_inr"],
        "budget_max_inr": row["budget_max_inr"],
        "travel_pace": row["travel_pace"],
        "flexibility_preference": row["flexibility_preference"],
        "comfort_preference": comfort_val,
        "walking_tolerance": walking_val,
        "crowd_tolerance": crowd_val,
        "convenience_priority": conv_val,
        "budget_flexibility": budget_flex_val,
        "cancellation_importance": cancel_val,
        "accessibility_requirements": clean_access,
        "hard_constraints": hard_constraints,
        "interest_weights": interest_weights,
        "explicit_interest_overrides": explicit_interest_overrides,
        "provenance": provenance,
        "travel_dna": travel_dna_payload,
        "profile_version": row["profile_version"],
        "is_synthetic": is_synth,
        "learning_consent": bool(row["learning_consent"]),
        "retention_policy": row["retention_policy"],
        "updated_at": row["updated_at"],
    }


def list_traveler_profiles(*, limit: int = 100) -> list[dict]:
    ensure_schema()
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM prism_traveler_profiles ORDER BY is_synthetic ASC, updated_at DESC, profile_id ASC LIMIT ?",
            (limit,),
        ).fetchall()
        weights_rows = conn.execute(
            "SELECT profile_id, interest_category, weight, explicit_override FROM prism_traveler_interest_weights"
        ).fetchall()
    w_by_prof: dict[str, list] = defaultdict(list)
    for w in weights_rows:
        w_by_prof[w["profile_id"]].append(w)
    return [_serialize_traveler_profile(r, w_by_prof.get(r["profile_id"], ())) for r in rows]


def get_traveler_profile(profile_id: str) -> dict:
    ensure_schema()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM prism_traveler_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        if row is None:
            raise TravelerProfileNotFound(f"Unknown traveler profile '{profile_id}'.")
        weights_rows = conn.execute(
            "SELECT profile_id, interest_category, weight, explicit_override "
            "FROM prism_traveler_interest_weights WHERE profile_id = ?",
            (profile_id,),
        ).fetchall()
    return _serialize_traveler_profile(row, weights_rows)


def create_traveler_profile(payload: dict) -> dict:
    """Persist a user-created Travel DNA profile atomically without affecting synthetic archetypes."""
    ensure_schema()
    now = _now()
    profile_id = f"prof-custom-{uuid.uuid4().hex[:8]}"
    hard = payload.get("hard_constraints") or {}
    iw = payload.get("interest_weights") or {}
    prov_in = dict(payload.get("provenance") or {})

    soft_map = {k: payload.get(k) for k in _SOFT_DNA_FIELDS}
    unset_fields = sorted(k for k, v in soft_map.items() if v is None)
    provenance = {}
    for k, v in soft_map.items():
        if v is None:
            provenance[k] = "neutral_default"
        else:
            p = prov_in.get(k)
            provenance[k] = p if p in ("explicit", "preset", "inferred") else "explicit"

    access_json = canonical_json({
        "wheelchair_accessible": bool(hard.get("wheelchair_accessible_only")),
        "_dna_meta": {
            "convenience_priority": soft_map["convenience_priority"],
            "cancellation_importance": soft_map["cancellation_importance"],
            "unset_fields": unset_fields,
            "provenance": provenance,
        },
    })
    hard_json = canonical_json({
        "require_refundable": bool(hard.get("require_refundable")),
        "wheelchair_accessible_only": bool(hard.get("wheelchair_accessible_only")),
        "max_walking_distance_m": hard.get("max_walking_distance_m"),
        "max_daily_travel_minutes": hard.get("max_daily_travel_minutes"),
    })
    learning_consent = 1 if payload.get("learning_consent") else 0
    retention_policy = payload.get("retention_policy") or "profile_retained"

    with connect(immediate=True) as conn:
        conn.execute(
            """INSERT INTO prism_traveler_profiles
               (profile_id, profile_owner_id, profile_name, archetype, preferred_currency,
                budget_min_inr, budget_max_inr, travel_pace, flexibility_preference,
                comfort_preference, walking_tolerance, crowd_tolerance,
                adventure_preference, cultural_interest, relaxation_preference, food_interest,
                accessibility_requirements_json, hard_constraints_json, profile_version,
                is_synthetic, learning_consent, consent_updated_at, retention_policy,
                created_at, updated_at)
               VALUES (?, NULL, ?, ?, 'INR', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?, ?)""",
            (
                profile_id,
                payload["profile_name"],
                payload.get("archetype") or "custom",
                int(payload.get("budget_min_inr", 15000)),
                int(payload.get("budget_max_inr", 65000)),
                payload.get("travel_pace") or "balanced",
                0.5 if soft_map["budget_flexibility"] is None else float(soft_map["budget_flexibility"]),
                0.5 if soft_map["comfort_preference"] is None else float(soft_map["comfort_preference"]),
                0.5 if soft_map["walking_tolerance"] is None else float(soft_map["walking_tolerance"]),
                0.5 if soft_map["crowd_tolerance"] is None else float(soft_map["crowd_tolerance"]),
                float(iw.get("adventure", 0.5)),
                float(iw.get("culture", 0.5)),
                float(iw.get("relaxation", 0.5)),
                float(iw.get("food", 0.5)),
                access_json,
                hard_json,
                learning_consent,
                now if learning_consent else None,
                retention_policy,
                now,
                now,
            ),
        )
        for cat, weight in sorted(iw.items()):
            conn.execute(
                """INSERT INTO prism_traveler_interest_weights
                   (profile_id, interest_category, weight, explicit_override, updated_at)
                   VALUES (?, ?, ?, 1, ?)""",
                (profile_id, cat, float(weight), now),
            )
        _audit(conn, "traveler_profile", profile_id, "created", None, {"profile_name": payload["profile_name"]}, now)
    return get_traveler_profile(profile_id)


def update_traveler_profile(profile_id: str, patch: dict) -> dict:
    """Atomically patch explicit Travel DNA overrides and bump profile_version."""
    ensure_schema()
    now = _now()
    with connect(immediate=True) as conn:
        row = conn.execute(
            "SELECT * FROM prism_traveler_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        if row is None:
            raise TravelerProfileNotFound(f"Unknown traveler profile '{profile_id}'.")
        w_rows = conn.execute(
            "SELECT profile_id, interest_category, weight, explicit_override "
            "FROM prism_traveler_interest_weights WHERE profile_id = ?",
            (profile_id,),
        ).fetchall()
        current = _serialize_traveler_profile(row, w_rows)

        new_name = patch["profile_name"] if patch.get("profile_name") is not None else current["profile_name"]
        new_pace = patch["travel_pace"] if patch.get("travel_pace") is not None else current["travel_pace"]
        new_bmin = int(patch["budget_min_inr"]) if patch.get("budget_min_inr") is not None else current["budget_min_inr"]
        new_bmax = int(patch["budget_max_inr"]) if patch.get("budget_max_inr") is not None else current["budget_max_inr"]
        if new_bmax < new_bmin:
            raise ValueError("budget_max_inr must be greater than or equal to budget_min_inr.")

        soft_map = {
            k: (patch[k] if k in patch else current[k])
            for k in _SOFT_DNA_FIELDS
        }
        unset_fields = sorted(k for k, v in soft_map.items() if v is None)
        prov_in = patch.get("provenance") or {}
        provenance = dict(current["provenance"])
        for k, v in soft_map.items():
            if v is None:
                provenance[k] = "neutral_default"
            elif k in patch:
                p = prov_in.get(k)
                provenance[k] = p if p in ("explicit", "preset", "inferred") else "explicit"

        hard = dict(current["hard_constraints"])
        if patch.get("hard_constraints") is not None:
            hc_in = patch["hard_constraints"]
            hard = {
                "require_refundable": bool(hc_in.get("require_refundable")),
                "wheelchair_accessible_only": bool(hc_in.get("wheelchair_accessible_only")),
                "max_walking_distance_m": hc_in.get("max_walking_distance_m"),
                "max_daily_travel_minutes": hc_in.get("max_daily_travel_minutes"),
            }

        access_json = canonical_json({
            **current["accessibility_requirements"],
            "wheelchair_accessible": bool(hard["wheelchair_accessible_only"]),
            "_dna_meta": {
                "convenience_priority": soft_map["convenience_priority"],
                "cancellation_importance": soft_map["cancellation_importance"],
                "unset_fields": unset_fields,
                "provenance": {k: provenance[k] for k in _SOFT_DNA_FIELDS},
            },
        })
        hard_json = canonical_json(hard)
        next_iw = patch["interest_weights"] if patch.get("interest_weights") is not None else current["interest_weights"]
        next_retention = patch.get("retention_policy") or current["retention_policy"]
        next_consent = int(bool(patch["learning_consent"])) if patch.get("learning_consent") is not None else int(current["learning_consent"])
        consent_ts = now if patch.get("learning_consent") is not None else row["consent_updated_at"]

        conn.execute(
            """UPDATE prism_traveler_profiles
               SET profile_name = ?, budget_min_inr = ?, budget_max_inr = ?, travel_pace = ?,
                   flexibility_preference = ?, comfort_preference = ?,
                   walking_tolerance = ?, crowd_tolerance = ?,
                   adventure_preference = ?, cultural_interest = ?,
                   relaxation_preference = ?, food_interest = ?,
                   accessibility_requirements_json = ?, hard_constraints_json = ?,
                   profile_version = profile_version + 1,
                   learning_consent = ?, consent_updated_at = ?, retention_policy = ?,
                   updated_at = ?
               WHERE profile_id = ?""",
            (
                new_name,
                new_bmin,
                new_bmax,
                new_pace,
                0.5 if soft_map["budget_flexibility"] is None else float(soft_map["budget_flexibility"]),
                0.5 if soft_map["comfort_preference"] is None else float(soft_map["comfort_preference"]),
                0.5 if soft_map["walking_tolerance"] is None else float(soft_map["walking_tolerance"]),
                0.5 if soft_map["crowd_tolerance"] is None else float(soft_map["crowd_tolerance"]),
                float(next_iw.get("adventure", row["adventure_preference"])),
                float(next_iw.get("culture", row["cultural_interest"])),
                float(next_iw.get("relaxation", row["relaxation_preference"])),
                float(next_iw.get("food", row["food_interest"])),
                access_json,
                hard_json,
                next_consent,
                consent_ts,
                next_retention,
                now,
                profile_id,
            ),
        )
        if patch.get("interest_weights") is not None:
            conn.execute("DELETE FROM prism_traveler_interest_weights WHERE profile_id = ?", (profile_id,))
            for cat, weight in sorted(next_iw.items()):
                conn.execute(
                    """INSERT INTO prism_traveler_interest_weights
                       (profile_id, interest_category, weight, explicit_override, updated_at)
                       VALUES (?, ?, ?, 1, ?)""",
                    (profile_id, cat, float(weight), now),
                )
        _audit(conn, "traveler_profile", profile_id, "updated", {"version": row["profile_version"]}, {"version": row["profile_version"] + 1}, now)
    return get_traveler_profile(profile_id)


def reset_traveler_profile(
    profile_id: str,
    *,
    fields: list[str] | None = None,
    clear_hard_constraints: bool = True,
    clear_interest_weights: bool = True,
) -> dict:
    """Clear inferred/preset/explicit Travel DNA overrides back to transparent neutral defaults (AC-12.03)."""
    ensure_schema()
    now = _now()
    with connect(immediate=True) as conn:
        row = conn.execute(
            "SELECT * FROM prism_traveler_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        if row is None:
            raise TravelerProfileNotFound(f"Unknown traveler profile '{profile_id}'.")
        w_rows = conn.execute(
            "SELECT profile_id, interest_category, weight, explicit_override "
            "FROM prism_traveler_interest_weights WHERE profile_id = ?",
            (profile_id,),
        ).fetchall()
        current = _serialize_traveler_profile(row, w_rows)

        reset_set = set(_SOFT_DNA_FIELDS) if not fields else (set(fields) & set(_SOFT_DNA_FIELDS))
        soft_map = {k: (None if k in reset_set else current[k]) for k in _SOFT_DNA_FIELDS}
        unset_fields = sorted(k for k, v in soft_map.items() if v is None)
        provenance = {
            k: ("neutral_default" if soft_map[k] is None else current["provenance"].get(k, "explicit"))
            for k in _SOFT_DNA_FIELDS
        }

        if clear_hard_constraints:
            hard = {
                "require_refundable": False,
                "wheelchair_accessible_only": False,
                "max_walking_distance_m": None,
                "max_daily_travel_minutes": None,
            }
        else:
            hard = dict(current["hard_constraints"])

        access_json = canonical_json({
            **current["accessibility_requirements"],
            "wheelchair_accessible": bool(hard["wheelchair_accessible_only"]),
            "_dna_meta": {
                "convenience_priority": soft_map["convenience_priority"],
                "cancellation_importance": soft_map["cancellation_importance"],
                "unset_fields": unset_fields,
                "provenance": provenance,
            },
        })
        conn.execute(
            """UPDATE prism_traveler_profiles
               SET flexibility_preference = ?, comfort_preference = ?,
                   walking_tolerance = ?, crowd_tolerance = ?,
                   accessibility_requirements_json = ?, hard_constraints_json = ?,
                   profile_version = profile_version + 1,
                   updated_at = ?
               WHERE profile_id = ?""",
            (
                0.5 if soft_map["budget_flexibility"] is None else float(soft_map["budget_flexibility"]),
                0.5 if soft_map["comfort_preference"] is None else float(soft_map["comfort_preference"]),
                0.5 if soft_map["walking_tolerance"] is None else float(soft_map["walking_tolerance"]),
                0.5 if soft_map["crowd_tolerance"] is None else float(soft_map["crowd_tolerance"]),
                access_json,
                canonical_json(hard),
                now,
                profile_id,
            ),
        )
        if clear_interest_weights:
            conn.execute("DELETE FROM prism_traveler_interest_weights WHERE profile_id = ?", (profile_id,))
        _audit(conn, "traveler_profile", profile_id, "reset_overrides", {"version": row["profile_version"]}, {"version": row["profile_version"] + 1}, now)
    return get_traveler_profile(profile_id)


# ------------------------------------------------------------------ Feature #25: Consent-Based Preference Learning

def update_learning_consent(
    profile_id: str,
    *,
    learning_consent: bool,
    retention_policy: str | None = None,
    purge_learned_on_opt_out: bool = True,
) -> dict:
    """Update opt-in learning consent & retention policy; opt-out halts collection and purges learned data (AC-25.01)."""
    from app.prism.preference_learning import ALLOWED_RETENTION_POLICIES

    ensure_schema()
    now = _now()
    with connect(immediate=True) as conn:
        row = conn.execute(
            "SELECT * FROM prism_traveler_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        if row is None:
            raise TravelerProfileNotFound(f"Unknown traveler profile '{profile_id}'.")

        next_consent = int(bool(learning_consent))
        if retention_policy is not None:
            if retention_policy not in ALLOWED_RETENTION_POLICIES:
                raise ValueError(f"Unsupported retention_policy '{retention_policy}'.")
            next_retention = retention_policy
        else:
            next_retention = "profile_retained" if learning_consent else "session_only"

        purged_signals = 0
        if (not learning_consent and purge_learned_on_opt_out) or next_retention == "delete_requested":
            cur = conn.execute(
                "DELETE FROM prism_preference_feedback WHERE profile_id = ?",
                (profile_id,),
            )
            purged_signals = cur.rowcount
            # Remove any non-explicit (inferred) interest weights while preserving explicit overrides (AC-25.02)
            conn.execute(
                "DELETE FROM prism_traveler_interest_weights WHERE profile_id = ? AND explicit_override = 0",
                (profile_id,),
            )

        conn.execute(
            """UPDATE prism_traveler_profiles
               SET learning_consent = ?, consent_updated_at = ?, retention_policy = ?,
                   profile_version = profile_version + 1, updated_at = ?
               WHERE profile_id = ?""",
            (next_consent, now, next_retention, now, profile_id),
        )
        _audit(
            conn,
            "traveler_profile",
            profile_id,
            "consent_updated",
            {"learning_consent": bool(row["learning_consent"]), "retention_policy": row["retention_policy"]},
            {"learning_consent": bool(next_consent), "retention_policy": next_retention, "purged_signals": purged_signals},
            now,
        )
    profile = get_traveler_profile(profile_id)
    return {
        "profile": profile,
        "purged_signals": purged_signals,
        "suggestions": get_preference_learning_suggestions(profile_id),
    }


def record_preference_feedback(
    profile_id: str,
    *,
    signal_type: str,
    target_entity_type: str | None = None,
    target_entity_id: str | None = None,
    payload: dict | None = None,
) -> dict:
    """Record explicit preference feedback ONLY when learning_consent is enabled (AC-25.01)."""
    from app.prism.preference_learning import ALLOWED_SIGNAL_TYPES

    if signal_type not in ALLOWED_SIGNAL_TYPES:
        raise ValueError(f"Unsupported signal_type '{signal_type}'.")
    ensure_schema()
    now = _now()
    # Strip any sensitive keys defensively (FR-25.03 — no PII or sensitive personal attributes).
    safe_keys = {
        "interests", "interest", "objective", "pace",
        "walking_tolerance", "crowd_tolerance", "convenience_priority",
        "budget_flexibility", "comfort_preference", "cancellation_importance",
        "note",
    }
    clean_payload = {k: v for k, v in (payload or {}).items() if k in safe_keys}

    with connect(immediate=True) as conn:
        row = conn.execute(
            "SELECT profile_id, learning_consent, retention_policy FROM prism_traveler_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        if row is None:
            raise TravelerProfileNotFound(f"Unknown traveler profile '{profile_id}'.")
        if not bool(row["learning_consent"]) or row["retention_policy"] == "delete_requested":
            return {
                "recorded": False,
                "reason": "learning_consent_disabled",
                "profile_id": profile_id,
                "signal_type": signal_type,
                "suggestions": get_preference_learning_suggestions(profile_id),
            }
        cur = conn.execute(
            """INSERT INTO prism_preference_feedback
               (profile_id, signal_type, target_entity_type, target_entity_id, payload_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                profile_id,
                signal_type,
                target_entity_type,
                target_entity_id,
                canonical_json(clean_payload),
                now,
            ),
        )
        feedback_id = cur.lastrowid

    return {
        "recorded": True,
        "feedback_id": feedback_id,
        "profile_id": profile_id,
        "signal_type": signal_type,
        "suggestions": get_preference_learning_suggestions(profile_id),
    }


def get_preference_learning_suggestions(profile_id: str) -> dict:
    """Compute transparent, bounded soft preference suggestions honoring consent & explicit overrides."""
    from app.prism.preference_learning import compute_learned_suggestions

    ensure_schema()
    profile = get_traveler_profile(profile_id)
    with connect() as conn:
        rows = conn.execute(
            """SELECT id, signal_type, target_entity_type, target_entity_id, payload_json, created_at
               FROM prism_preference_feedback
               WHERE profile_id = ?
               ORDER BY created_at DESC, id DESC
               LIMIT 250""",
            (profile_id,),
        ).fetchall()
    events = [
        {
            "id": r["id"],
            "signal_type": r["signal_type"],
            "target_entity_type": r["target_entity_type"],
            "target_entity_id": r["target_entity_id"],
            "payload": json.loads(r["payload_json"] or "{}"),
            "created_at": r["created_at"],
        }
        for r in rows
    ]
    return compute_learned_suggestions(profile, events)


# ------------------------------------------------------------------ Match Review Queue (Section 11)

def list_match_review_queue(*, status: str | None = "pending", limit: int = 50) -> list[dict]:
    ensure_schema()
    with connect() as conn:
        if status:
            rows = conn.execute(
                """SELECT q.*, c.left_record_id, c.right_record_id, c.generation_method,
                          e.name_similarity, e.address_similarity, e.geo_distance_m,
                          e.conflicting_evidence_json, e.evidence_details_json, e.decision_score
                   FROM prism_match_review_queue q
                   JOIN prism_match_candidates c ON c.candidate_id = q.candidate_id
                   LEFT JOIN prism_match_evidence e ON e.candidate_id = q.candidate_id
                   WHERE q.status = ?
                   ORDER BY CASE q.priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, q.created_at DESC
                   LIMIT ?""",
                (status, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT q.*, c.left_record_id, c.right_record_id, c.generation_method,
                          e.name_similarity, e.address_similarity, e.geo_distance_m,
                          e.conflicting_evidence_json, e.evidence_details_json, e.decision_score
                   FROM prism_match_review_queue q
                   JOIN prism_match_candidates c ON c.candidate_id = q.candidate_id
                   LEFT JOIN prism_match_evidence e ON e.candidate_id = q.candidate_id
                   ORDER BY q.created_at DESC
                   LIMIT ?""",
                (limit,),
            ).fetchall()
    return [
        {
            "review_id": r["review_id"],
            "candidate_id": r["candidate_id"],
            "entity_type": r["entity_type"],
            "left_record_id": r["left_record_id"],
            "right_record_id": r["right_record_id"],
            "priority": r["priority"],
            "review_reason": r["review_reason"],
            "status": r["status"],
            "name_similarity": r["name_similarity"],
            "address_similarity": r["address_similarity"],
            "geo_distance_m": r["geo_distance_m"],
            "decision_score": r["decision_score"],
            "conflicting_evidence": json.loads(r["conflicting_evidence_json"] or "[]"),
            "evidence": json.loads(r["evidence_details_json"] or "[]"),
            "created_at": r["created_at"],
            "resolved_at": r["resolved_at"],
        }
        for r in rows
    ]


def resolve_match_review(review_id: str, action: str, notes: str | None = None, actor: str = "operator") -> dict:
    """Delegate match-review resolution to the single authoritative transactional operator service."""
    from app.services.prism_operator import resolve_review

    return resolve_review(
        review_id,
        action=action,
        reason=notes or f"Resolved as {action}",
        expected_revision=None,
        actor=actor,
    )


# ------------------------------------------------------------------ Knowledge Graph View query (Section 19)

def query_knowledge_graph(
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    relationship_type: str | None = None,
    limit: int = 100,
) -> dict:
    """Query materialized indexed Knowledge Graph edges via prism_knowledge_graph service (Wave 3 O6)."""
    from app.services.prism_knowledge_graph import query_edges

    return query_edges(
        entity_type=entity_type,
        entity_id=entity_id,
        relationship_type=relationship_type,
        limit=limit,
    )


# ------------------------------------------------------------------ Explicit Quote Revalidation & Revert (Sections 15 & 17)

def _parse_iso_utc(ts: str | None, *, date_only_end_of_day: bool = False) -> datetime | None:
    """Parse ISO-8601 timestamp or YYYY-MM-DD date string to timezone-aware UTC datetime."""
    if not isinstance(ts, str) or not ts.strip():
        return None
    raw = ts.strip()
    try:
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
            raw = f"{raw}T23:59:59+00:00" if date_only_end_of_day else f"{raw}T00:00:00+00:00"
        elif raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _is_quote_expired(expires_at: str | None, ref_ts: str) -> bool:
    """Check whether a quote's expires_at timestamp is strictly earlier than the active reference clock (AC-22.01)."""
    if not expires_at:
        return False
    exp_dt = _parse_iso_utc(expires_at, date_only_end_of_day=True)
    ref_dt = _parse_iso_utc(ref_ts, date_only_end_of_day=False)
    if exp_dt is not None and ref_dt is not None:
        return exp_dt < ref_dt
    return str(expires_at) < str(ref_ts)


def _missing_required_amenities(conn, prefs: dict, hotel_id: str) -> list[str]:
    required = prefs.get("required_amenities")
    if not required:
        return []
    # Resolve the current mapping, since a property may have been split or relinked since saving.
    row = conn.execute(
        "SELECT canonical_id FROM prism_offers WHERE offer_id = ? AND kind = 'hotel' AND active = 1",
        (hotel_id,),
    ).fetchone()
    if not row:
        return list(required)
    cid = row["canonical_id"]
    return sorted(set(required).difference(verified_property_amenities(conn, [cid]).get(cid, ())))


def revalidate_itinerary_quotes(itinerary_id: str, *, reference_time: str | None = None) -> dict:
    """Explicitly revalidate every pinned offer in a saved itinerary without mutating historical snapshots.

    Enforces Feature #22 (FR-22.01..03, AC-22.01..03):
    - Checks quote expiration (`expires_at` & `availability_status == 'expired'`) so expired quotes
      never pass as confirmed_unchanged.
    - Enforces exact occupancy (`rooms_needed` for hotels, `adults` for experiences) and stay bounds.
    - Deduplicates multi-version dated quotes per stay/activity date via `ORDER BY quote_version DESC, id DESC`.
    - Computes exact integer-INR stay/line-total deltas (zero nightly rounding drift) and returns `None`
      current prices/deltas when an offer is unavailable or expired.
    - Uses batched `json_each(?)` SQL queries (zero N+1 loops).
    """
    ensure_schema()
    now = _now()
    with connect(immediate=True) as conn:
        row = conn.execute("SELECT * FROM prism_itineraries WHERE itinerary_id = ?", (itinerary_id,)).fetchone()
        if row is None:
            raise ItineraryNotFound(f"Unknown PRISM itinerary '{itinerary_id}'.")
        view = _itinerary_view(conn, row)
        quoted_versions = view["quoted_offer_versions"]
        snapshot = view["plan"]
        prefs = view.get("preferences") or {}
        missing_amenities = _missing_required_amenities(conn, prefs, snapshot["hotel"]["id"])
        ref_ts = reference_time or _get_meta(conn, "reference_clock") or "2027-04-01T00:00:00Z"

        adults = max(1, int(prefs.get("adults") or 2))
        snap_offers = {snapshot["hotel"]["id"]: snapshot["hotel"]}
        for e in snapshot.get("experiences") or []:
            snap_offers[e["id"]] = e

        # Fallback scheduled_date lookup from snapshot["schedule"] in case older snapshots omitted it on experiences[]
        sched_date_by_oid: dict[str, str] = {}
        for day_obj in snapshot.get("schedule") or []:
            day_date = day_obj.get("date")
            for ev in day_obj.get("events") or []:
                oid_ev = ev.get("offer_id")
                ev_dt = ev.get("scheduled_date") or day_date
                if oid_ev and ev_dt:
                    sched_date_by_oid[oid_ev] = str(ev_dt)

        stay_dates: list[str] = []
        if prefs.get("start_date") and prefs.get("days"):
            from datetime import date as _date, timedelta as _td
            try:
                _start = _date.fromisoformat(str(prefs["start_date"]))
                _nights = max(1, int(prefs["days"]) - 1)
                stay_dates = [(_start + _td(days=i)).isoformat() for i in range(_nights)]
            except ValueError:
                stay_dates = []
        nights = len(stay_dates) if stay_dates else max(1, int(prefs.get("days") or 2) - 1)

        all_oids = sorted(quoted_versions.keys())
        live_by_oid: dict[str, Any] = {}
        if all_oids:
            for lrow in conn.execute(
                """SELECT offer_id, kind, supplier_id, current_version, total_price, available, active, normalized_json
                   FROM prism_offers
                   WHERE offer_id IN (SELECT value FROM json_each(?))""",
                (json.dumps(all_oids),),
            ).fetchall():
                live_by_oid[lrow["offer_id"]] = lrow

        hotel_oids = [oid for oid in all_oids if (live_by_oid.get(oid) and live_by_oid[oid]["kind"] == "hotel")]
        exp_oids = [oid for oid in all_oids if (live_by_oid.get(oid) and live_by_oid[oid]["kind"] == "experience")]

        # Batch-load hotel rate plans and latest deduplicated dated quotes per (rate_plan_id, stay_date)
        rp_by_oid: dict[str, Any] = {}
        latest_hotel_quotes: dict[str, dict[str, Any]] = defaultdict(dict)
        dated_rps: set[str] = set()
        if hotel_oids:
            for rprow in conn.execute(
                """SELECT offer_id, rate_plan_id, minimum_stay, maximum_stay, active_status
                   FROM prism_hotel_rate_plans
                   WHERE offer_id IN (SELECT value FROM json_each(?))
                   ORDER BY CASE WHEN active_status = 'active' THEN 0 ELSE 1 END, rate_plan_id""",
                (json.dumps(hotel_oids),),
            ).fetchall():
                rp_by_oid.setdefault(rprow["offer_id"], rprow)
            rp_ids = [r["rate_plan_id"] for r in rp_by_oid.values()]
            if rp_ids:
                if stay_dates:
                    for qrow in conn.execute(
                        """SELECT rate_plan_id, stay_date, total_payable_amount, availability_status,
                                  available_inventory, quoted_at, expires_at, quote_version
                           FROM prism_hotel_rate_quotes
                           WHERE rate_plan_id IN (SELECT value FROM json_each(?))
                             AND stay_date IN (SELECT value FROM json_each(?))
                           ORDER BY quote_version DESC, id DESC""",
                        (json.dumps(rp_ids), json.dumps(stay_dates)),
                    ).fetchall():
                        latest_hotel_quotes[qrow["rate_plan_id"]].setdefault(qrow["stay_date"], qrow)
                dated_rps.update(latest_hotel_quotes.keys())
                missing_rps = [rid for rid in rp_ids if rid not in dated_rps]
                if missing_rps:
                    for any_r in conn.execute(
                        """SELECT DISTINCT rate_plan_id
                           FROM prism_hotel_rate_quotes
                           WHERE rate_plan_id IN (SELECT value FROM json_each(?))""",
                        (json.dumps(missing_rps),),
                    ).fetchall():
                        dated_rps.add(any_r["rate_plan_id"])

        # Batch-load experience mappings and latest deduplicated dated quotes per (mapping_id, applicable_date)
        sem_by_oid: dict[str, str] = {}
        latest_exp_quotes: dict[str, dict[str, Any]] = defaultdict(dict)
        dated_sems: set[str] = set()
        if exp_oids:
            for srow in conn.execute(
                """SELECT offer_id, mapping_id
                   FROM prism_supplier_experience_mappings
                   WHERE offer_id IN (SELECT value FROM json_each(?))""",
                (json.dumps(exp_oids),),
            ).fetchall():
                sem_by_oid[srow["offer_id"]] = srow["mapping_id"]
            sem_ids = list(sem_by_oid.values())
            needed_exp_dates = sorted({
                dt
                for oid in exp_oids
                if (dt := (snap_offers.get(oid) or {}).get("scheduled_date") or sched_date_by_oid.get(oid))
            })
            if sem_ids:
                if needed_exp_dates:
                    for eqrow in conn.execute(
                        """SELECT supplier_experience_mapping_id, applicable_date, pricing_unit,
                                  total_payable_amount, availability_status, available_spots,
                                  quoted_at, expires_at, quote_version
                           FROM prism_experience_quotes
                           WHERE supplier_experience_mapping_id IN (SELECT value FROM json_each(?))
                             AND applicable_date IN (SELECT value FROM json_each(?))
                           ORDER BY quote_version DESC, id DESC""",
                        (json.dumps(sem_ids), json.dumps(needed_exp_dates)),
                    ).fetchall():
                        latest_exp_quotes[eqrow["supplier_experience_mapping_id"]].setdefault(
                            eqrow["applicable_date"], eqrow
                        )
                dated_sems.update(latest_exp_quotes.keys())
                missing_sems = [sid for sid in sem_ids if sid not in dated_sems]
                if missing_sems:
                    for any_s in conn.execute(
                        """SELECT DISTINCT supplier_experience_mapping_id
                           FROM prism_experience_quotes
                           WHERE supplier_experience_mapping_id IN (SELECT value FROM json_each(?))""",
                        (json.dumps(missing_sems),),
                    ).fetchall():
                        dated_sems.add(any_s["supplier_experience_mapping_id"])

        items: list[dict] = []
        event_rows: list[tuple] = []
        any_discrepancy = False
        has_unavailable_or_expired = False
        live_line_totals: list[int] = []

        for oid in all_oids:
            qver = quoted_versions[oid]
            live = live_by_oid.get(oid)
            snap_o = snap_offers.get(oid) or {}
            kind = live["kind"] if live else ("hotel" if oid == snapshot["hotel"]["id"] else "experience")
            orig_cancel = snap_o.get("cancellation")
            orig_refundable = snap_o.get("refundable")

            orig_unit: int | None = None
            orig_stay_per_room: int | None = None
            orig_line_total: int | None = None
            curr_unit: int | None = None
            curr_stay_per_room: int | None = None
            curr_line_total: int | None = None
            rooms_needed: int | None = None
            pricing_basis = "per_room_night"
            sched_date: str | None = None
            quote_expired = False
            expires_at_val: str | None = None
            reval_qver: int | None = live["current_version"] if live else None
            policy_changed = False
            avail_res = "available"
            outcome = "confirmed_unchanged"

            live_norm = json.loads(live["normalized_json"]) if live is not None else {}

            if kind == "hotel":
                occ_raw = (snap_o.get("room") or {}).get("occupancy") or (live_norm.get("room") or {}).get("occupancy") or 2
                occ = occ_raw if (isinstance(occ_raw, int) and not isinstance(occ_raw, bool) and occ_raw > 0) else 2
                rooms_needed = (adults + occ - 1) // occ
                orig_unit = snap_o.get("total_price")
                if snap_o.get("stay_total_per_room") is not None:
                    orig_stay_per_room = int(snap_o["stay_total_per_room"])
                    pricing_basis = "full_stay"
                elif orig_unit is not None:
                    orig_stay_per_room = int(orig_unit) * nights
                orig_line_total = (orig_stay_per_room * rooms_needed) if orig_stay_per_room is not None else None
            else:
                sched_date = snap_o.get("scheduled_date") or sched_date_by_oid.get(oid)
                orig_unit = (
                    snap_o.get("scheduled_unit_price")
                    if snap_o.get("scheduled_unit_price") is not None
                    else snap_o.get("total_price")
                )
                snap_punit = snap_o.get("pricing_unit") or "per_person"
                pricing_basis = snap_punit
                orig_mult = 1 if snap_punit == "per_group" else adults
                if snap_o.get("scheduled_total_price") is not None:
                    orig_line_total = int(snap_o["scheduled_total_price"])
                elif orig_unit is not None:
                    orig_line_total = int(orig_unit) * orig_mult

            if live is None or live["active"] == 0 or live["available"] == 0:
                outcome = "unavailable"
                avail_res = "sold_out"
                any_discrepancy = True
                has_unavailable_or_expired = True
            elif kind == "hotel" and missing_amenities:
                outcome = "unavailable"
                avail_res = "restricted"
                any_discrepancy = True
                has_unavailable_or_expired = True
            else:
                policy_changed = (
                    live_norm.get("cancellation") != orig_cancel
                    or (orig_refundable is not None and live_norm.get("refundable") != orig_refundable)
                )

                if kind == "hotel":
                    rp = rp_by_oid.get(oid)
                    use_dated = bool(rp is not None and stay_dates and (rp["rate_plan_id"] in dated_rps or snap_o.get("dated_nights")))
                    if use_dated and rp is not None:
                        pricing_basis = "full_stay"
                        if rp["active_status"] != "active":
                            outcome = "unavailable"
                            avail_res = "sold_out"
                        elif not (rp["minimum_stay"] <= nights <= rp["maximum_stay"]):
                            outcome = "unavailable"
                            avail_res = "restricted"
                        else:
                            per_night = latest_hotel_quotes.get(rp["rate_plan_id"], {})
                            any_expired = False
                            any_missing = False
                            any_sold_out = False
                            any_restricted = False
                            any_unknown = False
                            sum_stay = 0
                            exp_list: list[str] = []
                            qvers: list[int] = []

                            for dt in stay_dates:
                                q = per_night.get(dt)
                                if q is None:
                                    any_missing = True
                                    continue
                                qvers.append(int(q["quote_version"]))
                                if q["expires_at"]:
                                    exp_list.append(q["expires_at"])
                                if q["availability_status"] == "expired" or _is_quote_expired(q["expires_at"], ref_ts):
                                    any_expired = True
                                elif q["availability_status"] == "closed_to_arrival":
                                    any_restricted = True
                                elif q["availability_status"] == "unknown" or q["total_payable_amount"] is None:
                                    any_unknown = True
                                elif q["availability_status"] not in ("available", "limited") or (q["available_inventory"] or 0) < (rooms_needed or 1):
                                    any_sold_out = True
                                else:
                                    sum_stay += int(q["total_payable_amount"])

                            if qvers:
                                reval_qver = max(reval_qver or 1, max(qvers))
                            if exp_list:
                                expires_at_val = min(exp_list)

                            if any_expired:
                                quote_expired = True
                                outcome = "expired"
                                avail_res = "unknown"
                            elif any_sold_out or any_missing:
                                outcome = "unavailable"
                                avail_res = "sold_out"
                            elif any_restricted:
                                outcome = "unavailable"
                                avail_res = "restricted"
                            elif any_unknown:
                                outcome = "unavailable"
                                avail_res = "unknown"
                            else:
                                curr_stay_per_room = sum_stay
                                curr_line_total = curr_stay_per_room * (rooms_needed or 1)
                                if orig_stay_per_room is not None and curr_stay_per_room == orig_stay_per_room:
                                    curr_unit = orig_unit
                                else:
                                    curr_unit = round(curr_stay_per_room / nights)
                                if orig_line_total is not None and curr_line_total != orig_line_total:
                                    outcome = "price_increased" if curr_line_total > orig_line_total else "price_decreased"
                                elif policy_changed:
                                    outcome = "policy_changed"
                                else:
                                    outcome = "confirmed_unchanged"
                    else:
                        # Undated fixture hotel offer: still check static validity window!
                        static_exp = live_norm.get("expires_at") or live_norm.get("valid_until")
                        expires_at_val = static_exp
                        if _is_quote_expired(static_exp, ref_ts):
                            quote_expired = True
                            outcome = "expired"
                            avail_res = "unknown"
                        elif live["total_price"] is None:
                            outcome = "unavailable"
                            avail_res = "unknown"
                        else:
                            curr_unit = int(live["total_price"])
                            curr_stay_per_room = curr_unit * nights
                            curr_line_total = curr_stay_per_room * (rooms_needed or 1)
                            if orig_line_total is not None and curr_line_total != orig_line_total:
                                outcome = "price_increased" if curr_line_total > orig_line_total else "price_decreased"
                            elif policy_changed:
                                outcome = "policy_changed"
                            else:
                                outcome = "confirmed_unchanged"
                else:
                    sem_id = sem_by_oid.get(oid)
                    use_dated_exp = bool(sem_id is not None and sched_date and sem_id in dated_sems)
                    if use_dated_exp and sem_id is not None and sched_date is not None:
                        dq = latest_exp_quotes.get(sem_id, {}).get(sched_date)
                        if dq is None:
                            outcome = "unavailable"
                            avail_res = "sold_out"
                        else:
                            reval_qver = max(reval_qver or 1, int(dq["quote_version"]))
                            expires_at_val = dq["expires_at"]
                            if dq["availability_status"] == "expired" or _is_quote_expired(dq["expires_at"], ref_ts):
                                quote_expired = True
                                outcome = "expired"
                                avail_res = "unknown"
                            elif dq["availability_status"] in ("sold_out", "closed") or (dq["available_spots"] or 0) < adults:
                                outcome = "unavailable"
                                avail_res = "sold_out"
                            elif dq["availability_status"] == "unknown" or dq["total_payable_amount"] is None:
                                outcome = "unavailable"
                                avail_res = "unknown"
                            else:
                                curr_unit = int(dq["total_payable_amount"])
                                live_punit = dq["pricing_unit"] or pricing_basis
                                pricing_basis = live_punit
                                curr_mult = 1 if live_punit == "per_group" else adults
                                curr_line_total = curr_unit * curr_mult
                                if orig_line_total is not None and curr_line_total != orig_line_total:
                                    outcome = "price_increased" if curr_line_total > orig_line_total else "price_decreased"
                                elif policy_changed:
                                    outcome = "policy_changed"
                                else:
                                    outcome = "confirmed_unchanged"
                    else:
                        static_exp = live_norm.get("expires_at") or live_norm.get("valid_until")
                        expires_at_val = static_exp
                        if _is_quote_expired(static_exp, ref_ts):
                            quote_expired = True
                            outcome = "expired"
                            avail_res = "unknown"
                        elif live["total_price"] is None:
                            outcome = "unavailable"
                            avail_res = "unknown"
                        else:
                            curr_unit = int(live["total_price"])
                            curr_mult = 1 if pricing_basis == "per_group" else adults
                            curr_line_total = curr_unit * curr_mult
                            if orig_line_total is not None and curr_line_total != orig_line_total:
                                outcome = "price_increased" if curr_line_total > orig_line_total else "price_decreased"
                            elif policy_changed:
                                outcome = "policy_changed"
                            else:
                                outcome = "confirmed_unchanged"

                if outcome != "confirmed_unchanged":
                    any_discrepancy = True
                if outcome in ("unavailable", "expired"):
                    has_unavailable_or_expired = True
                    # Never fabricate prices or bogus deltas on unavailable/expired quotes!
                    curr_unit = None
                    curr_stay_per_room = None
                    curr_line_total = None

            if curr_line_total is not None:
                live_line_totals.append(curr_line_total)

            line_delta = (
                curr_line_total - orig_line_total
                if (curr_line_total is not None and orig_line_total is not None)
                else None
            )
            stay_delta = (
                curr_stay_per_room - orig_stay_per_room
                if (curr_stay_per_room is not None and orig_stay_per_room is not None)
                else None
            )

            sup_id = live["supplier_id"] if live and live["supplier_id"] else None
            if sup_id:
                event_rows.append((
                    sup_id, oid, qver, reval_qver,
                    orig_line_total if orig_line_total is not None else orig_unit,
                    curr_line_total,
                    avail_res, int(policy_changed), outcome, now,
                ))

            item: dict[str, Any] = {
                "offer_id": oid,
                "kind": kind,
                "quoted_version": qver,
                "current_version": reval_qver,
                "pricing_basis": pricing_basis,
                "original_unit_price_inr": orig_unit,
                "current_unit_price_inr": curr_unit,
                "original_line_total_inr": orig_line_total,
                "current_line_total_inr": curr_line_total,
                "price_delta_inr": line_delta,
                "availability_result": avail_res,
                "quote_expired": quote_expired,
                "expires_at": expires_at_val,
                "policy_changed": policy_changed,
                "outcome": outcome,
            }
            if kind == "hotel":
                if missing_amenities:
                    item["unverified_required_amenities"] = missing_amenities
                item["rooms_needed"] = rooms_needed
                item["nights"] = nights
                item["original_stay_total_inr"] = orig_stay_per_room
                item["current_stay_total_inr"] = curr_stay_per_room
                item["stay_price_delta_inr"] = stay_delta
            else:
                item["adults"] = adults
                item["scheduled_date"] = sched_date
            items.append(item)

        if event_rows:
            conn.executemany(
                """INSERT INTO prism_quote_revalidation_events
                   (supplier_id, offer_id, original_quote_version, revalidated_quote_version,
                    original_price_inr, updated_price_inr, availability_result, policy_changed,
                    outcome_class, is_synthetic, revalidated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                event_rows,
            )

    transport_total = int((snapshot.get("metrics") or {}).get("transport") or 0)
    revalidated_total: int | None = (
        (sum(live_line_totals) + transport_total)
        if (not has_unavailable_or_expired and len(live_line_totals) == len(all_oids))
        else None
    )
    total_delta: int | None = (
        (revalidated_total - int(view["total_inr"]))
        if (revalidated_total is not None and view.get("total_inr") is not None)
        else None
    )

    return {
        "itinerary_id": itinerary_id,
        "revision": view["revision"],
        "historical_total_inr": view["total_inr"],
        "revalidated_total_inr": revalidated_total,
        "total_price_delta_inr": total_delta,
        "all_confirmed_unchanged": not any_discrepancy,
        "has_unavailable_or_expired": has_unavailable_or_expired,
        "reference_clock": ref_ts,
        "revalidated_at": now,
        "offers": items,
    }


def revert_itinerary(itinerary_id: str, expected_revision: int, target_revision: int) -> dict:
    """Revert a saved PRISM itinerary to an earlier persisted revision as a new atomic revision."""
    ensure_schema()
    now = _now()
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
        target = conn.execute(
            "SELECT * FROM prism_itinerary_revisions WHERE itinerary_id = ? AND revision = ?",
            (itinerary_id, target_revision),
        ).fetchone()
        if target is None:
            raise LookupError(f"Revision {target_revision} does not exist for itinerary '{itinerary_id}'.")

        next_rev = existing["current_revision"] + 1
        prefs_json = target["preferences_snapshot_json"] or existing["preferences_json"]
        conn.execute(
            """UPDATE prism_itineraries
               SET current_revision = ?, preferences_json = ?, selection_json = ?,
                   plan_snapshot_json = ?, total_inr = ?, updated_at = ?
               WHERE itinerary_id = ? AND current_revision = ?""",
            (
                next_rev,
                prefs_json,
                target["selection_json"],
                target["plan_snapshot_json"],
                target["total_inr"],
                now,
                itinerary_id,
                expected_revision,
            ),
        )
        conn.execute(
            """INSERT INTO prism_itinerary_revisions
               (itinerary_id, revision, selection_json, offer_versions_json, plan_snapshot_json,
                total_inr, change_reason, created_at, parent_revision, selected_objective,
                preferences_snapshot_json, budget_inr, estimated_transport_minutes, feasible, version_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reverted')""",
            (
                itinerary_id,
                next_rev,
                target["selection_json"],
                target["offer_versions_json"],
                target["plan_snapshot_json"],
                target["total_inr"],
                f"reverted_to_revision_{target_revision}",
                now,
                expected_revision,
                target["selected_objective"],
                prefs_json,
                target["budget_inr"],
                target["estimated_transport_minutes"],
                target["feasible"],
            ),
        )
        sync_normalized_itinerary_rows(
            conn,
            itinerary_id=itinerary_id,
            revision=next_rev,
            plan_snapshot=json.loads(target["plan_snapshot_json"]),
            offer_versions=json.loads(target["offer_versions_json"]),
            selection=json.loads(target["selection_json"]),
        )
        _audit(
            conn, "itinerary", itinerary_id, "reverted",
            {"revision": expected_revision}, {"revision": next_rev, "reverted_to": target_revision}, now
        )
        updated = conn.execute("SELECT * FROM prism_itineraries WHERE itinerary_id = ?", (itinerary_id,)).fetchone()
        return _itinerary_view(conn, updated)


# ------------------------------------------------------------------ Isolated Matching Evaluation Lab (Section 20)

def run_matching_evaluation(*, dataset_version: str = "full", algorithm_version: str = ALGORITHM_VERSION) -> dict:
    """Execute real operational matchers against isolated prism_eval_match_examples ground truth.

    Ground-truth labels are read ONLY here for scoring and are never exposed to matching logic.
    Reports candidate-generation recall, confirmed-match precision/recall/F1, uncertain decision
    rate, automatic coverage, explicit ambiguous-example accounting, and multiclass experience
    metrics honestly.
    """
    ensure_schema()
    started = time.perf_counter()
    now = _now()

    with connect() as conn:
        examples = conn.execute("SELECT * FROM prism_eval_match_examples ORDER BY example_id").fetchall()
        offer_rows = conn.execute("SELECT offer_id, kind, normalized_json FROM prism_offers").fetchall()
        offers_by_id = {r["offer_id"]: json.loads(r["normalized_json"]) for r in offer_rows}
        hotel_offers = [offers_by_id[r["offer_id"]] for r in offer_rows if r["kind"] == "hotel"]
        exp_offers = [offers_by_id[r["offer_id"]] for r in offer_rows if r["kind"] == "experience"]

    if not examples:
        return {"status": "no_examples", "evaluated": 0}

    hotel_cand_pairs = generate_hotel_candidate_pairs(hotel_offers)
    exp_cand_pairs = generate_experience_candidate_pairs(exp_offers)

    tp = fp = fn = tn = 0
    h_pos = h_cand_hit = e_pos = e_cand_hit = 0
    uncertain_preds = 0
    ambiguous_total = ambiguous_captured = ambiguous_false_merges = 0
    by_type: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0, "tn": 0, "total": 0, "uncertain": 0})
    by_split: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0, "tn": 0, "total": 0})
    exp_classes = ["equivalent", "different_inclusions", "related", "different", "insufficient_evidence"]
    exp_confusion: dict[str, dict[str, int]] = {ec: {pc: 0 for pc in exp_classes} for ec in exp_classes}
    skipped = 0

    for ex in examples:
        left = offers_by_id.get(ex["left_record_id"])
        right = offers_by_id.get(ex["right_record_id"])
        if left is None or right is None:
            skipped += 1
            continue
        etype = ex["entity_type"]
        expected = ex["expected_class"]
        pair_key = tuple(sorted((ex["left_record_id"], ex["right_record_id"])))

        if etype == "hotel":
            ev = evaluate_hotel_pair(left, right)
            pred_cls = ev["classification"]
            if expected == "merge":
                h_pos += 1
                if pair_key in hotel_cand_pairs:
                    h_cand_hit += 1
            if pred_cls == "uncertain":
                uncertain_preds += 1
                by_type[etype]["uncertain"] += 1
            if expected == "ambiguous":
                ambiguous_total += 1
                if pred_cls == "uncertain":
                    ambiguous_captured += 1
                elif pred_cls == "merge":
                    ambiguous_false_merges += 1
                    fp += 1
                    by_type[etype]["fp"] += 1
                continue
            pred_pos = (pred_cls == "merge")
            exp_pos = (expected == "merge")
        elif etype == "room":
            ev = evaluate_room_pair(left, right)
            pred_cls = ev["classification"]
            if pred_cls == "uncertain":
                uncertain_preds += 1
                by_type[etype]["uncertain"] += 1
            if expected == "ambiguous":
                ambiguous_total += 1
                if pred_cls == "uncertain":
                    ambiguous_captured += 1
                elif pred_cls == "equivalent":
                    ambiguous_false_merges += 1
                    fp += 1
                    by_type[etype]["fp"] += 1
                continue
            pred_pos = (pred_cls == "equivalent")
            exp_pos = (expected == "equivalent")
        else:
            ev = evaluate_experience_pair(left, right)
            pred_cls = ev["classification"]
            if pred_cls not in exp_classes:
                pred_cls = "insufficient_evidence"
            if pred_cls == "insufficient_evidence":
                uncertain_preds += 1
                by_type[etype]["uncertain"] += 1
            if expected in ("equivalent", "different_inclusions", "related"):
                e_pos += 1
                if pair_key in exp_cand_pairs:
                    e_cand_hit += 1
            exp_mapped = "insufficient_evidence" if expected == "ambiguous" else expected
            if exp_mapped in exp_classes:
                exp_confusion[exp_mapped][pred_cls] += 1
            if expected == "ambiguous":
                ambiguous_total += 1
                if pred_cls == "insufficient_evidence":
                    ambiguous_captured += 1
                elif pred_cls == "equivalent":
                    ambiguous_false_merges += 1
                continue
            if expected in ("equivalent", "different_inclusions"):
                pred_pos = (pred_cls == expected)
                exp_pos = True
            else:
                pred_pos = (pred_cls in ("equivalent", "different_inclusions"))
                exp_pos = False

        bucket_t = by_type[etype]
        bucket_s = by_split[ex["dataset_split"]]
        bucket_t["total"] += 1
        bucket_s["total"] += 1
        if exp_pos and pred_pos:
            tp += 1
            bucket_t["tp"] += 1
            bucket_s["tp"] += 1
        elif not exp_pos and pred_pos:
            fp += 1
            bucket_t["fp"] += 1
            bucket_s["fp"] += 1
        elif exp_pos and not pred_pos:
            fn += 1
            bucket_t["fn"] += 1
            bucket_s["fn"] += 1
        else:
            tn += 1
            bucket_t["tn"] += 1
            bucket_s["tn"] += 1

    runtime_ms = round((time.perf_counter() - started) * 1000.0, 2)

    def _prf(c_tp: int, c_fp: int, c_fn: int) -> dict[str, float]:
        prec = round(c_tp / (c_tp + c_fp), 4) if (c_tp + c_fp) else 1.0
        rec = round(c_tp / (c_tp + c_fn), 4) if (c_tp + c_fn) else 1.0
        f1 = round(2 * prec * rec / (prec + rec), 4) if (prec + rec) else 0.0
        return {"precision": prec, "recall": rec, "f1": f1}

    overall = _prf(tp, fp, fn)
    total_scored = tp + fp + fn + tn + ambiguous_total
    breakdown_type = {k: {**v, **_prf(v["tp"], v["fp"], v["fn"])} for k, v in sorted(by_type.items())}
    breakdown_split = {k: {**v, **_prf(v["tp"], v["fp"], v["fn"])} for k, v in sorted(by_split.items())}
    exp_per_class = {}
    for cls in exp_classes:
        c_tp = exp_confusion[cls][cls]
        c_fp = sum(exp_confusion[o][cls] for o in exp_classes if o != cls)
        c_fn = sum(exp_confusion[cls][o] for o in exp_classes if o != cls)
        sup = sum(exp_confusion[cls].values())
        if sup > 0 or c_fp > 0:
            exp_per_class[cls] = {"support": sup, "tp": c_tp, "fp": c_fp, "fn": c_fn, **_prf(c_tp, c_fp, c_fn)}
    exp_macro_f1 = round(sum(v["f1"] for v in exp_per_class.values()) / len(exp_per_class), 4) if exp_per_class else 1.0
    eval_run_id = "eval-" + uuid.uuid4().hex[:12]

    extra_metrics = {
        "by_type": breakdown_type,
        "by_split": breakdown_split,
        "skipped": skipped,
        "candidate_generation_recall": {
            "hotel": round(h_cand_hit / h_pos, 4) if h_pos else 1.0,
            "experience": round(e_cand_hit / e_pos, 4) if e_pos else 1.0,
        },
        "uncertain_decision_rate": round(uncertain_preds / total_scored, 4) if total_scored else 0.0,
        "automatic_decision_coverage": round(1.0 - (uncertain_preds / total_scored), 4) if total_scored else 1.0,
        "ambiguous_examples": {
            "total": ambiguous_total,
            "captured_as_uncertain": ambiguous_captured,
            "false_auto_merges": ambiguous_false_merges,
        },
        "experience_multiclass": {
            "macro_f1": exp_macro_f1,
            "per_class": exp_per_class,
        },
    }

    with connect(immediate=True) as conn:
        conn.execute(
            """INSERT INTO prism_eval_runs
               (eval_run_id, dataset_version, algorithm_version, config_json, executed_at,
                runtime_ms, precision_score, recall_score, f1_score, false_positives, false_negatives, metrics_json)
               VALUES (?, ?, ?, '{}', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                eval_run_id,
                dataset_version,
                algorithm_version,
                now,
                runtime_ms,
                overall["precision"],
                overall["recall"],
                overall["f1"],
                fp,
                fn,
                canonical_json(extra_metrics),
            ),
        )
        for metric_name, val in (("precision", overall["precision"]), ("recall", overall["recall"]), ("f1", overall["f1"])):
            conn.execute(
                """INSERT INTO prism_eval_experiment_results
                   (eval_run_id, experiment_type, metric_name, metric_value, unit, notes, recorded_at)
                   VALUES (?, 'matching_quality', ?, ?, 'ratio', 'Synthetic evaluation benchmark (not real-world accuracy)', ?)""",
                (eval_run_id, metric_name, val, now),
            )

    return {
        "eval_run_id": eval_run_id,
        "dataset_version": dataset_version,
        "algorithm_version": algorithm_version,
        "evaluated": tp + fp + fn + tn,
        "total_including_ambiguous": total_scored,
        "skipped": skipped,
        "runtime_ms": runtime_ms,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        **overall,
        **extra_metrics,
        "note": "Evaluated on synthetic labeled examples; synthetic performance does not establish real-world matching accuracy.",
    }


# ------------------------------------------------------------------ Wave 3 B4: Live Discovery & What-If Optimization Telemetry

def record_optimization_telemetry(
    preferences: dict[str, Any],
    result: dict[str, Any],
    *,
    source: str = "discover",
    solve_mode_override: str | None = None,
    runtime_ms: float = 0.0,
) -> dict[str, str] | None:
    """Persist live search & optimization telemetry to `prism_search_requests` and `prism_optimization_runs` (B4, #09/#28)."""
    from datetime import date, timedelta
    import logging

    try:
        ensure_schema()
        now = _now()
        search_id = f"srch-{uuid.uuid4().hex[:14]}"
        run_id = f"opt-{uuid.uuid4().hex[:14]}"
        dest_name = str(preferences.get("destination") or "Bali")
        start_str = str(preferences.get("start_date") or "2027-04-10")
        days = max(1, int(preferences.get("days") or 3))
        try:
            end_str = (date.fromisoformat(start_str) + timedelta(days=days - 1)).isoformat()
        except ValueError:
            end_str = start_str
        adults = max(1, int(preferences.get("adults") or 2))
        budget = max(1, int(preferences.get("budget") or 1))
        dna = preferences.get("travel_dna") if isinstance(preferences.get("travel_dna"), dict) else {}
        profile_id = dna.get("profile_id") if isinstance(dna.get("profile_id"), str) else None
        hard_constraints = dna.get("hard_constraints") if isinstance(dna.get("hard_constraints"), dict) else {}
        if preferences.get("required_amenities"):
            hard_constraints = {**hard_constraints, "required_amenities": preferences["required_amenities"]}
        soft_prefs = {
            k: v
            for k, v in dna.items()
            if k not in {"profile_id", "hard_constraints", "provenance"} and v is not None
        }

        stats = result.get("solver_stats") if isinstance(result.get("solver_stats"), dict) else {}
        reopt = result.get("reoptimization") if isinstance(result.get("reoptimization"), dict) else {}
        raw_mode = solve_mode_override or reopt.get("solve_mode") or stats.get("solve_mode") or "full"
        solve_mode = raw_mode if raw_mode in {"full", "incremental", "fallback_full"} else "full"
        raw_status = str(result.get("status") or "FOUND")
        completion_status = raw_status if raw_status in {"FOUND", "INFEASIBLE", "SEARCH_INCOMPLETE", "TIMEOUT"} else "FOUND"
        raw_scope = str(result.get("optimality_scope") or stats.get("optimality_scope") or "exact")
        optimality_scope = (
            raw_scope
            if raw_scope in {"exact", "restricted_candidate_set", "approximate", "timeout_limited"}
            else "exact"
        )
        candidate_count = max(0, int(stats.get("enumerated") or reopt.get("schedule_calls") or 0))
        if "feasible_count" in result and isinstance(result["feasible_count"], int):
            feasible_count = max(0, result["feasible_count"])
        elif isinstance(result.get("plans"), list):
            feasible_count = len(result["plans"])
        elif isinstance((result.get("scenario") or {}).get("plans"), list):
            feasible_count = len(result["scenario"]["plans"])
        else:
            feasible_count = 0
        pruned_count = max(0, int(result.get("pruned_count") or stats.get("pruned") or 0))
        input_fp = reopt.get("input_fingerprint") or stats.get("input_fingerprint")
        algo_ver = str(result.get("ranking_version") or "prism-rank-v2")

        with connect(immediate=True) as conn:
            drow = conn.execute(
                "SELECT destination_id FROM prism_destinations WHERE lower(name) = lower(?) OR lower(slug) = lower(?) LIMIT 1",
                (dest_name, dest_name),
            ).fetchone()
            dest_id = drow["destination_id"] if drow is not None else None
            valid_profile_id = None
            if profile_id:
                prow = conn.execute(
                    "SELECT profile_id FROM prism_traveler_profiles WHERE profile_id = ?",
                    (profile_id,),
                ).fetchone()
                if prow is not None:
                    valid_profile_id = prow["profile_id"]

            conn.execute(
                """INSERT INTO prism_search_requests
                   (search_id, destination_id, destination_name, travel_start_date, travel_end_date,
                    traveler_count, room_count, budget_inr, currency, profile_id,
                    preferences_snapshot_json, hard_constraints_json, soft_preferences_json,
                    objective_config_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1, ?, 'INR', ?, ?, ?, ?, ?, ?)""",
                (
                    search_id,
                    dest_id,
                    dest_name,
                    start_str,
                    end_str,
                    adults,
                    budget,
                    valid_profile_id,
                    canonical_json(preferences),
                    canonical_json(hard_constraints),
                    canonical_json(soft_prefs),
                    canonical_json({"source": source, "pace": preferences.get("pace")}),
                    now,
                ),
            )
            conn.execute(
                """INSERT INTO prism_optimization_runs
                   (run_id, search_id, algorithm_version, objective_config_json,
                    candidate_count, feasible_count, pruned_count, runtime_ms,
                    completion_status, optimality_scope, solve_mode, input_fingerprint, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    search_id,
                    algo_ver,
                    canonical_json({"source": source, "ranking_mode": result.get("ranking_mode")}),
                    candidate_count,
                    feasible_count,
                    pruned_count,
                    max(0.0, round(float(runtime_ms), 3)),
                    completion_status,
                    optimality_scope,
                    solve_mode,
                    input_fp,
                    now,
                ),
            )
        return {"search_id": search_id, "run_id": run_id, "solve_mode": solve_mode}
    except Exception:
        logging.getLogger(__name__).warning("Failed to record PRISM optimization telemetry", exc_info=True)
        return None


class PrismBookingConflict(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class PrismReservationNotFound(LookupError):
    pass


def _format_prism_reservation_row(row) -> dict:
    snapshot = json.loads(row["snapshot_json"])
    revalidation = json.loads(row["revalidation_json"])
    prefs = snapshot.get("preferences") or {}
    plan = snapshot.get("plan") or {}
    hotel = plan.get("hotel") or {}
    room = hotel.get("room") or {}
    schedule = plan.get("schedule") or []
    start_date = prefs.get("start_date")
    end_date = schedule[-1].get("date") if schedule else None
    nights = max(1, int(prefs.get("days") or 2) - 1)
    adults = int(prefs.get("adults") or 1)
    occupancy = int(room.get("occupancy") or 2)
    rooms = max(1, (adults + occupancy - 1) // max(1, occupancy))

    items: list[dict] = []
    if hotel:
        items.append({
            "item_id": "stay:hotel",
            "type": "hotel",
            "name": hotel.get("canonical_name") or hotel.get("name") or "Hotel stay",
            "room_name": room.get("name"),
            "supplier": hotel.get("supplier"),
            "city": hotel.get("destination") or row["destination"],
            "start": start_date,
            "end": end_date,
            "nights": nights,
            "quantity": rooms,
            "price_inr": (plan.get("metrics") or {}).get("accommodation"),
            "status": "BOOKED",
        })
    for day in schedule:
        for ev in day.get("events") or []:
            exp_offer = next((e for e in (plan.get("experiences") or []) if e.get("id") == ev.get("offer_id")), {})
            items.append({
                "item_id": ev.get("offer_id") or f"exp:{day.get('day')}",
                "type": "attraction",
                "name": ev.get("name") or exp_offer.get("display_name") or exp_offer.get("name") or "Activity",
                "supplier": exp_offer.get("supplier"),
                "city": row["destination"],
                "start": f"{day.get('date')}T{ev.get('start_minute', 0) // 60:02d}:{ev.get('start_minute', 0) % 60:02d}"
                if day.get("date") and isinstance(ev.get("start_minute"), int) else day.get("date"),
                "end": f"{day.get('date')}T{ev.get('end_minute', 0) // 60:02d}:{ev.get('end_minute', 0) % 60:02d}"
                if day.get("date") and isinstance(ev.get("end_minute"), int) else None,
                "quantity": adults,
                "price_inr": ev.get("scheduled_total_price"),
                "status": "BOOKED",
            })

    return {
        "reference": row["reference"],
        "booking_kind": "PRISM_GROUND",
        "itinerary_id": row["itinerary_id"],
        "confirmed_revision": row["confirmed_revision"],
        "destination": row["destination"],
        "status": row["status"],
        "total_inr": row["total_inr"],
        "budget_inr": row["budget_inr"],
        "over_budget_acknowledged": bool(row["over_budget_acknowledged"]),
        "confirmed_at": row["confirmed_at"],
        "traveler": {
            "name": row["traveler_name"] or "Guest",
            "adults": adults,
            "children": 0,
            "child_ages": [],
        },
        "start_date": start_date,
        "end_date": end_date,
        "days": prefs.get("days"),
        "nights": nights,
        "source": "prism",
        "traveler_name": row["traveler_name"],
        "flights_included": False,
        "trip": {
            "trip_id": row["itinerary_id"],
            "country": row["destination"],
            "destination": row["destination"],
            "start_date": start_date,
            "end_date": end_date,
            "total_inr": row["total_inr"],
            "budget_inr": row["budget_inr"],
            "status": "BOOKED",
            "traveler": {
                "name": row["traveler_name"] or "Guest",
                "adults": adults,
                "children": 0,
                "child_ages": [],
            },
            "booking": {"reference": row["reference"]},
            "items": items,
        },
        "revalidation": revalidation,
    }


def confirm_prism_itinerary(
    itinerary_id: str,
    *,
    expected_revision: int,
    acknowledge_over_budget: bool = False,
    accept_price_change: bool = False,
    traveler_name: str | None = None,
) -> dict:
    """Confirm a saved PRISM hotel/activity itinerary after live quote revalidation."""
    from app.lib.ref import generate_reference

    ensure_schema()
    with connect() as conn:
        existing = conn.execute("SELECT * FROM prism_itineraries WHERE itinerary_id = ?", (itinerary_id,)).fetchone()
        if existing is None:
            raise ItineraryNotFound(f"Unknown PRISM itinerary '{itinerary_id}'.")
        already = conn.execute(
            "SELECT * FROM prism_reservations WHERE itinerary_id = ?",
            (itinerary_id,),
        ).fetchone()
        if already is not None:
            return _format_prism_reservation_row(already)
        if existing["current_revision"] != expected_revision:
            raise ItineraryRevisionConflict(itinerary_id, expected_revision, existing["current_revision"])

    reval = revalidate_itinerary_quotes(itinerary_id)
    if reval.get("has_unavailable_or_expired"):
        bad = [o for o in reval.get("offers") or [] if o.get("outcome") in ("sold_out", "expired", "unavailable")]
        missing = next((o["unverified_required_amenities"] for o in bad if o.get("unverified_required_amenities")), [])
        raise PrismBookingConflict(
            "QUOTE_UNAVAILABLE",
            f"Required hotel amenities are no longer verified: {', '.join(missing)}." if missing else
            "One or more offers in this stay are sold out or expired. Refresh your search or swap the affected offer before booking.",
            {"revalidation": reval, "affected_offers": bad},
        )
    price_delta = reval.get("total_price_delta_inr")
    if price_delta is not None and price_delta > 0 and not accept_price_change:
        raise PrismBookingConflict(
            "PRICE_CHANGED",
            f"The live total increased by ₹{price_delta:,} since you saved this plan. Confirm again to accept the updated total.",
            {"revalidation": reval, "price_delta_inr": price_delta},
        )

    now = _now()
    with connect(immediate=True) as conn:
        existing = conn.execute("SELECT * FROM prism_itineraries WHERE itinerary_id = ?", (itinerary_id,)).fetchone()
        if existing is None:
            raise ItineraryNotFound(f"Unknown PRISM itinerary '{itinerary_id}'.")
        already = conn.execute(
            "SELECT * FROM prism_reservations WHERE itinerary_id = ?",
            (itinerary_id,),
        ).fetchone()
        if already is not None:
            return _format_prism_reservation_row(already)
        if existing["current_revision"] != expected_revision:
            raise ItineraryRevisionConflict(itinerary_id, expected_revision, existing["current_revision"])

        prefs = json.loads(existing["preferences_json"])
        plan = json.loads(existing["plan_snapshot_json"])
        # Recheck inside the booking write transaction in case an operator changed the evidence.
        missing = _missing_required_amenities(conn, prefs, plan["hotel"]["id"])
        if missing:
            raise PrismBookingConflict(
                "QUOTE_UNAVAILABLE",
                f"Required hotel amenities are no longer verified: {', '.join(missing)}.",
                {"unverified_required_amenities": missing},
            )
        budget_inr = prefs.get("budget")
        final_total = reval.get("revalidated_total_inr")
        if final_total is None:
            final_total = existing["total_inr"]
        if final_total is None:
            final_total = int((plan.get("metrics") or {}).get("total") or 0)
        final_total = int(final_total)

        if budget_inr is not None and final_total > int(budget_inr) and not acknowledge_over_budget:
            raise PrismBookingConflict(
                "OVER_BUDGET_NOT_ACKNOWLEDGED",
                "This stay exceeds your entered budget. Confirm that you understand the total before booking.",
                {"total_inr": final_total, "budget_inr": int(budget_inr)},
            )

        reference = None
        for _ in range(20):
            cand = generate_reference()
            clash_p = conn.execute("SELECT 1 FROM prism_reservations WHERE reference = ?", (cand,)).fetchone()
            clash_l = conn.execute("SELECT 1 FROM reservations WHERE reference = ?", (cand,)).fetchone()
            if clash_p is None and clash_l is None:
                reference = cand
                break
        if reference is None:
            raise RuntimeError("Could not allocate a unique reservation reference.")

        snapshot_payload = {
            "itinerary_id": itinerary_id,
            "name": existing["name"],
            "revision": existing["current_revision"],
            "preferences": prefs,
            "selection": json.loads(existing["selection_json"]),
            "plan": plan,
        }
        conn.execute(
            """INSERT INTO prism_reservations
               (reference, itinerary_id, confirmed_revision, destination, traveler_name, status,
                total_inr, budget_inr, over_budget_acknowledged, snapshot_json, revalidation_json, confirmed_at)
               VALUES (?, ?, ?, ?, ?, 'BOOKED', ?, ?, ?, ?, ?, ?)""",
            (
                reference,
                itinerary_id,
                existing["current_revision"],
                existing["destination"],
                traveler_name,
                final_total,
                int(budget_inr) if budget_inr is not None else None,
                int(bool(acknowledge_over_budget)),
                canonical_json(snapshot_payload),
                canonical_json(reval),
                now,
            ),
        )
        conn.execute(
            "UPDATE prism_itineraries SET is_demo = 0, updated_at = ? WHERE itinerary_id = ?",
            (now, itinerary_id),
        )
        _audit(
            conn,
            "reservation",
            reference,
            "confirmed",
            None,
            {"itinerary_id": itinerary_id, "revision": existing["current_revision"], "total_inr": final_total},
            now,
        )
        row = conn.execute("SELECT * FROM prism_reservations WHERE reference = ?", (reference,)).fetchone()
        return _format_prism_reservation_row(row)


def get_prism_reservation(reference: str) -> dict:
    """Look up a confirmed PRISM ground reservation by its 10-digit reference."""
    from app.lib.ref import valid_reference

    ensure_schema()
    clean = "".join(str(reference or "").split()).replace("-", "")
    if not valid_reference(clean):
        raise ValueError("Reservation reference must be 10 digits.")
    with connect() as conn:
        row = conn.execute("SELECT * FROM prism_reservations WHERE reference = ?", (clean,)).fetchone()
        if row is None:
            raise PrismReservationNotFound(f"No PRISM reservation found for reference '{clean}'.")
        return _format_prism_reservation_row(row)


def holiday_hotel(property_id):
    """One property as each supplier describes it."""
    with connect() as conn:
        return conn.execute(
            """SELECT p.canonical_id, p.destination, p.canonical_name, p.lat, p.lng, p.star_category, p.quality_rating,
                      p.property_type, p.check_in_time, p.check_out_time, o.normalized_json
               FROM prism_canonical_properties p JOIN prism_offers o ON o.canonical_id=p.canonical_id AND o.kind='hotel' AND o.active=1
               WHERE p.canonical_id=? ORDER BY o.offer_id""", (property_id,)).fetchall()


def holiday_hotel_rows(nights, *, city=None, offer_ids=None):
    """(rooms, current nightly prices) sold by suppliers for these nights. Reads only."""
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='prism_hotel_rate_quotes'").fetchone():
            return [], []
        scope, param = (("p.destination=?", city) if offer_ids is None
                        else ("o.offer_id IN (SELECT value FROM json_each(?))", canonical_json(offer_ids)))
        offers = conn.execute(
            f"""SELECT o.offer_id, o.supplier, o.normalized_json, o.room_group_id, p.canonical_id, p.destination, p.canonical_name,
                       p.lat, p.lng, p.star_category, p.quality_rating, p.property_type, p.check_in_time, p.check_out_time,
                       g.category, g.canonical_room_name, g.max_adults, g.max_children,
                       r.rate_plan_id, r.meal_plan, r.refundable_status, r.minimum_stay, r.maximum_stay
                FROM prism_offers o
                JOIN prism_canonical_properties p ON p.canonical_id=o.canonical_id
                JOIN prism_room_groups g ON g.room_group_id=o.room_group_id
                JOIN prism_hotel_rate_plans r ON r.offer_id=o.offer_id
                WHERE {scope} AND o.kind='hotel' AND o.active=1 AND p.active_status='active' AND g.active_status='active'
                  AND r.active_status='active' AND g.max_adults > 0 AND g.max_children IS NOT NULL
                ORDER BY o.offer_id""", (param,)).fetchall()
        reference, currency, _ = _quote_params(conn)
        quotes = conn.execute(
            """SELECT r.offer_id, q.stay_date, q.total_payable_amount, q.available_inventory
               FROM prism_hotel_rate_plans r
               CROSS JOIN json_each(?) n
               CROSS JOIN prism_hotel_rate_quotes q ON q.id = (
                   SELECT id FROM prism_hotel_rate_quotes l WHERE l.rate_plan_id=r.rate_plan_id AND l.stay_date=n.value
                   ORDER BY quote_version DESC LIMIT 1)
               WHERE r.rate_plan_id IN (SELECT value FROM json_each(?)) AND q.pricing_unit='per_room_night' AND q.source_type<>'live'
                 AND q.currency=? AND q.availability_status IN ('available','limited') AND q.available_inventory>0
                 AND q.total_payable_amount IS NOT NULL
                 AND (q.expires_at IS NULL OR julianday(q.expires_at) >= julianday(?))""",
            (canonical_json(nights), canonical_json([o["rate_plan_id"] for o in offers]), currency, reference)).fetchall()
        return offers, quotes


def holiday_offer_rows(day, *, city=None, offer_ids=None):
    """Read the latest dated quotes without triggering a facts refresh during package writes."""
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='prism_experience_quotes'").fetchone():
            return []
        if offer_ids is not None:
            source = """prism_offers o
                JOIN prism_experience_groups e ON e.experience_group_id=o.canonical_id"""
            scope, param = "o.offer_id IN (SELECT value FROM json_each(?))", canonical_json(offer_ids)
        else:
            source = """prism_experience_groups e
                CROSS JOIN prism_offers o ON o.canonical_id=e.experience_group_id"""
            scope, param = "e.destination=?", city
        return conn.execute(
            f"""SELECT e.experience_group_id, e.destination, e.canonical_name, e.experience_category,
                       o.offer_id, o.variant_id, o.normalized_json, o.supplier, o.dataset_profile, o.data_mode,
                       d.total_payable_amount, d.pricing_unit, d.available_spots, d.quote_version,
                       d.base_amount, d.child_amount, dep.local_start_minute, dep.local_end_minute
                FROM {source}
                CROSS JOIN prism_supplier_experience_mappings m ON m.offer_id=o.offer_id
                    AND m.experience_group_id=e.experience_group_id AND m.variant_id IS o.variant_id
                {_LATEST_SIGHTSEEING_QUOTE.replace("CROSS JOIN", "LEFT JOIN")}
                LEFT JOIN prism_experience_departures dep ON dep.departure_id=d.departure_id
                WHERE {scope} AND o.active=1 AND e.active_status='active' AND m.mapping_status!='rejected'
                  AND ((d.id IS NULL AND o.data_mode='sample_fixture')
                       OR ({_QUOTE_CURRENT} AND {_QUOTE_AVAILABLE}
                           AND (dep.departure_id IS NULL OR dep.operating_status IN ('open','limited'))))""",
            (day, param, *_quote_params(conn)),
        ).fetchall()
