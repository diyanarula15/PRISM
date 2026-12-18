"""Feature #07 — Content Enrichment Service: lazy canonical hotel & experience content, ETag caching,
safe local media serving, and RBAC-protected operator content curation.

Follows Scalability Playbook (§6, §13, §21):
- Full media galleries, aliases, and amenity provenance are fetched lazily on demand (never bloating `/discover`).
- Every detail payload emits an `ETag` keyed by `(entity_id, catalogue_revision)` so `304 Not Modified` works cleanly.
- All queries use indexed primary/foreign keys; operator curation bumps `catalogue_revision` & clears snapshot cache.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from app.db import connect
from app.prism.enrichment import (
    build_grounded_experience_summary,
    build_grounded_property_summary,
    compute_local_asset_hashes,
    deduplicate_media_gallery,
    resolve_local_media_path,
    resolve_property_amenities,
)
from app.prism.matching import choose_canonical_hotel_name, clean_display_name
from app.prism.normalize import normalize_amenity
from app.prism.schemas import OperatorContentResolveRequest
from app.repositories import prism_catalogue as repo
from app.repositories.prism_catalogue import _audit, ensure_schema


class ContentNotFound(LookupError):
    """Raised when a canonical hotel, experience group, or verified media asset does not exist."""


class ContentValidationError(ValueError):
    """Raised when an operator content curation payload is incomplete or invalid."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _etag_for(kind: str, entity_id: str, catalogue_revision: int) -> str:
    digest = hashlib.sha1(f"{kind}:{entity_id}:{catalogue_revision}".encode("utf-8")).hexdigest()[:16]
    return f'"{kind}-{digest}"'


def _catalogue_revision_on_conn(conn) -> int:
    row = conn.execute("SELECT value FROM prism_catalogue_meta WHERE key = 'catalogue_revision'").fetchone()
    return int(row["value"]) if row else 1


def _bump_revision(conn, now: str) -> int:
    next_rev = _catalogue_revision_on_conn(conn) + 1
    conn.execute(
        """INSERT INTO prism_catalogue_meta (key, value, updated_at)
           VALUES ('catalogue_revision', ?, ?)
           ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
        (str(next_rev), now),
    )
    return next_rev


def get_hotel_enrichment(canonical_id: str) -> tuple[dict[str, Any], str]:
    """Assemble full enriched canonical hotel content lazily via indexed PK/FK queries (Feature #07)."""
    ensure_schema()
    with connect() as conn:
        prop = conn.execute(
            "SELECT * FROM prism_canonical_properties WHERE canonical_id = ?",
            (canonical_id,),
        ).fetchone()
        if prop is None:
            raise ContentNotFound(f"Unknown canonical hotel '{canonical_id}'.")

        cat_rev = _catalogue_revision_on_conn(conn)
        etag = _etag_for("hotel-content", canonical_id, cat_rev)

        offer_rows = conn.execute(
            "SELECT offer_id, supplier, room_group_id, normalized_json FROM prism_offers "
            "WHERE kind = 'hotel' AND canonical_id = ? AND active = 1 ORDER BY offer_id",
            (canonical_id,),
        ).fetchall()
        offers = [json.loads(r["normalized_json"]) for r in offer_rows]
        offer_room_by_rg: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r, o in zip(offer_rows, offers):
            if r["room_group_id"]:
                offer_room_by_rg[r["room_group_id"]].append(o)

        alias_rows = conn.execute(
            """SELECT alternate_name, normalized_alternate_name, language, source, confidence, review_status
               FROM prism_hotel_aliases
               WHERE canonical_property_id = ? AND review_status != 'rejected'
               ORDER BY confidence DESC, alternate_name ASC""",
            (canonical_id,),
        ).fetchall()

        amenity_rows = [
            dict(r)
            for r in conn.execute(
                """SELECT amenity_code, status, evidence_source, updated_at
                   FROM prism_hotel_amenities
                   WHERE canonical_property_id = ?
                   ORDER BY amenity_code ASC""",
                (canonical_id,),
            ).fetchall()
        ]

        media_rows = [
            dict(r)
            for r in conn.execute(
                """SELECT media_id, canonical_property_id, media_url, media_type, original_source,
                          license_info, attribution, verification_status, content_hash, display_order, created_at
                   FROM prism_hotel_media
                   WHERE canonical_property_id = ?
                   ORDER BY display_order ASC, media_id ASC""",
                (canonical_id,),
            ).fetchall()
        ]

        rg_rows = conn.execute(
            """SELECT room_group_id, canonical_room_name, category, normalized_bed, occupancy,
                      size_sqm, max_adults, max_children, view_type, smoking_policy,
                      accessibility_json, amenities_json
               FROM prism_room_groups
               WHERE canonical_property_id = ? AND active_status = 'active'
               ORDER BY room_group_id ASC""",
            (canonical_id,),
        ).fetchall()

    # Collect any supplier-level media URLs/hashes carried on offers (only licensed/permitted entries)
    seen_media_ids = {m["media_id"] for m in media_rows}
    for o in offers:
        for idx, extra in enumerate(o.get("media") or []):
            if not isinstance(extra, dict):
                continue
            mid = extra.get("media_id") or f"offer-media-{o['id']}-{idx}"
            if mid in seen_media_ids:
                continue
            seen_media_ids.add(mid)
            media_rows.append({
                "media_id": mid,
                "canonical_property_id": canonical_id,
                "media_url": extra.get("media_url") or extra.get("url") or "",
                "media_type": extra.get("media_type") or "photo",
                "original_source": extra.get("original_source") or o.get("supplier") or "supplier_feed",
                "license_info": extra.get("license_info"),
                "attribution": extra.get("attribution"),
                "verification_status": extra.get("verification_status") or "unverified",
                "content_hash": extra.get("content_hash"),
                "perceptual_hash": extra.get("perceptual_hash") or extra.get("dhash") or extra.get("phash"),
                "display_order": int(extra.get("display_order") or 10 + idx),
            })

    canonical_name = choose_canonical_hotel_name(offers, prop["canonical_name"]) or prop["canonical_name"]
    suppliers = sorted({o["supplier"] for o in offers if o.get("supplier")})
    property_amenities = resolve_property_amenities(amenity_rows, offers)
    gallery = deduplicate_media_gallery(media_rows)

    # Strictly separate room-specific attributes & inclusions from property-level amenities (AC-07.03).
    room_specific_content: list[dict[str, Any]] = []
    for rg in rg_rows:
        rg_offers = offer_room_by_rg.get(rg["room_group_id"], [])
        stored_room_ams = json.loads(rg["amenities_json"] or "[]")
        offer_room_ams = sorted({
            am
            for o in rg_offers
            for am in ((o.get("room") or {}).get("amenities") or [])
            if isinstance(am, str) and am.strip()
        })
        room_ams = sorted(set(stored_room_ams) | set(offer_room_ams))
        rate_inclusions = sorted({
            o["meal"] for o in rg_offers if isinstance(o.get("meal"), str) and o["meal"].strip()
        })
        room_specific_content.append({
            "room_group_id": rg["room_group_id"],
            "scope": "room_specific",
            "canonical_room_name": rg["canonical_room_name"] or clean_display_name(rg["category"]) or "Room category",
            "category": rg["category"],
            "normalized_bed": rg["normalized_bed"],
            "occupancy": rg["occupancy"],
            "size_sqm": rg["size_sqm"],
            "view_type": rg["view_type"],
            "smoking_policy": rg["smoking_policy"],
            "accessibility": json.loads(rg["accessibility_json"] or "{}"),
            "room_amenities": room_ams,
            "rate_plan_meal_options": rate_inclusions,
            "offer_count": len(rg_offers),
        })

    summary = build_grounded_property_summary(
        canonical_name=canonical_name,
        destination=prop["destination"],
        property_type=prop["property_type"],
        star_category=prop["star_category"],
        verified_available=property_amenities["verified_available"],
        room_groups=room_specific_content,
        supplier_count=len(suppliers),
    )

    payload = {
        "entity_type": "hotel",
        "canonical_id": canonical_id,
        "catalogue_revision": cat_rev,
        "etag": etag,
        "canonical_name": canonical_name,
        "destination": prop["destination"],
        "address": prop["address"],
        "coordinates": {"lat": prop["lat"], "lng": prop["lng"]} if (prop["lat"] is not None and prop["lng"] is not None) else None,
        "property_type": prop["property_type"],
        "star_category": prop["star_category"],
        "quality_rating": prop["quality_rating"],
        "check_in_time": prop["check_in_time"],
        "check_out_time": prop["check_out_time"],
        "description": prop["description"],
        "grounded_summary": summary,
        "corroborating_suppliers": suppliers,
        "aliases": [dict(a) for a in alias_rows],
        "property_amenities": property_amenities,
        "room_specific_content": room_specific_content,
        "media_gallery": gallery,
        "provenance": {
            "data_mode": prop["data_mode"],
            "confidence": prop["confidence"],
            "version": prop["version"],
            "updated_at": prop["updated_at"],
            "canonical_preserves_raw_records": True,
        },
    }
    return payload, etag


def get_experience_enrichment(experience_group_id: str) -> tuple[dict[str, Any], str]:
    """Assemble enriched canonical experience content lazily via indexed PK/FK queries (Feature #07)."""
    ensure_schema()
    with connect() as conn:
        grp = conn.execute(
            "SELECT * FROM prism_experience_groups WHERE experience_group_id = ?",
            (experience_group_id,),
        ).fetchone()
        if grp is None:
            raise ContentNotFound(f"Unknown canonical experience '{experience_group_id}'.")

        cat_rev = _catalogue_revision_on_conn(conn)
        etag = _etag_for("experience-content", experience_group_id, cat_rev)

        var_rows = conn.execute(
            """SELECT variant_id, variant_name, duration_minutes, guide_type, activity_type,
                      transfer_included, meals_included, access_type, pickup_conditions,
                      equipment_included_json, additional_inclusions_json
               FROM prism_experience_variants
               WHERE experience_group_id = ? AND active_status = 'active'
               ORDER BY variant_id ASC""",
            (experience_group_id,),
        ).fetchall()

        var_ids = [v["variant_id"] for v in var_rows]
        inclusions_by_var: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if var_ids:
            # Playbook §13: use json_each(?) instead of unbounded dynamic IN lists
            for inc in conn.execute(
                """SELECT variant_id, inclusion_type, status, details, extra_cost_minor, currency
                   FROM prism_experience_inclusions
                   WHERE variant_id IN (SELECT value FROM json_each(?))
                   ORDER BY inclusion_type ASC""",
                (json.dumps(var_ids),),
            ).fetchall():
                inclusions_by_var[inc["variant_id"]].append(dict(inc))

        req_row = conn.execute(
            """SELECT physical_intensity, walking_distance_m, stair_requirement, wheelchair_accessible,
                      outdoor_exposure, minimum_age, rest_guidance, notes
               FROM prism_activity_requirements
               WHERE experience_group_id = ? LIMIT 1""",
            (experience_group_id,),
        ).fetchone()

        hours_rows = conn.execute(
            """SELECT weekday, open_minute, close_minute, is_closed, seasonal_note
               FROM prism_operating_hours
               WHERE entity_type = 'experience_group' AND entity_id = ?
               ORDER BY weekday ASC""",
            (experience_group_id,),
        ).fetchall()

        offer_rows = conn.execute(
            "SELECT supplier, normalized_json FROM prism_offers "
            "WHERE kind = 'experience' AND canonical_id = ? AND active = 1 ORDER BY offer_id",
            (experience_group_id,),
        ).fetchall()

    suppliers = sorted({r["supplier"] for r in offer_rows if r["supplier"]})
    variants = [
        {
            "variant_id": v["variant_id"],
            "variant_name": clean_display_name(v["variant_name"]) or v["variant_name"],
            "duration_minutes": v["duration_minutes"],
            "guide_type": v["guide_type"],
            "activity_type": v["activity_type"],
            "transfer_included": bool(v["transfer_included"]) if v["transfer_included"] is not None else None,
            "meals_included": v["meals_included"],
            "meal_included": (
                None
                if v["meals_included"] is None
                else (str(v["meals_included"]).strip().lower() not in {"", "none", "false", "no"})
            ),
            "access_type": v["access_type"],
            "pickup_conditions": v["pickup_conditions"],
            "equipment": json.loads(v["equipment_included_json"] or "[]"),
            "additional_inclusions": json.loads(v["additional_inclusions_json"] or "[]"),
            "inclusions": inclusions_by_var.get(v["variant_id"], []),
        }
        for v in var_rows
    ]
    activity_req = (
        {
            "physical_intensity": req_row["physical_intensity"],
            "walking_distance_m": req_row["walking_distance_m"],
            "stair_requirement": req_row["stair_requirement"],
            "wheelchair_accessible": bool(req_row["wheelchair_accessible"]) if req_row["wheelchair_accessible"] is not None else None,
            "outdoor_exposure": req_row["outdoor_exposure"],
            "minimum_age": req_row["minimum_age"],
            "rest_guidance": req_row["rest_guidance"],
            "notes": req_row["notes"],
        }
        if req_row is not None
        else None
    )

    canonical_name = clean_display_name(grp["canonical_name"]) or grp["canonical_name"]
    summary = build_grounded_experience_summary(
        canonical_name=canonical_name,
        destination=grp["destination"],
        category=grp["experience_category"],
        variants=variants,
        activity_requirements=activity_req,
    )

    payload = {
        "entity_type": "experience",
        "experience_group_id": experience_group_id,
        "catalogue_revision": cat_rev,
        "etag": etag,
        "canonical_name": canonical_name,
        "destination": grp["destination"],
        "experience_category": grp["experience_category"],
        "interest_tags": json.loads(grp["interest_tags_json"] or "[]"),
        "description": grp["description"],
        "grounded_summary": summary,
        "corroborating_suppliers": suppliers,
        "variants": variants,
        "activity_requirements": activity_req,
        "operating_hours": [dict(h) for h in hours_rows],
        "provenance": {
            "data_mode": grp["data_mode"],
            "confidence": grp["confidence"],
            "version": grp["version"],
            "updated_at": grp["updated_at"],
            "canonical_preserves_raw_records": True,
        },
    }
    return payload, etag


def resolve_media_file(media_id: str) -> tuple[Path, str]:
    """Safely resolve a verified local project media file under ROOT/images for HTTP serving."""
    ensure_schema()
    with connect() as conn:
        row = conn.execute(
            "SELECT media_id, media_url, license_info, verification_status, content_hash "
            "FROM prism_hotel_media WHERE media_id = ?",
            (media_id,),
        ).fetchone()
    if row is None or row["verification_status"] == "placeholder":
        raise ContentNotFound(f"Unknown or placeholder media '{media_id}'.")
    if not str(row["license_info"] or "").strip() or str(row["license_info"]).lower() in ("unknown", "unlicensed", "restricted"):
        raise ContentNotFound(f"Media '{media_id}' is not licensed for display.")
    path = resolve_local_media_path(row["media_url"])
    if path is None:
        raise ContentNotFound(f"Local asset for media '{media_id}' is unavailable.")
    sha, _, _ = compute_local_asset_hashes(row["media_url"])
    etag = f'"media-{(sha or media_id)[:16]}"'
    return path, etag


def resolve_operator_content(request: OperatorContentResolveRequest, *, actor: str) -> dict[str, Any]:
    """Authorized operator workflow to resolve conflicting amenities, verify/reject media, or curate descriptions."""
    ensure_schema()
    now = _now()
    cid = request.canonical_property_id
    with connect(immediate=True) as conn:
        prop = conn.execute(
            "SELECT canonical_id, destination, description, version FROM prism_canonical_properties WHERE canonical_id = ?",
            (cid,),
        ).fetchone()
        if prop is None:
            raise ContentNotFound(f"Unknown canonical hotel '{cid}'.")

        before_state: dict[str, Any] = {}
        after_state: dict[str, Any] = {}

        if request.action == "resolve_amenity":
            norm_code = normalize_amenity(request.amenity_code)
            if not norm_code or request.amenity_status is None:
                raise ContentValidationError("resolve_amenity requires both amenity_code and amenity_status.")
            prev = conn.execute(
                "SELECT status, evidence_source FROM prism_hotel_amenities "
                "WHERE canonical_property_id = ? AND amenity_code = ?",
                (cid, norm_code),
            ).fetchone()
            before_state = dict(prev) if prev else {"status": "unknown", "evidence_source": None}
            op_source = f"operator_verified:{actor}"
            conn.execute(
                """INSERT INTO prism_hotel_amenities
                   (canonical_property_id, amenity_code, status, evidence_source, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(canonical_property_id, amenity_code) DO UPDATE SET
                       status = excluded.status, evidence_source = excluded.evidence_source, updated_at = excluded.updated_at""",
                (cid, norm_code, request.amenity_status, op_source, now),
            )
            after_state = {"amenity_code": norm_code, "status": request.amenity_status, "evidence_source": op_source}

        elif request.action in ("verify_media", "reject_media"):
            if not request.media_id:
                raise ContentValidationError(f"{request.action} requires media_id.")
            m_row = conn.execute(
                "SELECT media_id, verification_status, license_info FROM prism_hotel_media "
                "WHERE media_id = ? AND canonical_property_id = ?",
                (request.media_id, cid),
            ).fetchone()
            if m_row is None:
                raise ContentNotFound(f"Unknown media '{request.media_id}' on property '{cid}'.")
            before_state = dict(m_row)
            if request.action == "verify_media":
                conn.execute(
                    "UPDATE prism_hotel_media SET verification_status = 'verified' WHERE media_id = ?",
                    (request.media_id,),
                )
                after_state = {"media_id": request.media_id, "verification_status": "verified"}
            else:
                conn.execute(
                    "UPDATE prism_hotel_media SET verification_status = 'placeholder', license_info = 'restricted' WHERE media_id = ?",
                    (request.media_id,),
                )
                after_state = {"media_id": request.media_id, "verification_status": "placeholder", "license_info": "restricted"}

        elif request.action == "update_description":
            if not request.description:
                raise ContentValidationError("update_description requires description text.")
            before_state = {"description": prop["description"]}
            conn.execute(
                "UPDATE prism_canonical_properties SET description = ?, version = version + 1, updated_at = ? WHERE canonical_id = ?",
                (request.description, now, cid),
            )
            after_state = {"description": request.description}

        next_rev = _bump_revision(conn, now)
        prop_dest = prop["destination"] if "destination" in prop.keys() else None
        if prop_dest:
            repo._bump_destination_revisions(conn, [prop_dest], now, structural=True, price=False)
        else:
            conn.execute(
                "UPDATE prism_destination_revisions SET structural_rev = structural_rev + 1, updated_at = ?",
                (now,),
            )
        _audit(
            conn,
            "content_enrichment",
            cid,
            request.action,
            before_state,
            {**after_state, "actor": actor, "reason": request.reason, "catalogue_revision": next_rev},
            now,
        )

    repo.clear_snapshot_cache(destinations=[prop_dest] if prop_dest else None)
    content, etag = get_hotel_enrichment(cid)
    return {
        "resolved": True,
        "action": request.action,
        "actor": actor,
        "catalogue_revision": next_rev,
        "etag": etag,
        "content": content,
    }
