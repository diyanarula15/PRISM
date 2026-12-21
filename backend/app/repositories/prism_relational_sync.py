"""Relational persistence sync helpers for PRISM's normalized multi-supplier layer.

Keeps prism_destinations, prism_locations, prism_suppliers, hotel/room/experience canonical
mappings, commercial policies, price components, dated quotes, match evidence/review queue,
mapping history, and normalized itinerary tables in lockstep with ingestion & itinerary writes.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sqlite3
from typing import Any

from app.lib.catalog_identity import canonical_hash, canonical_json
from app.prism.matching import (
    ALGORITHM_VERSION,
    evaluate_experience_pair,
    evaluate_hotel_pair,
    evaluate_room_pair,
)
from app.prism.normalize import (
    compute_total_price,
    coordinates,
    fold_text,
    is_text_list,
    is_whole,
    normalize_amenities,
    normalize_bed,
    offer_destination,
)
from app.prism.policies import (
    CURRENCY_SPECS,
    FIXTURE_FX_EFFECTIVE_AT,
    FIXTURE_FX_SOURCE,
    parse_cancellation_policy,
    parse_payment_policy,
)

# Verified public city-center metadata for PRISM's 6 core destinations.
KNOWN_DESTINATIONS: dict[str, dict[str, Any]] = {
    "bali": {
        "destination_id": "dest-bali",
        "slug": "bali",
        "name": "Bali",
        "country_code": "ID",
        "city_or_region": "Bali, Indonesia",
        "latitude": -8.5069,
        "longitude": 115.2625,
        "timezone": "Asia/Makassar",
        "default_currency": "IDR",
        "description": "Island province of Indonesia known for terraced hills, temple coastlines, craft neighborhoods in Ubud, and beach towns across Seminyak, Sanur, and Uluwatu.",
    },
    "bangkok": {
        "destination_id": "dest-bangkok",
        "slug": "bangkok",
        "name": "Bangkok",
        "country_code": "TH",
        "city_or_region": "Bangkok, Thailand",
        "latitude": 13.7563,
        "longitude": 100.5018,
        "timezone": "Asia/Bangkok",
        "default_currency": "THB",
        "description": "Thailand's riverside capital blending royal heritage temples, street-food quarters, Chao Phraya ferry routes, and dense transit-linked districts.",
    },
    "singapore": {
        "destination_id": "dest-singapore",
        "slug": "singapore",
        "name": "Singapore",
        "country_code": "SG",
        "city_or_region": "Singapore",
        "latitude": 1.3521,
        "longitude": 103.8198,
        "timezone": "Asia/Singapore",
        "default_currency": "SGD",
        "description": "Compact island city-state spanning Marina Bay gardens, historic ethnic enclaves, Sentosa attractions, and high-efficiency metro logistics.",
    },
    "dubai": {
        "destination_id": "dest-dubai",
        "slug": "dubai",
        "name": "Dubai",
        "country_code": "AE",
        "city_or_region": "Dubai, UAE",
        "latitude": 25.2048,
        "longitude": 55.2708,
        "timezone": "Asia/Dubai",
        "default_currency": "AED",
        "description": "Desert metropolis pairing Downtown landmarks, Marina waterfront resorts, creekside heritage souks, and desert conservation excursions.",
    },
    "kyoto": {
        "destination_id": "dest-kyoto",
        "slug": "kyoto",
        "name": "Kyoto",
        "country_code": "JP",
        "city_or_region": "Kyoto, Japan",
        "latitude": 35.0116,
        "longitude": 135.7681,
        "timezone": "Asia/Tokyo",
        "default_currency": "JPY",
        "description": "Historic imperial capital of Japan featuring Higashiyama shrines, Arashiyama bamboo groves, traditional machiya stays, and culinary alleys.",
    },
    "jaipur": {
        "destination_id": "dest-jaipur",
        "slug": "jaipur",
        "name": "Jaipur",
        "country_code": "IN",
        "city_or_region": "Jaipur, Rajasthan, India",
        "latitude": 26.9124,
        "longitude": 75.7873,
        "timezone": "Asia/Kolkata",
        "default_currency": "INR",
        "description": "Rajasthan's Pink City celebrated for hilltop forts, royal palaces, heritage havelis, bazaar craft walks, and culinary experiences.",
    },
}

KNOWN_SUPPLIERS: dict[str, dict[str, Any]] = {
    "AtlasBed Wholesale": {
        "supplier_id": "sup-atlas",
        "supplier_code": "SUP-ATLAS",
        "adapter_name": "atlas_nested",
        "default_currency": "USD",
        "categories": ["hotel"],
        "integration_type": "simulated_feed",
        "data_source_type": "synthetic",
    },
    "BazaarStays Direct": {
        "supplier_id": "sup-bazaar",
        "supplier_code": "SUP-BAZAAR",
        "adapter_name": "bazaar_flat",
        "default_currency": "INR",
        "categories": ["hotel"],
        "integration_type": "simulated_feed",
        "data_source_type": "synthetic",
    },
    "Meridian Rooms & Tours": {
        "supplier_id": "sup-meridian",
        "supplier_code": "SUP-MERIDIAN",
        "adapter_name": "meridian_text",
        "default_currency": "INR",
        "categories": ["hotel", "experience"],
        "integration_type": "simulated_feed",
        "data_source_type": "synthetic",
    },
    "Horizon GDS Connect": {
        "supplier_id": "sup-horizon",
        "supplier_code": "SUP-HORIZON",
        "adapter_name": "horizon_gds",
        "default_currency": "INR",
        "categories": ["hotel"],
        "integration_type": "gds",
        "data_source_type": "synthetic",
    },
    "Kaleido Experiences": {
        "supplier_id": "sup-kaleido",
        "supplier_code": "SUP-KALEIDO",
        "adapter_name": "kaleido_exp",
        "default_currency": "INR",
        "categories": ["experience"],
        "integration_type": "simulated_feed",
        "data_source_type": "synthetic",
    },
    "Nomad Local Direct": {
        "supplier_id": "sup-nomad",
        "supplier_code": "SUP-NOMAD",
        "adapter_name": "nomad_direct",
        "default_currency": "INR",
        "categories": ["hotel", "experience"],
        "integration_type": "direct_connect",
        "data_source_type": "synthetic",
    },
}


def ensure_destination(conn: sqlite3.Connection, dest_name: str, now: str) -> tuple[str, str]:
    """Ensure a destination row exists; return (destination_id, timezone)."""
    slug = fold_text(dest_name).replace(" ", "-") or "bali"
    known = KNOWN_DESTINATIONS.get(slug)
    if known:
        conn.execute(
            """INSERT INTO prism_destinations
               (destination_id, slug, name, country_code, city_or_region, latitude, longitude,
                timezone, default_currency, description, active, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
               ON CONFLICT(destination_id) DO NOTHING""",
            (
                known["destination_id"],
                known["slug"],
                known["name"],
                known["country_code"],
                known["city_or_region"],
                known["latitude"],
                known["longitude"],
                known["timezone"],
                known["default_currency"],
                known["description"],
                now,
                now,
            ),
        )
        return known["destination_id"], known["timezone"]

    dest_id = f"dest-{slug}"
    existing = conn.execute(
        "SELECT destination_id, timezone FROM prism_destinations WHERE destination_id = ? OR lower(name) = lower(?)",
        (dest_id, dest_name),
    ).fetchone()
    if existing:
        return existing["destination_id"], existing["timezone"]
    conn.execute(
        """INSERT INTO prism_destinations
           (destination_id, slug, name, country_code, city_or_region, latitude, longitude,
            timezone, default_currency, description, active, created_at, updated_at)
           VALUES (?, ?, ?, 'XX', ?, 0.0, 0.0, 'UTC', 'INR', ?, 1, ?, ?)
           ON CONFLICT(destination_id) DO NOTHING""",
        (dest_id, slug, dest_name, dest_name, f"Travel destination {dest_name}.", now, now),
    )
    return dest_id, "UTC"


def ensure_exchange_rates(conn: sqlite3.Connection) -> None:
    """Seed reproducible fixture FX rates idempotently (never claimed as live market rates)."""
    for code, spec in CURRENCY_SPECS.items():
        if code == "INR":
            continue
        conn.execute(
            """INSERT OR IGNORE INTO prism_exchange_rates
               (source_currency, target_currency, rate_micros, effective_at, source, data_origin)
               VALUES (?, 'INR', ?, ?, ?, 'sample_fixture')""",
            (code, spec["rate_micros"], FIXTURE_FX_EFFECTIVE_AT, FIXTURE_FX_SOURCE),
        )


def ensure_supplier(
    conn: sqlite3.Connection,
    supplier_name: str,
    *,
    adapter_name: str = "canonical",
    data_mode: str = "sample_fixture",
    destination: str = "Bali",
    now: str,
) -> str:
    """Ensure a supplier registry record exists and return its supplier_id."""
    known = KNOWN_SUPPLIERS.get(supplier_name)
    if known:
        sid = known["supplier_id"]
        row = conn.execute(
            "SELECT supported_destinations_json FROM prism_suppliers WHERE supplier_id = ?", (sid,)
        ).fetchone()
        if row is None:
            conn.execute(
                """INSERT INTO prism_suppliers
                   (supplier_id, supplier_code, name, adapter_name, supported_categories_json,
                    supported_destinations_json, integration_type, data_source_type,
                    default_currency, active, last_synced_at, config_metadata_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, '{}', ?, ?)
                   ON CONFLICT(supplier_id) DO UPDATE SET last_synced_at = excluded.last_synced_at, updated_at = excluded.updated_at""",
                (
                    sid,
                    known["supplier_code"],
                    supplier_name,
                    known["adapter_name"],
                    canonical_json(known["categories"]),
                    canonical_json([destination]),
                    known["integration_type"],
                    known["data_source_type"],
                    known["default_currency"],
                    now,
                    now,
                    now,
                ),
            )
        else:
            import json
            dests = set(json.loads(row["supported_destinations_json"] or "[]"))
            if destination not in dests:
                dests.add(destination)
                conn.execute(
                    "UPDATE prism_suppliers SET supported_destinations_json = ?, last_synced_at = ?, updated_at = ? WHERE supplier_id = ?",
                    (canonical_json(sorted(dests)), now, now, sid),
                )
        return sid

    slug = fold_text(supplier_name).replace(" ", "-") or "supplier"
    sid = f"sup-{slug[:32]}"
    existing = conn.execute(
        "SELECT supplier_id FROM prism_suppliers WHERE name = ? OR supplier_id = ? LIMIT 1",
        (supplier_name, sid),
    ).fetchone()
    if existing is not None:
        conn.execute(
            "UPDATE prism_suppliers SET last_synced_at = ?, updated_at = ? WHERE supplier_id = ?",
            (now, now, existing["supplier_id"]),
        )
        return existing["supplier_id"]

    code = ("SUP-" + "".join(ch for ch in slug.upper() if ch.isalnum())[:12])
    source_type = (
        "authorized_live"
        if data_mode == "live"
        else ("sample_fixture" if data_mode == "sample_fixture" else "synthetic")
    )
    integration_type = (
        "rest_api"
        if data_mode == "live"
        else ("fixture" if data_mode == "sample_fixture" else "simulated_feed")
    )
    conn.execute(
        """INSERT INTO prism_suppliers
           (supplier_id, supplier_code, name, adapter_name, supported_categories_json,
            supported_destinations_json, integration_type, data_source_type,
            default_currency, active, last_synced_at, config_metadata_json, created_at, updated_at)
           VALUES (?, ?, ?, ?, '["hotel","experience"]', ?, ?, ?, 'INR', 1, ?, '{}', ?, ?)
           ON CONFLICT(name) DO UPDATE SET last_synced_at = excluded.last_synced_at, updated_at = excluded.updated_at""",
        (
            sid,
            code,
            supplier_name,
            adapter_name,
            canonical_json([destination]),
            integration_type,
            source_type,
            now,
            now,
            now,
        ),
    )
    row = conn.execute("SELECT supplier_id FROM prism_suppliers WHERE name = ?", (supplier_name,)).fetchone()
    return row["supplier_id"]


def ensure_location(
    conn: sqlite3.Connection,
    *,
    location_id: str,
    destination_id: str,
    name: str,
    location_type: str,
    address: str | None,
    neighborhood: str | None,
    lat: float | None,
    lng: float | None,
    coordinate_source: str = "synthetic",
    coordinate_precision: str = "street",
    accessibility: dict | None = None,
    now: str,
) -> str:
    if lat is None or lng is None:
        coordinate_source = "unknown"
        coordinate_precision = "unknown"
    conn.execute(
        """INSERT INTO prism_locations
           (location_id, destination_id, name, location_type, address, neighborhood,
            latitude, longitude, coordinate_source, coordinate_precision, accessibility_json, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(location_id) DO UPDATE SET
               address = COALESCE(excluded.address, prism_locations.address),
               neighborhood = COALESCE(excluded.neighborhood, prism_locations.neighborhood),
               latitude = COALESCE(excluded.latitude, prism_locations.latitude),
               longitude = COALESCE(excluded.longitude, prism_locations.longitude),
               updated_at = excluded.updated_at""",
        (
            location_id,
            destination_id,
            name,
            location_type,
            address,
            neighborhood,
            lat,
            lng,
            coordinate_source,
            coordinate_precision,
            canonical_json(accessibility or {}),
            now,
            now,
        ),
    )
    return location_id


def upsert_cancellation_policy(conn: sqlite3.Connection, policy: dict, now: str) -> str:
    conn.execute(
        """INSERT INTO prism_cancellation_policies
           (policy_id, policy_hash, original_text, classification, refundable_status,
            free_cancellation_hours, applicable_timezone, penalty_tiers_json, policy_version,
            interpretation_confidence, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
           ON CONFLICT(policy_hash) DO NOTHING""",
        (
            policy["policy_id"],
            policy["policy_hash"],
            policy["original_text"],
            policy["classification"],
            policy["refundable_status"],
            policy["free_cancellation_hours"],
            policy["applicable_timezone"],
            canonical_json(policy["penalty_tiers"]),
            policy["interpretation_confidence"],
            now,
        ),
    )
    row = conn.execute(
        "SELECT policy_id FROM prism_cancellation_policies WHERE policy_hash = ?",
        (policy["policy_hash"],),
    ).fetchone()
    return row["policy_id"]


def upsert_payment_policy(conn: sqlite3.Connection, policy: dict, now: str) -> str:
    conn.execute(
        """INSERT INTO prism_payment_policies
           (policy_id, policy_hash, payment_type, deposit_percent, payment_deadline_hours,
            original_text, restrictions_json, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(policy_hash) DO NOTHING""",
        (
            policy["policy_id"],
            policy["policy_hash"],
            policy["payment_type"],
            policy["deposit_percent"],
            policy["payment_deadline_hours"],
            policy["original_text"],
            canonical_json(policy["restrictions"]),
            now,
        ),
    )
    row = conn.execute(
        "SELECT policy_id FROM prism_payment_policies WHERE policy_hash = ?",
        (policy["policy_hash"],),
    ).fetchone()
    return row["policy_id"]


def _write_hotel_quotes(conn: sqlite3.Connection, quote_rows: list[tuple]) -> None:
    """Write the same bounded batch to the history and current tables in the caller's transaction."""
    conn.executemany(
        """INSERT INTO prism_hotel_rate_quotes
           (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
            base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
            currency, available_inventory, availability_status, restrictions_json,
            quoted_at, expires_at, source_type, quote_version)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(rate_plan_id, stay_date, guest_occupancy, quote_version) DO UPDATE SET
               checkout_date = excluded.checkout_date,
               pricing_unit = excluded.pricing_unit,
               currency = excluded.currency,
               source_type = excluded.source_type,
               restrictions_json = excluded.restrictions_json,
               base_amount = excluded.base_amount,
               mandatory_taxes = excluded.mandatory_taxes,
               mandatory_fees = excluded.mandatory_fees,
               discount_amount = excluded.discount_amount,
               total_payable_amount = excluded.total_payable_amount,
               available_inventory = excluded.available_inventory,
               availability_status = excluded.availability_status,
               expires_at = excluded.expires_at,
               quoted_at = excluded.quoted_at""",
        quote_rows,
    )
    # Wave 3 O7: Maintain hot current-quotes table for zero-temp-sort dated overlays
    conn.executemany(
        """INSERT INTO prism_hotel_rate_quotes_current
           (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
            base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
            currency, available_inventory, availability_status, restrictions_json,
            quoted_at, expires_at, source_type, quote_version)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
        quote_rows,
    )


def sync_hotel_rates(conn: sqlite3.Connection, rates: list[tuple[dict, str, str]], now: str) -> None:
    """Persist mapped rates without repeating room matching, policy writes or per-rate watermarks."""
    cancellations: dict[str, str] = {}
    payments: dict[str, str] = {}
    quote_rows: list[tuple] = []
    wrote_quotes = False
    for o, srm_id, tz in rates:
        oid = o["id"]
        rm = o.get("room") or {}
        rp_meta = o.get("rate_plan_meta") if isinstance(o.get("rate_plan_meta"), dict) else {}
        cpol = rp_meta.get("cancellation_policy") or parse_cancellation_policy(
            o.get("cancellation"), refundable=o.get("refundable"), timezone=tz
        )
        ppol = rp_meta.get("payment_policy") or parse_payment_policy(o.get("payment"))
        if cpol["policy_hash"] not in cancellations:
            cancellations[cpol["policy_hash"]] = upsert_cancellation_policy(conn, cpol, now)
        if ppol["policy_hash"] not in payments:
            payments[ppol["policy_hash"]] = upsert_payment_policy(conn, ppol, now)
        cpol_id = cancellations[cpol["policy_hash"]]
        ppol_id = payments[ppol["policy_hash"]]

        rp_id = f"rp-{oid}"
        ext_rp_id = rp_meta.get("external_rate_plan_id") or oid
        min_stay = max(1, int(rp_meta.get("minimum_stay") or 1))
        max_stay = max(min_stay, int(rp_meta.get("maximum_stay") or 30))
        conn.execute(
            """INSERT INTO prism_hotel_rate_plans
               (rate_plan_id, offer_id, supplier_room_mapping_id, external_rate_plan_id,
                meal_plan, cancellation_policy_id, payment_policy_id, currency,
                minimum_stay, maximum_stay, occupancy_conditions_json, refundable_status,
                booking_conditions_json, active_status, source_version, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 1, ?, ?)
               ON CONFLICT(rate_plan_id) DO UPDATE SET
                   minimum_stay = CASE WHEN ? THEN excluded.minimum_stay ELSE prism_hotel_rate_plans.minimum_stay END,
                   maximum_stay = CASE WHEN ? THEN excluded.maximum_stay ELSE prism_hotel_rate_plans.maximum_stay END,
                   meal_plan = excluded.meal_plan,
                   cancellation_policy_id = excluded.cancellation_policy_id,
                   payment_policy_id = excluded.payment_policy_id,
                   refundable_status = excluded.refundable_status,
                   source_version = prism_hotel_rate_plans.source_version + 1,
                   updated_at = excluded.updated_at""",
            (
                rp_id,
                oid,
                srm_id,
                ext_rp_id,
                o.get("meal"),
                cpol_id,
                ppol_id,
                o.get("currency") if isinstance(o.get("currency"), str) and len(o.get("currency")) == 3 else "INR",
                min_stay,
                max_stay,
                canonical_json({"max_adults": rm.get("max_adults") or rm.get("occupancy"), "max_children": rm.get("max_children", 0)}),
                cpol["refundable_status"],
                canonical_json({"source_currency": rp_meta.get("source_currency", "INR"), "fx_conversion": rp_meta.get("fx_conversion")}),
                now,
                now,
                "minimum_stay" in rp_meta and "maximum_stay" in rp_meta,
                "minimum_stay" in rp_meta and "maximum_stay" in rp_meta,
            ),
        )

        # Price components
        comps = o.get("price_components")
        if comps is None and is_whole(o.get("base_price")):
            comps = [{"component_type": "base_price", "amount_minor": o["base_price"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "Base room rate"}]
            if is_whole(o.get("taxes")) and o["taxes"] > 0:
                comps.append({"component_type": "tax", "amount_minor": o["taxes"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "Taxes"})
            if is_whole(o.get("mandatory_fees")) and o["mandatory_fees"] > 0:
                comps.append({"component_type": "mandatory_resort_fee", "amount_minor": o["mandatory_fees"], "currency": "INR", "payment_timing": "payable_at_property", "obligation": "mandatory", "description": "Mandatory property fees"})
        if comps:
            conn.execute("DELETE FROM prism_price_components WHERE offer_kind = 'hotel_rate_plan' AND offer_ref_id = ?", (rp_id,))
            conn.executemany(
                """INSERT INTO prism_price_components
                   (offer_kind, offer_ref_id, component_type, amount_minor, currency, payment_timing, obligation, description)
                   VALUES ('hotel_rate_plan', ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        rp_id,
                        c["component_type"],
                        c["amount_minor"],
                        c.get("currency", "INR"),
                        c.get("payment_timing", "included"),
                        c.get("obligation", "mandatory"),
                        c.get("description"),
                    )
                    for c in comps
                ],
            )

        for q in o.get("dated_quotes") or ():
            stay_date = q.get("stay_date")
            if not stay_date:
                continue
            quote_rows.append((
                rp_id,
                stay_date,
                q.get("checkout_date"),
                max(1, int(q.get("guest_occupancy") or rm.get("occupancy") or 2)),
                q.get("pricing_unit", "per_room_night"),
                q.get("base_amount"),
                q.get("mandatory_taxes"),
                q.get("mandatory_fees"),
                int(q.get("discount_amount") or 0),
                q.get("total_payable_amount"),
                q.get("currency", "INR"),
                max(0, int(q.get("available_inventory") or 0)),
                q.get("availability_status", "available"),
                canonical_json(q.get("restrictions") or {}),
                q.get("quoted_at") or now,
                q.get("expires_at"),
                q.get("source_type", "synthetic"),
                int(q.get("quote_version") or 1),
            ))
            if len(quote_rows) == 512:
                _write_hotel_quotes(conn, quote_rows)
                quote_rows.clear()
                wrote_quotes = True
    if quote_rows:
        _write_hotel_quotes(conn, quote_rows)
    if wrote_quotes or quote_rows:
        max_qid = conn.execute("SELECT COALESCE(MAX(id), 0) FROM prism_hotel_rate_quotes").fetchone()[0]
        conn.execute(
            """INSERT INTO prism_catalogue_meta (key, value, updated_at)
               VALUES ('hot_quotes_synced_max_id', ?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
            (str(max_qid), now),
        )


def sync_hotel_group_relational(
    conn: sqlite3.Connection,
    *,
    canonical_id: str,
    group: dict,
    data_mode: str,
    dataset_profile: str,
    now: str,
    record_match_evidence: bool = True,
    changed_offer_ids: set[str] | None = None,
) -> None:
    """Populate normalized destination, location, supplier mappings, aliases, amenities, media,
    room mappings, rate plans, dated quotes, price components, and match evidence for one hotel group."""
    offers = group["offers"]
    anchor = offers[0]
    dest_name = offer_destination(anchor)
    dest_id, tz = ensure_destination(conn, dest_name, now)
    coords = next((pin for o in offers if (pin := coordinates(o)) is not None), None)
    lat, lng = coords if coords is not None else (None, None)
    # Merge non-null hotel_meta fields across ALL offers in the group so fields from any corroborating supplier
    # (e.g., star_category, property_type, media_url, check_in/out) are preserved without losing earlier values.
    hotel_meta: dict[str, Any] = {}
    media_urls: list[str] = []
    for o in offers:
        om = o.get("hotel_meta")
        if not isinstance(om, dict):
            continue
        for k, v in om.items():
            if v is not None and v != "" and k not in hotel_meta:
                hotel_meta[k] = v
        m_url = om.get("media_url")
        if isinstance(m_url, str) and m_url.strip() and m_url.strip() not in media_urls:
            media_urls.append(m_url.strip())

    loc_id = ensure_location(
        conn,
        location_id=f"loc-{canonical_id}",
        destination_id=dest_id,
        name=group["name"],
        location_type="hotel",
        address=anchor.get("address"),
        neighborhood=anchor.get("neighborhood"),
        lat=lat,
        lng=lng,
        coordinate_source=hotel_meta.get("coordinate_source", "synthetic"),
        coordinate_precision=hotel_meta.get("coordinate_precision", "street"),
        now=now,
    )

    qualities = [o["quality"] for o in offers if isinstance(o.get("quality"), (int, float))]
    avg_q = round(sum(qualities) / len(qualities), 2) if qualities else None
    raw_ptype = hotel_meta.get("property_type")
    prop_type = (
        raw_ptype
        if raw_ptype in {"budget", "boutique", "business", "mid_range", "luxury", "resort", "family", "apartment", "hotel"}
        else None
    )
    # Never fabricate official star_category from guest review quality_rating (FR-07.01 / FR-07.03);
    # preserve existing star_category & property_type via COALESCE when re-syncing offers without hotel_meta.
    raw_star = hotel_meta.get("star_category")
    star_cat = (
        int(raw_star)
        if isinstance(raw_star, int) and not isinstance(raw_star, bool) and 1 <= raw_star <= 5
        else None
    )

    conn.execute(
        """UPDATE prism_canonical_properties
           SET destination = ?, destination_id = ?, location_id = ?,
               property_type = COALESCE(?, property_type),
               star_category = COALESCE(?, star_category),
               description = COALESCE(?, description),
               check_in_time = COALESCE(?, check_in_time), check_out_time = COALESCE(?, check_out_time),
               quality_rating = ?, rating_source = ?, active_status = 'active', dataset_profile = ?
           WHERE canonical_id = ?""",
        (
            dest_name,
            dest_id,
            loc_id,
            prop_type,
            star_cat,
            hotel_meta.get("description"),
            hotel_meta.get("check_in_time"),
            hotel_meta.get("check_out_time"),
            avg_q,
            "sample_fixture" if data_mode == "sample_fixture" else "synthetic",
            dataset_profile,
            canonical_id,
        ),
    )

    # Aliases & amenities (source-quality conflict preservation per FR-07.03 / AC-07.01; never overwrites operator verification).
    from app.prism.enrichment import (
        AmenityClaim,
        compute_local_asset_hashes,
        encode_amenity_resolution,
        resolve_amenity_claims,
    )

    seen_aliases: set[str] = set()
    claims_by_amenity: dict[str, list[AmenityClaim]] = {}
    for o in offers:
        for nm in [o.get("name"), *(o.get("aliases") or [])]:
            norm_nm = fold_text(nm)
            if norm_nm and norm_nm not in seen_aliases:
                seen_aliases.add(norm_nm)
                conn.execute(
                    """INSERT OR IGNORE INTO prism_hotel_aliases
                       (canonical_property_id, alternate_name, normalized_alternate_name, language, source, confidence, review_status, created_at)
                       VALUES (?, ?, ?, 'en', ?, ?, 'approved', ?)""",
                    (canonical_id, nm, norm_nm, o["supplier"], group["confidence"], now),
                )
        for am in normalize_amenities(o.get("amenities") or []):
            claims_by_amenity.setdefault(am, []).append(AmenityClaim(am, "available", o["supplier"]))
        ometa = o.get("hotel_meta") if isinstance(o.get("hotel_meta"), dict) else {}
        for unav in normalize_amenities(ometa.get("unavailable_amenities") or []):
            claims_by_amenity.setdefault(unav, []).append(AmenityClaim(unav, "unavailable", o["supplier"]))
        for unav in normalize_amenities(o.get("unavailable_amenities") or []):
            claims_by_amenity.setdefault(unav, []).append(AmenityClaim(unav, "unavailable", o["supplier"]))

    if claims_by_amenity:
        existing_am = {
            r["amenity_code"]: (r["status"], r["evidence_source"])
            for r in conn.execute(
                "SELECT amenity_code, status, evidence_source FROM prism_hotel_amenities WHERE canonical_property_id = ?",
                (canonical_id,),
            ).fetchall()
        }
        for am_code, claims in sorted(claims_by_amenity.items()):
            prev = existing_am.get(am_code)
            if prev and str(prev[1] or "").startswith("operator_verified:"):
                continue  # Operator-verified amenity resolution is authoritative and never overwritten by sync.
            resolved = resolve_amenity_claims(claims)
            db_status, db_evidence = encode_amenity_resolution(resolved)
            conn.execute(
                """INSERT INTO prism_hotel_amenities
                   (canonical_property_id, amenity_code, status, evidence_source, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(canonical_property_id, amenity_code) DO UPDATE SET
                       status = excluded.status, evidence_source = excluded.evidence_source, updated_at = excluded.updated_at""",
                (canonical_id, am_code, db_status, db_evidence, now),
            )

    for m_idx, m_url in enumerate(media_urls):
        sha_hex, _, _ = compute_local_asset_hashes(m_url)
        # Only persist local catalog assets as 'verified' when the image file genuinely exists on disk (AC-07.02).
        if sha_hex is None:
            continue
        conn.execute(
            """INSERT OR IGNORE INTO prism_hotel_media
               (media_id, canonical_property_id, media_url, media_type, original_source,
                license_info, attribution, verification_status, content_hash, display_order, created_at)
               VALUES (?, ?, ?, 'photo', 'local_catalog_asset', 'project_demo_attribution',
                       'See images/ATTRIBUTIONS.md', 'verified', ?, ?, ?)""",
            (f"media-{canonical_id}-{m_idx}", canonical_id, m_url, sha_hex, m_idx, now),
        )

    # Mapping work stays scoped to this property and transaction.
    supplier_ids: dict[str, str] = {}
    rates: list[tuple[dict, str, str]] = []
    # Existing neighbours were loaded from compact JSON without dated metadata.
    # Reuse their plans when the underlying supplier room mapping survived.
    existing_mappings = {}
    if changed_offer_ids is not None:
        peers = [o["id"] for o in offers if o["id"] not in changed_offer_ids]
        if peers:
            existing_mappings = dict(conn.execute(
                """SELECT offer_id, supplier_room_mapping_id FROM prism_hotel_rate_plans
                   WHERE offer_id IN (SELECT value FROM json_each(?))""",
                (canonical_json(peers),),
            ))
    for o in offers:
        oid = o["id"]
        rg_id = o.get("room_group_id")
        rm = o.get("room") if isinstance(o.get("room"), dict) else {}
        if o["supplier"] not in supplier_ids:
            supplier_ids[o["supplier"]] = ensure_supplier(
                conn, o["supplier"], data_mode=data_mode, destination=dest_name, now=now
            )
        supplier_id = supplier_ids[o["supplier"]]
        if rg_id:
            conn.execute(
                """UPDATE prism_room_groups
                   SET canonical_room_name = COALESCE(?, canonical_room_name),
                       max_adults = COALESCE(?, max_adults),
                       max_children = COALESCE(?, max_children),
                       view_type = COALESCE(?, view_type),
                       accessibility_json = COALESCE(?, accessibility_json),
                       amenities_json = COALESCE(?, amenities_json)
                   WHERE room_group_id = ?""",
                (
                    rm.get("name"),
                    rm.get("max_adults") or rm.get("occupancy"),
                    rm.get("max_children", 0),
                    rm.get("view_type"),
                    canonical_json(rm.get("accessibility") or {}),
                    canonical_json(rm.get("amenities") or []),
                    rg_id,
                ),
            )

        ext_hotel_id = o["supplier_property_id"]
        shm_id = f"shm-{supplier_id}-{canonical_hash({'e': ext_hotel_id})[:10]}"
        prev_shm = conn.execute(
            "SELECT mapping_id, canonical_property_id FROM prism_supplier_hotel_mappings WHERE supplier_id = ? AND external_hotel_id = ?",
            (supplier_id, ext_hotel_id),
        ).fetchone()
        if prev_shm is None:
            conn.execute(
                """INSERT INTO prism_supplier_hotel_mappings
                   (mapping_id, supplier_id, external_hotel_id, canonical_property_id,
                    original_name, original_address, supplier_lat, supplier_lng,
                    match_confidence, match_evidence_json, mapping_status, locked_by_operator,
                    mapping_version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', 0, 1, ?, ?)""",
                (
                    shm_id,
                    supplier_id,
                    ext_hotel_id,
                    canonical_id,
                    o["name"],
                    o.get("address"),
                    o.get("lat"),
                    o.get("lng"),
                    group["confidence"],
                    canonical_json(group["evidence"]),
                    now,
                    now,
                ),
            )
            conn.execute(
                """INSERT INTO prism_entity_mapping_history
                   (entity_type, supplier_id, external_id, previous_canonical_id, new_canonical_id, change_type, actor, reason, changed_at)
                   VALUES ('hotel', ?, ?, NULL, ?, 'initial_link', 'system', 'entity_resolution', ?)""",
                (supplier_id, ext_hotel_id, canonical_id, now),
            )
        else:
            shm_id = prev_shm["mapping_id"]
            if prev_shm["canonical_property_id"] != canonical_id:
                old_cid = prev_shm["canonical_property_id"]
                old_still_active = conn.execute(
                    "SELECT 1 FROM prism_offers WHERE kind = 'hotel' AND active = 1 AND supplier = ? AND supplier_entity_id = ? AND canonical_id = ? LIMIT 1",
                    (o["supplier"], ext_hotel_id, old_cid),
                ).fetchone()
                if old_still_active is None:
                    # Property genuinely relinked; remove old property's room mappings before updating composite FK target.
                    conn.execute("DELETE FROM prism_supplier_room_mappings WHERE supplier_hotel_mapping_id = ?", (shm_id,))
                    conn.execute(
                        """UPDATE prism_supplier_hotel_mappings
                           SET canonical_property_id = ?, match_confidence = ?, match_evidence_json = ?,
                               mapping_version = mapping_version + 1, updated_at = ?
                           WHERE mapping_id = ? AND locked_by_operator = 0""",
                        (canonical_id, group["confidence"], canonical_json(group["evidence"]), now, shm_id),
                    )
                    conn.execute(
                        """INSERT INTO prism_entity_mapping_history
                           (entity_type, supplier_id, external_id, previous_canonical_id, new_canonical_id, change_type, actor, reason, changed_at)
                           VALUES ('hotel', ?, ?, ?, ?, 'relinked', 'system', 'recluster_update', ?)""",
                        (supplier_id, ext_hotel_id, old_cid, canonical_id, now),
                    )
                else:
                    # Supplier property split across two active clusters due to degraded attributes;
                    # do not violate composite room->property FK invariant.
                    rg_id = None

        # Rate plan + supplier room mapping (only when room_group_id exists).
        rp_id = None
        if rg_id:
            ext_room_id = rm.get("external_room_id") or f"RM-{canonical_hash({'n': rm.get('name'), 'c': rm.get('category'), 'b': normalize_bed(rm.get('bed'))})[:8]}"
            srm_id = f"srm-{canonical_hash({'shm': shm_id, 'r': ext_room_id})[:12]}"
            existing_srm = conn.execute(
                "SELECT mapping_id FROM prism_supplier_room_mappings WHERE supplier_id = ? AND supplier_hotel_mapping_id = ? AND external_room_id = ?",
                (supplier_id, shm_id, ext_room_id),
            ).fetchone()
            if existing_srm is None:
                conn.execute(
                    """INSERT INTO prism_supplier_room_mappings
                       (mapping_id, supplier_id, supplier_hotel_mapping_id, canonical_property_id,
                        external_room_id, room_group_id, original_room_label, supplier_room_attributes_json,
                        match_confidence, match_evidence_json, mapping_status, mapping_version, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.96, '["Room category, bed, and occupancy matched."]', 'confirmed', 1, ?, ?)""",
                    (
                        srm_id,
                        supplier_id,
                        shm_id,
                        canonical_id,
                        ext_room_id,
                        rg_id,
                        rm.get("name") or "Standard Room",
                        canonical_json(rm),
                        now,
                        now,
                    ),
                )
            else:
                srm_id = existing_srm["mapping_id"]

            rp_id = f"rp-{oid}"
            if existing_mappings.get(oid) != srm_id:
                rates.append((o, srm_id, tz))

        conn.execute(
            """UPDATE prism_offers
               SET destination = ?, destination_id = ?, supplier_id = ?, rate_plan_id = ?, dataset_profile = ?
               WHERE offer_id = ?""",
            (dest_name, dest_id, supplier_id, rp_id, dataset_profile, oid),
        )

    sync_hotel_rates(conn, rates, now)

    # Persist pairwise hotel match evidence inside this cluster (anchor vs cross-supplier peers)
    # AND evaluate uncertain room pairs within the same canonical hotel for operator review.
    if record_match_evidence and len(offers) > 1:
        anchor_offer = offers[0]
        seen_suppliers = {anchor_offer["supplier"]}
        for peer in offers[1:]:
            if peer["supplier"] in seen_suppliers and peer["supplier_property_id"] == anchor_offer["supplier_property_id"]:
                continue
            seen_suppliers.add(peer["supplier"])
            _persist_match_pair(conn, "hotel", anchor_offer, peer, "blocking_key_cluster", now)

        # Check distinct room groups within this hotel for uncertain room pairs (missing bed/occupancy).
        reps_by_rg: dict[str, dict] = {}
        for o in offers:
            rg = o.get("room_group_id")
            if rg and rg not in reps_by_rg:
                reps_by_rg[rg] = {**o, "canonical_id": canonical_id}
        rg_reps = list(reps_by_rg.values())
        for i in range(len(rg_reps)):
            for j in range(i + 1, len(rg_reps)):
                left, right = sorted((rg_reps[i], rg_reps[j]), key=lambda o: o["id"])
                rev = evaluate_room_pair(left, right)
                if rev.get("needs_review"):
                    _persist_match_pair(conn, "room", left, right, "intra_property_room_check", now, evaluated_room=rev)


def sync_experience_group_relational(
    conn: sqlite3.Connection,
    *,
    experience_group_id: str,
    group: dict,
    data_mode: str,
    dataset_profile: str,
    now: str,
    record_match_evidence: bool = True,
) -> None:
    """Populate normalized experience group, variants, inclusions, requirements, departures, and quotes."""
    offers = group["offers"]
    anchor = offers[0]
    dest_name = offer_destination(anchor)
    dest_id, tz = ensure_destination(conn, dest_name, now)
    coords = next((pin for o in offers if (pin := coordinates(o)) is not None), None)
    lat, lng = coords if coords is not None else (None, None)
    vmeta0 = next((o.get("variant_meta") for o in offers if isinstance(o.get("variant_meta"), dict)), {}) or {}

    loc_id = ensure_location(
        conn,
        location_id=f"loc-{experience_group_id}",
        destination_id=dest_id,
        name=group["name"],
        location_type="attraction",
        address=anchor.get("address"),
        neighborhood=anchor.get("neighborhood"),
        lat=lat,
        lng=lng,
        coordinate_source="verified_public" if data_mode == "sample_fixture" else "synthetic",
        coordinate_precision="street",
        now=now,
    )

    interests_union = sorted({tag for o in offers for tag in (o.get("interests") or [])})
    qualities = [o["quality"] for o in offers if isinstance(o.get("quality"), (int, float))]
    avg_q = round(sum(qualities) / len(qualities), 2) if qualities else None

    conn.execute(
        """UPDATE prism_experience_groups
           SET destination = ?, destination_id = ?, location_id = ?, experience_category = ?,
               description = COALESCE(?, description), interest_tags_json = ?,
               physical_intensity = COALESCE(?, physical_intensity),
               indoor_outdoor_type = COALESCE(?, indoor_outdoor_type),
               weather_sensitivity = COALESCE(?, weather_sensitivity),
               quality_rating = ?, active_status = 'active', dataset_profile = ?
           WHERE experience_group_id = ?""",
        (
            dest_name,
            dest_id,
            loc_id,
            vmeta0.get("experience_category", "cultural_tour"),
            anchor.get("description"),
            canonical_json(interests_union),
            vmeta0.get("physical_intensity"),
            vmeta0.get("indoor_outdoor_type"),
            vmeta0.get("weather_sensitivity"),
            avg_q,
            dataset_profile,
            experience_group_id,
        ),
    )

    relations_by_id = {rel["offer_id"]: rel for rel in group.get("relations") or []}

    for o in offers:
        oid = o["id"]
        supplier_id = ensure_supplier(
            conn, o["supplier"], data_mode=data_mode, destination=dest_name, now=now
        )
        vmeta = o.get("variant_meta") if isinstance(o.get("variant_meta"), dict) else {}

        # Variant fingerprint distinguishes truly different experience variants (access, duration, transfers, guide, meal, equipment).
        variant_sig = canonical_hash({
            "group": experience_group_id,
            "access": fold_text(o.get("access")),
            "duration": o.get("duration_minutes"),
            "transfers": o.get("transfers"),
            "guide": o.get("guide"),
            "meal": fold_text(o.get("meal")),
            "equipment": sorted(fold_text(x) for x in (o.get("equipment") or [])),
            "covered": sorted(fold_text(x) for x in (o.get("included_attractions") or [])),
        })
        variant_id = f"var-{experience_group_id[:20]}-{variant_sig[:10]}"
        guide_type = vmeta.get("guide_type")
        if guide_type not in {"self_guided", "audio_guide", "group_guide", "private_guide", "unknown"}:
            guide_type = "group_guide" if o.get("guide") is True else "self_guided" if o.get("guide") is False else "unknown"
        language_options = o.get("guide_languages", vmeta.get("language_options"))

        conn.execute(
            """INSERT INTO prism_experience_variants
               (variant_id, experience_group_id, variant_name, access_type, duration_minutes,
                guide_type, activity_type, transfer_included, meals_included, equipment_included_json,
                pickup_conditions, group_size_min, group_size_max, language_options_json,
                minimum_age, physical_requirements_json, additional_inclusions_json,
                active_status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
               ON CONFLICT(variant_id) DO UPDATE SET
                   variant_name = excluded.variant_name,
                   updated_at = excluded.updated_at""",
            (
                variant_id,
                experience_group_id,
                vmeta.get("variant_name") or o["name"],
                o.get("access") or "standard",
                o.get("duration_minutes"),
                guide_type,
                vmeta.get("activity_type", "group_excursion"),
                None if o.get("transfers") is None else int(o["transfers"]),
                o.get("meal"),
                canonical_json(o.get("equipment") or []),
                vmeta.get("pickup_conditions"),
                vmeta.get("group_size_min", 1),
                vmeta.get("group_size_max", 20),
                canonical_json(language_options if is_text_list(language_options) and o.get("guide") is not False else []),
                vmeta.get("minimum_age", 0),
                canonical_json(vmeta.get("activity_requirements") or {}),
                canonical_json(o.get("included_attractions") or []),
                now,
                now,
            ),
        )

        # Inclusions (included / excluded / optional_paid / unknown)
        inc_details = vmeta.get("inclusions_detail")
        if not inc_details:
            inc_details = [
                {"inclusion_type": "admission", "status": "included", "details": o.get("access"), "extra_cost_minor": None},
                {"inclusion_type": "hotel_pickup", "status": "included" if o.get("transfers") is True else "excluded" if o.get("transfers") is False else "unknown", "details": None, "extra_cost_minor": None},
                {"inclusion_type": "guide", "status": "included" if o.get("guide") is True else "excluded" if o.get("guide") is False else "unknown", "details": None, "extra_cost_minor": None},
            ]
            if o.get("meal"):
                meal_key = "dinner" if "dinner" in fold_text(o["meal"]) else "breakfast" if "breakfast" in fold_text(o["meal"]) else "lunch"
                inc_details.append({"inclusion_type": meal_key, "status": "included", "details": o["meal"], "extra_cost_minor": None})
            if o.get("equipment"):
                inc_details.append({"inclusion_type": "equipment", "status": "included", "details": ", ".join(o["equipment"]), "extra_cost_minor": None})

        for inc in inc_details:
            conn.execute(
                """INSERT INTO prism_experience_inclusions
                   (variant_id, inclusion_type, status, details, extra_cost_minor, currency)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(variant_id, inclusion_type) DO UPDATE SET
                       status = excluded.status, details = excluded.details, extra_cost_minor = excluded.extra_cost_minor""",
                (
                    variant_id,
                    inc["inclusion_type"],
                    inc["status"],
                    inc.get("details"),
                    inc.get("extra_cost_minor"),
                    "INR" if inc.get("extra_cost_minor") is not None else None,
                ),
            )

        # Activity requirements (Reality Check foundation)
        act_req = vmeta.get("activity_requirements") if isinstance(vmeta.get("activity_requirements"), dict) else {}
        if act_req:
            has_req = conn.execute(
                "SELECT 1 FROM prism_activity_requirements WHERE experience_group_id = ? AND variant_id = ? LIMIT 1",
                (experience_group_id, variant_id),
            ).fetchone()
            if has_req is None:
                conn.execute(
                    """INSERT INTO prism_activity_requirements
                       (experience_group_id, variant_id, physical_intensity, walking_distance_m,
                        stair_requirement, wheelchair_accessible, outdoor_exposure, minimum_age,
                        equipment_required_json, rest_guidance, notes)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        experience_group_id,
                        variant_id,
                        act_req.get("physical_intensity", vmeta.get("physical_intensity", "moderate")),
                        act_req.get("walking_distance_m"),
                        act_req.get("stair_requirement", "unknown"),
                        None if act_req.get("wheelchair_accessible") is None else int(act_req["wheelchair_accessible"]),
                        act_req.get("outdoor_exposure", "mixed"),
                        act_req.get("minimum_age", 0),
                        canonical_json(act_req.get("equipment_required") or []),
                        act_req.get("rest_guidance"),
                        act_req.get("notes"),
                    ),
                )

        # Supplier experience mapping
        rel = relations_by_id.get(oid) or {"classification": "equivalent", "evidence": group["evidence"]}
        eq_cls = rel["classification"]
        if eq_cls not in {"equivalent", "different_inclusions", "related", "different", "insufficient_evidence"}:
            eq_cls = "insufficient_evidence"
        ext_prod_id = o["supplier_product_id"]
        sem_id = f"sem-{supplier_id}-{canonical_hash({'p': ext_prod_id})[:10]}"
        existing_sem = conn.execute(
            "SELECT mapping_id, experience_group_id FROM prism_supplier_experience_mappings WHERE supplier_id = ? AND external_product_id = ?",
            (supplier_id, ext_prod_id),
        ).fetchone()
        if existing_sem is None:
            conn.execute(
                """INSERT INTO prism_supplier_experience_mappings
                   (mapping_id, supplier_id, external_product_id, experience_group_id, variant_id, offer_id,
                    original_name, original_description, equivalence_class, match_confidence, match_evidence_json,
                    mapping_status, locked_by_operator, mapping_version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', 0, 1, ?, ?)""",
                (
                    sem_id,
                    supplier_id,
                    ext_prod_id,
                    experience_group_id,
                    variant_id,
                    oid,
                    o["name"],
                    o.get("description"),
                    eq_cls,
                    group["confidence"],
                    canonical_json(rel["evidence"]),
                    now,
                    now,
                ),
            )
            conn.execute(
                """INSERT INTO prism_entity_mapping_history
                   (entity_type, supplier_id, external_id, previous_canonical_id, new_canonical_id, change_type, actor, reason, changed_at)
                   VALUES ('experience', ?, ?, NULL, ?, 'initial_link', 'system', 'entity_resolution', ?)""",
                (supplier_id, ext_prod_id, experience_group_id, now),
            )
        else:
            sem_id = existing_sem["mapping_id"]
            conn.execute(
                """UPDATE prism_supplier_experience_mappings
                   SET experience_group_id = ?, variant_id = ?, offer_id = ?, equivalence_class = ?,
                       match_confidence = ?, match_evidence_json = ?, updated_at = ?
                   WHERE mapping_id = ?""",
                (experience_group_id, variant_id, oid, eq_cls, group["confidence"], canonical_json(rel["evidence"]), now, sem_id),
            )

        sync_experience_quotes(conn, o, sem_id, variant_id, loc_id, tz, now, refresh=existing_sem is not None)

        conn.execute(
            """UPDATE prism_offers
               SET destination = ?, destination_id = ?, supplier_id = ?, variant_id = ?, dataset_profile = ?
               WHERE offer_id = ?""",
            (dest_name, dest_id, supplier_id, variant_id, dataset_profile, oid),
        )

    if record_match_evidence and len(offers) > 1:
        anchor_offer = offers[0]
        for peer in offers[1:]:
            _persist_match_pair(conn, "experience", anchor_offer, peer, "blocking_key_cluster", now)


def sync_experience_quotes(
    conn: sqlite3.Connection,
    offer: dict,
    mapping_id: str,
    variant_id: str,
    location_id: str | None,
    tz: str,
    now: str,
    *,
    refresh: bool,
) -> None:
    """Append changed dates only. A supplier may send just one day of a larger calendar."""
    vmeta = offer.get("variant_meta") if isinstance(offer.get("variant_meta"), dict) else {}
    cpol = vmeta.get("cancellation_policy") or parse_cancellation_policy(
        offer.get("cancellation"), refundable=offer.get("refundable"), timezone=tz
    )
    ppol = vmeta.get("payment_policy") or parse_payment_policy(offer.get("payment"))
    cpol_id = upsert_cancellation_policy(conn, cpol, now)
    ppol_id = upsert_payment_policy(conn, ppol, now)
    # A single delivery can include older versions after a newer blackout.
    dates = {}
    for incoming in offer.get("dated_quotes") or ():
        day = incoming.get("applicable_date")
        if day and int(incoming.get("quote_version") or 1) >= int(dates.get(day, {}).get("quote_version") or 1):
            dates[day] = incoming
    if not dates:
        return

    previous = {}
    if refresh:
        # One indexed probe per incoming date, regardless of the length of quote history.
        rows = conn.execute(
            """SELECT q.*, d.capacity, d.local_start_minute, d.local_end_minute,
                      d.booking_cutoff_minutes, d.timezone
               FROM json_each(?) days
               JOIN prism_experience_quotes q ON q.id = (
                   SELECT id FROM prism_experience_quotes
                   WHERE supplier_experience_mapping_id = ? AND applicable_date = days.value
                   ORDER BY quote_version DESC LIMIT 1)
               LEFT JOIN prism_experience_departures d ON d.departure_id = q.departure_id""",
            (canonical_json(list(dates)), mapping_id),
        )
        previous = {row["applicable_date"]: dict(row) for row in rows}

    departures = []
    quotes = []
    for day, q in dates.items():
        old = previous.get(day, {})
        terms = {**old, **q}

        def departure_int(field: str, fallback: int | None, default: int) -> int:
            value = terms.get(field)
            if value is None:
                value = fallback
            return int(value) if value is not None else default

        # Some feeds omit a departure ID. Scope that fallback to the supplier,
        # since two equivalent offers may share a variant but never inventory.
        dep_id = q.get("departure_id") or old.get("departure_id") or f"dep-{mapping_id}-{day}"
        start = departure_int("local_start_minute", offer.get("start_minute"), 540)
        end = departure_int("local_end_minute", offer.get("end_minute"), max(start + 60, 960))
        if end <= start:
            end = min(1440, start + max(60, int(offer.get("duration_minutes") or 90)))
        cap = max(0, departure_int("capacity", None, 20))
        status = terms.get("availability_status", "available") or "unknown"
        if status in ("closed", "sold_out"):
            spots = 0
        elif terms.get("available_spots") is None:
            # The schema requires an integer count. Unknown inventory cannot
            # establish a sellout or a bookable departure.
            status, spots = "unknown", 0
        else:
            spots = min(cap, max(0, int(terms["available_spots"])))
        if status == "closed":
            operating = "closed"
        elif not spots:
            operating = "sold_out"
        else:
            operating = "limited" if status == "limited" or spots <= 3 else "open"
        departure = {
            "local_start_minute": start, "local_end_minute": end, "capacity": cap,
            "booking_cutoff_minutes": departure_int("booking_cutoff_minutes", None, 120),
            "timezone": q.get("timezone") or old.get("timezone") or tz,
        }
        # Missing fields in a date patch retain their last terms. Explicit nulls
        # still mean unknown. Never reuse an old total when its components change.
        total = terms.get("total_payable_amount")
        if old and "total_payable_amount" not in q and q.keys() & {
            "base_amount", "mandatory_taxes", "mandatory_fees", "discount_amount", "currency"
        }:
            subtotal = compute_total_price(
                terms.get("currency"), terms.get("base_amount"), terms.get("mandatory_taxes"), terms.get("mandatory_fees")
            )
            discount = terms.get("discount_amount", 0)
            total = subtotal - discount if subtotal is not None and is_whole(discount) and discount <= subtotal else None
        quote = {
            "supplier_experience_mapping_id": mapping_id, "departure_id": dep_id, "applicable_date": day,
            "pricing_unit": terms.get("pricing_unit", vmeta.get("pricing_unit", "per_person")),
            "base_amount": terms.get("base_amount"), "child_amount": terms.get("child_amount"),
            "mandatory_taxes": terms.get("mandatory_taxes"), "mandatory_fees": terms.get("mandatory_fees"),
            "discount_amount": int(terms.get("discount_amount") or 0), "total_payable_amount": total,
            "group_pricing_json": canonical_json(q.get("group_pricing") or vmeta.get("group_pricing") or {})
                if "group_pricing" in q or "group_pricing" in vmeta else old.get("group_pricing_json", "{}"),
            "currency": terms.get("currency", "INR"), "cancellation_policy_id": cpol_id,
            "payment_policy_id": ppol_id, "available_spots": spots, "availability_status": status,
            "expires_at": terms.get("expires_at"), "source_type": old.get("source_type", "synthetic"),
        }
        # A feed-wide capture timestamp alone does not change a date's terms.
        if old and all(old[k] == v for k, v in quote.items()) and all(old[k] == v for k, v in departure.items()):
            continue
        if dep_id == f"dep-{variant_id}-{day}":
            # Older seeds used shared fallback IDs. Leave those rows intact.
            quote["departure_id"] = f"dep-{mapping_id}-{day}"
        quote["quoted_at"] = q.get("quoted_at") or now
        quote["quote_version"] = old["quote_version"] + 1 if old else int(q.get("quote_version") or 1)
        departures.append({
            **departure, "departure_id": quote["departure_id"], "variant_id": variant_id,
            "departure_date": day, "meeting_location_id": location_id, "remaining_capacity": spots,
            "operating_status": operating,
        })
        quotes.append(quote)

    if not quotes:
        return
    conn.executemany(
        """INSERT INTO prism_experience_departures
           (departure_id, variant_id, departure_date, local_start_minute, local_end_minute,
            meeting_location_id, capacity, remaining_capacity, booking_cutoff_minutes, operating_status, timezone)
           VALUES (:departure_id, :variant_id, :departure_date, :local_start_minute, :local_end_minute,
                   :meeting_location_id, :capacity, :remaining_capacity, :booking_cutoff_minutes, :operating_status, :timezone)
           ON CONFLICT(departure_id) DO UPDATE SET
               local_start_minute = excluded.local_start_minute, local_end_minute = excluded.local_end_minute,
               capacity = excluded.capacity, remaining_capacity = excluded.remaining_capacity,
               booking_cutoff_minutes = excluded.booking_cutoff_minutes, timezone = excluded.timezone,
               operating_status = excluded.operating_status""",
        departures,
    )
    conn.executemany(
        """INSERT INTO prism_experience_quotes
           (supplier_experience_mapping_id, departure_id, applicable_date, pricing_unit,
            base_amount, child_amount, mandatory_taxes, mandatory_fees, discount_amount,
            total_payable_amount, group_pricing_json, currency, cancellation_policy_id,
            payment_policy_id, available_spots, availability_status, quoted_at, expires_at,
            source_type, quote_version)
           VALUES (:supplier_experience_mapping_id, :departure_id, :applicable_date, :pricing_unit,
                   :base_amount, :child_amount, :mandatory_taxes, :mandatory_fees, :discount_amount,
                   :total_payable_amount, :group_pricing_json, :currency, :cancellation_policy_id,
                   :payment_policy_id, :available_spots, :availability_status, :quoted_at, :expires_at,
                   :source_type, :quote_version)""",
        quotes,
    )


def _persist_match_pair(
    conn: sqlite3.Connection,
    entity_type: str,
    left: dict,
    right: dict,
    method: str,
    now: str,
    *,
    force_review_reason: str | None = None,
    evaluated_room: dict | None = None,
) -> None:
    """Persist structured candidate, match evidence, match decision, and (if uncertain/conflicting) review queue entry."""
    lid, rid = sorted((left["id"], right["id"]))
    if lid == rid:
        return
    # Fast path (O4): check existing candidate pair BEFORE running expensive pair evaluation.
    existing = conn.execute(
        "SELECT candidate_id FROM prism_match_candidates WHERE entity_type = ? AND left_record_id = ? AND right_record_id = ?",
        (entity_type, lid, rid),
    ).fetchone()
    if existing is not None:
        cand_id = existing["candidate_id"]
        if force_review_reason:
            # New conflicting supplier evidence against a locked operator decision -> open a fresh review item!
            open_rev = conn.execute(
                "SELECT 1 FROM prism_match_review_queue WHERE candidate_id = ? AND status = 'pending' LIMIT 1",
                (cand_id,),
            ).fetchone()
            if open_rev is None:
                rev_id = f"rev-{entity_type[0]}-{canonical_hash({'c': cand_id, 't': now, 'r': force_review_reason})[:12]}"
                conn.execute(
                    """INSERT INTO prism_match_review_queue
                       (review_id, candidate_id, entity_type, priority, review_reason, status, created_at)
                       VALUES (?, ?, ?, 'high', ?, 'pending', ?)""",
                    (rev_id, cand_id, entity_type, force_review_reason, now),
                )
                conn.execute("UPDATE prism_match_candidates SET status = 'pending' WHERE candidate_id = ?", (cand_id,))
        return

    a, b = (left, right) if left["id"] == lid else (right, left)
    if entity_type == "hotel":
        ev = evaluate_hotel_pair(a, b)
    elif entity_type == "room":
        ev = evaluated_room if evaluated_room is not None else evaluate_room_pair(a, b)
    else:
        ev = evaluate_experience_pair(a, b)

    cand_id = f"cand-{entity_type[0]}-{canonical_hash({'l': lid, 'r': rid})[:12]}"

    conn.execute(
        """INSERT INTO prism_match_candidates
           (candidate_id, entity_type, left_record_id, right_record_id, generation_method, status, created_at)
           VALUES (?, ?, ?, ?, ?, 'evaluated', ?)""",
        (cand_id, entity_type, lid, rid, method, now),
    )
    conn.execute(
        """INSERT INTO prism_match_evidence
           (candidate_id, name_similarity, address_similarity, geo_distance_m,
            room_category_compatible, occupancy_compatible, bed_compatible,
            inclusion_compatible, duration_diff_min, conflicting_evidence_json,
            evidence_details_json, algorithm_version, decision_score, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            cand_id,
            ev.get("name_similarity"),
            ev.get("address_similarity"),
            ev.get("geo_distance_m"),
            ev.get("room_category_compatible"),
            ev.get("occupancy_compatible"),
            ev.get("bed_compatible"),
            ev.get("inclusion_compatible"),
            ev.get("duration_diff_min"),
            canonical_json(ev.get("conflicting_evidence") or []),
            canonical_json(ev.get("evidence") or []),
            ev.get("algorithm_version") or ALGORITHM_VERSION,
            ev["decision_score"],
            now,
        ),
    )
    dec_id = f"dec-{cand_id[5:]}"
    conn.execute(
        """INSERT INTO prism_entity_match_decisions
           (decision_id, candidate_id, match_classification, confidence, reason_codes_json,
            decision_source, reviewer_id, decision_version, decided_at)
           VALUES (?, ?, ?, ?, ?, 'algorithm', NULL, 1, ?)""",
        (
            dec_id,
            cand_id,
            ev["classification"],
            ev["confidence"],
            canonical_json(ev.get("reason_codes") or ev.get("evidence") or []),
            now,
        ),
    )
    if ev.get("needs_review") or force_review_reason:
        rev_id = f"rev-{cand_id[5:]}"
        priority = "high" if (ev.get("conflicting_evidence") or force_review_reason) else "medium"
        conn.execute(
            """INSERT OR IGNORE INTO prism_match_review_queue
               (review_id, candidate_id, entity_type, priority, review_reason, status, created_at)
               VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
            (
                rev_id,
                cand_id,
                entity_type,
                priority,
                force_review_reason or ev.get("review_reason") or "Uncertain match",
                now,
            ),
        )


def sync_normalized_itinerary_rows(
    conn: sqlite3.Connection,
    *,
    itinerary_id: str,
    revision: int,
    plan_snapshot: dict,
    offer_versions: dict[str, int],
    selection: dict,
) -> None:
    """Populate normalized prism_itinerary_days, prism_itinerary_items, and prism_itinerary_transport_legs."""
    locked_set = set(selection.get("locked_offer_ids") or [])
    hotel = plan_snapshot.get("hotel") or {}
    hotel_id = hotel.get("id")
    if hotel_id:
        conn.execute(
            """INSERT INTO prism_itinerary_items
               (itinerary_id, revision, stable_item_id, day_number, item_type, product_ref_id,
                offer_ref_id, offer_version, start_minute, end_minute, location_id, quantity,
                snapshot_price_inr, locked, sort_order, commercial_terms_json)
               VALUES (?, ?, ?, NULL, 'hotel', ?, ?, ?, NULL, NULL, NULL, 1, ?, ?, 0, ?)""",
            (
                itinerary_id,
                revision,
                f"item-hotel-{hotel_id}",
                hotel.get("supplier_property_id") or hotel_id,
                hotel_id,
                offer_versions.get(hotel_id, 1),
                plan_snapshot.get("metrics", {}).get("accommodation"),
                int(hotel_id in locked_set),
                canonical_json({
                    "supplier": hotel.get("supplier"),
                    "meal": hotel.get("meal"),
                    "cancellation": hotel.get("cancellation"),
                    "refundable": hotel.get("refundable"),
                    "payment": hotel.get("payment"),
                    "unit_price_inr": hotel.get("total_price"),
                }),
            ),
        )

    exp_by_id = {e["id"]: e for e in (plan_snapshot.get("experiences") or [])}
    for day in plan_snapshot.get("schedule") or []:
        day_num = day["day"]
        day_events = day.get("events") or []
        conn.execute(
            """INSERT OR IGNORE INTO prism_itinerary_days
               (itinerary_id, revision, day_number, calendar_date, summary_json)
               VALUES (?, ?, ?, ?, ?)""",
            (
                itinerary_id,
                revision,
                day_num,
                day["date"],
                canonical_json({
                    "event_count": len(day_events),
                    "travel_minutes": sum(e.get("travel_minutes") or 0 for e in day_events),
                    "transport_cost_inr": sum(e.get("transport_cost") or 0 for e in day_events),
                }),
            ),
        )
        for order_idx, ev in enumerate(day_events, start=1):
            oid = ev["offer_id"]
            exp = exp_by_id.get(oid) or {}
            stable_id = f"item-exp-{oid}"
            conn.execute(
                """INSERT INTO prism_itinerary_items
                   (itinerary_id, revision, stable_item_id, day_number, item_type, product_ref_id,
                    offer_ref_id, offer_version, start_minute, end_minute, location_id, quantity,
                    snapshot_price_inr, locked, sort_order, commercial_terms_json)
                   VALUES (?, ?, ?, ?, 'experience', ?, ?, ?, ?, ?, NULL, 1, ?, ?, ?, ?)""",
                (
                    itinerary_id,
                    revision,
                    stable_id,
                    day_num,
                    exp.get("supplier_product_id") or oid,
                    oid,
                    offer_versions.get(oid, 1),
                    ev.get("start_minute"),
                    ev.get("end_minute"),
                    exp.get("total_price"),
                    int(oid in locked_set),
                    order_idx,
                    canonical_json({
                        "supplier": exp.get("supplier"),
                        "transfers": exp.get("transfers"),
                        "guide": exp.get("guide"),
                        "meal": exp.get("meal"),
                        "refundable": exp.get("refundable"),
                    }),
                ),
            )
            # Round-trip transport leg between hotel and experience.
            conn.execute(
                """INSERT INTO prism_itinerary_transport_legs
                   (itinerary_id, revision, day_number, from_item_id, to_item_id, route_estimate_id,
                    transport_mode, distance_meters, duration_minutes, estimated_cost_inr, included_in_offer)
                   VALUES (?, ?, ?, ?, ?, NULL, 'car_taxi', NULL, ?, ?, ?)""",
                (
                    itinerary_id,
                    revision,
                    day_num,
                    f"item-hotel-{hotel_id}" if hotel_id else "hotel",
                    stable_id,
                    ev.get("travel_minutes"),
                    ev.get("transport_cost"),
                    int(exp.get("transfers") is True),
                ),
            )
