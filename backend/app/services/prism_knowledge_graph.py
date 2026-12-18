"""PRISM Feature #29 — Travel Knowledge Graph Query & Path Retrieval Service.

Builds directly on the authoritative read-only relational SQLite VIEW
`prism_knowledge_graph_edges` (11 canonical edge types across hotels, rooms, rate plans,
suppliers, policies, destinations, experiences, variants, inclusions, and route proximity).

Guarantees (FR-29.01..04, AC-29.01..03, Playbook §16):
- Playbook §16: Splits `entity_id` lookups into `UNION ALL` branches (source + target)
  rather than un-indexable `OR` scans.
- AC-29.01: Cross-category path queries reconcile strictly against canonical catalogue
  tables and context filters.
- AC-29.02: Because edges derive live from canonical mapping tables, operator merges,
  splits, or relinks immediately invalidate old edges and materialize new edges.
- AC-29.03: Every path result explicitly states that graph paths do NOT imply unverified
  inclusions or live availability — authoritative validation stays in the planner/revalidation.
- FR-29.04: Neighborhood subgraph retrieval stays focused and bounded (`<= 60` edges) so UI
  visualizes a clean relevant entity neighborhood instead of a decorative hairball.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
import sqlite3
from typing import Any

from app.db import connect
from app.prism.matching import clean_display_name
from app.repositories.prism_catalogue import ensure_schema

KG_VERSION = "prism-kg-materialized-v3"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def rebuild_kg_edges(conn: sqlite3.Connection, now: str | None = None) -> int:
    """Materialize all derived Knowledge Graph edges into indexed `prism_kg_edges` (Wave 3 O6).

    Must be called inside a write transaction (or via `ensure_kg_edges_materialized`).
    Keeps `prism_knowledge_graph_edges` SQL VIEW as the single canonical derivation source
    while eliminating the 9 full-table scans on live KG queries.
    """
    ts = now or _utc_now()
    rev_row = conn.execute(
        "SELECT value FROM prism_catalogue_meta WHERE key = 'catalogue_revision'"
    ).fetchone()
    cat_rev = int(rev_row["value"]) if rev_row else 0

    conn.execute("DELETE FROM prism_kg_edges")
    conn.execute(
        """INSERT INTO prism_kg_edges
           (source_entity_type, source_entity_id, relationship_type,
            target_entity_type, target_entity_id, provenance, confidence, destination_id)
           SELECT e.source_entity_type,
                  e.source_entity_id,
                  e.relationship_type,
                  e.target_entity_type,
                  e.target_entity_id,
                  e.provenance,
                  e.confidence,
                  COALESCE(
                      CASE WHEN e.target_entity_type = 'destination' THEN e.target_entity_id END,
                      CASE WHEN e.source_entity_type = 'destination' THEN e.source_entity_id END,
                      p_src.destination_id,
                      p_dst.destination_id,
                      x_src.destination_id,
                      x_dst.destination_id,
                      l_src.destination_id,
                      l_dst.destination_id
                  ) AS destination_id
           FROM prism_knowledge_graph_edges e
           LEFT JOIN prism_canonical_properties p_src
             ON e.source_entity_type = 'hotel' AND p_src.canonical_id = e.source_entity_id
           LEFT JOIN prism_canonical_properties p_dst
             ON e.target_entity_type = 'hotel' AND p_dst.canonical_id = e.target_entity_id
           LEFT JOIN prism_experience_groups x_src
             ON e.source_entity_type = 'experience' AND x_src.experience_group_id = e.source_entity_id
           LEFT JOIN prism_experience_groups x_dst
             ON e.target_entity_type = 'experience' AND x_dst.experience_group_id = e.target_entity_id
           LEFT JOIN prism_locations l_src
             ON e.source_entity_type = 'location' AND l_src.location_id = e.source_entity_id
           LEFT JOIN prism_locations l_dst
             ON e.target_entity_type = 'location' AND l_dst.location_id = e.target_entity_id"""
    )
    conn.execute(
        """INSERT INTO prism_catalogue_meta (key, value, updated_at)
           VALUES ('kg_materialized_revision', ?, ?)
           ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
        (str(cat_rev), ts),
    )
    return int(conn.execute("SELECT COUNT(*) FROM prism_kg_edges").fetchone()[0])


def ensure_kg_edges_materialized(conn: sqlite3.Connection | None = None) -> int:
    """Guarantee `prism_kg_edges` is synchronized with the current `catalogue_revision`."""
    ensure_schema()

    def _is_fresh(c: sqlite3.Connection) -> tuple[bool, int]:
        rows = {
            r["key"]: r["value"]
            for r in c.execute(
                "SELECT key, value FROM prism_catalogue_meta WHERE key IN ('catalogue_revision', 'kg_materialized_revision')"
            ).fetchall()
        }
        cat_rev = int(rows.get("catalogue_revision") or "0")
        kg_rev = rows.get("kg_materialized_revision")
        if kg_rev is not None and int(kg_rev) == cat_rev:
            # Verify non-empty when canonical entities exist (handles fresh V7 upgrade on existing V6 DB).
            has_edge = c.execute("SELECT 1 FROM prism_kg_edges LIMIT 1").fetchone() is not None
            if has_edge or cat_rev == 0:
                return True, cat_rev
            has_entities = (
                c.execute("SELECT 1 FROM prism_canonical_properties LIMIT 1").fetchone() is not None
                or c.execute("SELECT 1 FROM prism_experience_groups LIMIT 1").fetchone() is not None
            )
            if not has_entities:
                return True, cat_rev
        return False, cat_rev

    if conn is not None:
        fresh, cat_rev = _is_fresh(conn)
        if fresh:
            return cat_rev
    else:
        with connect() as rconn:
            fresh, cat_rev = _is_fresh(rconn)
            if fresh:
                return cat_rev

    with connect(immediate=True) as wconn:
        fresh, cat_rev = _is_fresh(wconn)
        if not fresh:
            rebuild_kg_edges(wconn)
            rev_row = wconn.execute(
                "SELECT value FROM prism_catalogue_meta WHERE key = 'catalogue_revision'"
            ).fetchone()
            cat_rev = int(rev_row["value"]) if rev_row else 0
    return cat_rev


def query_edges(
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    relationship_type: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Query materialized indexed Knowledge Graph edges with zero full-table scans (Wave 3 O6, Playbook §16)."""
    ensure_schema()
    safe_limit = max(1, min(500, int(limit)))
    with connect() as conn:
        cat_rev = ensure_kg_edges_materialized(conn)
        if entity_id:
            # Indexed UNION ALL on idx_prism_kg_edges_src + idx_prism_kg_edges_dst (0 full table scans)
            extra_where_src = []
            extra_where_dst = []
            params_src: list[Any] = [entity_id]
            params_dst: list[Any] = [entity_id]
            if entity_type:
                extra_where_src.append("source_entity_type = ?")
                params_src.append(entity_type)
                extra_where_dst.append("target_entity_type = ?")
                params_dst.append(entity_type)
            if relationship_type:
                extra_where_src.append("relationship_type = ?")
                params_src.append(relationship_type)
                extra_where_dst.append("relationship_type = ?")
                params_dst.append(relationship_type)
            src_sql = " AND ".join(["source_entity_id = ?", *extra_where_src])
            dst_sql = " AND ".join(["target_entity_id = ?", *extra_where_dst])
            rows = conn.execute(
                f"""SELECT source_entity_type, source_entity_id, relationship_type,
                           target_entity_type, target_entity_id, provenance, confidence
                    FROM (
                        SELECT source_entity_type, source_entity_id, relationship_type,
                               target_entity_type, target_entity_id, provenance, confidence
                        FROM prism_kg_edges WHERE {src_sql}
                        UNION ALL
                        SELECT source_entity_type, source_entity_id, relationship_type,
                               target_entity_type, target_entity_id, provenance, confidence
                        FROM prism_kg_edges WHERE {dst_sql}
                    )
                    LIMIT ?""",
                (*params_src, *params_dst, safe_limit),
            ).fetchall()
        elif relationship_type and not entity_type:
            # Indexed lookup via idx_prism_kg_edges_rel_dest
            rows = conn.execute(
                """SELECT source_entity_type, source_entity_id, relationship_type,
                          target_entity_type, target_entity_id, provenance, confidence
                   FROM prism_kg_edges
                   WHERE relationship_type = ?
                   LIMIT ?""",
                (relationship_type, safe_limit),
            ).fetchall()
        elif entity_type:
            # Split source/target type filters into indexed branches when possible
            params_q: list[Any] = [entity_type]
            rel_clause = ""
            if relationship_type:
                rel_clause = " AND relationship_type = ?"
                params_q.append(relationship_type)
            params_q.append(entity_type)
            if relationship_type:
                params_q.append(relationship_type)
            rows = conn.execute(
                f"""SELECT source_entity_type, source_entity_id, relationship_type,
                           target_entity_type, target_entity_id, provenance, confidence
                    FROM (
                        SELECT source_entity_type, source_entity_id, relationship_type,
                               target_entity_type, target_entity_id, provenance, confidence
                        FROM prism_kg_edges
                        WHERE source_entity_type = ?{rel_clause}
                        UNION ALL
                        SELECT source_entity_type, source_entity_id, relationship_type,
                               target_entity_type, target_entity_id, provenance, confidence
                        FROM prism_kg_edges
                        WHERE target_entity_type = ?{rel_clause}
                    )
                    LIMIT ?""",
                (*params_q, safe_limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT source_entity_type, source_entity_id, relationship_type,
                          target_entity_type, target_entity_id, provenance, confidence
                   FROM prism_kg_edges
                   LIMIT ?""",
                (safe_limit,),
            ).fetchall()

    return {
        "kg_version": KG_VERSION,
        "catalogue_revision": cat_rev,
        "derived_from": "prism_kg_edges (materialized indexed table derived from prism_knowledge_graph_edges VIEW)",
        "graph_path_does_not_imply_live_availability": True,
        "count": len(rows),
        "edges": [dict(r) for r in rows],
    }


def _resolve_node_labels(conn, node_keys: set[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """Hydrate human-readable display labels for graph nodes via indexed json_each(?) lookups."""
    by_type: dict[str, list[str]] = defaultdict(list)
    for etype, eid in node_keys:
        by_type[etype].append(eid)

    labels: dict[tuple[str, str], str] = {}
    if by_type["hotel"]:
        for r in conn.execute(
            "SELECT canonical_id, canonical_name FROM prism_canonical_properties WHERE canonical_id IN (SELECT value FROM json_each(?))",
            (json.dumps(by_type["hotel"]),),
        ).fetchall():
            labels[("hotel", r["canonical_id"])] = clean_display_name(r["canonical_name"]) or r["canonical_name"]

    if by_type["experience"]:
        for r in conn.execute(
            "SELECT experience_group_id, canonical_name FROM prism_experience_groups WHERE experience_group_id IN (SELECT value FROM json_each(?))",
            (json.dumps(by_type["experience"]),),
        ).fetchall():
            labels[("experience", r["experience_group_id"])] = clean_display_name(r["canonical_name"]) or r["canonical_name"]

    if by_type["supplier"]:
        for r in conn.execute(
            "SELECT supplier_id, name FROM prism_suppliers WHERE supplier_id IN (SELECT value FROM json_each(?))",
            (json.dumps(by_type["supplier"]),),
        ).fetchall():
            labels[("supplier", r["supplier_id"])] = r["name"]

    if by_type["room_type"]:
        for r in conn.execute(
            "SELECT room_group_id, canonical_room_name, category FROM prism_room_groups WHERE room_group_id IN (SELECT value FROM json_each(?))",
            (json.dumps(by_type["room_type"]),),
        ).fetchall():
            labels[("room_type", r["room_group_id"])] = r["canonical_room_name"] or r["category"] or r["room_group_id"]

    if by_type["destination"]:
        for r in conn.execute(
            "SELECT destination_id, name FROM prism_destinations WHERE destination_id IN (SELECT value FROM json_each(?))",
            (json.dumps(by_type["destination"]),),
        ).fetchall():
            labels[("destination", r["destination_id"])] = r["name"]

    if by_type["experience_variant"]:
        for r in conn.execute(
            "SELECT variant_id, variant_name FROM prism_experience_variants WHERE variant_id IN (SELECT value FROM json_each(?))",
            (json.dumps(by_type["experience_variant"]),),
        ).fetchall():
            labels[("experience_variant", r["variant_id"])] = clean_display_name(r["variant_name"]) or r["variant_name"]

    if by_type["location"]:
        for r in conn.execute(
            "SELECT location_id, name, neighborhood FROM prism_locations WHERE location_id IN (SELECT value FROM json_each(?))",
            (json.dumps(by_type["location"]),),
        ).fetchall():
            labels[("location", r["location_id"])] = r["name"] or r["neighborhood"] or r["location_id"]

    return labels


def get_entity_neighborhood(
    *,
    entity_type: str,
    entity_id: str,
    limit: int = 45,
) -> dict[str, Any]:
    """Return a focused, bounded 1-hop neighborhood around a canonical entity (FR-29.04)."""
    safe_limit = max(5, min(60, int(limit)))
    raw = query_edges(entity_type=entity_type, entity_id=entity_id, limit=safe_limit)
    edges = raw["edges"]

    # Also enrich hotels with direct NEAR experience links derived from prism_route_estimates!
    ensure_schema()
    with connect() as conn:
        if entity_type == "hotel":
            prop = conn.execute(
                "SELECT location_id, canonical_name FROM prism_canonical_properties WHERE canonical_id = ?",
                (entity_id,),
            ).fetchone()
            if prop and prop["location_id"]:
                near_rows = conn.execute(
                    """SELECT e.experience_group_id, e.canonical_name, r.estimated_duration_minutes, r.distance_meters
                       FROM prism_route_estimates r
                       JOIN prism_experience_groups e ON e.location_id = r.destination_location_id
                       WHERE r.origin_location_id = ? AND e.active_status = 'active'
                       ORDER BY r.estimated_duration_minutes ASC
                       LIMIT 8""",
                    (prop["location_id"],),
                ).fetchall()
                for nr in near_rows:
                    edges.append({
                        "source_entity_type": "hotel",
                        "source_entity_id": entity_id,
                        "relationship_type": "NEAR_ACTIVITY",
                        "target_entity_type": "experience",
                        "target_entity_id": nr["experience_group_id"],
                        "provenance": f"prism_route_estimates (~{nr['estimated_duration_minutes']} min, {nr['distance_meters']}m)",
                        "confidence": 0.9,
                    })

        edges = edges[:safe_limit]
        node_keys: set[tuple[str, str]] = {(entity_type, entity_id)}
        for e in edges:
            node_keys.add((e["source_entity_type"], e["source_entity_id"]))
            node_keys.add((e["target_entity_type"], e["target_entity_id"]))
        labels = _resolve_node_labels(conn, node_keys)

    nodes = [
        {
            "id": eid,
            "type": etype,
            "label": labels.get((etype, eid), eid),
            "is_center": (etype == entity_type and eid == entity_id),
        }
        for etype, eid in sorted(node_keys, key=lambda kv: (not (kv[0] == entity_type and kv[1] == entity_id), kv[0], kv[1]))
    ]
    return {
        "kg_version": KG_VERSION,
        "catalogue_revision": raw["catalogue_revision"],
        "center": {"type": entity_type, "id": entity_id, "label": labels.get((entity_type, entity_id), entity_id)},
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": nodes,
        "edges": edges,
        "graph_path_does_not_imply_live_availability": True,
        "disclaimer": (
            "Knowledge graph edges reflect canonical catalogue links and estimated proximity; "
            "live pricing, inclusions, and availability remain governed by authoritative quotes and planner validation."
        ),
    }


def query_hotels_near_preferred_attractions(
    *,
    destination: str = "Bali",
    interests: list[str] | None = None,
    refundable_only: bool = True,
    max_minutes: int = 35,
    min_attractions: int = 2,
    limit: int = 12,
) -> dict[str, Any]:
    """Cross-category multi-hop Knowledge Graph path query (FR-29.02, FR-29 example scenario, AC-29.01..03).

    Finds canonical hotels in `destination` that have compatible refundable (or any active)
    supplier offers AND lie within `max_minutes` (via persisted `prism_route_estimates` or
    Haversine road estimate fallback) of at least `min_attractions` matching experiences,
    returning each hotel with concrete provenance-tagged relationship paths!
    """
    from app.prism.normalize import haversine_km

    ensure_schema()
    req_interests = {i.strip().lower() for i in (interests or []) if i and i.strip()}
    safe_limit = max(1, min(30, int(limit)))

    with connect() as conn:
        cat_rev_row = conn.execute(
            "SELECT value FROM prism_catalogue_meta WHERE key = 'catalogue_revision'"
        ).fetchone()
        cat_rev = int(cat_rev_row["value"]) if cat_rev_row else 0

        drow = conn.execute(
            "SELECT destination_id, name FROM prism_destinations WHERE lower(name) = lower(?) OR lower(slug) = lower(?) LIMIT 1",
            (destination, destination),
        ).fetchone()
        dest_id = drow["destination_id"] if drow else None
        dest_name = drow["name"] if drow else destination

        # 1. Fetch canonical hotels & experiences via indexed destination_id (Wave 3 O6: zero OR-fallback full scans)
        hotels = []
        exps = []
        if dest_id:
            hotels = conn.execute(
                """SELECT canonical_id, canonical_name, location_id, lat, lng, property_type, quality_rating, confidence
                   FROM prism_canonical_properties
                   WHERE active_status = 'active' AND destination_id = ?
                   ORDER BY COALESCE(quality_rating, 0) DESC, canonical_name ASC""",
                (dest_id,),
            ).fetchall()
            exps = conn.execute(
                """SELECT experience_group_id, canonical_name, location_id, lat, lng, interest_tags_json, experience_category
                   FROM prism_experience_groups
                   WHERE active_status = 'active' AND destination_id = ?""",
                (dest_id,),
            ).fetchall()
        if not hotels:
            hotels = conn.execute(
                """SELECT canonical_id, canonical_name, location_id, lat, lng, property_type, quality_rating, confidence
                   FROM prism_canonical_properties
                   WHERE active_status = 'active' AND lower(destination) = lower(?)
                   ORDER BY COALESCE(quality_rating, 0) DESC, canonical_name ASC""",
                (dest_name,),
            ).fetchall()
        if not exps:
            exps = conn.execute(
                """SELECT experience_group_id, canonical_name, location_id, lat, lng, interest_tags_json, experience_category
                   FROM prism_experience_groups
                   WHERE active_status = 'active' AND lower(destination) = lower(?)""",
                (dest_name,),
            ).fetchall()

        # Filter experiences by preferred interests when supplied
        matching_exps = []
        for e in exps:
            tags = {str(t).lower() for t in json.loads(e["interest_tags_json"] or "[]")}
            if not req_interests or (req_interests & tags):
                matching_exps.append({**dict(e), "tags": sorted(tags)})

        # 2. Fetch active hotel offers + refundable policy evidence in one batch
        hotel_ids = [h["canonical_id"] for h in hotels]
        offers_by_hotel: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if hotel_ids:
            for o in conn.execute(
                """SELECT o.offer_id, o.canonical_id, o.supplier, o.room_group_id, o.total_price,
                          o.available, o.normalized_json, rp.refundable_status, rp.meal_plan
                   FROM prism_offers o
                   LEFT JOIN prism_hotel_rate_plans rp ON rp.offer_id = o.offer_id
                   WHERE o.kind = 'hotel' AND o.active = 1
                     AND o.canonical_id IN (SELECT value FROM json_each(?))""",
                (json.dumps(hotel_ids),),
            ).fetchall():
                norm = json.loads(o["normalized_json"] or "{}")
                ref_status = o["refundable_status"]
                if not ref_status or ref_status == "unknown":
                    if norm.get("refundable") is True:
                        ref_status = "refundable"
                    elif norm.get("refundable") is False:
                        ref_status = "non_refundable"
                    else:
                        ref_status = "unknown"
                offers_by_hotel[o["canonical_id"]].append({
                    "offer_id": o["offer_id"],
                    "supplier": o["supplier"],
                    "room_group_id": o["room_group_id"],
                    "total_price": o["total_price"],
                    "available": bool(o["available"]) if o["available"] is not None else None,
                    "refundable_status": ref_status,
                    "meal_plan": o["meal_plan"] or norm.get("meal"),
                })

        # 3. Fetch persisted route estimates in one batch
        route_map: dict[tuple[str, str], tuple[int, int, str]] = {}
        origin_locs = [h["location_id"] for h in hotels if h["location_id"]]
        if origin_locs:
            for rt in conn.execute(
                """SELECT origin_location_id, destination_location_id, estimated_duration_minutes, distance_meters, estimation_method
                   FROM prism_route_estimates
                   WHERE origin_location_id IN (SELECT value FROM json_each(?))""",
                (json.dumps(sorted(set(origin_locs))),),
            ).fetchall():
                route_map[(rt["origin_location_id"], rt["destination_location_id"])] = (
                    int(rt["estimated_duration_minutes"]),
                    int(rt["distance_meters"]),
                    rt["estimation_method"],
                )

    candidates: list[dict[str, Any]] = []
    for h in hotels:
        cid = h["canonical_id"]
        h_offers = offers_by_hotel.get(cid, [])
        if refundable_only:
            matching_offers = [o for o in h_offers if o["refundable_status"] == "refundable"]
        else:
            matching_offers = h_offers
        if not matching_offers:
            continue

        # Find nearby matching experiences (stored route estimates preferred; Haversine fallback labeled estimated!)
        nearby: list[dict[str, Any]] = []
        for e in matching_exps:
            rt = route_map.get((h["location_id"], e["location_id"])) if (h["location_id"] and e["location_id"]) else None
            if rt is not None:
                mins, dist_m, method = rt
                source = "prism_route_estimates"
            elif h["lat"] is not None and h["lng"] is not None and e["lat"] is not None and e["lng"] is not None:
                road_km = haversine_km((h["lat"], h["lng"]), (e["lat"], e["lng"])) * 1.25
                mins = max(1, int(round(road_km / 30.0 * 60.0)))
                dist_m = int(round(road_km * 1000.0))
                method = "haversine_road_uplift_estimated"
                source = "computed_haversine_fallback"
            else:
                continue
            if mins <= max_minutes:
                nearby.append({
                    "experience_group_id": e["experience_group_id"],
                    "canonical_name": clean_display_name(e["canonical_name"]) or e["canonical_name"],
                    "estimated_minutes": mins,
                    "distance_meters": dist_m,
                    "matched_interests": sorted(req_interests & set(e["tags"])) if req_interests else e["tags"][:3],
                    "provenance": source,
                    "method": method,
                })

        nearby.sort(key=lambda x: (x["estimated_minutes"], x["canonical_name"]))
        if len(nearby) < min_attractions:
            continue

        suppliers = sorted({o["supplier"] for o in matching_offers if o.get("supplier")})
        prices = [o["total_price"] for o in matching_offers if isinstance(o.get("total_price"), int)]
        h_name = clean_display_name(h["canonical_name"]) or h["canonical_name"]
        # Build explicit concrete relationship paths explaining why this hotel matches (FR-29.02)
        paths = [
            f"{suppliers[0]} -[OFFERS]-> {h_name} ({len(matching_offers)} {'refundable ' if refundable_only else ''}offer(s) across {len(suppliers)} supplier(s))",
            *(
                f"{h_name} -[NEAR (~{nb['estimated_minutes']} min via {nb['provenance']})]-> {nb['canonical_name']}"
                + (f" -[TAGGED]-> {', '.join(nb['matched_interests'])}" if nb["matched_interests"] else "")
                for nb in nearby[:4]
            ),
        ]
        candidates.append({
            "canonical_id": cid,
            "canonical_name": h_name,
            "destination": dest_name,
            "property_type": h["property_type"],
            "quality_rating": h["quality_rating"],
            "match_confidence": h["confidence"],
            "matching_offer_count": len(matching_offers),
            "suppliers": suppliers,
            "min_sample_price_inr": min(prices) if prices else None,
            "nearby_attraction_count": len(nearby),
            "nearby_attractions": nearby[:6],
            "relationship_paths": paths,
        })

    candidates.sort(key=lambda c: (-c["nearby_attraction_count"], -(c["quality_rating"] or 0.0), c["min_sample_price_inr"] or 10**9, c["canonical_name"]))
    return {
        "kg_version": KG_VERSION,
        "catalogue_revision": cat_rev,
        "query": {
            "destination": dest_name,
            "interests": sorted(req_interests),
            "refundable_only": refundable_only,
            "max_minutes": max_minutes,
            "min_attractions": min_attractions,
        },
        "total_matches": len(candidates),
        "candidates": candidates[:safe_limit],
        "graph_path_does_not_imply_live_availability": True,
        "disclaimer": (
            "Graph paths explain canonical proximity and policy attributes only; "
            "dated availability, live quotes, and schedule feasibility must still be verified by the planner."
        ),
    }
