"""PRISM Supplier Ingestion, Validation, Quarantine & Catalogue Sync Service (Features #01 & #10).

Orchestrates supplier adapters (app.prism.adapters), unified normalization (app.prism.normalize),
durable SQLite persistence (app.repositories.prism_catalogue), and planning snapshots.
"""

from copy import deepcopy
import json
import logging
from time import perf_counter

from app.db import db_path
from app.lib.catalog_identity import canonical_hash, canonical_json, canonical_json_digest
from app.prism import inventory as inventory_mod
from app.prism.adapters import TBO_FIELD_MAP, RawRecord, get_adapter
from app.prism.inventory import InventoryUnavailable, sanitize_offer
from app.prism.normalize import (
    FEE_BASES,
    MAX_SAFE_INTEGER,
    build_normalized_index,
    clean_text,
    commercial_hash,
    compute_total_price,
    identity_hash,
    is_bool,
    is_finite_number,
    is_iso_currency,
    is_offer_id,
    is_positive_int,
    is_text,
    is_text_list,
    is_whole,
    offer_payload_hash,
    parse_iso_date_strict,
)
from app.prism.planning import discover
from app.prism.schemas import Preferences
from app.repositories import prism_catalogue as repo
from app.repositories.prism_catalogue import (
    DemoResetForbidden,
    PreparedOffer,
    QuarantinedEntry,
)

log = logging.getLogger(__name__)
_PRICE_FIELDS = ("base_price", "taxes", "mandatory_fees", "total_price")


def _safe_raw_json(raw) -> str:
    try:
        return json.dumps(raw, ensure_ascii=False, sort_keys=True, default=str)
    except Exception:
        return json.dumps({"unserializable": repr(raw)[:500]}, ensure_ascii=False)


def _record_meta(raw) -> tuple[str | None, str | None]:
    if not isinstance(raw, dict):
        return None, None
    ext_id = clean_text(raw.get("id") or raw.get("offer_id") or raw.get("external_id"))
    supplier = clean_text(raw.get("supplier") or raw.get("provider") or raw.get("vendor"))
    return ext_id, supplier


def _validate_strict_record(record: RawRecord) -> tuple[dict | None, list[str], list[str]]:
    """Strict validation for supplier feeds (FR-01.02 / AC-01.03).

    Quarantines individual records with missing identity, malformed currency, negative/invalid prices,
    invalid coordinates, invalid date ranges, or bad structured types, while keeping optional missing
    values (such as meal or cancellation) explicitly None.
    """
    reasons: list[str] = []
    messages: list[str] = []
    offer = record.adapted

    def fail(code: str, message: str) -> None:
        if code not in reasons:
            reasons.append(code)
        messages.append(message)

    if record.kind not in ("hotel", "experience") or not isinstance(offer, dict):
        fail("INVALID_RECORD_SHAPE", "Record must be a JSON object with kind 'hotel' or 'experience'.")
        return None, reasons, messages

    is_hotel = record.kind == "hotel"
    required = ("supplier_property_id",) if is_hotel else ("supplier_product_id", "attraction")
    if not is_offer_id(offer.get("id")) or not all(is_text(offer.get(f)) for f in ("supplier", "name", *required)):
        fail(
            "MISSING_IDENTITY",
            f"Record requires valid id, supplier, name and {', '.join(required)}.",
        )

    # Currency validation (FR-01.02, AC-01.03): non-ISO / malformed currency is quarantined.
    currency = offer.get("currency")
    if currency is not None:
        if not is_iso_currency(currency):
            fail("MALFORMED_CURRENCY", f"Currency {currency!r} is not a valid 3-letter ISO-4217 code.")
        else:
            offer["currency"] = currency.strip()

    # Price validation (FR-01.02, AC-01.03): negative, boolean, string, or unsafe ints are quarantined.
    for field in _PRICE_FIELDS:
        val = offer.get(field)
        if val is None:
            continue
        if type(val) is not int:
            fail("INVALID_PRICE_TYPE", f"{field} must be a whole integer or null.")
        elif val < 0:
            fail("NEGATIVE_PRICE", f"{field} cannot be negative ({val}).")
        elif val > MAX_SAFE_INTEGER:
            fail("UNSAFE_INTEGER", f"{field} exceeds maximum safe integer.")

    # Coordinates validation (FR-01.02).
    lat, lng = offer.get("lat"), offer.get("lng")
    if (lat is None) != (lng is None):
        fail("INVALID_COORDINATES", "Both lat and lng must be provided together or both null.")
    elif lat is not None and lng is not None:
        if not (is_finite_number(lat) and is_finite_number(lng)) or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            fail("INVALID_COORDINATES", "Coordinates must be finite numbers within valid latitude/longitude bounds.")

    # Validity date range validation (FR-01.02).
    vf_raw, vu_raw = offer.get("valid_from"), offer.get("valid_until")
    vf = parse_iso_date_strict(vf_raw) if vf_raw is not None else None
    vu = parse_iso_date_strict(vu_raw) if vu_raw is not None else None
    if vf_raw is not None and vf is None:
        fail("INVALID_DATE_RANGE", f"valid_from {vf_raw!r} is not a valid YYYY-MM-DD date.")
    if vu_raw is not None and vu is None:
        fail("INVALID_DATE_RANGE", f"valid_until {vu_raw!r} is not a valid YYYY-MM-DD date.")
    if vf is not None and vu is not None and vf > vu:
        fail("INVALID_DATE_RANGE", f"valid_from ({vf_raw}) cannot be after valid_until ({vu_raw}).")

    # Quality / reliability / boolean / fee_basis checks.
    quality = offer.get("quality")
    if quality is not None and (not is_finite_number(quality) or not 0 <= quality <= 5):
        fail("INVALID_FIELD_VALUE", "quality must be a finite number between 0 and 5.")
    reliability = offer.get("reliability")
    if reliability is not None and (not is_finite_number(reliability) or not 0 <= reliability <= 1):
        fail("INVALID_FIELD_VALUE", "reliability must be a finite number between 0 and 1.")
    for flag in ("available", "refundable", "tax_inclusive"):
        if offer.get(flag) is not None and not is_bool(offer.get(flag)):
            fail("INVALID_FIELD_VALUE", f"{flag} must be a boolean or null.")
    fee_basis = offer.get("fee_basis")
    if fee_basis is not None and (not isinstance(fee_basis, str) or fee_basis not in FEE_BASES):
        fail("INVALID_FIELD_VALUE", f"fee_basis must be one of {sorted(FEE_BASES)}.")

    # Kind-specific structured validation.
    if is_hotel:
        room = offer.get("room")
        if room is not None:
            if not isinstance(room, dict):
                fail("INVALID_FIELD_VALUE", "room must be an object or null.")
            else:
                if room.get("occupancy") is not None and not is_positive_int(room.get("occupancy")):
                    fail("INVALID_FIELD_VALUE", "room.occupancy must be a positive safe integer.")
                if room.get("size_sqm") is not None and (
                    not is_finite_number(room.get("size_sqm")) or room["size_sqm"] <= 0
                ):
                    fail("INVALID_FIELD_VALUE", "room.size_sqm must be a positive finite number.")
                if room.get("amenities") is not None and not is_text_list(room.get("amenities")):
                    fail("INVALID_FIELD_VALUE", "room.amenities must be a list of strings.")
        for list_field in ("aliases", "amenities"):
            if offer.get(list_field) is not None and not is_text_list(offer.get(list_field)):
                fail("INVALID_FIELD_VALUE", f"{list_field} must be a list of strings.")
    else:
        for flag in ("transfers", "guide"):
            if offer.get(flag) is not None and not is_bool(offer.get(flag)):
                fail("INVALID_FIELD_VALUE", f"{flag} must be a boolean or null.")
        for list_field in ("equipment", "interests", "included_attractions"):
            if offer.get(list_field) is not None and not is_text_list(offer.get(list_field)):
                fail("INVALID_FIELD_VALUE", f"{list_field} must be a list of strings.")
        for minute_field in ("duration_minutes", "start_minute", "end_minute", "day_hint"):
            val = offer.get(minute_field)
            if val is not None and not is_whole(val):
                fail("INVALID_FIELD_VALUE", f"{minute_field} must be a non-negative integer.")
        start_m, end_m, dur_m = offer.get("start_minute"), offer.get("end_minute"), offer.get("duration_minutes")
        if all(is_whole(v) for v in (start_m, end_m, dur_m)):
            if not (0 < dur_m <= end_m - start_m and end_m <= 1440):
                fail("INVALID_TIME_WINDOW", "Activity duration and opening window must satisfy 0 < duration <= end - start <= 1440.")

    if reasons:
        return None, reasons, messages

    # Keep optional string fields clean without inventing missing values.
    for opt_text in ("meal", "cancellation", "payment", "verified_at", "catalog_id", "city", "destination", "neighborhood", "address", "description", "access"):
        if opt_text in offer and offer[opt_text] is not None:
            cleaned = clean_text(offer[opt_text])
            if cleaned is None:
                offer[opt_text] = None
            else:
                offer[opt_text] = cleaned

    # Authoritative server-side total price recomputation (FR-05.01 / AC-05.01).
    if offer.get("currency") != "INR":
        for field in ("base_price", "taxes", "mandatory_fees"):
            offer[field] = None
        offer["total_price"] = None
    else:
        offer["total_price"] = compute_total_price(
            offer.get("currency"),
            offer.get("base_price"),
            offer.get("taxes"),
            offer.get("mandatory_fees"),
            tax_inclusive=offer.get("tax_inclusive"),
        )

    return offer, [], []


def prepare_batch(
    payload: dict,
    *,
    adapter_name: str = "canonical",
    policy: str = "strict",
) -> tuple[list[PreparedOffer], list[QuarantinedEntry], int, int]:
    """Run adapter extraction, per-record validation/quarantine, and in-batch duplicate/conflict resolution."""
    adapter = get_adapter(adapter_name)
    records = adapter.extract(payload)
    quarantined: list[QuarantinedEntry] = []
    staged: dict[str, tuple[RawRecord, dict, str, tuple[str, ...], str, str]] = {}
    conflicts: set[str] = set()
    conflict_records: list[tuple[RawRecord, str]] = []

    for rec in records:
        raw_ext_id, raw_supplier = _record_meta(rec.raw)
        ad_ext_id, ad_supplier = _record_meta(rec.adapted)
        ext_id = ad_ext_id or raw_ext_id
        supplier = ad_supplier or raw_supplier
        if policy == "strict":
            normalized, reason_codes, messages = _validate_strict_record(rec)
            sanitized_fields: tuple[str, ...] = ()
        else:
            if rec.kind not in ("hotel", "experience"):
                normalized, reason_codes, messages = None, ["INVALID_RECORD_SHAPE"], ["Unsupported record kind."]
                sanitized_fields = ()
            else:
                normalized, sfields = sanitize_offer(rec.adapted, rec.kind)
                if normalized is None:
                    reason_codes = sfields or ["MISSING_IDENTITY"]
                    messages = [f"Missing or invalid identity fields on {rec.kind} record {rec.index}."]
                    sanitized_fields = ()
                else:
                    reason_codes, messages = [], []
                    sanitized_fields = tuple(sfields)

        if normalized is None:
            log.warning("Quarantining PRISM %s record %d (%s)", rec.kind, rec.index, ", ".join(reason_codes))
            quarantined.append(
                QuarantinedEntry(
                    kind=rec.kind if rec.kind in ("hotel", "experience") else "unknown",
                    record_index=rec.index,
                    external_id=ext_id,
                    supplier=supplier,
                    disposition="quarantined",
                    reason_codes=tuple(reason_codes),
                    messages=tuple(messages),
                    raw_json=_safe_raw_json(rec.raw),
                )
            )
            continue

        try:
            phash = offer_payload_hash(normalized)
            # Hash the same immutable bytes the repository writes. Preserve the historical
            # wrapper for non-object input without changing its source digest.
            raw_json = canonical_json(rec.raw)
            raw_hash = canonical_json_digest(raw_json)
            if not isinstance(rec.raw, dict):
                raw_json = canonical_json({"value": rec.raw})
        except (TypeError, ValueError, UnicodeError, RecursionError):
            log.warning("Quarantining PRISM %s record %d with unserializable JSON", rec.kind, rec.index)
            quarantined.append(
                QuarantinedEntry(
                    kind=rec.kind,
                    record_index=rec.index,
                    external_id=ext_id,
                    supplier=supplier,
                    disposition="quarantined",
                    reason_codes=("UNSERIALIZABLE_PAYLOAD",),
                    messages=("Record contains invalid or unserializable JSON text.",),
                    raw_json=_safe_raw_json(rec.raw),
                )
            )
            continue

        oid = normalized["id"]
        prev = staged.get(oid)
        if prev is None:
            staged[oid] = (rec, normalized, phash, sanitized_fields, raw_json, raw_hash)
            if sanitized_fields:
                quarantined.append(
                    QuarantinedEntry(
                        kind=rec.kind,
                        record_index=rec.index,
                        external_id=oid,
                        supplier=normalized["supplier"],
                        disposition="sanitized",
                        reason_codes=("FIELD_SANITIZED",),
                        messages=(f"Sanitized invalid optional field(s): {', '.join(sanitized_fields)}.",),
                        raw_json=_safe_raw_json(rec.raw),
                    )
                )
        else:
            prev_rec, _, prev_phash, *_ = prev
            if (rec.kind, phash) != (prev_rec.kind, prev_phash):
                log.warning("Skipping conflicting PRISM offer at %s record %d (id=%s)", rec.kind, rec.index, oid)
                if oid not in conflicts:
                    conflicts.add(oid)
                    conflict_records.append((prev_rec, oid))
                conflict_records.append((rec, oid))

    for rec, oid in conflict_records:
        raw_ext_id, raw_supplier = _record_meta(rec.raw)
        ad_ext_id, ad_supplier = _record_meta(rec.adapted)
        ext_id = ad_ext_id or raw_ext_id
        supplier = ad_supplier or raw_supplier
        quarantined.append(
            QuarantinedEntry(
                kind=rec.kind,
                record_index=rec.index,
                external_id=ext_id or oid,
                supplier=supplier,
                disposition="quarantined",
                reason_codes=("CONFLICTING_DUPLICATE_ID",),
                messages=(f"Conflicting duplicate records shared offer id '{oid}' in the same ingestion batch.",),
                raw_json=_safe_raw_json(rec.raw),
            )
        )

    prepared: list[PreparedOffer] = []
    for oid, (rec, normalized, phash, sfields, raw_json, raw_hash) in staged.items():
        if oid in conflicts:
            continue
        entity_id = normalized["supplier_property_id"] if rec.kind == "hotel" else normalized["supplier_product_id"]
        prepared.append(
            PreparedOffer(
                kind=rec.kind,
                index=rec.index,
                offer_id=oid,
                supplier=normalized["supplier"],
                supplier_entity_id=entity_id,
                raw_json=raw_json,
                raw_hash=raw_hash,
                normalized=normalized,
                normalized_index=build_normalized_index(normalized, rec.kind),
                payload_hash=phash,
                identity_hash=identity_hash(normalized, rec.kind),
                commercial_hash=commercial_hash(normalized, rec.kind),
                sanitized_fields=sfields,
            )
        )

    return prepared, quarantined, len(conflicts), len(records)


def ingest_batch(
    payload: dict,
    *,
    source_name: str,
    adapter_name: str = "canonical",
    data_mode: str = "sample_feed",
    policy: str = "strict",
    dataset_profile: str = "fixture",
    defer_tier2_jobs: bool = False,
) -> dict:
    """Ingest a supplier payload through the adapter + quarantine + SQLite persistence pipeline."""
    started = perf_counter()
    prepared, quarantined, conflict_count, total = prepare_batch(
        payload, adapter_name=adapter_name, policy=policy
    )
    source_fp = canonical_hash({"source_name": source_name, "adapter": adapter_name, "payload": payload})
    prepared_at = perf_counter()
    result = repo.persist_ingestion_batch(
        source_name=source_name,
        adapter_name=adapter_name,
        data_mode=data_mode,
        policy=policy,
        source_fingerprint=source_fp,
        total_records=total,
        prepared=prepared,
        quarantined=quarantined,
        conflict_count=conflict_count,
        dataset_profile=dataset_profile,
        defer_tier2_jobs=defer_tier2_jobs,
    )
    result["timings_ms"] = {
        "prepare": round((prepared_at - started) * 1000, 2),
        "persist": round((perf_counter() - prepared_at) * 1000, 2),
    }
    return result


_FIXTURE_SYNC_CACHE: dict[tuple[str, str], tuple[int, int]] = {}


def clear_fixture_sync_cache() -> None:
    """Invalidate the in-process fixture sync fast-path cache (called on reset)."""
    _FIXTURE_SYNC_CACHE.clear()


def ensure_demo_catalogue_synced() -> None:
    """Ensure the active sample fixture is persisted in SQLite; fast-path stat check avoids per-request SHA-256."""
    fixture_target = inventory_mod._INVENTORY_PATH
    try:
        st = fixture_target.stat()
        resolved_fixture = str(fixture_target.resolve())
        stat_sig = (st.st_mtime_ns, st.st_size)
    except OSError as error:
        raise InventoryUnavailable("Could not read the PRISM sample inventory.") from error

    current_db = db_path()
    cache_key = (str(current_db), resolved_fixture)
    if _FIXTURE_SYNC_CACHE.get(cache_key) == stat_sig and current_db.exists():
        return

    raw_payload, path_str, sha256_hex = inventory_mod.read_raw_fixture()
    stored_path, stored_sha = repo.get_fixture_sync_state()
    if stored_path == path_str and stored_sha == sha256_hex:
        _FIXTURE_SYNC_CACHE[cache_key] = stat_sig
        return
    prepared, quarantined, conflict_count, total = prepare_batch(
        raw_payload, adapter_name="canonical", policy="fixture_compat"
    )
    repo.persist_ingestion_batch(
        source_name="bali_sample_fixture",
        adapter_name="canonical",
        data_mode="sample_fixture",
        policy="fixture_compat",
        source_fingerprint=sha256_hex,
        total_records=total,
        prepared=prepared,
        quarantined=quarantined,
        conflict_count=conflict_count,
        replace_data_mode="sample_fixture",
        fixture_meta=(path_str, sha256_hex),
        dataset_profile="fixture",
    )
    _FIXTURE_SYNC_CACHE[cache_key] = stat_sig


def load_synced_snapshot(
    destination: str | None = None,
    *,
    start_date: str | None = None,
    days: int | None = None,
    adults: int | None = None,
) -> dict:
    """Sync fixture if needed, then return the O(1) revision-cached SQLite CatalogueSnapshot."""
    ensure_demo_catalogue_synced()
    return repo.load_persisted_snapshot(
        destination=destination,
        start_date=start_date,
        days=days,
        adults=adults,
    )


def reset_demo_catalogue() -> dict:
    """Safely reset ONLY isolated PRISM demo state and re-seed from the active manifest (demo or fixture)."""
    clear_fixture_sync_cache()
    if not repo.demo_reset_allowed():
        raise DemoResetForbidden(
            "PRISM demo reset is disabled by default. Set PRISM_ALLOW_DEMO_RESET=true in an isolated demo environment."
        )
    status = repo.get_catalogue_status()
    active_manifest = (status.get("manifests") or [None])[0]
    active_profile = active_manifest["profile"] if active_manifest else "fixture"
    if active_profile in ("full", "stress"):
        raise DemoResetForbidden(
            f"Demo reset is blocked because this database holds the '{active_profile}' dataset. "
            "Use `scripts/prism_db.py seed` explicitly to re-seed a FULL or STRESS profile."
        )
    if active_profile == "demo":
        from app.prism.generator.pipeline import run_seed_pipeline

        seed_val = int(active_manifest.get("seed") or 42)
        ref_date = active_manifest.get("reference_date") or "2027-04-01"
        reset_info = repo.reset_demo_state()
        seed_report = run_seed_pipeline(profile="demo", seed=seed_val, reference_date=ref_date, clean_prism_first=False)
        snapshot = repo.load_persisted_snapshot(destination="Bali", start_date="2027-04-10", days=4, adults=2)
        return {
            "reset": True,
            "demo": True,
            "restored_profile": "demo",
            "demo_itineraries_removed": reset_info["demo_itineraries_removed"],
            "ingestion": seed_report,
            "baseline": discover(Preferences().model_dump(), snapshot),
        }

    # Read and prepare the fixture BEFORE touching SQLite so a corrupt file cannot leave the DB wiped.
    raw_payload, path_str, sha256_hex = inventory_mod.read_raw_fixture()
    prepared, quarantined, conflict_count, total = prepare_batch(
        raw_payload, adapter_name="canonical", policy="fixture_compat"
    )
    reset_info = repo.reset_demo_state()
    ingest_report = repo.persist_ingestion_batch(
        source_name="bali_sample_fixture",
        adapter_name="canonical",
        data_mode="sample_fixture",
        policy="fixture_compat",
        source_fingerprint=sha256_hex,
        total_records=total,
        prepared=prepared,
        quarantined=quarantined,
        conflict_count=conflict_count,
        fixture_meta=(path_str, sha256_hex),
        dataset_profile="fixture",
    )
    snapshot = repo.load_persisted_snapshot(destination="Bali")
    return {
        "reset": True,
        "demo": True,
        "restored_profile": "fixture",
        "demo_itineraries_removed": reset_info["demo_itineraries_removed"],
        "ingestion": ingest_report,
        "baseline": discover(Preferences().model_dump(), snapshot),
    }


def replay_quarantine_record(
    quarantine_id: int,
    *,
    patched_record: dict | None = None,
    adapter_name: str | None = None,
    actor: str = "operator",
) -> dict:
    """Replay a quarantined supplier record (optionally with operator-patched fields) through strict ingestion."""
    rec = repo.get_quarantine_record(quarantine_id)
    if rec is None:
        raise LookupError(f"Quarantine record #{quarantine_id} not found.")

    base_raw = rec["raw"] if isinstance(rec["raw"], dict) else {}
    use_adapter = adapter_name or rec.get("adapter_name") or "canonical"
    if use_adapter == "tbo_staging" and rec["kind"] == "hotel" and isinstance(base_raw.get("hotel"), dict) and isinstance(base_raw.get("room"), dict):
        hotel_part = deepcopy(base_raw["hotel"])
        room_part = deepcopy(base_raw["room"])
        if isinstance(patched_record, dict):
            if isinstance(patched_record.get("hotel"), dict):
                hotel_part.update(patched_record["hotel"])
            if isinstance(patched_record.get("room"), dict):
                room_part.update(patched_record["room"])
            for k, v in patched_record.items():
                if k in ("hotel", "room"):
                    continue
                if k in ("HotelCode", "HotelName", "Address", "CityName", "Latitude", "Longitude", "Map", "SupplierName"):
                    hotel_part[k] = v
                else:
                    room_part[k] = v
        if base_raw.get("fallback_offer_id") and not any(room_part.get(k) for k in TBO_FIELD_MAP["room_code"]):
            room_part["RoomCode"] = base_raw["fallback_offer_id"]
        hotel_part["Rooms"] = [room_part]
        payload = {**(base_raw.get("search_context") or {}), "HotelResult": [hotel_part]}
    else:
        merged = deepcopy(base_raw)
        if isinstance(patched_record, dict):
            merged.update(patched_record)
        if use_adapter == "tbo_staging":
            payload = {"HotelResult": [merged]} if rec["kind"] == "hotel" else {"SightseeingResult": [merged]}
        elif use_adapter == "csv_static_hotel":
            payload = {"rows": [merged]}
        else:
            payload = {"hotels": [merged]} if rec["kind"] == "hotel" else {"experiences": [merged]}

    ingest_res = ingest_batch(
        payload,
        source_name=f"quarantine_replay:{quarantine_id}",
        adapter_name=use_adapter,
        data_mode="sample_feed",
        policy="strict",
    )
    counts = ingest_res.get("counts") or {}
    succeeded = counts.get("quarantined", 0) == 0 and (
        counts.get("inserted", 0) + counts.get("updated", 0) + counts.get("unchanged", 0)
    ) >= 1
    resolution = None
    if succeeded:
        resolution = repo.mark_quarantine_resolved(
            quarantine_id,
            resolution_status="replayed",
            actor=actor,
            replayed_run_id=ingest_res["run_id"],
            reason="Replayed cleanly through strict ingestion",
        )
    return {
        "quarantine_id": quarantine_id,
        "replayed": succeeded,
        "resolution": resolution,
        "ingestion": ingest_res,
    }


def dismiss_quarantine_record(quarantine_id: int, *, reason: str, actor: str = "operator") -> dict:
    """Dismiss a permanently unusable quarantined supplier row with audit trail."""
    return repo.mark_quarantine_resolved(
        quarantine_id,
        resolution_status="dismissed",
        actor=actor,
        reason=reason,
    )


def ensure_heritage_catalogue() -> int:
    """Load a versioned offline catalogue once, alongside existing city inventory."""
    from app.prism import heritage
    from app.prism.generator.heritage import OFFERS_PER_SITE, offers_for_site

    sites, _, _ = heritage.catalogue()
    expected = OFFERS_PER_SITE * len(sites)
    if repo.active_heritage_offers(heritage.PROFILE) == expected:
        return 0
    result = ingest_batch(
        {"experiences": [offer for site in sites for offer in offers_for_site(site)]},
        source_name="World Heritage tours · offline sample", data_mode="synthetic",
        dataset_profile=heritage.PROFILE,
    )
    if repo.active_heritage_offers(heritage.PROFILE) != expected:
        raise RuntimeError(f"Heritage import incomplete: {result['counts']}")
    return expected
