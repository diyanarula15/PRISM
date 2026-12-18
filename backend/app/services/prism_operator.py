"""Inventory Operator Console & Transactional Match Review Service (Feature #16 & #17).

Provides:
  - Backend-enforced operator authorization (local demo mode vs token/disabled mode).
  - Real SQLite overview metrics, quarantined/data-quality inspection, and filterable/paginated review queue.
  - Detailed side-by-side Record A vs Record B comparison with live operator-facing matching evidence.
  - Transactional canonical corrections (confirm_equivalent, keep_separate, merge, split, relink,
    mark_unresolved, defer_review) with expected-revision concurrency guards, composite-FK-safe room
    mapping migration, operator locks, immutable audit trail, safe reversal, cache invalidation,
    and saved-itinerary revalidation detection without mutating historical snapshots.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime, timezone
import hmac
import json
import os
import sqlite3
from typing import Any
import uuid

from app.db import connect
from app.lib.catalog_identity import canonical_hash, canonical_json
from app.prism.matching import (
    ALGORITHM_VERSION,
    build_experience_group,
    build_hotel_group,
    evaluate_experience_pair,
    evaluate_hotel_pair,
    evaluate_room_pair,
)
from app.prism.normalize import (
    coordinates,
    expand_hotel_abbrevs,
    fold_text,
    normalize_address,
    normalize_bed,
    offer_destination,
)
from app.repositories import prism_catalogue as repo
from app.repositories.prism_relational_sync import (
    ensure_destination,
    ensure_supplier,
    sync_experience_group_relational,
    sync_hotel_group_relational,
)


# ------------------------------------------------------------------ domain exceptions

class OperatorUnauthorized(PermissionError):
    """401: Missing credentials when token mode is enabled."""


class OperatorForbidden(PermissionError):
    """403: Caller lacks operator permission or operator mutations are disabled."""


class OperatorConflict(RuntimeError):
    """409: Stale expected_revision or reversal blocked by newer mutation."""

    def __init__(self, message: str, *, current_revision: int | None = None):
        super().__init__(message)
        self.current_revision = current_revision


class OperatorValidationError(ValueError):
    """422: Invalid operator request (missing reason, incompatible merge/split/relink)."""


# ------------------------------------------------------------------ backend operator authorization

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})

# Headers a reverse proxy / load balancer adds. Their presence means the TCP peer is a proxy, not the operator's
# own machine, so a loopback peer must not be treated as local demo access.
PROXY_FORWARDING_HEADERS: tuple[str, ...] = ("x-forwarded-for", "forwarded", "x-real-ip", "x-forwarded-host")

# Non-loopback sentinel used by routes when proxy headers are present (forces token mode, fail closed).
PROXIED_CLIENT_HOST = "proxied.invalid"


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return True
    cleaned = host.strip().lower().strip("[]")
    if cleaned in _LOOPBACK_HOSTS or cleaned.startswith("127."):
        return True
    return False


def has_proxy_forwarding_headers(headers: Mapping[str, str] | None) -> bool:
    """True when any reverse-proxy forwarding header is present (case-insensitive key match)."""
    if not headers:
        return False
    present = {str(key).lower() for key in headers.keys()}
    return any(name in present for name in PROXY_FORWARDING_HEADERS)


def _bind_requires_token_mode() -> bool:
    """Fail-closed to token mode whenever bound to a non-loopback interface (Wave 3 B5)."""
    for env_key in ("PRISM_HOST", "HOST", "UVICORN_HOST"):
        val = (os.environ.get(env_key) or "").strip()
        if val and not _is_loopback_host(val):
            return True
    return False


def operator_auth_status() -> dict[str, Any]:
    """Describe current backend operator authorization mode without leaking credentials or header literals (B5)."""
    raw_mode = os.environ.get("PRISM_OPERATOR_MODE", "demo_local").strip().lower() or "demo_local"
    token_configured = bool(os.environ.get("PRISM_OPERATOR_TOKEN", "").strip())
    non_loopback_bind = _bind_requires_token_mode()
    effective_mode = (
        "token"
        if (raw_mode == "token" or token_configured or (raw_mode == "demo_local" and non_loopback_bind))
        else raw_mode
    )
    return {
        "mode": effective_mode,
        "token_required": effective_mode == "token",
        "mutations_enabled": effective_mode != "disabled",
        "non_loopback_fail_closed": non_loopback_bind,
        "documentation": (
            "Operator mutations are enforced on the backend. Loopback local demonstrations support "
            "role-scoped local access; non-loopback deployments automatically fail closed to token authentication "
            "and should be fronted by SSO/OIDC RBAC middleware in production."
        ),
    }


def authorize_operator(
    *,
    role_header: str | None = None,
    token_header: str | None = None,
    actor_header: str | None = None,
    client_host: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Enforce operator mutation permissions strictly on the backend with constant-time compare & fail-closed host guards (B5).

    A loopback ``client_host`` is only treated as local when no reverse-proxy forwarding header is present in
    ``headers``; otherwise the request fails closed to token mode exactly like a non-loopback client.
    """
    mode = os.environ.get("PRISM_OPERATOR_MODE", "demo_local").strip().lower() or "demo_local"
    configured_token = os.environ.get("PRISM_OPERATOR_TOKEN", "").strip()
    role = (role_header or "").strip().lower()
    token = (token_header or "").strip()
    actor = (actor_header or "").strip() or "demo-operator"

    if mode == "disabled":
        raise OperatorForbidden("Operator mutations are disabled in this environment.")

    require_token = (
        mode == "token"
        or bool(configured_token)
        or _bind_requires_token_mode()
        or not _is_loopback_host(client_host)
        or has_proxy_forwarding_headers(headers)
    )
    if require_token:
        if not token:
            raise OperatorUnauthorized("Operator authentication required.")
        if not configured_token or not hmac.compare_digest(token.encode("utf-8"), configured_token.encode("utf-8")):
            raise OperatorForbidden("Operator authentication failed.")
        if role and role not in {"inventory_operator", "admin"}:
            raise OperatorForbidden("Insufficient operator privileges.")
        return {"actor": actor, "role": role or "inventory_operator", "mode": "token"}

    if mode != "demo_local":
        raise OperatorForbidden("Operator authorization configuration is invalid; refusing mutation.")

    if role not in {"inventory_operator", "admin"}:
        raise OperatorForbidden("Operator authorization required.")
    return {"actor": actor, "role": role, "mode": "demo_local"}


# ------------------------------------------------------------------ internal helpers

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get_catalogue_revision(conn: sqlite3.Connection) -> int:
    raw = repo._get_meta(conn, "catalogue_revision")
    return int(raw) if raw is not None else 0


def _bump_catalogue_revision(
    conn: sqlite3.Connection,
    now: str,
    destinations: list[str] | set[str] | None = None,
) -> int:
    nxt = repo._bump_revision(conn, now)
    if destinations:
        repo._bump_destination_revisions(conn, destinations, now, structural=True, price=True)
    else:
        conn.execute(
            """UPDATE prism_destination_revisions
               SET structural_rev = structural_rev + 1, price_rev = price_rev + 1, updated_at = ?""",
            (now,),
        )
    return nxt


def _find_itineraries_requiring_revalidation(conn: sqlite3.Connection, offer_ids: set[str]) -> list[dict[str, Any]]:
    """Identify saved PRISM itineraries referencing any affected offer without modifying their snapshots."""
    if not offer_ids:
        return []
    # Candidate set is the union of three sources, then the exact overlap check below runs on candidates only:
    #   1. normalized item rows of the CURRENT revision referencing an affected offer (indexed via json_each);
    #   2. legacy itineraries with no item rows at all (saved before normalization);
    #   3. itineraries whose CURRENT revision is infeasible: their selection may name experiences that were never
    #      scheduled, so no item row exists for them. prism_itinerary_revisions.feasible is the typed column written
    #      from the same flag as plan_snapshot.feasible at save time.
    rows = conn.execute(
        """SELECT p.itinerary_id, p.name, p.destination, p.current_revision, p.selection_json, p.total_inr, p.is_demo
           FROM prism_itineraries AS p
           WHERE p.itinerary_id IN (
                     SELECT i.itinerary_id
                     FROM prism_itinerary_items AS i
                     JOIN prism_itineraries AS q
                       ON q.itinerary_id = i.itinerary_id AND q.current_revision = i.revision
                     WHERE i.offer_ref_id IN (SELECT value FROM json_each(?))
                 )
              OR p.itinerary_id NOT IN (SELECT itinerary_id FROM prism_itinerary_items)
              OR p.itinerary_id IN (
                     SELECT rv.itinerary_id
                     FROM prism_itinerary_revisions AS rv
                     JOIN prism_itineraries AS q
                       ON q.itinerary_id = rv.itinerary_id AND q.current_revision = rv.revision
                     WHERE rv.feasible IS NOT 1
                 )
           ORDER BY p.rowid""",
        (json.dumps(sorted(offer_ids)),),
    ).fetchall()
    flagged: list[dict[str, Any]] = []
    for r in rows:
        sel = json.loads(r["selection_json"] or "{}")
        used = set()
        if sel.get("hotel_offer_id"):
            used.add(sel["hotel_offer_id"])
        used.update(sel.get("experience_offer_ids") or [])
        overlap = sorted(used & offer_ids)
        if overlap:
            flagged.append({
                "itinerary_id": r["itinerary_id"],
                "name": r["name"],
                "destination": r["destination"],
                "revision": r["current_revision"],
                "historical_total_inr": r["total_inr"],
                "is_demo": bool(r["is_demo"]),
                "affected_offer_ids": overlap,
                "action_required": "revalidate_quotes",
            })
    return flagged


def _load_offer_record(conn: sqlite3.Connection, offer_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM prism_offers WHERE offer_id = ?", (offer_id,)).fetchone()
    if row is None:
        return None
    norm = json.loads(row["normalized_json"])
    norm["canonical_id"] = row["canonical_id"]
    norm["room_group_id"] = row["room_group_id"]
    norm["current_version"] = row["current_version"]
    norm["active"] = bool(row["active"])
    link = conn.execute(
        "SELECT * FROM prism_supplier_links WHERE offer_id = ?", (offer_id,)
    ).fetchone()
    raw_row = conn.execute(
        """SELECT run_id, record_version, raw_hash, raw_json, ingested_at
           FROM prism_raw_records
           WHERE kind = ? AND supplier = ? AND external_id = ?
           ORDER BY record_version DESC LIMIT 1""",
        (row["kind"], row["supplier"], offer_id),
    ).fetchone()
    return {
        "row": row,
        "offer": norm,
        "link": link,
        "raw": raw_row,
    }


def _serialize_side_record(rec: dict[str, Any]) -> dict[str, Any]:
    row = rec["row"]
    o = rec["offer"]
    link = rec["link"]
    raw = rec["raw"]
    coords = coordinates(o)
    return {
        "offer_id": row["offer_id"],
        "kind": row["kind"],
        "supplier": row["supplier"],
        "external_id": row["supplier_entity_id"],
        "supplier_property_id": o.get("supplier_property_id"),
        "supplier_product_id": o.get("supplier_product_id"),
        "canonical_id": row["canonical_id"],
        "room_group_id": row["room_group_id"],
        "destination": row["destination"],
        "neighborhood": o.get("neighborhood"),
        "original_name": o.get("name"),
        "normalized_name": expand_hotel_abbrevs(o.get("name") or "") if row["kind"] == "hotel" else fold_text(o.get("attraction") or o.get("name")),
        "aliases": o.get("aliases") or [],
        "address": o.get("address"),
        "normalized_address": normalize_address(o.get("address")) or None,
        "coordinates": {"lat": coords[0], "lng": coords[1]} if coords else None,
        "room": o.get("room") if row["kind"] == "hotel" else None,
        "experience": {
            "attraction": o.get("attraction"),
            "access": o.get("access"),
            "guide": o.get("guide"),
            "transfers": o.get("transfers"),
            "duration_minutes": o.get("duration_minutes"),
            "meal": o.get("meal"),
            "equipment": o.get("equipment"),
            "included_attractions": o.get("included_attractions"),
            "start_minute": o.get("start_minute"),
            "end_minute": o.get("end_minute"),
        } if row["kind"] == "experience" else None,
        "commercial": {
            "currency": row["currency"],
            "base_price": row["base_price"],
            "taxes": row["taxes"],
            "mandatory_fees": row["mandatory_fees"],
            "total_price": row["total_price"],
            "tax_inclusive": None if row["tax_inclusive"] is None else bool(row["tax_inclusive"]),
            "meal": o.get("meal"),
            "cancellation": o.get("cancellation"),
            "refundable": o.get("refundable"),
            "payment": o.get("payment"),
            "available": None if row["available"] is None else bool(row["available"]),
        },
        "link": {
            "match_status": link["match_status"],
            "locked_by_operator": bool(link["locked_by_operator"]),
            "version": link["version"],
            "confidence": link["confidence"],
        } if link is not None else None,
        "raw_provenance": {
            "run_id": raw["run_id"],
            "record_version": raw["record_version"],
            "raw_hash": raw["raw_hash"],
            "ingested_at": raw["ingested_at"],
            "raw_payload": json.loads(raw["raw_json"]),
        } if raw is not None else None,
    }


def _evaluate_pair_live(entity_type: str, left_offer: dict, right_offer: dict) -> dict[str, Any]:
    if entity_type == "hotel":
        return evaluate_hotel_pair(left_offer, right_offer)
    if entity_type == "room":
        return evaluate_room_pair(left_offer, right_offer)
    return evaluate_experience_pair(left_offer, right_offer)


def _snapshot_offer_mappings(conn: sqlite3.Connection, offer_ids: list[str]) -> dict[str, Any]:
    """Capture complete reversible state for a set of offers before an operator mutation."""
    if not offer_ids:
        return {"offers": {}, "canonical_properties": {}, "experience_groups": {}, "room_groups": {}}
    ph = ",".join("?" for _ in offer_ids)
    o_rows = conn.execute(
        f"SELECT offer_id, kind, supplier, supplier_id, supplier_entity_id, canonical_id, room_group_id, destination, data_mode, dataset_profile FROM prism_offers WHERE offer_id IN ({ph})",
        offer_ids,
    ).fetchall()
    l_rows = conn.execute(
        f"SELECT offer_id, kind, canonical_id, room_group_id, match_status, locked_by_operator, confidence, evidence_json, version FROM prism_supplier_links WHERE offer_id IN ({ph})",
        offer_ids,
    ).fetchall()
    links_by_oid = {r["offer_id"]: dict(r) for r in l_rows}
    offers_state = {
        r["offer_id"]: {**dict(r), "link": links_by_oid.get(r["offer_id"])}
        for r in o_rows
    }
    canon_ids = sorted({r["canonical_id"] for r in o_rows if r["kind"] == "hotel"})
    exp_ids = sorted({r["canonical_id"] for r in o_rows if r["kind"] == "experience"})
    rg_ids = sorted({r["room_group_id"] for r in o_rows if r["room_group_id"]})

    props_state = {}
    if canon_ids:
        phc = ",".join("?" for _ in canon_ids)
        for p in conn.execute(f"SELECT * FROM prism_canonical_properties WHERE canonical_id IN ({phc})", canon_ids).fetchall():
            props_state[p["canonical_id"]] = dict(p)
    exps_state = {}
    if exp_ids:
        phe = ",".join("?" for _ in exp_ids)
        for e in conn.execute(f"SELECT * FROM prism_experience_groups WHERE experience_group_id IN ({phe})", exp_ids).fetchall():
            exps_state[e["experience_group_id"]] = dict(e)
    rgs_state = {}
    if rg_ids:
        phr = ",".join("?" for _ in rg_ids)
        for g in conn.execute(f"SELECT * FROM prism_room_groups WHERE room_group_id IN ({phr})", rg_ids).fetchall():
            rgs_state[g["room_group_id"]] = dict(g)

    return {
        "offers": offers_state,
        "canonical_properties": props_state,
        "experience_groups": exps_state,
        "room_groups": rgs_state,
    }


def _rebuild_hotel_canonical(
    conn: sqlite3.Connection,
    canonical_id: str,
    *,
    now: str,
    override_name: str | None = None,
    operator_note: str | None = None,
    operator_reason_code: str | None = None,
) -> None:
    """Recompute canonical property, room groups, and composite-FK-safe supplier hotel/room mappings."""
    rows = conn.execute(
        "SELECT offer_id, room_group_id, data_mode, dataset_profile, normalized_json FROM prism_offers "
        "WHERE kind = 'hotel' AND active = 1 AND canonical_id = ? ORDER BY offer_id",
        (canonical_id,),
    ).fetchall()
    if not rows:
        # No active offers remain under this canonical property -> remove stale property cleanly.
        conn.execute("DELETE FROM prism_canonical_properties WHERE canonical_id = ?", (canonical_id,))
        return

    offers = []
    persisted_rg: dict[str, str | None] = {}
    for r in rows:
        o = json.loads(r["normalized_json"])
        offers.append(o)
        persisted_rg[r["offer_id"]] = r["room_group_id"]

    group = build_hotel_group(offers, group_id=canonical_id)
    # Preserve operator-assigned room_group_id where valid; ensure room_group belongs to this canonical_id.
    for o in group["offers"]:
        oid = o["id"]
        prg = persisted_rg.get(oid)
        if prg:
            rg_owner = conn.execute(
                "SELECT canonical_property_id FROM prism_room_groups WHERE room_group_id = ?", (prg,)
            ).fetchone()
            if rg_owner is not None and rg_owner["canonical_property_id"] == canonical_id:
                o["room_group_id"] = prg

    # Ensure every offer has a room_group_id owned by THIS canonical_id (prevent cross-property collision).
    used_rg_ids: set[str] = set()
    for o in group["offers"]:
        rg_id = o["room_group_id"]
        rg_owner = conn.execute(
            "SELECT canonical_property_id FROM prism_room_groups WHERE room_group_id = ?", (rg_id,)
        ).fetchone()
        if rg_owner is not None and rg_owner["canonical_property_id"] != canonical_id:
            rg_id = f"room-{canonical_id[-12:]}-{o['id']}"
            o["room_group_id"] = rg_id
        used_rg_ids.add(rg_id)

    evidence = list(group["evidence"])
    if operator_note and operator_note not in evidence:
        evidence.insert(0, operator_note)
    group["evidence"] = evidence
    if override_name:
        group["name"] = override_name

    anchor = group["offers"][0]
    dest_name = offer_destination(anchor)
    coords = next((pin for o in group["offers"] if (pin := coordinates(o)) is not None), None)
    lat, lng = coords if coords is not None else (None, None)
    data_mode = rows[0]["data_mode"]
    dataset_profile = rows[0]["dataset_profile"]

    conn.execute(
        """INSERT INTO prism_canonical_properties
           (canonical_id, destination, canonical_name, normalized_name, address, normalized_address,
            lat, lng, confidence, evidence_json, reason_codes_json, traveler_explanation,
            room_explanations_json, data_mode, version, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
           ON CONFLICT(canonical_id) DO UPDATE SET
               destination = excluded.destination,
               canonical_name = COALESCE(?, prism_canonical_properties.canonical_name),
               normalized_name = COALESCE(?, prism_canonical_properties.normalized_name),
               address = COALESCE(excluded.address, prism_canonical_properties.address),
               normalized_address = COALESCE(excluded.normalized_address, prism_canonical_properties.normalized_address),
               lat = COALESCE(excluded.lat, prism_canonical_properties.lat),
               lng = COALESCE(excluded.lng, prism_canonical_properties.lng),
               confidence = excluded.confidence,
               evidence_json = excluded.evidence_json,
               reason_codes_json = excluded.reason_codes_json,
               traveler_explanation = excluded.traveler_explanation,
               room_explanations_json = excluded.room_explanations_json,
               version = prism_canonical_properties.version + 1,
               updated_at = excluded.updated_at""",
        (
            canonical_id, dest_name, group["name"], fold_text(group["name"]),
            anchor.get("address"), normalize_address(anchor.get("address")) or None,
            lat, lng, 1.0 if operator_reason_code == "OPERATOR_CONFIRMED" else group["confidence"],
            canonical_json(group["evidence"]),
            canonical_json(group.get("reason_codes") or []),
            group.get("traveler_explanation"),
            canonical_json(group.get("room_explanations") or {}),
            data_mode, now, now,
            override_name, fold_text(override_name) if override_name else None,
        ),
    )

    rooms_by_id: dict[str, list[dict]] = defaultdict(list)
    for o in group["offers"]:
        rooms_by_id[o["room_group_id"]].append(o)

    for rg_id, rg_offers in sorted(rooms_by_id.items()):
        rep_room = rg_offers[0].get("room") or {}
        conn.execute(
            """INSERT INTO prism_room_groups
               (room_group_id, canonical_property_id, category, normalized_bed, occupancy,
                size_sqm, version, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
               ON CONFLICT(room_group_id) DO UPDATE SET
                   canonical_property_id = excluded.canonical_property_id,
                   category = COALESCE(excluded.category, prism_room_groups.category),
                   normalized_bed = COALESCE(excluded.normalized_bed, prism_room_groups.normalized_bed),
                   occupancy = COALESCE(excluded.occupancy, prism_room_groups.occupancy),
                   version = prism_room_groups.version + 1,
                   updated_at = excluded.updated_at""",
            (
                rg_id, canonical_id, rep_room.get("category"),
                normalize_bed(rep_room.get("bed")) or None,
                rep_room.get("occupancy"), rep_room.get("size_sqm"), now, now,
            ),
        )

    for o in group["offers"]:
        oid = o["id"]
        rg_id = o["room_group_id"]
        conn.execute(
            "UPDATE prism_offers SET canonical_id = ?, room_group_id = ?, updated_at = ? WHERE offer_id = ?",
            (canonical_id, rg_id, now, oid),
        )
        conn.execute(
            """UPDATE prism_supplier_links
               SET canonical_id = ?, room_group_id = ?, evidence_json = ?, updated_at = ?
               WHERE kind = 'hotel' AND offer_id = ?""",
            (canonical_id, rg_id, canonical_json(group["evidence"]), now, oid),
        )

    # Composite-FK safe migration of supplier_hotel_mappings & supplier_room_mappings!
    # When a supplier's external hotel mapping moves to canonical_id, clear any old contradictory
    # child room mappings first (preserving rate plans by re-binding cleanly via sync_hotel_group_relational).
    for o in group["offers"]:
        sup_id = ensure_supplier(conn, o["supplier"], data_mode=data_mode, destination=dest_name, now=now)
        ext_hid = o["supplier_property_id"]
        shm = conn.execute(
            "SELECT mapping_id, canonical_property_id FROM prism_supplier_hotel_mappings WHERE supplier_id = ? AND external_hotel_id = ?",
            (sup_id, ext_hid),
        ).fetchone()
        if shm is not None and shm["canonical_property_id"] != canonical_id:
            # Check if any active offer for (supplier, ext_hid) STILL lives in the old canonical property!
            other_still_old = conn.execute(
                """SELECT 1 FROM prism_offers
                   WHERE kind = 'hotel' AND active = 1 AND supplier = ? AND supplier_entity_id = ?
                     AND canonical_id = ? LIMIT 1""",
                (o["supplier"], ext_hid, shm["canonical_property_id"]),
            ).fetchone()
            if other_still_old is None:
                # Rebind existing rate plans cleanly after updating supplier_hotel_mapping & supplier_room_mapping.
                old_srms = conn.execute(
                    "SELECT mapping_id, external_room_id FROM prism_supplier_room_mappings WHERE supplier_hotel_mapping_id = ?",
                    (shm["mapping_id"],),
                ).fetchall()
                # Temporarily save rate plans & quotes for offers moved under this supplier hotel mapping
                # by updating via safe re-sync only when no conflicting offers remain.
                # Note: ON DELETE CASCADE on prism_hotel_rate_plans -> preserve dated quotes before re-creating!
                saved_rps = []
                for srm in old_srms:
                    rps = conn.execute(
                        "SELECT * FROM prism_hotel_rate_plans WHERE supplier_room_mapping_id = ?",
                        (srm["mapping_id"],),
                    ).fetchall()
                    for rp in rps:
                        qs = [dict(q) for q in conn.execute("SELECT * FROM prism_hotel_rate_quotes WHERE rate_plan_id = ?", (rp["rate_plan_id"],)).fetchall()]
                        pcs = [dict(p) for p in conn.execute("SELECT * FROM prism_price_components WHERE offer_kind = 'hotel_rate_plan' AND offer_ref_id = ?", (rp["rate_plan_id"],)).fetchall()]
                        saved_rps.append((srm["external_room_id"], dict(rp), qs, pcs))
                conn.execute("DELETE FROM prism_supplier_room_mappings WHERE supplier_hotel_mapping_id = ?", (shm["mapping_id"],))
                conn.execute(
                    """UPDATE prism_supplier_hotel_mappings
                       SET canonical_property_id = ?, mapping_status = 'operator_override',
                           locked_by_operator = 1, mapping_version = mapping_version + 1, updated_at = ?
                       WHERE mapping_id = ?""",
                    (canonical_id, now, shm["mapping_id"]),
                )
                # Re-sync room mappings, then restore exact preserved rate plans & dated quotes!
                sync_hotel_group_relational(
                    conn, canonical_id=canonical_id, group=group, data_mode=data_mode,
                    dataset_profile=dataset_profile, now=now, record_match_evidence=False,
                )
                for ext_rid, rp, qs, pcs in saved_rps:
                    new_srm = conn.execute(
                        "SELECT mapping_id FROM prism_supplier_room_mappings WHERE supplier_hotel_mapping_id = ? AND external_room_id = ?",
                        (shm["mapping_id"], ext_rid),
                    ).fetchone()
                    if new_srm is None:
                        continue
                    conn.execute(
                        """INSERT OR IGNORE INTO prism_hotel_rate_plans
                           (rate_plan_id, offer_id, supplier_room_mapping_id, external_rate_plan_id, meal_plan,
                            cancellation_policy_id, payment_policy_id, currency, minimum_stay, maximum_stay,
                            occupancy_conditions_json, refundable_status, booking_conditions_json, active_status,
                            source_version, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            rp["rate_plan_id"], rp["offer_id"], new_srm["mapping_id"], rp["external_rate_plan_id"],
                            rp["meal_plan"], rp["cancellation_policy_id"], rp["payment_policy_id"], rp["currency"],
                            rp["minimum_stay"], rp["maximum_stay"], rp["occupancy_conditions_json"], rp["refundable_status"],
                            rp["booking_conditions_json"], rp["active_status"], rp["source_version"], rp["created_at"], now,
                        ),
                    )
                    for q in qs:
                        conn.execute(
                            """INSERT OR IGNORE INTO prism_hotel_rate_quotes
                               (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
                                base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                                currency, available_inventory, availability_status, restrictions_json,
                                quoted_at, expires_at, source_type, quote_version)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (
                                q["rate_plan_id"], q["stay_date"], q["checkout_date"], q["guest_occupancy"], q["pricing_unit"],
                                q["base_amount"], q["mandatory_taxes"], q["mandatory_fees"], q["discount_amount"], q["total_payable_amount"],
                                q["currency"], q["available_inventory"], q["availability_status"], q["restrictions_json"],
                                q["quoted_at"], q["expires_at"], q["source_type"], q["quote_version"],
                            ),
                        )
                    for pc in pcs:
                        conn.execute(
                            """INSERT INTO prism_price_components
                               (offer_kind, offer_ref_id, component_type, amount_minor, currency, payment_timing, obligation, description)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                            (pc["offer_kind"], pc["offer_ref_id"], pc["component_type"], pc["amount_minor"], pc["currency"], pc["payment_timing"], pc["obligation"], pc["description"]),
                        )

    sync_hotel_group_relational(
        conn, canonical_id=canonical_id, group=group, data_mode=data_mode,
        dataset_profile=dataset_profile, now=now, record_match_evidence=False,
    )

    # Prune empty room groups under this canonical property
    for rg in conn.execute("SELECT room_group_id FROM prism_room_groups WHERE canonical_property_id = ?", (canonical_id,)).fetchall():
        in_use = conn.execute(
            "SELECT 1 FROM prism_offers WHERE active = 1 AND room_group_id = ? LIMIT 1", (rg["room_group_id"],)
        ).fetchone()
        if in_use is None:
            conn.execute("DELETE FROM prism_room_groups WHERE room_group_id = ?", (rg["room_group_id"],))


def _rebuild_experience_canonical(
    conn: sqlite3.Connection,
    experience_group_id: str,
    *,
    now: str,
    override_name: str | None = None,
    operator_note: str | None = None,
) -> None:
    rows = conn.execute(
        "SELECT offer_id, data_mode, dataset_profile, normalized_json FROM prism_offers "
        "WHERE kind = 'experience' AND active = 1 AND canonical_id = ? ORDER BY offer_id",
        (experience_group_id,),
    ).fetchall()
    if not rows:
        conn.execute("DELETE FROM prism_experience_groups WHERE experience_group_id = ?", (experience_group_id,))
        return

    offers = [json.loads(r["normalized_json"]) for r in rows]
    group = build_experience_group(offers, group_id=experience_group_id)
    if override_name:
        group["name"] = override_name
    evidence = list(group["evidence"])
    if operator_note and operator_note not in evidence:
        evidence.insert(0, operator_note)
    group["evidence"] = evidence

    anchor = min(group["offers"], key=lambda o: (o.get("duration_minutes") or float("inf"), o["id"]))
    dest_name = offer_destination(anchor)
    coords = next((pin for o in group["offers"] if (pin := coordinates(o)) is not None), None)
    lat, lng = coords if coords is not None else (None, None)
    data_mode = rows[0]["data_mode"]
    dataset_profile = rows[0]["dataset_profile"]

    conn.execute(
        """INSERT INTO prism_experience_groups
           (experience_group_id, destination, canonical_name, normalized_attraction, anchor_offer_id,
            lat, lng, confidence, evidence_json, relations_json, traveler_explanation,
            data_mode, version, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
           ON CONFLICT(experience_group_id) DO UPDATE SET
               destination = excluded.destination,
               canonical_name = COALESCE(?, prism_experience_groups.canonical_name),
               normalized_attraction = COALESCE(?, prism_experience_groups.normalized_attraction),
               anchor_offer_id = excluded.anchor_offer_id,
               confidence = excluded.confidence,
               evidence_json = excluded.evidence_json,
               relations_json = excluded.relations_json,
               traveler_explanation = excluded.traveler_explanation,
               version = prism_experience_groups.version + 1,
               updated_at = excluded.updated_at""",
        (
            experience_group_id, dest_name, group["name"], fold_text(group["name"]),
            anchor["id"], lat, lng, group["confidence"], canonical_json(group["evidence"]),
            canonical_json(group["relations"]), group.get("traveler_explanation"),
            data_mode, now, now,
            override_name, fold_text(override_name) if override_name else None,
        ),
    )
    for o in group["offers"]:
        conn.execute(
            "UPDATE prism_offers SET canonical_id = ?, updated_at = ? WHERE offer_id = ?",
            (experience_group_id, now, o["id"]),
        )
        conn.execute(
            "UPDATE prism_supplier_links SET canonical_id = ?, evidence_json = ?, updated_at = ? WHERE kind = 'experience' AND offer_id = ?",
            (experience_group_id, canonical_json(group["evidence"]), now, o["id"]),
        )
    sync_experience_group_relational(
        conn, experience_group_id=experience_group_id, group=group,
        data_mode=data_mode, dataset_profile=dataset_profile, now=now, record_match_evidence=False,
    )


def _lock_supplier_links(
    conn: sqlite3.Connection,
    offer_ids: list[str],
    *,
    match_status: str,
    now: str,
) -> None:
    for oid in offer_ids:
        conn.execute(
            """UPDATE prism_supplier_links
               SET match_status = ?, locked_by_operator = 1, version = version + 1, updated_at = ?
               WHERE offer_id = ?""",
            (match_status, now, oid),
        )
        o_row = conn.execute("SELECT kind, supplier_id, supplier_entity_id FROM prism_offers WHERE offer_id = ?", (oid,)).fetchone()
        if o_row is None:
            continue
        if o_row["kind"] == "hotel" and o_row["supplier_id"]:
            conn.execute(
                """UPDATE prism_supplier_hotel_mappings
                   SET mapping_status = ?, locked_by_operator = 1, mapping_version = mapping_version + 1, updated_at = ?
                   WHERE supplier_id = ? AND external_hotel_id = ?""",
                (match_status, now, o_row["supplier_id"], o_row["supplier_entity_id"]),
            )
        elif o_row["kind"] == "experience":
            conn.execute(
                """UPDATE prism_supplier_experience_mappings
                   SET mapping_status = ?, locked_by_operator = 1, mapping_version = mapping_version + 1, updated_at = ?
                   WHERE offer_id = ?""",
                (match_status, now, oid),
            )


def _record_human_pair_decision(
    conn: sqlite3.Connection,
    entity_type: str,
    left_id: str,
    right_id: str,
    classification: str,
    reason_codes: list[str],
    actor: str,
    now: str,
    *,
    candidate_id: str | None = None,
) -> str:
    lid, rid = sorted((left_id, right_id))
    if candidate_id is None:
        row = conn.execute(
            "SELECT candidate_id FROM prism_match_candidates WHERE entity_type = ? AND left_record_id = ? AND right_record_id = ?",
            (entity_type, lid, rid),
        ).fetchone()
        if row is not None:
            candidate_id = row["candidate_id"]
        else:
            candidate_id = f"cand-{entity_type[0]}-{canonical_hash({'l': lid, 'r': rid})[:12]}"
            conn.execute(
                """INSERT INTO prism_match_candidates
                   (candidate_id, entity_type, left_record_id, right_record_id, generation_method, status, created_at)
                   VALUES (?, ?, ?, ?, 'operator_action', 'reviewed', ?)""",
                (candidate_id, entity_type, lid, rid, now),
            )
    conn.execute("UPDATE prism_match_candidates SET status = 'reviewed' WHERE candidate_id = ?", (candidate_id,))
    max_v = conn.execute(
        "SELECT COALESCE(MAX(decision_version), 0) FROM prism_entity_match_decisions WHERE candidate_id = ?",
        (candidate_id,),
    ).fetchone()[0]
    dec_id = "dec-op-" + uuid.uuid4().hex[:10]
    conn.execute(
        """INSERT INTO prism_entity_match_decisions
           (decision_id, candidate_id, match_classification, confidence, reason_codes_json,
            decision_source, reviewer_id, decision_version, decided_at)
           VALUES (?, ?, ?, 1.0, ?, 'human_reviewer', ?, ?, ?)""",
        (dec_id, candidate_id, classification, canonical_json(reason_codes), actor, max_v + 1, now),
    )
    return dec_id


def _record_mapping_history(
    conn: sqlite3.Connection,
    *,
    entity_type: str,
    offer_id: str,
    prev_cid: str | None,
    new_cid: str,
    change_type: str,
    actor: str,
    reason: str,
    now: str,
) -> None:
    o_row = conn.execute("SELECT supplier_id, supplier_entity_id FROM prism_offers WHERE offer_id = ?", (offer_id,)).fetchone()
    sup_id = o_row["supplier_id"] if o_row else None
    ext_id = o_row["supplier_entity_id"] if o_row else offer_id
    conn.execute(
        """INSERT INTO prism_entity_mapping_history
           (entity_type, supplier_id, external_id, previous_canonical_id, new_canonical_id,
            change_type, actor, reason, changed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (entity_type, sup_id, ext_id, prev_cid, new_cid, change_type, actor, reason, now),
    )


def _insert_operator_audit(
    conn: sqlite3.Connection,
    *,
    entity_id: str,
    action: str,
    before_payload: dict[str, Any],
    after_payload: dict[str, Any],
    actor: str,
    now: str,
) -> int:
    cur = conn.execute(
        """INSERT INTO prism_audit_log
           (entity_type, entity_id, action, before_json, after_json, actor, created_at)
           VALUES ('operator_mapping', ?, ?, ?, ?, ?, ?)""",
        (entity_id, action, canonical_json(before_payload), canonical_json(after_payload), actor, now),
    )
    return int(cur.lastrowid)


# ------------------------------------------------------------------ Overview, Queue & Detail Queries

def get_operator_overview() -> dict[str, Any]:
    """Real SQLite overview metrics for the Inventory Operator Console (Section 14)."""
    repo.ensure_schema()
    with connect() as conn:
        pending_total = conn.execute("SELECT COUNT(*) FROM prism_match_review_queue WHERE status = 'pending'").fetchone()[0]
        by_type = {
            r["entity_type"]: r["cnt"]
            for r in conn.execute(
                "SELECT entity_type, COUNT(*) AS cnt FROM prism_match_review_queue WHERE status = 'pending' GROUP BY entity_type"
            ).fetchall()
        }
        deferred_count = conn.execute(
            "SELECT COUNT(*) FROM prism_match_review_queue WHERE status = 'pending' AND resolution_action IN ('defer_review', 'mark_unresolved')"
        ).fetchone()[0]
        resolved_total = conn.execute("SELECT COUNT(*) FROM prism_match_review_queue WHERE status != 'pending'").fetchone()[0]
        recent_resolved = [
            dict(r)
            for r in conn.execute(
                """SELECT review_id, entity_type, resolution_action, status, reviewer_notes, resolved_at
                   FROM prism_match_review_queue
                   WHERE status != 'pending'
                   ORDER BY resolved_at DESC LIMIT 8"""
            ).fetchall()
        ]
        quarantined_total = conn.execute("SELECT COUNT(*) FROM prism_quarantine WHERE disposition = 'quarantined'").fetchone()[0]
        recent_quarantine = [
            {
                "id": q["id"],
                "run_id": q["run_id"],
                "kind": q["kind"],
                "external_id": q["external_id"],
                "supplier": q["supplier"],
                "disposition": q["disposition"],
                "reason_codes": json.loads(q["reason_codes_json"] or "[]"),
                "messages": json.loads(q["messages_json"] or "[]"),
                "created_at": q["created_at"],
            }
            for q in conn.execute(
                "SELECT * FROM prism_quarantine ORDER BY id DESC LIMIT 12"
            ).fetchall()
        ]
        locked_links = conn.execute("SELECT COUNT(*) FROM prism_supplier_links WHERE locked_by_operator = 1").fetchone()[0]

        # Data quality counts derived from persisted offers & canonical properties
        missing_coords = conn.execute(
            "SELECT COUNT(*) FROM prism_canonical_properties WHERE active_status = 'active' AND (lat IS NULL OR lng IS NULL)"
        ).fetchone()[0]
        missing_address = conn.execute(
            "SELECT COUNT(*) FROM prism_canonical_properties WHERE active_status = 'active' AND (address IS NULL OR trim(address) = '')"
        ).fetchone()[0]
        missing_room_attrs = conn.execute(
            "SELECT COUNT(*) FROM prism_room_groups WHERE active_status = 'active' AND (normalized_bed IS NULL OR occupancy IS NULL OR category IS NULL)"
        ).fetchone()[0]
        incomplete_exp = conn.execute(
            "SELECT COUNT(*) FROM prism_experience_variants WHERE active_status = 'active' AND (transfer_included IS NULL OR duration_minutes IS NULL)"
        ).fetchone()[0]
        rev = _get_catalogue_revision(conn)

        # Count saved itineraries with any stale offers
        stale_itins = 0
        for row in conn.execute("SELECT * FROM prism_itineraries").fetchall():
            view = repo._itinerary_view(conn, row)
            if view["stale_offers"]:
                stale_itins += 1

    return {
        "catalogue_revision": rev,
        "algorithm_version": ALGORITHM_VERSION,
        "authorization": operator_auth_status(),
        "supported_date_range": repo.get_supported_date_range(),
        "counts": {
            "pending_reviews": pending_total,
            "uncertain_hotels": by_type.get("hotel", 0),
            "uncertain_rooms": by_type.get("room", 0),
            "uncertain_experiences": by_type.get("experience", 0),
            "deferred_or_unresolved": deferred_count,
            "resolved_reviews": resolved_total,
            "quarantined_records": quarantined_total,
            "locked_mappings": locked_links,
            "itineraries_requiring_revalidation": stale_itins,
        },
        "data_quality": {
            "missing_coordinates": missing_coords,
            "missing_address": missing_address,
            "missing_room_attributes": missing_room_attrs,
            "incomplete_experience_inclusions": incomplete_exp,
        },
        "recently_resolved": recent_resolved,
        "recent_quarantine": recent_quarantine,
    }


def list_review_queue(
    *,
    destination: str | None = None,
    supplier: str | None = None,
    entity_type: str | None = None,
    status: str | None = "pending",
    min_confidence: float | None = None,
    max_confidence: float | None = None,
    contradiction_type: str | None = None,
    data_quality_issue: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Filterable, paginated operator match review queue backed by live SQLite records (Section 15)."""
    repo.ensure_schema()
    where = ["1 = 1"]
    params: list[Any] = []

    if status and status != "all":
        if status == "resolved":
            where.append("q.status != 'pending'")
        elif status == "deferred":
            where.append("q.status = 'pending' AND q.resolution_action = 'defer_review'")
        elif status == "unresolved":
            where.append("q.status = 'pending' AND q.resolution_action = 'mark_unresolved'")
        else:
            where.append("q.status = ?")
            params.append(status)
    if entity_type and entity_type != "all":
        where.append("q.entity_type = ?")
        params.append(entity_type)

    with connect() as conn:
        cat_rev = _get_catalogue_revision(conn)
        rows = conn.execute(
            f"""SELECT q.*, c.left_record_id, c.right_record_id, c.generation_method,
                       e.name_similarity, e.address_similarity, e.geo_distance_m,
                       e.conflicting_evidence_json, e.evidence_details_json, e.decision_score, e.algorithm_version
                FROM prism_match_review_queue q
                JOIN prism_match_candidates c ON c.candidate_id = q.candidate_id
                LEFT JOIN prism_match_evidence e ON e.candidate_id = q.candidate_id
                WHERE {' AND '.join(where)}
                ORDER BY CASE q.status WHEN 'pending' THEN 0 ELSE 1 END,
                         CASE q.priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END,
                         q.created_at DESC""",
            params,
        ).fetchall()

        all_dests: set[str] = set()
        all_suppliers: set[str] = set()
        all_contradictions: set[str] = set()
        enriched: list[dict[str, Any]] = []

        for r in rows:
            left_rec = _load_offer_record(conn, r["left_record_id"])
            right_rec = _load_offer_record(conn, r["right_record_id"])
            if left_rec is None or right_rec is None:
                continue
            lo, ro = left_rec["offer"], right_rec["offer"]
            ldest, rdest = left_rec["row"]["destination"], right_rec["row"]["destination"]
            lsup, rsup = left_rec["row"]["supplier"], right_rec["row"]["supplier"]
            all_dests.update(d for d in (ldest, rdest) if d)
            all_suppliers.update(s for s in (lsup, rsup) if s)

            live_ev = _evaluate_pair_live(r["entity_type"], lo, ro)
            reason_codes = live_ev.get("reason_codes") or []
            contradiction_codes = [c for c in reason_codes if "CONFLICT" in c or "DIFFERENCE" in c or "DIVERGENCE" in c]
            missing_attrs = live_ev.get("missing_attributes") or []
            if r["entity_type"] == "experience":
                missing_attrs = (live_ev.get("fingerprint") or {}).get("unknown") or []
            all_contradictions.update(contradiction_codes)

            score = live_ev.get("decision_score") if live_ev.get("decision_score") is not None else r["decision_score"]
            eff_status = (
                "deferred" if r["status"] == "pending" and r["resolution_action"] == "defer_review"
                else "unresolved" if r["status"] == "pending" and r["resolution_action"] == "mark_unresolved"
                else r["status"]
            )

            # Apply rich filters cleanly
            if destination and destination.lower() not in {ldest.lower(), rdest.lower()}:
                continue
            if supplier and supplier.lower() not in {lsup.lower(), rsup.lower()}:
                continue
            if min_confidence is not None and (score is None or score < min_confidence):
                continue
            if max_confidence is not None and (score is None or score > max_confidence):
                continue
            if contradiction_type and contradiction_type not in reason_codes:
                continue
            if data_quality_issue:
                if data_quality_issue == "missing_coordinates" and "coordinates" not in missing_attrs and "MISSING_COORDINATES" not in reason_codes:
                    continue
                if data_quality_issue == "missing_address" and "address" not in missing_attrs and "MISSING_ADDRESS" not in reason_codes:
                    continue
                if data_quality_issue == "missing_room_attributes" and not ({"bed_configuration", "occupancy", "room_category"} & set(missing_attrs)):
                    continue
                if data_quality_issue == "incomplete_inclusions" and r["entity_type"] != "experience":
                    continue
            if q:
                needle = q.strip().lower()
                hay = " ".join(
                    str(v or "") for v in (
                        r["review_id"], lo.get("name"), ro.get("name"), lo.get("attraction"), ro.get("attraction"),
                        lsup, rsup, ldest, rdest, r["review_reason"], " ".join(reason_codes),
                    )
                ).lower()
                if needle not in hay:
                    continue

            l_ver = left_rec["link"]["version"] if left_rec["link"] is not None else 1
            r_ver = right_rec["link"]["version"] if right_rec["link"] is not None else 1
            enriched.append({
                "review_id": r["review_id"],
                "candidate_id": r["candidate_id"],
                "entity_type": r["entity_type"],
                "priority": r["priority"],
                "status": eff_status,
                "db_status": r["status"],
                "resolution_action": r["resolution_action"],
                "reviewer_notes": r["reviewer_notes"],
                "review_reason": r["review_reason"],
                "generation_method": r["generation_method"],
                "destination": ldest if ldest == rdest else f"{ldest} / {rdest}",
                "left_record_id": r["left_record_id"],
                "right_record_id": r["right_record_id"],
                "left_summary": {
                    "offer_id": r["left_record_id"],
                    "supplier": lsup,
                    "name": lo.get("name"),
                    "room_name": (lo.get("room") or {}).get("name"),
                    "canonical_id": left_rec["row"]["canonical_id"],
                    "room_group_id": left_rec["row"]["room_group_id"],
                    "locked_by_operator": bool(left_rec["link"]["locked_by_operator"]) if left_rec["link"] else False,
                },
                "right_summary": {
                    "offer_id": r["right_record_id"],
                    "supplier": rsup,
                    "name": ro.get("name"),
                    "room_name": (ro.get("room") or {}).get("name"),
                    "canonical_id": right_rec["row"]["canonical_id"],
                    "room_group_id": right_rec["row"]["room_group_id"],
                    "locked_by_operator": bool(right_rec["link"]["locked_by_operator"]) if right_rec["link"] else False,
                },
                "proposed_canonical_id": left_rec["row"]["canonical_id"],
                "currently_same_canonical": (
                    left_rec["row"]["room_group_id"] == right_rec["row"]["room_group_id"]
                    if r["entity_type"] == "room"
                    else left_rec["row"]["canonical_id"] == right_rec["row"]["canonical_id"]
                ),
                "match_classification": live_ev.get("display_classification") or live_ev.get("classification"),
                "decision_score": score,
                "name_similarity": live_ev.get("name_similarity"),
                "address_similarity": live_ev.get("address_similarity"),
                "geo_distance_m": live_ev.get("geo_distance_m"),
                "reason_codes": reason_codes,
                "contradiction_codes": contradiction_codes,
                "conflicting_evidence": live_ev.get("conflicting_evidence") or json.loads(r["conflicting_evidence_json"] or "[]"),
                "missing_attributes": missing_attrs,
                "evidence": live_ev.get("evidence") or json.loads(r["evidence_details_json"] or "[]"),
                "expected_revision": cat_rev,
                "mapping_version_pair": [l_ver, r_ver],
                "created_at": r["created_at"],
                "resolved_at": r["resolved_at"],
            })

    total = len(enriched)
    page_items = enriched[offset : offset + limit]
    return {
        "catalogue_revision": cat_rev,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": page_items,
        "available_filters": {
            "destinations": sorted(all_dests),
            "suppliers": sorted(all_suppliers),
            "contradiction_types": sorted(all_contradictions),
        },
    }


def get_review_detail(review_id: str) -> dict[str, Any]:
    """Return full side-by-side Record A vs Record B inspection payload and operator-facing evidence (Section 16 & 22)."""
    repo.ensure_schema()
    with connect() as conn:
        row = conn.execute(
            """SELECT q.*, c.left_record_id, c.right_record_id, c.generation_method
               FROM prism_match_review_queue q
               JOIN prism_match_candidates c ON c.candidate_id = q.candidate_id
               WHERE q.review_id = ?""",
            (review_id,),
        ).fetchone()
        if row is None:
            raise LookupError(f"Unknown review queue item '{review_id}'.")

        left_rec = _load_offer_record(conn, row["left_record_id"])
        right_rec = _load_offer_record(conn, row["right_record_id"])
        if left_rec is None or right_rec is None:
            raise LookupError(f"Review item '{review_id}' references missing supplier offer records.")

        cat_rev = _get_catalogue_revision(conn)
        live_ev = _evaluate_pair_live(row["entity_type"], left_rec["offer"], right_rec["offer"])

        decisions = [
            {
                "decision_id": d["decision_id"],
                "classification": d["match_classification"],
                "confidence": d["confidence"],
                "reason_codes": json.loads(d["reason_codes_json"] or "[]"),
                "decision_source": d["decision_source"],
                "reviewer_id": d["reviewer_id"],
                "decision_version": d["decision_version"],
                "decided_at": d["decided_at"],
            }
            for d in conn.execute(
                "SELECT * FROM prism_entity_match_decisions WHERE candidate_id = ? ORDER BY decision_version DESC, decided_at DESC",
                (row["candidate_id"],),
            ).fetchall()
        ]
        history = [
            dict(h)
            for h in conn.execute(
                """SELECT * FROM prism_entity_mapping_history
                   WHERE external_id IN (?, ?)
                   ORDER BY changed_at DESC, id DESC LIMIT 20""",
                (left_rec["row"]["supplier_entity_id"], right_rec["row"]["supplier_entity_id"]),
            ).fetchall()
        ]
        affected_itins = _find_itineraries_requiring_revalidation(
            conn, {row["left_record_id"], row["right_record_id"]}
        )

    eff_status = (
        "deferred" if row["status"] == "pending" and row["resolution_action"] == "defer_review"
        else "unresolved" if row["status"] == "pending" and row["resolution_action"] == "mark_unresolved"
        else row["status"]
    )
    return {
        "review_id": row["review_id"],
        "candidate_id": row["candidate_id"],
        "entity_type": row["entity_type"],
        "priority": row["priority"],
        "status": eff_status,
        "db_status": row["status"],
        "resolution_action": row["resolution_action"],
        "reviewer_notes": row["reviewer_notes"],
        "review_reason": row["review_reason"],
        "generation_method": row["generation_method"],
        "created_at": row["created_at"],
        "resolved_at": row["resolved_at"],
        "catalogue_revision": cat_rev,
        "expected_revision": cat_rev,
        "record_a": _serialize_side_record(left_rec),
        "record_b": _serialize_side_record(right_rec),
        "matching_evidence": {
            "algorithm_version": live_ev.get("algorithm_version", ALGORITHM_VERSION),
            "proposed_classification": live_ev.get("display_classification") or live_ev.get("classification"),
            "decision_score": live_ev.get("decision_score"),
            "score_note": live_ev.get("score_note") or "Heuristic similarity score; not a calibrated probability.",
            "name_similarity": live_ev.get("name_similarity"),
            "address_similarity": live_ev.get("address_similarity"),
            "geo_distance_m": live_ev.get("geo_distance_m"),
            "matching_attributes": live_ev.get("matching_attributes") or [],
            "conflicting_attributes": live_ev.get("conflicting_attributes") or [],
            "missing_attributes": live_ev.get("missing_attributes") or [],
            "applied_hard_rules": live_ev.get("applied_hard_rules") or [],
            "reason_codes": live_ev.get("reason_codes") or [],
            "conflicting_evidence": live_ev.get("conflicting_evidence") or [],
            "evidence": live_ev.get("evidence") or [],
            "traveler_explanation": live_ev.get("traveler_explanation"),
            "fingerprint": live_ev.get("fingerprint"),
            "field_comparisons": live_ev.get("field_comparisons") or [],
        },
        "decision_history": decisions,
        "mapping_history": history,
        "affected_itineraries": affected_itins,
    }


def list_canonical_entities(
    *,
    entity_type: str = "hotel",
    destination: str | None = None,
    q: str | None = None,
    limit: int = 30,
    offset: int = 0,
) -> dict[str, Any]:
    """List canonical hotel/experience entities with their member offers for Merge/Split/Relink workflows."""
    repo.ensure_schema()
    with connect() as conn:
        cat_rev = _get_catalogue_revision(conn)
        if entity_type == "experience":
            where = ["active_status = 'active'"]
            params: list[Any] = []
            if destination:
                where.append("lower(destination) = lower(?)")
                params.append(destination)
            if q:
                where.append("(lower(canonical_name) LIKE lower(?) OR lower(experience_group_id) LIKE lower(?))")
                params.extend([f"%{q}%", f"%{q}%"])
            total = conn.execute(f"SELECT COUNT(*) FROM prism_experience_groups WHERE {' AND '.join(where)}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT experience_group_id AS id, canonical_name AS name, destination, confidence, version FROM prism_experience_groups WHERE {' AND '.join(where)} ORDER BY canonical_name LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            items = []
            for r in rows:
                offs = [
                    dict(o) for o in conn.execute(
                        "SELECT offer_id, supplier, supplier_entity_id, total_price, active FROM prism_offers WHERE kind = 'experience' AND active = 1 AND canonical_id = ? ORDER BY offer_id",
                        (r["id"],),
                    ).fetchall()
                ]
                items.append({**dict(r), "entity_type": "experience", "offer_count": len(offs), "offers": offs})
        else:
            where = ["active_status = 'active'"]
            params = []
            if destination:
                where.append("lower(destination) = lower(?)")
                params.append(destination)
            if q:
                where.append("(lower(canonical_name) LIKE lower(?) OR lower(canonical_id) LIKE lower(?) OR lower(COALESCE(address,'')) LIKE lower(?))")
                params.extend([f"%{q}%", f"%{q}%", f"%{q}%"])
            total = conn.execute(f"SELECT COUNT(*) FROM prism_canonical_properties WHERE {' AND '.join(where)}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT canonical_id AS id, canonical_name AS name, destination, address, confidence, version FROM prism_canonical_properties WHERE {' AND '.join(where)} ORDER BY canonical_name LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            items = []
            for r in rows:
                offs = [
                    dict(o) for o in conn.execute(
                        "SELECT offer_id, supplier, supplier_entity_id, room_group_id, total_price, active FROM prism_offers WHERE kind = 'hotel' AND active = 1 AND canonical_id = ? ORDER BY offer_id",
                        (r["id"],),
                    ).fetchall()
                ]
                rgs = [
                    dict(g) for g in conn.execute(
                        "SELECT room_group_id, category, normalized_bed, occupancy FROM prism_room_groups WHERE canonical_property_id = ? ORDER BY room_group_id",
                        (r["id"],),
                    ).fetchall()
                ]
                items.append({**dict(r), "entity_type": "hotel", "offer_count": len(offs), "offers": offs, "room_groups": rgs})

    return {"catalogue_revision": cat_rev, "total": total, "limit": limit, "offset": offset, "items": items}


# ------------------------------------------------------------------ Transactional Operator Mutations (Sections 17–20)

def resolve_review(
    review_id: str,
    *,
    action: str,
    reason: str | None,
    expected_revision: int | None,
    actor: str,
    target_canonical_id: str | None = None,
) -> dict[str, Any]:
    """Transactionally resolve a review queue item and propagate canonical updates + locks + audit."""
    repo.ensure_schema()
    valid_actions = {
        "confirm_equivalent", "keep_separate", "merge", "split", "relink",
        "mark_unresolved", "defer_review",
        # Legacy aliases kept backward compatible with earlier endpoint tests
        "approved", "rejected", "merged",
    }
    if action not in valid_actions:
        raise OperatorValidationError(f"Unsupported operator action '{action}'.")

    # Normalize aliases
    canonical_action = {
        "approved": "confirm_equivalent",
        "merged": "merge",
        "rejected": "keep_separate",
    }.get(action, action)

    consequential = canonical_action in {"confirm_equivalent", "keep_separate", "merge", "split", "relink"}
    cleaned_reason = (reason or "").strip()
    if consequential and not cleaned_reason:
        raise OperatorValidationError("A non-empty reason is required for consequential mapping changes.")

    now = _now()
    with connect(immediate=True) as conn:
        cat_rev = _get_catalogue_revision(conn)
        if expected_revision is not None and expected_revision != cat_rev:
            raise OperatorConflict(
                f"Stale catalogue revision: expected {expected_revision}, current is {cat_rev}. Reload before committing.",
                current_revision=cat_rev,
            )

        qrow = conn.execute(
            """SELECT q.*, c.left_record_id, c.right_record_id
               FROM prism_match_review_queue q
               JOIN prism_match_candidates c ON c.candidate_id = q.candidate_id
               WHERE q.review_id = ?""",
            (review_id,),
        ).fetchone()
        if qrow is None:
            raise LookupError(f"Unknown review queue item '{review_id}'.")

        etype = qrow["entity_type"]
        lid, rid = qrow["left_record_id"], qrow["right_record_id"]
        left_rec = _load_offer_record(conn, lid)
        right_rec = _load_offer_record(conn, rid)
        if left_rec is None or right_rec is None:
            raise LookupError("One or both supplier offers referenced by this review no longer exist.")

        # Defer or Mark Unresolved: keep status='pending' with explicit resolution_action, zero mapping mutation!
        if canonical_action in {"mark_unresolved", "defer_review"}:
            conn.execute(
                """UPDATE prism_match_review_queue
                   SET status = 'pending', resolution_action = ?, reviewer_notes = ?
                   WHERE review_id = ?""",
                (canonical_action, cleaned_reason or f"Marked {canonical_action}", review_id),
            )
            audit_id = _insert_operator_audit(
                conn,
                entity_id=review_id,
                action=canonical_action,
                before_payload={"review_id": review_id, "status": qrow["status"], "resolution_action": qrow["resolution_action"]},
                after_payload={"review_id": review_id, "status": "pending", "resolution_action": canonical_action, "reason": cleaned_reason},
                actor=actor,
                now=now,
            )
            return {
                "review_id": review_id,
                "audit_id": audit_id,
                "action": canonical_action,
                "status": "deferred" if canonical_action == "defer_review" else "unresolved",
                "catalogue_revision": cat_rev,
                "itineraries_requiring_revalidation": [],
            }

        l_cid = left_rec["row"]["canonical_id"]
        r_cid = right_rec["row"]["canonical_id"]
        l_rg = left_rec["row"]["room_group_id"]
        r_rg = right_rec["row"]["room_group_id"]

        # Gather all offers in both groups for clean snapshot & transactional updates.
        affected_offer_ids: set[str] = {lid, rid}
        if etype in ("hotel", "experience"):
            for cid in {l_cid, r_cid}:
                for o in conn.execute("SELECT offer_id FROM prism_offers WHERE active = 1 AND canonical_id = ?", (cid,)).fetchall():
                    affected_offer_ids.add(o["offer_id"])
        before_state = _snapshot_offer_mappings(conn, sorted(affected_offer_ids))
        before_state["review_queue"] = {
            "review_id": review_id,
            "status": qrow["status"],
            "resolution_action": qrow["resolution_action"],
            "reviewer_notes": qrow["reviewer_notes"],
            "resolved_at": qrow["resolved_at"],
        }

        if canonical_action in {"confirm_equivalent", "merge"}:
            # Validate cross-destination & cross-property guards!
            if left_rec["row"]["destination"].lower() != right_rec["row"]["destination"].lower():
                raise OperatorValidationError(
                    f"Cannot merge entities from different destinations ({left_rec['row']['destination']} vs {right_rec['row']['destination']})."
                )
            if etype == "room":
                if l_cid != r_cid:
                    raise OperatorValidationError(
                        f"Cannot merge rooms belonging to different canonical properties ({l_cid} vs {r_cid})."
                    )
                target_rg = l_rg or f"room-{lid}"
                # Move all offers in right's room group into target_rg under l_cid
                moved = [
                    r["offer_id"]
                    for r in conn.execute("SELECT offer_id FROM prism_offers WHERE active = 1 AND room_group_id = ?", (r_rg,)).fetchall()
                ] if r_rg else [rid]
                for oid in moved:
                    conn.execute("UPDATE prism_offers SET room_group_id = ?, updated_at = ? WHERE offer_id = ?", (target_rg, now, oid))
                    conn.execute("UPDATE prism_supplier_links SET room_group_id = ?, updated_at = ? WHERE offer_id = ?", (target_rg, now, oid))
                    _record_mapping_history(conn, entity_type="room", offer_id=oid, prev_cid=r_rg, new_cid=target_rg, change_type="manual_merge", actor=actor, reason=cleaned_reason, now=now)
                _lock_supplier_links(conn, list({lid, *moved}), match_status="operator_override", now=now)
                _rebuild_hotel_canonical(conn, l_cid, now=now, operator_note=f"Operator confirmed compatible room group ({cleaned_reason}).", operator_reason_code="OPERATOR_CONFIRMED")
                _record_human_pair_decision(conn, "room", lid, rid, "equivalent", ["OPERATOR_CONFIRMED"], actor, now, candidate_id=qrow["candidate_id"])
            elif etype == "hotel":
                target_cid = target_canonical_id or l_cid
                source_cid = r_cid if target_cid == l_cid else l_cid
                if source_cid != target_cid:
                    moved = [
                        r["offer_id"]
                        for r in conn.execute("SELECT offer_id FROM prism_offers WHERE kind = 'hotel' AND active = 1 AND canonical_id = ?", (source_cid,)).fetchall()
                    ]
                    for oid in moved:
                        conn.execute("UPDATE prism_offers SET canonical_id = ?, updated_at = ? WHERE offer_id = ?", (target_cid, now, oid))
                        _record_mapping_history(conn, entity_type="hotel", offer_id=oid, prev_cid=source_cid, new_cid=target_cid, change_type="manual_merge", actor=actor, reason=cleaned_reason, now=now)
                    _lock_supplier_links(conn, sorted(affected_offer_ids), match_status="operator_override", now=now)
                    _rebuild_hotel_canonical(conn, target_cid, now=now, operator_note=f"Operator confirmed equivalent hotel ({cleaned_reason}).", operator_reason_code="OPERATOR_CONFIRMED")
                    _rebuild_hotel_canonical(conn, source_cid, now=now)
                else:
                    _lock_supplier_links(conn, [lid, rid], match_status="operator_override", now=now)
                    _rebuild_hotel_canonical(conn, target_cid, now=now, operator_note=f"Operator confirmed equivalent hotel ({cleaned_reason}).", operator_reason_code="OPERATOR_CONFIRMED")
                _record_human_pair_decision(conn, "hotel", lid, rid, "merge", ["OPERATOR_CONFIRMED"], actor, now, candidate_id=qrow["candidate_id"])
            else:
                target_cid = target_canonical_id or l_cid
                source_cid = r_cid if target_cid == l_cid else l_cid
                if source_cid != target_cid:
                    moved = [
                        r["offer_id"]
                        for r in conn.execute("SELECT offer_id FROM prism_offers WHERE kind = 'experience' AND active = 1 AND canonical_id = ?", (source_cid,)).fetchall()
                    ]
                    for oid in moved:
                        conn.execute("UPDATE prism_offers SET canonical_id = ?, updated_at = ? WHERE offer_id = ?", (target_cid, now, oid))
                        _record_mapping_history(conn, entity_type="experience", offer_id=oid, prev_cid=source_cid, new_cid=target_cid, change_type="manual_merge", actor=actor, reason=cleaned_reason, now=now)
                    _lock_supplier_links(conn, sorted(affected_offer_ids), match_status="operator_override", now=now)
                    _rebuild_experience_canonical(conn, target_cid, now=now, operator_note=f"Operator confirmed equivalent experience ({cleaned_reason}).")
                    _rebuild_experience_canonical(conn, source_cid, now=now)
                else:
                    _lock_supplier_links(conn, [lid, rid], match_status="operator_override", now=now)
                _record_human_pair_decision(conn, "experience", lid, rid, "equivalent", ["OPERATOR_CONFIRMED"], actor, now, candidate_id=qrow["candidate_id"])

            db_status = "merged" if canonical_action == "merge" else "approved"

        elif canonical_action in {"keep_separate", "split"}:
            # Ensure left and right sit in distinct canonical entities (splitting if currently merged!),
            # lock both links, and record human 'separate' pair decision so re-ingestion preserves it.
            if etype == "room":
                if l_rg and r_rg and l_rg == r_rg:
                    new_rg = f"room-split-{rid[:24]}"
                    conn.execute("UPDATE prism_offers SET room_group_id = ?, updated_at = ? WHERE offer_id = ?", (new_rg, now, rid))
                    conn.execute("UPDATE prism_supplier_links SET room_group_id = ?, updated_at = ? WHERE offer_id = ?", (new_rg, now, rid))
                    _record_mapping_history(conn, entity_type="room", offer_id=rid, prev_cid=l_rg, new_cid=new_rg, change_type="manual_split", actor=actor, reason=cleaned_reason, now=now)
                    _rebuild_hotel_canonical(conn, l_cid, now=now, operator_note=f"Operator kept room types separate ({cleaned_reason}).")
                _lock_supplier_links(conn, [lid, rid], match_status="manual_split", now=now)
                _record_human_pair_decision(conn, "room", lid, rid, "separate", ["OPERATOR_KEPT_SEPARATE"], actor, now, candidate_id=qrow["candidate_id"])
            elif etype == "hotel":
                if l_cid == r_cid:
                    new_cid = f"hotel-split-{rid[:24]}"
                    conn.execute("UPDATE prism_offers SET canonical_id = ?, room_group_id = NULL, updated_at = ? WHERE offer_id = ?", (new_cid, now, rid))
                    _record_mapping_history(conn, entity_type="hotel", offer_id=rid, prev_cid=l_cid, new_cid=new_cid, change_type="manual_split", actor=actor, reason=cleaned_reason, now=now)
                    _rebuild_hotel_canonical(conn, l_cid, now=now, operator_note=f"Operator kept hotels separate ({cleaned_reason}).")
                    _rebuild_hotel_canonical(conn, new_cid, now=now, operator_note=f"Operator split from {l_cid} ({cleaned_reason}).")
                else:
                    _rebuild_hotel_canonical(conn, l_cid, now=now, operator_note=f"Operator kept separate from {r_cid} ({cleaned_reason}).")
                    _rebuild_hotel_canonical(conn, r_cid, now=now, operator_note=f"Operator kept separate from {l_cid} ({cleaned_reason}).")
                _lock_supplier_links(conn, [lid, rid], match_status="manual_split", now=now)
                _record_human_pair_decision(conn, "hotel", lid, rid, "separate", ["OPERATOR_KEPT_SEPARATE"], actor, now, candidate_id=qrow["candidate_id"])
            else:
                if l_cid == r_cid:
                    new_cid = f"experience-split-{rid[:24]}"
                    conn.execute("UPDATE prism_offers SET canonical_id = ?, updated_at = ? WHERE offer_id = ?", (new_cid, now, rid))
                    _record_mapping_history(conn, entity_type="experience", offer_id=rid, prev_cid=l_cid, new_cid=new_cid, change_type="manual_split", actor=actor, reason=cleaned_reason, now=now)
                    _rebuild_experience_canonical(conn, l_cid, now=now, operator_note=f"Operator kept experiences separate ({cleaned_reason}).")
                    _rebuild_experience_canonical(conn, new_cid, now=now, operator_note=f"Operator split from {l_cid} ({cleaned_reason}).")
                _lock_supplier_links(conn, [lid, rid], match_status="manual_split", now=now)
                _record_human_pair_decision(conn, "experience", lid, rid, "separate", ["OPERATOR_KEPT_SEPARATE"], actor, now, candidate_id=qrow["candidate_id"])

            db_status = "split" if canonical_action == "split" else "rejected"

        else:  # relink
            if not target_canonical_id:
                raise OperatorValidationError("target_canonical_id is required for relink action.")
            return _relink_in_tx(
                conn,
                entity_type=etype,
                offer_id=rid,
                target_canonical_id=target_canonical_id,
                reason=cleaned_reason,
                actor=actor,
                now=now,
                review_id=review_id,
                candidate_id=qrow["candidate_id"],
                before_review=before_state["review_queue"],
            )

        conn.execute(
            """UPDATE prism_match_review_queue
               SET status = ?, resolution_action = ?, reviewer_notes = ?, resolved_at = ?
               WHERE review_id = ?""",
            (db_status, canonical_action, cleaned_reason, now, review_id),
        )
        new_rev = _bump_catalogue_revision(conn, now)
        after_state = _snapshot_offer_mappings(conn, sorted(affected_offer_ids))
        after_state["review_id"] = review_id
        after_state["action"] = canonical_action
        after_state["reason"] = cleaned_reason
        after_state["catalogue_revision"] = new_rev
        after_state["affected_offer_ids"] = sorted(affected_offer_ids)
        after_state["affected_canonical_ids"] = sorted(
            {o["canonical_id"] for o in before_state["offers"].values()}
            | {o["canonical_id"] for o in after_state["offers"].values()}
        )

        audit_id = _insert_operator_audit(
            conn,
            entity_id=review_id,
            action=canonical_action,
            before_payload=before_state,
            after_payload=after_state,
            actor=actor,
            now=now,
        )
        reval = _find_itineraries_requiring_revalidation(conn, affected_offer_ids)

    repo.clear_snapshot_cache()
    return {
        "review_id": review_id,
        "audit_id": audit_id,
        "action": canonical_action,
        "status": db_status,
        "reason": cleaned_reason,
        "actor": actor,
        "catalogue_revision": new_rev,
        "resolved_at": now,
        "itineraries_requiring_revalidation": reval,
    }


def merge_entities(
    *,
    entity_type: str,
    source_canonical_id: str,
    target_canonical_id: str,
    reason: str,
    expected_revision: int | None,
    actor: str,
) -> dict[str, Any]:
    """Transactionally merge source canonical entity into target canonical entity (Section 17 & 18)."""
    repo.ensure_schema()
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise OperatorValidationError("A non-empty reason is required to merge entities.")
    if source_canonical_id == target_canonical_id:
        raise OperatorValidationError("Source and target canonical IDs must be different.")
    if entity_type not in {"hotel", "room", "experience"}:
        raise OperatorValidationError(f"Unsupported entity_type '{entity_type}'.")

    now = _now()
    with connect(immediate=True) as conn:
        cat_rev = _get_catalogue_revision(conn)
        if expected_revision is not None and expected_revision != cat_rev:
            raise OperatorConflict(
                f"Stale catalogue revision: expected {expected_revision}, current is {cat_rev}.",
                current_revision=cat_rev,
            )

        if entity_type == "hotel":
            src = conn.execute("SELECT canonical_id, destination FROM prism_canonical_properties WHERE canonical_id = ?", (source_canonical_id,)).fetchone()
            tgt = conn.execute("SELECT canonical_id, destination FROM prism_canonical_properties WHERE canonical_id = ?", (target_canonical_id,)).fetchone()
            if src is None or tgt is None:
                raise LookupError("Source or target canonical hotel does not exist.")
            if src["destination"].lower() != tgt["destination"].lower():
                raise OperatorValidationError(f"Cannot merge hotels across destinations ({src['destination']} vs {tgt['destination']}).")
            moved_rows = conn.execute(
                "SELECT offer_id FROM prism_offers WHERE kind = 'hotel' AND active = 1 AND canonical_id = ?",
                (source_canonical_id,),
            ).fetchall()
            kept_rows = conn.execute(
                "SELECT offer_id FROM prism_offers WHERE kind = 'hotel' AND active = 1 AND canonical_id = ?",
                (target_canonical_id,),
            ).fetchall()
            if not moved_rows or not kept_rows:
                raise OperatorValidationError("Both source and target hotels must contain active offers.")
            moved_ids = [r["offer_id"] for r in moved_rows]
            all_ids = sorted({*moved_ids, *(r["offer_id"] for r in kept_rows)})
            before_state = _snapshot_offer_mappings(conn, all_ids)
            for oid in moved_ids:
                conn.execute("UPDATE prism_offers SET canonical_id = ?, updated_at = ? WHERE offer_id = ?", (target_canonical_id, now, oid))
                _record_mapping_history(conn, entity_type="hotel", offer_id=oid, prev_cid=source_canonical_id, new_cid=target_canonical_id, change_type="manual_merge", actor=actor, reason=cleaned_reason, now=now)
            _lock_supplier_links(conn, all_ids, match_status="operator_override", now=now)
            _rebuild_hotel_canonical(conn, target_canonical_id, now=now, operator_note=f"Operator merged {source_canonical_id} ({cleaned_reason}).", operator_reason_code="OPERATOR_CONFIRMED")
            _rebuild_hotel_canonical(conn, source_canonical_id, now=now)
            _record_human_pair_decision(conn, "hotel", kept_rows[0]["offer_id"], moved_ids[0], "merge", ["OPERATOR_CONFIRMED"], actor, now)

        elif entity_type == "room":
            src = conn.execute("SELECT room_group_id, canonical_property_id FROM prism_room_groups WHERE room_group_id = ?", (source_canonical_id,)).fetchone()
            tgt = conn.execute("SELECT room_group_id, canonical_property_id FROM prism_room_groups WHERE room_group_id = ?", (target_canonical_id,)).fetchone()
            if src is None or tgt is None:
                raise LookupError("Source or target room group does not exist.")
            if src["canonical_property_id"] != tgt["canonical_property_id"]:
                raise OperatorValidationError("Cannot merge room groups belonging to different canonical hotels.")
            moved_ids = [r["offer_id"] for r in conn.execute("SELECT offer_id FROM prism_offers WHERE active = 1 AND room_group_id = ?", (source_canonical_id,)).fetchall()]
            kept_ids = [r["offer_id"] for r in conn.execute("SELECT offer_id FROM prism_offers WHERE active = 1 AND room_group_id = ?", (target_canonical_id,)).fetchall()]
            if not moved_ids or not kept_ids:
                raise OperatorValidationError("Both room groups must have active offers.")
            all_ids = sorted({*moved_ids, *kept_ids})
            before_state = _snapshot_offer_mappings(conn, all_ids)
            for oid in moved_ids:
                conn.execute("UPDATE prism_offers SET room_group_id = ?, updated_at = ? WHERE offer_id = ?", (target_canonical_id, now, oid))
                conn.execute("UPDATE prism_supplier_links SET room_group_id = ?, updated_at = ? WHERE offer_id = ?", (target_canonical_id, now, oid))
                _record_mapping_history(conn, entity_type="room", offer_id=oid, prev_cid=source_canonical_id, new_cid=target_canonical_id, change_type="manual_merge", actor=actor, reason=cleaned_reason, now=now)
            _lock_supplier_links(conn, all_ids, match_status="operator_override", now=now)
            _rebuild_hotel_canonical(conn, tgt["canonical_property_id"], now=now, operator_note=f"Operator merged room group {source_canonical_id} ({cleaned_reason}).", operator_reason_code="OPERATOR_CONFIRMED")
            _record_human_pair_decision(conn, "room", kept_ids[0], moved_ids[0], "equivalent", ["OPERATOR_CONFIRMED"], actor, now)

        else:  # experience
            src = conn.execute("SELECT experience_group_id, destination FROM prism_experience_groups WHERE experience_group_id = ?", (source_canonical_id,)).fetchone()
            tgt = conn.execute("SELECT experience_group_id, destination FROM prism_experience_groups WHERE experience_group_id = ?", (target_canonical_id,)).fetchone()
            if src is None or tgt is None:
                raise LookupError("Source or target experience group does not exist.")
            if src["destination"].lower() != tgt["destination"].lower():
                raise OperatorValidationError("Cannot merge experience groups across destinations.")
            moved_ids = [r["offer_id"] for r in conn.execute("SELECT offer_id FROM prism_offers WHERE kind = 'experience' AND active = 1 AND canonical_id = ?", (source_canonical_id,)).fetchall()]
            kept_ids = [r["offer_id"] for r in conn.execute("SELECT offer_id FROM prism_offers WHERE kind = 'experience' AND active = 1 AND canonical_id = ?", (target_canonical_id,)).fetchall()]
            if not moved_ids or not kept_ids:
                raise OperatorValidationError("Both experience groups must have active offers.")
            all_ids = sorted({*moved_ids, *kept_ids})
            before_state = _snapshot_offer_mappings(conn, all_ids)
            for oid in moved_ids:
                conn.execute("UPDATE prism_offers SET canonical_id = ?, updated_at = ? WHERE offer_id = ?", (target_canonical_id, now, oid))
                _record_mapping_history(conn, entity_type="experience", offer_id=oid, prev_cid=source_canonical_id, new_cid=target_canonical_id, change_type="manual_merge", actor=actor, reason=cleaned_reason, now=now)
            _lock_supplier_links(conn, all_ids, match_status="operator_override", now=now)
            _rebuild_experience_canonical(conn, target_canonical_id, now=now, operator_note=f"Operator merged {source_canonical_id} ({cleaned_reason}).")
            _rebuild_experience_canonical(conn, source_canonical_id, now=now)
            _record_human_pair_decision(conn, "experience", kept_ids[0], moved_ids[0], "equivalent", ["OPERATOR_CONFIRMED"], actor, now)

        new_rev = _bump_catalogue_revision(conn, now)
        after_state = _snapshot_offer_mappings(conn, all_ids)
        after_state.update({
            "action": "merge",
            "entity_type": entity_type,
            "source_canonical_id": source_canonical_id,
            "target_canonical_id": target_canonical_id,
            "reason": cleaned_reason,
            "catalogue_revision": new_rev,
            "affected_offer_ids": all_ids,
            "affected_canonical_ids": sorted({source_canonical_id, target_canonical_id}),
        })
        audit_id = _insert_operator_audit(
            conn, entity_id=target_canonical_id, action="merge",
            before_payload=before_state, after_payload=after_state, actor=actor, now=now,
        )
        reval = _find_itineraries_requiring_revalidation(conn, set(all_ids))

    repo.clear_snapshot_cache()
    return {
        "audit_id": audit_id,
        "action": "merge",
        "entity_type": entity_type,
        "source_canonical_id": source_canonical_id,
        "target_canonical_id": target_canonical_id,
        "moved_offer_ids": moved_ids,
        "catalogue_revision": new_rev,
        "itineraries_requiring_revalidation": reval,
    }


def split_entity(
    *,
    entity_type: str,
    canonical_id: str,
    offer_ids: list[str],
    reason: str,
    expected_revision: int | None,
    actor: str,
    new_name: str | None = None,
) -> dict[str, Any]:
    """Transactionally split selected supplier offers out of a canonical group without losing any offers."""
    repo.ensure_schema()
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise OperatorValidationError("A non-empty reason is required to split an entity.")
    if not offer_ids:
        raise OperatorValidationError("Select at least one offer ID to split.")
    if entity_type not in {"hotel", "room", "experience"}:
        raise OperatorValidationError(f"Unsupported entity_type '{entity_type}'.")

    split_set = set(offer_ids)
    now = _now()
    with connect(immediate=True) as conn:
        cat_rev = _get_catalogue_revision(conn)
        if expected_revision is not None and expected_revision != cat_rev:
            raise OperatorConflict(
                f"Stale catalogue revision: expected {expected_revision}, current is {cat_rev}.",
                current_revision=cat_rev,
            )

        if entity_type == "room":
            members = [r["offer_id"] for r in conn.execute("SELECT offer_id FROM prism_offers WHERE active = 1 AND room_group_id = ?", (canonical_id,)).fetchall()]
            rg_row = conn.execute("SELECT canonical_property_id FROM prism_room_groups WHERE room_group_id = ?", (canonical_id,)).fetchone()
            if rg_row is None or not members:
                raise LookupError(f"Unknown room group '{canonical_id}'.")
            if not split_set < set(members):
                raise OperatorValidationError("Split offer_ids must be a strict subset of active offers in this room group.")
            kept_ids = sorted(set(members) - split_set)
            moved_ids = sorted(split_set)
            before_state = _snapshot_offer_mappings(conn, sorted(members))
            new_cid = f"room-split-{moved_ids[0][:20]}-{uuid.uuid4().hex[:6]}"
            for oid in moved_ids:
                conn.execute("UPDATE prism_offers SET room_group_id = ?, updated_at = ? WHERE offer_id = ?", (new_cid, now, oid))
                conn.execute("UPDATE prism_supplier_links SET room_group_id = ?, updated_at = ? WHERE offer_id = ?", (new_cid, now, oid))
                _record_mapping_history(conn, entity_type="room", offer_id=oid, prev_cid=canonical_id, new_cid=new_cid, change_type="manual_split", actor=actor, reason=cleaned_reason, now=now)
            _lock_supplier_links(conn, sorted(members), match_status="manual_split", now=now)
            _rebuild_hotel_canonical(conn, rg_row["canonical_property_id"], now=now, operator_note=f"Operator split room group {canonical_id} ({cleaned_reason}).")
            _record_human_pair_decision(conn, "room", kept_ids[0], moved_ids[0], "separate", ["OPERATOR_KEPT_SEPARATE"], actor, now)

        elif entity_type == "hotel":
            members = [r["offer_id"] for r in conn.execute("SELECT offer_id FROM prism_offers WHERE kind = 'hotel' AND active = 1 AND canonical_id = ?", (canonical_id,)).fetchall()]
            if not members:
                raise LookupError(f"Unknown canonical hotel '{canonical_id}'.")
            if not split_set < set(members):
                raise OperatorValidationError("Split offer_ids must be a strict subset of active offers in this hotel.")
            kept_ids = sorted(set(members) - split_set)
            moved_ids = sorted(split_set)
            before_state = _snapshot_offer_mappings(conn, sorted(members))
            new_cid = f"hotel-split-{moved_ids[0][:20]}-{uuid.uuid4().hex[:6]}"
            for oid in moved_ids:
                conn.execute("UPDATE prism_offers SET canonical_id = ?, room_group_id = NULL, updated_at = ? WHERE offer_id = ?", (new_cid, now, oid))
                _record_mapping_history(conn, entity_type="hotel", offer_id=oid, prev_cid=canonical_id, new_cid=new_cid, change_type="manual_split", actor=actor, reason=cleaned_reason, now=now)
            _lock_supplier_links(conn, sorted(members), match_status="manual_split", now=now)
            _rebuild_hotel_canonical(conn, canonical_id, now=now, operator_note=f"Operator split offers into {new_cid} ({cleaned_reason}).")
            _rebuild_hotel_canonical(conn, new_cid, now=now, override_name=new_name, operator_note=f"Operator split from {canonical_id} ({cleaned_reason}).")
            for k in kept_ids[:3]:
                for m in moved_ids[:3]:
                    _record_human_pair_decision(conn, "hotel", k, m, "separate", ["OPERATOR_KEPT_SEPARATE"], actor, now)

        else:  # experience
            members = [r["offer_id"] for r in conn.execute("SELECT offer_id FROM prism_offers WHERE kind = 'experience' AND active = 1 AND canonical_id = ?", (canonical_id,)).fetchall()]
            if not members:
                raise LookupError(f"Unknown canonical experience group '{canonical_id}'.")
            if not split_set < set(members):
                raise OperatorValidationError("Split offer_ids must be a strict subset of active offers in this experience group.")
            kept_ids = sorted(set(members) - split_set)
            moved_ids = sorted(split_set)
            before_state = _snapshot_offer_mappings(conn, sorted(members))
            new_cid = f"experience-split-{moved_ids[0][:20]}-{uuid.uuid4().hex[:6]}"
            for oid in moved_ids:
                conn.execute("UPDATE prism_offers SET canonical_id = ?, updated_at = ? WHERE offer_id = ?", (new_cid, now, oid))
                _record_mapping_history(conn, entity_type="experience", offer_id=oid, prev_cid=canonical_id, new_cid=new_cid, change_type="manual_split", actor=actor, reason=cleaned_reason, now=now)
            _lock_supplier_links(conn, sorted(members), match_status="manual_split", now=now)
            _rebuild_experience_canonical(conn, canonical_id, now=now, operator_note=f"Operator split offers into {new_cid} ({cleaned_reason}).")
            _rebuild_experience_canonical(conn, new_cid, now=now, override_name=new_name, operator_note=f"Operator split from {canonical_id} ({cleaned_reason}).")
            _record_human_pair_decision(conn, "experience", kept_ids[0], moved_ids[0], "separate", ["OPERATOR_KEPT_SEPARATE"], actor, now)

        new_rev = _bump_catalogue_revision(conn, now)
        after_state = _snapshot_offer_mappings(conn, sorted(members))
        after_state.update({
            "action": "split",
            "entity_type": entity_type,
            "source_canonical_id": canonical_id,
            "new_canonical_id": new_cid,
            "moved_offer_ids": moved_ids,
            "reason": cleaned_reason,
            "catalogue_revision": new_rev,
            "affected_offer_ids": sorted(members),
            "affected_canonical_ids": sorted({canonical_id, new_cid}),
        })
        audit_id = _insert_operator_audit(
            conn, entity_id=canonical_id, action="split",
            before_payload=before_state, after_payload=after_state, actor=actor, now=now,
        )
        reval = _find_itineraries_requiring_revalidation(conn, set(members))

    repo.clear_snapshot_cache()
    return {
        "audit_id": audit_id,
        "action": "split",
        "entity_type": entity_type,
        "original_canonical_id": canonical_id,
        "new_canonical_id": new_cid,
        "moved_offer_ids": moved_ids,
        "kept_offer_ids": kept_ids,
        "catalogue_revision": new_rev,
        "itineraries_requiring_revalidation": reval,
    }


def _relink_in_tx(
    conn: sqlite3.Connection,
    *,
    entity_type: str,
    offer_id: str,
    target_canonical_id: str,
    reason: str,
    actor: str,
    now: str,
    target_room_group_id: str | None = None,
    review_id: str | None = None,
    candidate_id: str | None = None,
    before_review: dict | None = None,
) -> dict[str, Any]:
    rec = _load_offer_record(conn, offer_id)
    if rec is None:
        raise LookupError(f"Unknown supplier offer '{offer_id}'.")
    o_row = rec["row"]
    prev_cid = o_row["canonical_id"]
    prev_rg = o_row["room_group_id"]

    if o_row["kind"] == "hotel":
        tgt = conn.execute("SELECT canonical_id, destination FROM prism_canonical_properties WHERE canonical_id = ?", (target_canonical_id,)).fetchone()
        if tgt is None:
            raise LookupError(f"Unknown target canonical hotel '{target_canonical_id}'.")
        if tgt["destination"].lower() != o_row["destination"].lower():
            raise OperatorValidationError("Cannot relink offer to a hotel in a different destination.")
        if target_room_group_id:
            rg = conn.execute("SELECT canonical_property_id FROM prism_room_groups WHERE room_group_id = ?", (target_room_group_id,)).fetchone()
            if rg is None or rg["canonical_property_id"] != target_canonical_id:
                raise OperatorValidationError("target_room_group_id does not belong to target_canonical_id.")
    else:
        tgt = conn.execute("SELECT experience_group_id, destination FROM prism_experience_groups WHERE experience_group_id = ?", (target_canonical_id,)).fetchone()
        if tgt is None:
            raise LookupError(f"Unknown target experience group '{target_canonical_id}'.")
        if tgt["destination"].lower() != o_row["destination"].lower():
            raise OperatorValidationError("Cannot relink offer to an experience group in a different destination.")

    before_state = _snapshot_offer_mappings(conn, [offer_id])
    if before_review:
        before_state["review_queue"] = before_review

    if o_row["kind"] == "hotel":
        conn.execute(
            "UPDATE prism_offers SET canonical_id = ?, room_group_id = ?, updated_at = ? WHERE offer_id = ?",
            (target_canonical_id, target_room_group_id, now, offer_id),
        )
        _lock_supplier_links(conn, [offer_id], match_status="operator_override", now=now)
        _rebuild_hotel_canonical(conn, target_canonical_id, now=now, operator_note=f"Operator relinked {offer_id} ({reason}).", operator_reason_code="OPERATOR_CONFIRMED")
        if prev_cid != target_canonical_id:
            _rebuild_hotel_canonical(conn, prev_cid, now=now)
        _record_mapping_history(conn, entity_type="hotel", offer_id=offer_id, prev_cid=prev_cid, new_cid=target_canonical_id, change_type="relinked", actor=actor, reason=reason, now=now)
    else:
        conn.execute(
            "UPDATE prism_offers SET canonical_id = ?, updated_at = ? WHERE offer_id = ?",
            (target_canonical_id, now, offer_id),
        )
        _lock_supplier_links(conn, [offer_id], match_status="operator_override", now=now)
        _rebuild_experience_canonical(conn, target_canonical_id, now=now, operator_note=f"Operator relinked {offer_id} ({reason}).")
        if prev_cid != target_canonical_id:
            _rebuild_experience_canonical(conn, prev_cid, now=now)
        _record_mapping_history(conn, entity_type="experience", offer_id=offer_id, prev_cid=prev_cid, new_cid=target_canonical_id, change_type="relinked", actor=actor, reason=reason, now=now)

    if review_id:
        conn.execute(
            "UPDATE prism_match_review_queue SET status = 'approved', resolution_action = 'relink', reviewer_notes = ?, resolved_at = ? WHERE review_id = ?",
            (reason, now, review_id),
        )
        if candidate_id:
            conn.execute("UPDATE prism_match_candidates SET status = 'reviewed' WHERE candidate_id = ?", (candidate_id,))

    new_rev = _bump_catalogue_revision(conn, now)
    after_state = _snapshot_offer_mappings(conn, [offer_id])
    after_state.update({
        "action": "relink",
        "offer_id": offer_id,
        "previous_canonical_id": prev_cid,
        "target_canonical_id": target_canonical_id,
        "previous_room_group_id": prev_rg,
        "reason": reason,
        "catalogue_revision": new_rev,
        "affected_offer_ids": [offer_id],
        "affected_canonical_ids": sorted({prev_cid, target_canonical_id}),
    })
    audit_id = _insert_operator_audit(
        conn, entity_id=review_id or offer_id, action="relink",
        before_payload=before_state, after_payload=after_state, actor=actor, now=now,
    )
    reval = _find_itineraries_requiring_revalidation(conn, {offer_id})
    return {
        "audit_id": audit_id,
        "action": "relink",
        "offer_id": offer_id,
        "previous_canonical_id": prev_cid,
        "target_canonical_id": target_canonical_id,
        "catalogue_revision": new_rev,
        "itineraries_requiring_revalidation": reval,
    }


def relink_supplier_record(
    *,
    entity_type: str,
    offer_id: str,
    target_canonical_id: str,
    reason: str,
    expected_revision: int | None,
    actor: str,
    target_room_group_id: str | None = None,
) -> dict[str, Any]:
    """Transactionally relink a supplier offer to another canonical entity with operator lock & audit."""
    repo.ensure_schema()
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise OperatorValidationError("A non-empty reason is required to relink a supplier record.")
    now = _now()
    with connect(immediate=True) as conn:
        cat_rev = _get_catalogue_revision(conn)
        if expected_revision is not None and expected_revision != cat_rev:
            raise OperatorConflict(
                f"Stale catalogue revision: expected {expected_revision}, current is {cat_rev}.",
                current_revision=cat_rev,
            )
        result = _relink_in_tx(
            conn,
            entity_type=entity_type,
            offer_id=offer_id,
            target_canonical_id=target_canonical_id,
            target_room_group_id=target_room_group_id,
            reason=cleaned_reason,
            actor=actor,
            now=now,
        )
    repo.clear_snapshot_cache()
    return result


# ------------------------------------------------------------------ Audit History & Safe Reversal (Section 20)

def _check_reversal_eligibility(conn: sqlite3.Connection, target_row: sqlite3.Row) -> tuple[bool, str | None]:
    if target_row["action"] in {"reversed", "defer_review", "mark_unresolved"}:
        return False, f"Audit entry '{target_row['action']}' is not a reversible mapping mutation."
    after = json.loads(target_row["after_json"] or "{}")
    before = json.loads(target_row["before_json"] or "{}")
    if not before.get("offers"):
        return False, "No reversible mapping snapshot recorded for this entry."

    # Check if already reversed
    already = conn.execute(
        """SELECT id FROM prism_audit_log
           WHERE entity_type = 'operator_mapping' AND action = 'reversed' AND entity_id = ? LIMIT 1""",
        (f"audit-{target_row['id']}",),
    ).fetchone()
    if already is not None:
        return False, f"Already reversed by audit entry #{already['id']}."

    affected_offers = set(after.get("affected_offer_ids") or before.get("offers", {}).keys())
    affected_canons = set(after.get("affected_canonical_ids") or [])
    later_rows = conn.execute(
        """SELECT id, action, after_json FROM prism_audit_log
           WHERE entity_type = 'operator_mapping' AND id > ? AND action NOT IN ('defer_review', 'mark_unresolved')
           ORDER BY id ASC""",
        (target_row["id"],),
    ).fetchall()
    for lr in later_rows:
        la = json.loads(lr["after_json"] or "{}")
        later_offers = set(la.get("affected_offer_ids") or [])
        later_canons = set(la.get("affected_canonical_ids") or [])
        if (affected_offers & later_offers) or (affected_canons & later_canons):
            return False, (
                f"Blocked by subsequent mapping operation #{lr['id']} ({lr['action']}) touching the same entities; "
                "submit a new reviewed correction instead."
            )
    return True, None


def list_decision_history(*, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """Return immutable operator mapping audit trail with live reversibility status (Section 20)."""
    repo.ensure_schema()
    with connect() as conn:
        cat_rev = _get_catalogue_revision(conn)
        total = conn.execute(
            "SELECT COUNT(*) FROM prism_audit_log WHERE entity_type = 'operator_mapping'"
        ).fetchone()[0]
        rows = conn.execute(
            """SELECT * FROM prism_audit_log
               WHERE entity_type = 'operator_mapping'
               ORDER BY id DESC LIMIT ? OFFSET ?""",
            (limit, offset),
        ).fetchall()
        items = []
        for r in rows:
            before = json.loads(r["before_json"] or "{}")
            after = json.loads(r["after_json"] or "{}")
            rev_ok, rev_reason = _check_reversal_eligibility(conn, r)
            items.append({
                "audit_id": r["id"],
                "entity_id": r["entity_id"],
                "action": r["action"],
                "actor": r["actor"],
                "reason": after.get("reason"),
                "catalogue_revision": after.get("catalogue_revision"),
                "affected_offer_ids": after.get("affected_offer_ids") or [],
                "affected_canonical_ids": after.get("affected_canonical_ids") or [],
                "reversible": rev_ok,
                "reversal_blocked_reason": rev_reason,
                "before_summary": {
                    oid: {"canonical_id": o["canonical_id"], "room_group_id": o["room_group_id"]}
                    for oid, o in (before.get("offers") or {}).items()
                },
                "after_summary": {
                    oid: {"canonical_id": o["canonical_id"], "room_group_id": o["room_group_id"]}
                    for oid, o in (after.get("offers") or {}).items()
                },
                "created_at": r["created_at"],
            })
    return {"catalogue_revision": cat_rev, "total": total, "limit": limit, "offset": offset, "items": items}


def reverse_decision(
    audit_id: int,
    *,
    reason: str,
    expected_revision: int | None,
    actor: str,
) -> dict[str, Any]:
    """Safely reverse a prior operator decision if no later conflicting mutation blocks it (Section 20)."""
    repo.ensure_schema()
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise OperatorValidationError("A non-empty reason is required to reverse a decision.")
    now = _now()
    with connect(immediate=True) as conn:
        cat_rev = _get_catalogue_revision(conn)
        if expected_revision is not None and expected_revision != cat_rev:
            raise OperatorConflict(
                f"Stale catalogue revision: expected {expected_revision}, current is {cat_rev}.",
                current_revision=cat_rev,
            )

        target_row = conn.execute(
            "SELECT * FROM prism_audit_log WHERE id = ? AND entity_type = 'operator_mapping'",
            (audit_id,),
        ).fetchone()
        if target_row is None:
            raise LookupError(f"Unknown operator audit entry #{audit_id}.")

        rev_ok, rev_reason = _check_reversal_eligibility(conn, target_row)
        if not rev_ok:
            raise OperatorConflict(rev_reason or "Decision cannot be safely reversed.", current_revision=cat_rev)

        before = json.loads(target_row["before_json"] or "{}")
        after = json.loads(target_row["after_json"] or "{}")
        offers_before = before.get("offers") or {}
        offer_ids = sorted(offers_before.keys())
        pre_reverse_state = _snapshot_offer_mappings(conn, offer_ids)

        # Recreate any canonical property / experience group / room group that existed before the mutation.
        for cid, p in (before.get("canonical_properties") or {}).items():
            conn.execute(
                """INSERT OR IGNORE INTO prism_canonical_properties
                   (canonical_id, destination, canonical_name, normalized_name, address, normalized_address,
                    lat, lng, confidence, evidence_json, reason_codes_json, traveler_explanation,
                    room_explanations_json, data_mode, version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    p["canonical_id"], p["destination"], p["canonical_name"], p["normalized_name"],
                    p["address"], p["normalized_address"], p["lat"], p["lng"], p["confidence"],
                    p["evidence_json"], p.get("reason_codes_json") or "[]",
                    p.get("traveler_explanation"), p.get("room_explanations_json") or "{}",
                    p["data_mode"], p["version"], p["created_at"], now,
                ),
            )
        for gid, g in (before.get("experience_groups") or {}).items():
            conn.execute(
                """INSERT OR IGNORE INTO prism_experience_groups
                   (experience_group_id, destination, canonical_name, normalized_attraction, anchor_offer_id,
                    lat, lng, confidence, evidence_json, relations_json, traveler_explanation,
                    data_mode, version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    g["experience_group_id"], g["destination"], g["canonical_name"], g["normalized_attraction"],
                    g["anchor_offer_id"], g["lat"], g["lng"], g["confidence"], g["evidence_json"],
                    g["relations_json"], g.get("traveler_explanation"),
                    g["data_mode"], g["version"], g["created_at"], now,
                ),
            )
        for rgid, rg in (before.get("room_groups") or {}).items():
            conn.execute(
                """INSERT OR IGNORE INTO prism_room_groups
                   (room_group_id, canonical_property_id, category, normalized_bed, occupancy,
                    size_sqm, version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    rg["room_group_id"], rg["canonical_property_id"], rg["category"], rg["normalized_bed"],
                    rg["occupancy"], rg["size_sqm"], rg["version"], rg["created_at"], now,
                ),
            )

        touched_hotels: set[str] = set()
        touched_exps: set[str] = set()
        for oid, o_before in offers_before.items():
            cur_o = conn.execute("SELECT canonical_id, room_group_id, kind FROM prism_offers WHERE offer_id = ?", (oid,)).fetchone()
            if cur_o is None:
                continue
            prev_cur_cid = cur_o["canonical_id"]
            restore_cid = o_before["canonical_id"]
            restore_rg = o_before["room_group_id"]
            conn.execute(
                "UPDATE prism_offers SET canonical_id = ?, room_group_id = ?, updated_at = ? WHERE offer_id = ?",
                (restore_cid, restore_rg, now, oid),
            )
            link_b = o_before.get("link")
            if link_b:
                conn.execute(
                    """UPDATE prism_supplier_links
                       SET canonical_id = ?, room_group_id = ?, match_status = ?, locked_by_operator = ?,
                           confidence = ?, evidence_json = ?, version = version + 1, updated_at = ?
                       WHERE offer_id = ?""",
                    (
                        link_b["canonical_id"], link_b["room_group_id"], link_b["match_status"],
                        link_b["locked_by_operator"], link_b["confidence"], link_b["evidence_json"], now, oid,
                    ),
                )
            _record_mapping_history(
                conn, entity_type=cur_o["kind"], offer_id=oid, prev_cid=prev_cur_cid, new_cid=restore_cid,
                change_type="reverted", actor=actor, reason=f"Reversed audit #{audit_id}: {cleaned_reason}", now=now,
            )
            if cur_o["kind"] == "hotel":
                touched_hotels.update({prev_cur_cid, restore_cid})
            else:
                touched_exps.update({prev_cur_cid, restore_cid})

        for cid in sorted(touched_hotels):
            _rebuild_hotel_canonical(conn, cid, now=now)
        for gid in sorted(touched_exps):
            _rebuild_experience_canonical(conn, gid, now=now)

        # Restore review queue item status if reversal targets a review resolution!
        rq = before.get("review_queue")
        if rq and rq.get("review_id"):
            conn.execute(
                """UPDATE prism_match_review_queue
                   SET status = ?, resolution_action = ?, reviewer_notes = ?, resolved_at = ?
                   WHERE review_id = ?""",
                (rq["status"], rq["resolution_action"], rq["reviewer_notes"], rq["resolved_at"], rq["review_id"]),
            )
            q_cand = conn.execute("SELECT candidate_id FROM prism_match_review_queue WHERE review_id = ?", (rq["review_id"],)).fetchone()
            if q_cand:
                # Record reversal decision in prism_entity_match_decisions (never delete prior decision history!)
                max_v = conn.execute(
                    "SELECT COALESCE(MAX(decision_version), 0) FROM prism_entity_match_decisions WHERE candidate_id = ?",
                    (q_cand["candidate_id"],),
                ).fetchone()[0]
                conn.execute(
                    """INSERT INTO prism_entity_match_decisions
                       (decision_id, candidate_id, match_classification, confidence, reason_codes_json,
                        decision_source, reviewer_id, decision_version, decided_at)
                       VALUES (?, ?, 'uncertain', 0.5, ?, 'human_reviewer', ?, ?, ?)""",
                    ("dec-rev-" + uuid.uuid4().hex[:10], q_cand["candidate_id"], canonical_json(["OPERATOR_REVERSED", cleaned_reason]), actor, max_v + 1, now),
                )

        new_rev = _bump_catalogue_revision(conn, now)
        post_reverse_state = _snapshot_offer_mappings(conn, offer_ids)
        post_reverse_state.update({
            "action": "reversed",
            "reversed_audit_id": audit_id,
            "reason": cleaned_reason,
            "catalogue_revision": new_rev,
            "affected_offer_ids": offer_ids,
            "affected_canonical_ids": sorted(touched_hotels | touched_exps),
        })
        new_audit_id = _insert_operator_audit(
            conn,
            entity_id=f"audit-{audit_id}",
            action="reversed",
            before_payload=pre_reverse_state,
            after_payload=post_reverse_state,
            actor=actor,
            now=now,
        )
        reval = _find_itineraries_requiring_revalidation(conn, set(offer_ids))

    repo.clear_snapshot_cache()
    return {
        "audit_id": new_audit_id,
        "reversed_audit_id": audit_id,
        "action": "reversed",
        "reason": cleaned_reason,
        "catalogue_revision": new_rev,
        "itineraries_requiring_revalidation": reval,
    }
