"""Sample fixture reader & in-memory sanitizer built on the unified PRISM normalization primitives."""

import hashlib
import json
import logging
from pathlib import Path

from app.prism.normalize import (
    FEE_BASES,
    MAX_SAFE_INTEGER,
    compute_total_price,
    is_bool,
    is_finite_number,
    is_offer_id,
    is_positive_int,
    is_text,
    is_text_list,
    is_whole,
    parse_finite_float,
    parse_iso_date_strict,
)

_INVENTORY_PATH = Path(__file__).resolve().parents[3] / "data" / "prism" / "bali.json"
_AMOUNTS = ("base_price", "taxes", "mandatory_fees")
log = logging.getLogger(__name__)


class InventoryUnavailable(Exception):
    """The sample file could not be read as the expected catalogue."""


def _normalize_fields(record: dict, validators: dict) -> list[str]:
    sanitized: list[str] = []
    for key, is_valid in validators.items():
        if key in record and record[key] is not None and not is_valid(record[key]):
            record[key] = None
            sanitized.append(key)
    return sanitized


COMMON_FIELD_VALIDATORS = {
    "currency": is_text,
    "lat": lambda value: is_finite_number(value) and -90 <= value <= 90,
    "lng": lambda value: is_finite_number(value) and -180 <= value <= 180,
    "quality": lambda value: is_finite_number(value) and 0 <= value <= 5,
    "reliability": lambda value: is_finite_number(value) and 0 <= value <= 1,
    "available": is_bool,
    "refundable": is_bool,
    "tax_inclusive": is_bool,
    "fee_basis": lambda value: isinstance(value, str) and value in FEE_BASES,
    "valid_from": lambda value: parse_iso_date_strict(value) is not None,
    "valid_until": lambda value: parse_iso_date_strict(value) is not None,
    **dict.fromkeys(("meal", "cancellation", "payment", "verified_at", "catalog_id", "city"), is_text),
}
HOTEL_FIELD_VALIDATORS = {
    "address": is_text,
    "aliases": is_text_list,
    "amenities": is_text_list,
    "room": lambda value: isinstance(value, dict),
}
ROOM_FIELD_VALIDATORS = {
    **dict.fromkeys(("name", "category", "bed"), is_text),
    "occupancy": is_positive_int,
    "size_sqm": lambda value: is_finite_number(value) and value > 0,
    "amenities": is_text_list,
}
EXPERIENCE_FIELD_VALIDATORS = {
    "description": is_text,
    "access": is_text,
    "transfers": is_bool,
    "guide": is_bool,
    **dict.fromkeys(("equipment", "interests", "included_attractions"), is_text_list),
    **dict.fromkeys(("duration_minutes", "start_minute", "end_minute", "day_hint"), is_whole),
}


def sanitize_offer(offer, kind: str) -> tuple[dict | None, list[str]]:
    """Lenient fixture sanitizer: keeps eligible & incomplete rows while preserving unknown as None."""
    is_hotel = kind in ("hotel", "hotels")
    required = ("supplier_property_id",) if is_hotel else ("supplier_product_id", "attraction")
    if not isinstance(offer, dict) or not is_offer_id(offer.get("id")) or not all(
        is_text(offer.get(field)) for field in ("supplier", "name", *required)
    ):
        return None, ["MISSING_IDENTITY"]

    sanitized_fields: list[str] = []
    sanitized_fields.extend(_normalize_fields(offer, COMMON_FIELD_VALIDATORS))
    sanitized_fields.extend(_normalize_fields(offer, HOTEL_FIELD_VALIDATORS if is_hotel else EXPERIENCE_FIELD_VALIDATORS))
    if is_hotel and offer.get("room") is not None:
        sanitized_fields.extend(
            f"room.{name}" for name in _normalize_fields(offer["room"], ROOM_FIELD_VALIDATORS)
        )

    # Reject inverted validity date windows gracefully in fixture mode.
    vf, vu = parse_iso_date_strict(offer.get("valid_from")), parse_iso_date_strict(offer.get("valid_until"))
    if vf is not None and vu is not None and vf > vu:
        offer["valid_from"], offer["valid_until"] = None, None
        sanitized_fields.append("validity_window")

    currency = offer.get("currency")
    quoted_in_inr = currency == "INR"
    for field in _AMOUNTS:
        if not quoted_in_inr or not is_whole(offer.get(field)):
            if offer.get(field) is not None:
                sanitized_fields.append(field)
            offer[field] = None
    offer["total_price"] = compute_total_price(
        currency,
        offer.get("base_price"),
        offer.get("taxes"),
        offer.get("mandatory_fees"),
        tax_inclusive=offer.get("tax_inclusive"),
    )
    return offer, sanitized_fields


def _normalize_offer(offer, kind: str):
    normalized, _ = sanitize_offer(offer, kind)
    return normalized


def read_raw_fixture(path: Path | None = None) -> tuple[dict, str, str]:
    """Read raw sample JSON fixture, validating top-level structure and returning (payload, path_str, sha256)."""
    target = Path(path) if path is not None else _INVENTORY_PATH
    try:
        raw_bytes = target.read_bytes()
        raw_text = raw_bytes.decode("utf-8")
        inventory = json.loads(raw_text, parse_constant=parse_finite_float, parse_float=parse_finite_float)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as error:
        raise InventoryUnavailable("Could not read the PRISM sample inventory.") from error

    kinds = ("hotels", "experiences")
    if not isinstance(inventory, dict) or any(not isinstance(inventory.get(kind), list) for kind in kinds):
        raise InventoryUnavailable("The PRISM sample inventory must contain hotel and experience lists.")

    fingerprint = hashlib.sha256(raw_bytes).hexdigest()
    return inventory, str(target.resolve()), fingerprint


def load_inventory() -> dict:
    """Keep valid offers and optional metadata, collapsing identical normalized repeats by ID."""
    inventory, _, _ = read_raw_fixture()
    kinds = ("hotels", "experiences")

    offers_by_id = {}
    conflicts = set()
    for kind in kinds:
        for index, record in enumerate(inventory[kind]):
            offer = _normalize_offer(record, kind)
            if offer is None:
                log.warning("Skipping PRISM %s record %d with missing or invalid identity fields", kind, index)
                continue
            try:
                encoded = json.dumps(offer, ensure_ascii=False, sort_keys=True).encode("utf-8")
            except (UnicodeError, ValueError, RecursionError):
                log.warning("Skipping PRISM %s record %d with invalid JSON text", kind, index)
                continue
            key = offer["id"]
            existing = offers_by_id.get(key)
            if existing is None:
                offers_by_id[key] = (kind, encoded, offer)
            elif (kind, encoded) != existing[:2]:
                log.warning("Skipping conflicting PRISM offer at %s record %d", kind, index)
                conflicts.add(key)

    result = {kind: [] for kind in kinds}
    for key, (kind, _, offer) in offers_by_id.items():
        if key not in conflicts:
            result[kind].append(offer)
    return result
