"""Supplier feed adapters converting heterogeneous raw payloads into normalized PRISM records.

Supports:
  - canonical: Direct PRISM fixture format (used by Bali baseline & legacy API feeds)
  - heterogeneous: Generic aliased vendor feed format
  - atlas_nested: AtlasBed Wholesale (nested property -> rooms -> rate_plans -> nightly_quotes, separated VAT/city/resort levies, USD or INR)
  - bazaar_flat: BazaarStays Direct (flat denormalized rows, tax-inclusive all-in rates, abbreviated street addresses)
  - meridian_text: Meridian Rooms & Tours (unstructured free-text cancellation policies, destination-local FX currencies, mixed hotels & tours)
  - horizon_gds: Horizon GDS Connect (terse GDS room/board/cancel codes, itemized mandatory_surcharges[], occasional missing/rounded geo)
  - kaleido_exp: Kaleido Experiences (experience-native schema with nested departures[], inclusions/exclusions/optional addons, group pricing)
  - nomad_direct: Nomad Local Direct (boutique direct stays & private/local guides, pay-at-property, rich accessibility & physical requirements)

Raw source values are never discarded: every RawRecord preserves the verbatim original payload
alongside the adapted dictionary handed to validation, normalization, and entity resolution.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Protocol

from app.prism import fx
from app.prism.normalize import clean_text, is_whole, normalize_fee_type, parse_room_descriptor
from app.prism.sightseeing_parser import parse_sightseeing_text
from app.prism.policies import (
    CURRENCY_SPECS,
    FIXTURE_FX_EFFECTIVE_AT,
    FIXTURE_FX_SOURCE,
    convert_to_inr,
    parse_cancellation_policy,
    parse_payment_policy,
)


@dataclass(frozen=True)
class RawRecord:
    kind: str  # "hotel" | "experience" | "unknown"
    index: int
    raw: dict | object
    adapted: dict | object


class SupplierAdapter(Protocol):
    adapter_name: str
    adapter_version: str

    def extract(self, payload: dict) -> list[RawRecord]:
        ...


# ------------------------------------------------------------------ Shared helpers

def _first(mapping: dict, *keys):
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _has_any(mapping: dict, *keys) -> bool:
    return any(key in mapping for key in keys)


def _adapt_coordinates(source: dict, out: dict) -> None:
    if "lat" in source or "lng" in source:
        if "lat" in source:
            out["lat"] = source["lat"]
        if "lng" in source:
            out["lng"] = source["lng"]
        return
    loc = _first(source, "coords", "location", "geo")
    if isinstance(loc, dict):
        if _has_any(loc, "lat", "latitude"):
            out["lat"] = _first(loc, "lat", "latitude")
        if _has_any(loc, "lng", "lon", "longitude"):
            out["lng"] = _first(loc, "lng", "lon", "longitude")


def _adapt_pricing(source: dict, out: dict) -> None:
    """Map nested vendor pricing blocks & aliased fee keys without fabricating unknown amounts."""
    pricing = _first(source, "pricing", "rate", "price_breakdown")
    containers = [source]
    if isinstance(pricing, dict):
        containers.append(pricing)

    fee_components: dict[str, list] = {"base_price": [], "taxes": [], "mandatory_fees": []}
    for container in containers:
        for key, value in container.items():
            canonical_key = normalize_fee_type(key)
            if canonical_key is not None:
                fee_components[canonical_key].append((key, value))

    for canonical_key, entries in fee_components.items():
        if not entries:
            continue
        if len(entries) == 1:
            out[canonical_key] = entries[0][1]
        else:
            values = [val for _, val in entries]
            if all(is_whole(v) for v in values):
                out[canonical_key] = sum(values)
            else:
                bad = next((v for v in values if v is not None and not is_whole(v)), None)
                out[canonical_key] = bad

    for container in reversed(containers):
        if "currency" in container and "currency" not in out:
            out["currency"] = container["currency"]
        if "total_price" in container and "total_price" not in out:
            out["total_price"] = container["total_price"]
        if "tax_inclusive" in container and "tax_inclusive" not in out:
            out["tax_inclusive"] = container["tax_inclusive"]
        if "fee_basis" in container and "fee_basis" not in out:
            out["fee_basis"] = container["fee_basis"]

    if "mandatory_fees" not in out and isinstance(pricing, dict):
        if "base_price" in out and "taxes" in out and not any(
            normalize_fee_type(k) == "mandatory_fees" for k in pricing
        ):
            out["mandatory_fees"] = 0


def _adapt_validity(source: dict, out: dict) -> None:
    if "valid_from" in source:
        out["valid_from"] = source["valid_from"]
    if "valid_until" in source:
        out["valid_until"] = source["valid_until"]
    validity = source.get("validity")
    if isinstance(validity, dict):
        if "valid_from" not in out and _has_any(validity, "from", "start", "valid_from"):
            out["valid_from"] = _first(validity, "from", "start", "valid_from")
        if "valid_until" not in out and _has_any(validity, "to", "end", "valid_until"):
            out["valid_until"] = _first(validity, "to", "end", "valid_until")


def _fx_supported(currency: str) -> bool:
    """True when prism_exchange_rates or the fixture table has an INR rate for `currency`."""
    return fx.get_rate_micros(currency)[0] is not None


def _fx_convert_money(amount: int | None, currency: str) -> tuple[int | None, dict | None]:
    """Convert non-INR currency to whole INR using the active prism_exchange_rates row (fixture fallback)."""
    if currency == "INR":
        return amount, None
    if amount is None:
        return None, None
    rate_micros, prov = fx.get_rate_micros(currency)
    if rate_micros is None:
        return None, None
    converted = convert_to_inr(amount, currency, rate_micros=rate_micros)
    meta = {
        "source_currency": currency,
        "target_currency": "INR",
        "rate_micros": rate_micros,
        "effective_at": prov["effective_at"],
        "source": prov["source"],
        "data_origin": prov["data_origin"],
    }
    return converted, meta


def _representative_quote(quotes: list[dict], *, date_key: str = "stay_date") -> dict | None:
    """Pick the first available dated quote (or first quote overall) for headline offer pricing."""
    if not quotes:
        return None
    for q in quotes:
        if q.get("availability_status") in ("available", "limited") or q.get("status") in ("available", "limited"):
            return q
    return quotes[0]


# ------------------------------------------------------------------ Existing adapters (preserved)

def _adapt_hotel(record) -> dict | object:
    if not isinstance(record, dict):
        return record
    out = deepcopy(record)
    if "id" not in out and _has_any(record, "offer_id", "external_id"):
        out["id"] = _first(record, "offer_id", "external_id")
    if "supplier" not in out and _has_any(record, "provider", "vendor", "supplier_name"):
        out["supplier"] = _first(record, "provider", "vendor", "supplier_name")
    if "supplier_property_id" not in out and _has_any(record, "property_id", "hotel_code"):
        out["supplier_property_id"] = _first(record, "property_id", "hotel_code")
    if "name" not in out and _has_any(record, "property_name", "hotel_name", "title"):
        out["name"] = _first(record, "property_name", "hotel_name", "title")
    if "aliases" not in out and _has_any(record, "alt_names", "aka"):
        out["aliases"] = _first(record, "alt_names", "aka")
    if "address" not in out and _has_any(record, "street_address", "full_address"):
        out["address"] = _first(record, "street_address", "full_address")
    if "destination" not in out and _has_any(record, "dest", "destination_name"):
        out["destination"] = _first(record, "dest", "destination_name")
    if "meal" not in out and _has_any(record, "meal_plan", "board_basis"):
        out["meal"] = _first(record, "meal_plan", "board_basis")
    if "cancellation" not in out and "cancellation_policy" in record:
        out["cancellation"] = record["cancellation_policy"]
    if "refundable" not in out and _has_any(record, "free_cancellation", "is_refundable"):
        out["refundable"] = _first(record, "free_cancellation", "is_refundable")
    if "payment" not in out and _has_any(record, "payment_terms", "pay_type"):
        out["payment"] = _first(record, "payment_terms", "pay_type")

    raw_room = _first(record, "room", "room_details", "room_type")
    if isinstance(raw_room, dict):
        room = deepcopy(raw_room)
        if "name" not in room and "room_name" in raw_room:
            room["name"] = raw_room["room_name"]
        if "category" not in room and _has_any(raw_room, "room_category", "tier"):
            room["category"] = _first(raw_room, "room_category", "tier")
        if "bed" not in room and _has_any(raw_room, "bed_config", "bed_type"):
            room["bed"] = _first(raw_room, "bed_config", "bed_type")
        if "occupancy" not in room and _has_any(raw_room, "max_occupancy", "guests"):
            room["occupancy"] = _first(raw_room, "max_occupancy", "guests")
        if "size_sqm" not in room and _has_any(raw_room, "area_sqm", "size"):
            room["size_sqm"] = _first(raw_room, "area_sqm", "size")
        out["room"] = room
    elif "room" not in out and raw_room is not None:
        out["room"] = raw_room

    _adapt_coordinates(record, out)
    _adapt_pricing(record, out)
    _adapt_validity(record, out)
    return out


def _adapt_experience(record) -> dict | object:
    if not isinstance(record, dict):
        return record
    out = deepcopy(record)
    if "id" not in out and _has_any(record, "offer_id", "external_id"):
        out["id"] = _first(record, "offer_id", "external_id")
    if "supplier" not in out and _has_any(record, "provider", "vendor", "supplier_name"):
        out["supplier"] = _first(record, "provider", "vendor", "supplier_name")
    if "supplier_product_id" not in out and _has_any(record, "product_id", "activity_code"):
        out["supplier_product_id"] = _first(record, "product_id", "activity_code")
    if "name" not in out and _has_any(record, "title", "product_name"):
        out["name"] = _first(record, "title", "product_name")
    if "attraction" not in out and _has_any(record, "core_attraction", "site"):
        out["attraction"] = _first(record, "core_attraction", "site")
    if "destination" not in out and _has_any(record, "dest", "destination_name"):
        out["destination"] = _first(record, "dest", "destination_name")
    if "cancellation" not in out and "cancellation_policy" in record:
        out["cancellation"] = record["cancellation_policy"]
    if "refundable" not in out and _has_any(record, "free_cancellation", "is_refundable"):
        out["refundable"] = _first(record, "free_cancellation", "is_refundable")
    if "payment" not in out and _has_any(record, "payment_terms", "pay_type"):
        out["payment"] = _first(record, "payment_terms", "pay_type")

    inclusions = record.get("inclusions")
    if isinstance(inclusions, dict):
        if "transfers" not in out and _has_any(inclusions, "transfers", "hotel_transfers", "pickup"):
            out["transfers"] = _first(inclusions, "transfers", "hotel_transfers", "pickup")
        if "guide" not in out and _has_any(inclusions, "guide", "guided"):
            out["guide"] = _first(inclusions, "guide", "guided")
        if "meal" not in out and _has_any(inclusions, "meal", "meals"):
            out["meal"] = _first(inclusions, "meal", "meals")
        if "access" not in out and _has_any(inclusions, "access", "entry", "admission"):
            out["access"] = _first(inclusions, "access", "entry", "admission")
        if "equipment" not in out and _has_any(inclusions, "equipment", "gear"):
            out["equipment"] = _first(inclusions, "equipment", "gear")

    _adapt_coordinates(record, out)
    _adapt_pricing(record, out)
    _adapt_validity(record, out)
    return out


class CanonicalFixtureAdapter:
    adapter_name = "canonical"
    adapter_version = "1.1"

    def extract(self, payload: dict) -> list[RawRecord]:
        records: list[RawRecord] = []
        for idx, item in enumerate(payload.get("hotels") or []):
            records.append(RawRecord("hotel", idx, item, deepcopy(item)))
        for idx, item in enumerate(payload.get("experiences") or []):
            records.append(RawRecord("experience", idx, item, deepcopy(item)))
        return records


class HeterogeneousFeedAdapter:
    adapter_name = "heterogeneous"
    adapter_version = "1.1"

    def extract(self, payload: dict) -> list[RawRecord]:
        records: list[RawRecord] = []
        for idx, item in enumerate(payload.get("hotels") or []):
            records.append(RawRecord("hotel", idx, item, _adapt_hotel(item)))
        for idx, item in enumerate(payload.get("experiences") or []):
            records.append(RawRecord("experience", idx, item, _adapt_experience(item)))
        for idx, item in enumerate(payload.get("records") or []):
            kind_raw = clean_text(item.get("type")) if isinstance(item, dict) else None
            kind = kind_raw.lower() if kind_raw else "unknown"
            if kind == "hotel":
                records.append(RawRecord("hotel", idx, item, _adapt_hotel(item)))
            elif kind == "experience":
                records.append(RawRecord("experience", idx, item, _adapt_experience(item)))
            else:
                records.append(RawRecord("unknown", idx, item, item))
        return records


# ------------------------------------------------------------------ 6 Distinct Simulated Supplier Adapters (Section 21.6)

class AtlasNestedAdapter:
    """Adapter #1 — AtlasBed Wholesale: nested property -> rooms[] -> plans[] -> quotes[],
    separate VAT / city_tax / resort_levy lines, USD or INR conversion with exact FX provenance."""

    adapter_name = "atlas_nested"
    adapter_version = "2.0"

    def extract(self, payload: dict) -> list[RawRecord]:
        records: list[RawRecord] = []
        supplier_name = payload.get("supplier_name") or "AtlasBed Wholesale"
        supplier_code = payload.get("supplier_code") or "SUP-ATLAS"
        idx = 0
        for prop in payload.get("properties") or []:
            if not isinstance(prop, dict):
                records.append(RawRecord("hotel", idx, prop, prop))
                idx += 1
                continue
            geo = prop.get("geo") if isinstance(prop.get("geo"), dict) else {}
            dest = prop.get("dest") or "Bali"
            tz = prop.get("timezone") or "UTC"
            for rm in prop.get("rooms") or []:
                if not isinstance(rm, dict):
                    continue
                for plan in rm.get("plans") or []:
                    if not isinstance(plan, dict):
                        continue
                    src_currency = (plan.get("currency") or "INR").upper()
                    raw_quotes = plan.get("quotes") or []
                    dated_quotes: list[dict] = []
                    fx_meta = None
                    for q in raw_quotes:
                        base_src = q.get("base_rate")
                        tax_src = (q.get("vat_amount") or 0) + (q.get("city_tax") or 0)
                        fee_src = q.get("resort_levy") or 0
                        disc_src = q.get("promo_discount") or 0
                        if src_currency != "INR":
                            base_inr, fx_meta = _fx_convert_money(base_src, src_currency)
                            tax_inr, _ = _fx_convert_money(tax_src, src_currency)
                            fee_inr, _ = _fx_convert_money(fee_src, src_currency)
                            disc_inr, _ = _fx_convert_money(disc_src, src_currency)
                        else:
                            base_inr, tax_inr, fee_inr, disc_inr = base_src, tax_src, fee_src, disc_src
                        total_inr = (
                            (base_inr + tax_inr + fee_inr - (disc_inr or 0))
                            if all(is_whole(v) for v in (base_inr, tax_inr, fee_inr))
                            else None
                        )
                        dated_quotes.append({
                            "stay_date": q.get("stay_date"),
                            "guest_occupancy": rm.get("max_adults") or 2,
                            "pricing_unit": q.get("pricing_unit") or "per_room_night",
                            "base_amount": base_inr,
                            "mandatory_taxes": tax_inr,
                            "mandatory_fees": fee_inr,
                            "discount_amount": disc_inr or 0,
                            "total_payable_amount": total_inr,
                            "currency": "INR",
                            "source_currency": src_currency,
                            "available_inventory": q.get("rooms_left", 0),
                            "availability_status": q.get("status", "available"),
                            "restrictions": {"min_stay": plan.get("min_stay", 1), "max_stay": plan.get("max_stay", 30)},
                            "quoted_at": q.get("quoted_at") or prop.get("verified_at") or FIXTURE_FX_EFFECTIVE_AT,
                            "expires_at": q.get("expires_at"),
                            "source_type": "synthetic",
                        })
                    rep = _representative_quote(dated_quotes)
                    cpol = parse_cancellation_policy(plan.get("cancel_rule"), timezone=tz)
                    ppol = parse_payment_policy(plan.get("pay_rule"))
                    components = []
                    if rep and is_whole(rep.get("base_amount")):
                        components.append({"component_type": "base_price", "amount_minor": rep["base_amount"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "Room base rate"})
                        components.append({"component_type": "tax", "amount_minor": rep["mandatory_taxes"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "VAT & city tax"})
                        if rep["mandatory_fees"] > 0:
                            components.append({"component_type": "mandatory_resort_fee", "amount_minor": rep["mandatory_fees"], "currency": "INR", "payment_timing": "payable_at_property", "obligation": "mandatory", "description": "Mandatory resort levy"})
                        if rep.get("discount_amount", 0) > 0:
                            components.append({"component_type": "discount", "amount_minor": -rep["discount_amount"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "Promotional discount"})
                    raw_slice = {
                        "supplier_code": supplier_code,
                        "property": {k: v for k, v in prop.items() if k != "rooms"},
                        "room": {k: v for k, v in rm.items() if k != "plans"},
                        "plan": plan,
                    }
                    adapted = {
                        "id": plan.get("offer_id") or f"atlas-{prop.get('prop_code')}-{rm.get('room_code')}-{plan.get('plan_code')}",
                        "supplier": supplier_name,
                        "supplier_code": supplier_code,
                        "supplier_property_id": prop.get("prop_code"),
                        "destination": dest,
                        "city": dest,
                        "name": prop.get("title"),
                        "aliases": list(prop.get("aliases") or []),
                        "address": prop.get("addr"),
                        "neighborhood": prop.get("neighborhood"),
                        "lat": geo.get("lat"),
                        "lng": geo.get("lng"),
                        "quality": prop.get("quality"),
                        "amenities": list(prop.get("amenities") or []),
                        "room": {
                            "external_room_id": rm.get("room_code"),
                            "name": rm.get("label"),
                            "category": rm.get("category"),
                            "occupancy": (rm.get("max_adults") or 2) + (rm.get("max_children") or 0),
                            "max_adults": rm.get("max_adults") or 2,
                            "max_children": rm.get("max_children") or 0,
                            "bed": rm.get("beds"),
                            "size_sqm": rm.get("area_sqm"),
                            "view_type": rm.get("view"),
                            "accessibility": rm.get("accessibility") or {},
                            "amenities": list(rm.get("room_amenities") or []),
                        },
                        "base_price": rep["base_amount"] if rep else None,
                        "taxes": rep["mandatory_taxes"] if rep else None,
                        "mandatory_fees": rep["mandatory_fees"] if rep else None,
                        "tax_inclusive": False,
                        "fee_basis": "per_room_night",
                        "currency": "INR",
                        "meal": plan.get("board"),
                        "cancellation": plan.get("cancel_rule"),
                        "refundable": cpol["refundable_status"] == "refundable" if cpol["refundable_status"] != "unknown" else None,
                        "payment": plan.get("pay_rule"),
                        "available": any(q["availability_status"] in ("available", "limited") and q["available_inventory"] > 0 for q in dated_quotes),
                        "verified_at": prop.get("verified_at") or FIXTURE_FX_EFFECTIVE_AT,
                        "reliability": prop.get("reliability"),
                        "hotel_meta": {
                            "property_type": prop.get("property_type", "hotel"),
                            "star_category": prop.get("stars"),
                            "description": prop.get("description"),
                            "check_in_time": prop.get("check_in_time", "15:00"),
                            "check_out_time": prop.get("check_out_time", "11:00"),
                            "unavailable_amenities": list(prop.get("unavailable_amenities") or []),
                            "media_url": prop.get("media_url"),
                            "coordinate_source": prop.get("coordinate_source", "supplier_reported"),
                            "coordinate_precision": prop.get("coordinate_precision", "street"),
                        },
                        "rate_plan_meta": {
                            "external_rate_plan_id": plan.get("plan_code"),
                            "minimum_stay": plan.get("min_stay", 1),
                            "maximum_stay": plan.get("max_stay", 30),
                            "cancellation_policy": cpol,
                            "payment_policy": ppol,
                            "fx_conversion": fx_meta,
                            "source_currency": src_currency,
                        },
                        "price_components": components,
                        "dated_quotes": dated_quotes,
                    }
                    records.append(RawRecord("hotel", idx, raw_slice, adapted))
                    idx += 1
        return records


class BazaarFlatAdapter:
    """Adapter #2 — BazaarStays Direct: flat denormalized listings with all-inclusive
    (tax_inclusive=True) rates, local fees, and abbreviated street addresses."""

    adapter_name = "bazaar_flat"
    adapter_version = "2.0"

    def extract(self, payload: dict) -> list[RawRecord]:
        records: list[RawRecord] = []
        supplier_name = payload.get("supplier_name") or "BazaarStays Direct"
        supplier_code = payload.get("supplier_code") or "SUP-BAZAAR"
        for idx, row in enumerate(payload.get("listings") or []):
            if not isinstance(row, dict):
                records.append(RawRecord("hotel", idx, row, row))
                continue
            dest = row.get("dest_city") or "Bali"
            tz = row.get("timezone") or "UTC"
            cpol = parse_cancellation_policy(row.get("cancel_text"), timezone=tz)
            ppol = parse_payment_policy(row.get("pay_mode"))
            dated_quotes: list[dict] = []
            for cal in row.get("avail_calendar") or []:
                all_in = cal.get("rate")
                levy = cal.get("levy", 0)
                est_tax = cal.get("included_tax", 0)
                total = (all_in + levy) if (is_whole(all_in) and is_whole(levy)) else None
                dated_quotes.append({
                    "stay_date": cal.get("date"),
                    "guest_occupancy": row.get("pax_cap") or 2,
                    "pricing_unit": "per_room_night",
                    "base_amount": all_in,
                    "mandatory_taxes": est_tax,
                    "mandatory_fees": levy,
                    "discount_amount": 0,
                    "total_payable_amount": total,
                    "currency": "INR",
                    "available_inventory": cal.get("qty", 0),
                    "availability_status": cal.get("status", "available"),
                    "restrictions": {"min_stay": row.get("min_nights", 1)},
                    "quoted_at": row.get("verified_at") or FIXTURE_FX_EFFECTIVE_AT,
                    "expires_at": cal.get("expires_at"),
                    "source_type": "synthetic",
                })
            rep = _representative_quote(dated_quotes)
            all_in_base = rep["base_amount"] if rep else row.get("all_inclusive_rate")
            inc_tax = rep["mandatory_taxes"] if rep else row.get("included_tax", 0)
            levy_fee = rep["mandatory_fees"] if rep else row.get("local_levy", 0)
            components = []
            if is_whole(all_in_base) and is_whole(levy_fee):
                components.append({"component_type": "base_price", "amount_minor": all_in_base, "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "Tax-inclusive room rate"})
                if levy_fee > 0:
                    components.append({"component_type": "service_charge", "amount_minor": levy_fee, "currency": "INR", "payment_timing": "payable_separately", "obligation": "mandatory", "description": "Mandatory local fee"})
            adapted = {
                "id": row.get("listing_id"),
                "supplier": supplier_name,
                "supplier_code": supplier_code,
                "supplier_property_id": row.get("hotel_code"),
                "destination": dest,
                "city": dest,
                "name": row.get("hotel_title"),
                "aliases": list(row.get("aka") or []),
                "address": row.get("street_addr"),
                "neighborhood": row.get("neighborhood"),
                "lat": row.get("latitude"),
                "lng": row.get("longitude"),
                "quality": row.get("score_5"),
                "amenities": list(row.get("perks") or []),
                "room": {
                    "external_room_id": row.get("room_code") or f"BZ-{row.get('room_tier', 'STD')}",
                    "name": row.get("room_label"),
                    "category": row.get("room_tier"),
                    "occupancy": row.get("pax_cap"),
                    "max_adults": row.get("max_adults") or row.get("pax_cap"),
                    "max_children": row.get("max_children", 0),
                    "bed": row.get("bed_spec"),
                    "size_sqm": row.get("sqm"),
                    "view_type": row.get("view_type"),
                    "amenities": list(row.get("room_perks") or []),
                },
                "base_price": all_in_base,
                "taxes": inc_tax,
                "mandatory_fees": levy_fee,
                "tax_inclusive": True,
                "fee_basis": "per_room_night",
                "currency": "INR",
                "meal": row.get("meal_tag"),
                "cancellation": row.get("cancel_text"),
                "refundable": cpol["refundable_status"] == "refundable" if cpol["refundable_status"] != "unknown" else None,
                "payment": row.get("pay_mode"),
                "available": any(q["availability_status"] in ("available", "limited") and q["available_inventory"] > 0 for q in dated_quotes) if dated_quotes else row.get("in_stock", True),
                "verified_at": row.get("verified_at") or FIXTURE_FX_EFFECTIVE_AT,
                "reliability": row.get("reliability"),
                "hotel_meta": {
                    "property_type": row.get("property_type", "hotel"),
                    "star_category": row.get("stars"),
                    "description": row.get("description"),
                    "coordinate_source": row.get("coordinate_source", "supplier_reported"),
                    "coordinate_precision": row.get("coordinate_precision", "street"),
                },
                "rate_plan_meta": {
                    "external_rate_plan_id": row.get("rate_code") or row.get("listing_id"),
                    "minimum_stay": row.get("min_nights", 1),
                    "maximum_stay": row.get("max_nights", 30),
                    "cancellation_policy": cpol,
                    "payment_policy": ppol,
                },
                "price_components": components,
                "dated_quotes": dated_quotes,
            }
            records.append(RawRecord("hotel", idx, deepcopy(row), adapted))
        return records


class MeridianTextAdapter:
    """Adapter #3 — Meridian Rooms & Tours: mixed stays[] and tours[], unstructured free-text
    cancellation policies, comma-separated amenity strings, and local destination currencies."""

    adapter_name = "meridian_text"
    adapter_version = "2.0"

    def extract(self, payload: dict) -> list[RawRecord]:
        records: list[RawRecord] = []
        supplier_name = payload.get("supplier_name") or "Meridian Rooms & Tours"
        supplier_code = payload.get("supplier_code") or "SUP-MERIDIAN"
        for idx, stay in enumerate(payload.get("stays") or []):
            if not isinstance(stay, dict):
                records.append(RawRecord("hotel", idx, stay, stay))
                continue
            dest = stay.get("destination") or "Bali"
            tz = stay.get("timezone") or "UTC"
            src_ccy = (stay.get("local_currency") or "INR").upper()
            cpol = parse_cancellation_policy(stay.get("policy_notes"), timezone=tz)
            ppol = parse_payment_policy(stay.get("settlement_terms"))
            amenities_csv = stay.get("facilities_csv") or ""
            amenities = [part.strip() for part in amenities_csv.split(",") if part.strip()]
            dated_quotes: list[dict] = []
            fx_meta = None
            for q in stay.get("nightly_rates") or []:
                b_inr, fx_meta = _fx_convert_money(q.get("net_rate"), src_ccy)
                t_inr, _ = _fx_convert_money(q.get("tax_local", 0), src_ccy)
                f_inr, _ = _fx_convert_money(q.get("fee_local", 0), src_ccy)
                tot = (b_inr + t_inr + f_inr) if all(is_whole(v) for v in (b_inr, t_inr, f_inr)) else None
                dated_quotes.append({
                    "stay_date": q.get("date"),
                    "guest_occupancy": stay.get("max_guests") or 2,
                    "pricing_unit": "per_room_night",
                    "base_amount": b_inr,
                    "mandatory_taxes": t_inr,
                    "mandatory_fees": f_inr,
                    "discount_amount": 0,
                    "total_payable_amount": tot,
                    "currency": "INR",
                    "source_currency": src_ccy,
                    "available_inventory": q.get("allotment", 0),
                    "availability_status": q.get("state", "available"),
                    "restrictions": {"min_stay": stay.get("min_stay", 1)},
                    "quoted_at": stay.get("captured_at") or FIXTURE_FX_EFFECTIVE_AT,
                    "expires_at": q.get("expires_at"),
                    "source_type": "synthetic",
                })
            rep = _representative_quote(dated_quotes)
            components = []
            if rep and is_whole(rep.get("base_amount")):
                components.append({"component_type": "base_price", "amount_minor": rep["base_amount"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": f"Converted from {src_ccy}"})
                components.append({"component_type": "tax", "amount_minor": rep["mandatory_taxes"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "Local taxes"})
                if rep["mandatory_fees"] > 0:
                    components.append({"component_type": "booking_fee", "amount_minor": rep["mandatory_fees"], "currency": "INR", "payment_timing": "payable_separately", "obligation": "mandatory", "description": "Supplier service fee"})
            adapted = {
                "id": stay.get("ref_id"),
                "supplier": supplier_name,
                "supplier_code": supplier_code,
                "supplier_property_id": stay.get("vendor_hotel_id"),
                "destination": dest,
                "city": dest,
                "name": stay.get("hotel_display"),
                "aliases": list(stay.get("alt_titles") or []),
                "address": stay.get("mailing_address"),
                "neighborhood": stay.get("district"),
                "lat": stay.get("geo_lat"),
                "lng": stay.get("geo_lng"),
                "quality": stay.get("guest_score"),
                "amenities": amenities,
                "room": {
                    "external_room_id": stay.get("room_ref") or f"MR-{stay.get('room_class', 'STD')}",
                    "name": stay.get("room_title"),
                    "category": stay.get("room_class"),
                    "occupancy": stay.get("max_guests"),
                    "max_adults": stay.get("max_adults") or stay.get("max_guests"),
                    "max_children": stay.get("max_children", 0),
                    "bed": stay.get("bedding_text"),
                    "size_sqm": stay.get("floor_area_sqm"),
                    "amenities": list(stay.get("room_features") or []),
                },
                "base_price": rep["base_amount"] if rep else None,
                "taxes": rep["mandatory_taxes"] if rep else None,
                "mandatory_fees": rep["mandatory_fees"] if rep else None,
                "tax_inclusive": False,
                "fee_basis": "per_room_night",
                "currency": "INR",
                "meal": stay.get("dining_plan"),
                "cancellation": stay.get("policy_notes"),
                "refundable": cpol["refundable_status"] == "refundable" if cpol["refundable_status"] != "unknown" else None,
                "payment": stay.get("settlement_terms"),
                "available": any(q["availability_status"] in ("available", "limited") and q["available_inventory"] > 0 for q in dated_quotes),
                "verified_at": stay.get("captured_at") or FIXTURE_FX_EFFECTIVE_AT,
                "reliability": stay.get("reliability"),
                "hotel_meta": {
                    "property_type": stay.get("property_type", "hotel"),
                    "star_category": stay.get("star_rating"),
                    "description": stay.get("blurb"),
                    "coordinate_source": stay.get("coordinate_source", "supplier_reported"),
                    "coordinate_precision": stay.get("coordinate_precision", "neighborhood"),
                },
                "rate_plan_meta": {
                    "external_rate_plan_id": stay.get("rate_plan_code") or stay.get("ref_id"),
                    "minimum_stay": stay.get("min_stay", 1),
                    "maximum_stay": stay.get("max_stay", 30),
                    "cancellation_policy": cpol,
                    "payment_policy": ppol,
                    "fx_conversion": fx_meta,
                    "source_currency": src_ccy,
                },
                "price_components": components,
                "dated_quotes": dated_quotes,
            }
            records.append(RawRecord("hotel", idx, deepcopy(stay), adapted))

        for idx, tour in enumerate(payload.get("tours") or []):
            if not isinstance(tour, dict):
                records.append(RawRecord("experience", idx, tour, tour))
                continue
            dest = tour.get("destination") or "Bali"
            tz = tour.get("timezone") or "UTC"
            src_ccy = (tour.get("local_currency") or "INR").upper()
            cpol = parse_cancellation_policy(tour.get("policy_notes"), timezone=tz)
            ppol = parse_payment_policy(tour.get("settlement_terms"))
            dated_quotes = []
            for dep in tour.get("schedule_dates") or []:
                b_inr, _ = _fx_convert_money(dep.get("adult_net"), src_ccy)
                c_inr, _ = _fx_convert_money(dep.get("child_net"), src_ccy) if dep.get("child_net") is not None else (None, None)
                t_inr, _ = _fx_convert_money(dep.get("tax_local", 0), src_ccy)
                f_inr, _ = _fx_convert_money(dep.get("fee_local", 0), src_ccy)
                tot = (b_inr + t_inr + f_inr) if all(is_whole(v) for v in (b_inr, t_inr, f_inr)) else None
                dated_quotes.append({
                    "applicable_date": dep.get("date"),
                    "pricing_unit": tour.get("pricing_unit", "per_person"),
                    "base_amount": b_inr,
                    "child_amount": c_inr,
                    "mandatory_taxes": t_inr,
                    "mandatory_fees": f_inr,
                    "discount_amount": 0,
                    "total_payable_amount": tot,
                    "currency": "INR",
                    "available_spots": dep.get("spots_left", 0),
                    "availability_status": dep.get("state", "available"),
                    "local_start_minute": dep.get("start_min", tour.get("start_minute", 540)),
                    "local_end_minute": dep.get("end_min", tour.get("end_minute", 960)),
                    "capacity": dep.get("capacity", 16),
                    "quoted_at": tour.get("captured_at") or FIXTURE_FX_EFFECTIVE_AT,
                    "expires_at": dep.get("expires_at"),
                    "timezone": tz,
                })
            rep = _representative_quote(dated_quotes, date_key="applicable_date")
            adapted = {
                "id": tour.get("tour_offer_id"),
                "supplier": supplier_name,
                "supplier_code": supplier_code,
                "supplier_product_id": tour.get("tour_code"),
                "destination": dest,
                "city": dest,
                "name": tour.get("tour_name"),
                "description": tour.get("summary"),
                "attraction": tour.get("landmark"),
                "included_attractions": list(tour.get("covered_landmarks") or [tour.get("landmark")]),
                "lat": tour.get("geo_lat"),
                "lng": tour.get("geo_lng"),
                "duration_minutes": tour.get("duration_min"),
                "start_minute": tour.get("start_minute"),
                "end_minute": tour.get("end_minute"),
                "transfers": tour.get("has_pickup"),
                "meal": tour.get("included_meal"),
                "guide": tour.get("has_guide"),
                "guide_languages": _first(tour, "guide_languages", "language_options", "languages"),
                "access": tour.get("ticket_tier"),
                "equipment": list(tour.get("gear_provided") or []),
                "interests": list(tour.get("tags") or []),
                "quality": tour.get("guest_score"),
                "base_price": rep["base_amount"] if rep else None,
                "taxes": rep["mandatory_taxes"] if rep else None,
                "mandatory_fees": rep["mandatory_fees"] if rep else None,
                "currency": "INR",
                "cancellation": tour.get("policy_notes"),
                "refundable": cpol["refundable_status"] == "refundable" if cpol["refundable_status"] != "unknown" else None,
                "payment": tour.get("settlement_terms"),
                "available": any(q["availability_status"] in ("available", "limited") and q["available_spots"] > 0 for q in dated_quotes),
                "verified_at": tour.get("captured_at") or FIXTURE_FX_EFFECTIVE_AT,
                "reliability": tour.get("reliability"),
                "day_hint": tour.get("day_hint", 0),
                "variant_meta": {
                    "experience_category": tour.get("category", "cultural_tour"),
                    "variant_name": tour.get("variant_name") or tour.get("tour_name"),
                    "guide_type": tour.get("guide_type", "group_guide" if tour.get("has_guide") else "self_guided"),
                    "activity_type": tour.get("activity_type", "group_excursion"),
                    "physical_intensity": tour.get("physical_intensity", "moderate"),
                    "indoor_outdoor_type": tour.get("indoor_outdoor_type", "outdoor"),
                    "weather_sensitivity": tour.get("weather_sensitivity", "moderate"),
                    "cancellation_policy": cpol,
                    "payment_policy": ppol,
                    "inclusions_detail": tour.get("inclusions_detail") or [],
                },
                "dated_quotes": dated_quotes,
            }
            records.append(RawRecord("experience", idx, deepcopy(tour), adapted))
        return records


_GDS_BOARD_MAP = {
    "RO": "Room only",
    "BB": "Breakfast",
    "HB": "Half board",
    "FB": "Full board",
    "AI": "All inclusive",
}
_GDS_CANCEL_MAP = {
    "NRF": "Non-refundable after booking",
    "FLEX24": "Free cancellation until 24 hours before arrival",
    "FLEX48": "Free cancellation until 48 hours before arrival",
    "MOD72": "Free cancellation until 72h prior; 50% penalty within 72h; 100% within 24h",
    "STRICT": "50% penalty on cancellation within 7 days; non-refundable within 48h",
}


class HorizonGdsAdapter:
    """Adapter #4 — Horizon GDS Connect: terse GDS codes (RO/BB/HB, NRF/FLEX48/MOD72),
    itemized mandatory_surcharges[] list, and occasional rounded/missing coordinates."""

    adapter_name = "horizon_gds"
    adapter_version = "2.0"

    def extract(self, payload: dict) -> list[RawRecord]:
        records: list[RawRecord] = []
        supplier_name = payload.get("supplier_name") or "Horizon GDS Connect"
        supplier_code = payload.get("supplier_code") or "SUP-HORIZON"
        for idx, item in enumerate(payload.get("gds_hotels") or []):
            if not isinstance(item, dict):
                records.append(RawRecord("hotel", idx, item, item))
                continue
            dest = item.get("city_name") or "Bali"
            tz = item.get("timezone") or "UTC"
            cancel_text = _GDS_CANCEL_MAP.get(item.get("cancel_code", ""), item.get("cancel_code"))
            cpol = parse_cancellation_policy(cancel_text, timezone=tz)
            ppol = parse_payment_policy(item.get("pay_code_text", "Prepay"))
            surcharges = item.get("mandatory_surcharges") or []
            surcharge_sum = sum(s.get("amount", 0) for s in surcharges if is_whole(s.get("amount")))
            dated_quotes: list[dict] = []
            for blk in item.get("inventory_blocks") or []:
                b = blk.get("base")
                t = blk.get("tax")
                f = blk.get("surcharges", surcharge_sum)
                tot = (b + t + f) if all(is_whole(v) for v in (b, t, f)) else None
                dated_quotes.append({
                    "stay_date": blk.get("dt"),
                    "guest_occupancy": item.get("occ_max") or 2,
                    "pricing_unit": "per_room_night",
                    "base_amount": b,
                    "mandatory_taxes": t,
                    "mandatory_fees": f,
                    "discount_amount": 0,
                    "total_payable_amount": tot,
                    "currency": "INR",
                    "available_inventory": blk.get("avail", 0),
                    "availability_status": blk.get("status", "available"),
                    "restrictions": {"min_stay": blk.get("min_stay", item.get("min_stay", 1))},
                    "quoted_at": item.get("timestamp") or FIXTURE_FX_EFFECTIVE_AT,
                    "expires_at": blk.get("expires_at"),
                    "source_type": "synthetic",
                })
            rep = _representative_quote(dated_quotes)
            components = []
            if rep and is_whole(rep.get("base_amount")):
                components.append({"component_type": "base_price", "amount_minor": rep["base_amount"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "GDS room base"})
                if is_whole(rep.get("mandatory_taxes")):
                    components.append({"component_type": "tax", "amount_minor": rep["mandatory_taxes"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "GDS taxes"})
                for s in surcharges:
                    if is_whole(s.get("amount")) and s["amount"] > 0:
                        components.append({
                            "component_type": s.get("component_type", "mandatory_resort_fee"),
                            "amount_minor": s["amount"],
                            "currency": "INR",
                            "payment_timing": s.get("timing", "payable_at_property"),
                            "obligation": "mandatory",
                            "description": s.get("label", "Mandatory GDS surcharge"),
                        })
            adapted = {
                "id": item.get("gds_offer_key"),
                "supplier": supplier_name,
                "supplier_code": supplier_code,
                "supplier_property_id": item.get("gds_prop_id"),
                "destination": dest,
                "city": dest,
                "name": item.get("prop_name"),
                "aliases": list(item.get("aliases") or []),
                "address": item.get("addr_line"),
                "neighborhood": item.get("zone"),
                "lat": item.get("lat"),
                "lng": item.get("lng"),
                "quality": item.get("rating_5"),
                "amenities": list(item.get("amenity_codes") or []),
                "room": {
                    "external_room_id": item.get("room_code"),
                    "name": item.get("room_desc"),
                    "category": item.get("room_cat"),
                    "occupancy": item.get("occ_max"),
                    "max_adults": item.get("max_adults") or item.get("occ_max"),
                    "max_children": item.get("max_children", 0),
                    "bed": item.get("bed_code_desc"),
                    "size_sqm": item.get("size_sqm"),
                    "amenities": list(item.get("room_amenities") or []),
                },
                "base_price": rep["base_amount"] if rep else None,
                "taxes": rep["mandatory_taxes"] if rep else None,
                "mandatory_fees": rep["mandatory_fees"] if rep else None,
                "tax_inclusive": False,
                "fee_basis": "per_room_night",
                "currency": "INR",
                "meal": _GDS_BOARD_MAP.get(item.get("board_code", ""), item.get("board_code")),
                "cancellation": cancel_text,
                "refundable": cpol["refundable_status"] == "refundable" if cpol["refundable_status"] != "unknown" else None,
                "payment": item.get("pay_code_text", "Prepay"),
                "available": any(q["availability_status"] in ("available", "limited") and q["available_inventory"] > 0 for q in dated_quotes),
                "verified_at": item.get("timestamp") or FIXTURE_FX_EFFECTIVE_AT,
                "reliability": item.get("reliability"),
                "hotel_meta": {
                    "property_type": item.get("property_type", "business"),
                    "star_category": item.get("stars"),
                    "description": item.get("description"),
                    "coordinate_source": item.get("coordinate_source", "supplier_reported"),
                    "coordinate_precision": item.get("coordinate_precision", "neighborhood"),
                },
                "rate_plan_meta": {
                    "external_rate_plan_id": item.get("rate_code") or item.get("gds_offer_key"),
                    "minimum_stay": item.get("min_stay", 1),
                    "maximum_stay": item.get("max_stay", 30),
                    "cancellation_policy": cpol,
                    "payment_policy": ppol,
                },
                "price_components": components,
                "dated_quotes": dated_quotes,
            }
            records.append(RawRecord("hotel", idx, deepcopy(item), adapted))
        return records


class KaleidoExperienceAdapter:
    """Adapter #5 — Kaleido Experiences: experience-native nested catalog with departures[],
    explicit inclusions/exclusions/optional_addons, and per-person vs per-group pricing."""

    adapter_name = "kaleido_exp"
    adapter_version = "2.0"

    def extract(self, payload: dict) -> list[RawRecord]:
        records: list[RawRecord] = []
        supplier_name = payload.get("supplier_name") or "Kaleido Experiences"
        supplier_code = payload.get("supplier_code") or "SUP-KALEIDO"
        for idx, exp in enumerate(payload.get("catalog_experiences") or []):
            if not isinstance(exp, dict):
                records.append(RawRecord("experience", idx, exp, exp))
                continue
            dest = exp.get("destination_name") or "Bali"
            tz = exp.get("timezone") or "UTC"
            win = exp.get("window") if isinstance(exp.get("window"), dict) else {}
            cpol = parse_cancellation_policy(exp.get("cancellation_terms"), timezone=tz)
            ppol = parse_payment_policy(exp.get("payment_terms", "Prepay"))

            inclusions_set = set(exp.get("inclusions_list") or [])
            exclusions_set = set(exp.get("exclusions_list") or [])
            inclusions_detail = []
            for inc_type in ("admission", "hotel_pickup", "return_transfer", "guide", "lunch", "dinner", "equipment", "photography", "priority_access"):
                if inc_type in inclusions_set:
                    inclusions_detail.append({"inclusion_type": inc_type, "status": "included", "details": None, "extra_cost_minor": None})
                elif inc_type in exclusions_set:
                    inclusions_detail.append({"inclusion_type": inc_type, "status": "excluded", "details": None, "extra_cost_minor": None})
            for addon in exp.get("optional_addons") or []:
                inclusions_detail.append({
                    "inclusion_type": addon.get("type", "photography"),
                    "status": "optional_paid",
                    "details": addon.get("label"),
                    "extra_cost_minor": addon.get("price_inr"),
                })

            has_transfers = ("hotel_pickup" in inclusions_set) or ("return_transfer" in inclusions_set)
            if "hotel_pickup" not in inclusions_set and "hotel_pickup" not in exclusions_set and exp.get("transfers_unknown"):
                has_transfers = None
            has_guide = "guide" in inclusions_set
            if "guide" not in inclusions_set and "guide" not in exclusions_set and exp.get("guide_unknown"):
                has_guide = None
            meal = "Lunch" if "lunch" in inclusions_set else "Dinner" if "dinner" in inclusions_set else None

            dated_quotes: list[dict] = []
            for dep in exp.get("departures") or []:
                b, t, f = dep.get("base"), dep.get("tax", 0), dep.get("fee", 0)
                tot = (b + t + f) if all(is_whole(v) for v in (b, t, f)) else None
                dated_quotes.append({
                    "departure_id": dep.get("dep_id"),
                    "applicable_date": dep.get("date"),
                    "pricing_unit": exp.get("pricing_model", "per_person"),
                    "base_amount": b,
                    "child_amount": dep.get("child_price"),
                    "mandatory_taxes": t,
                    "mandatory_fees": f,
                    "discount_amount": 0,
                    "total_payable_amount": tot,
                    "group_pricing": exp.get("group_tiers") or {},
                    "currency": "INR",
                    "available_spots": dep.get("left", 0),
                    "availability_status": dep.get("status", "available"),
                    "local_start_minute": dep.get("start", win.get("open", 540)),
                    "local_end_minute": dep.get("end", win.get("close", 960)),
                    "capacity": dep.get("cap", 16),
                    "booking_cutoff_minutes": dep.get("cutoff_min", 120),
                    "quoted_at": exp.get("verified_at") or FIXTURE_FX_EFFECTIVE_AT,
                    "expires_at": dep.get("expires_at"),
                    "timezone": tz,
                })
            rep = _representative_quote(dated_quotes, date_key="applicable_date")
            components = []
            if rep and is_whole(rep.get("base_amount")):
                components.append({"component_type": "base_price", "amount_minor": rep["base_amount"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "Experience ticket/tour base"})
                if rep.get("mandatory_taxes", 0) > 0:
                    components.append({"component_type": "tax", "amount_minor": rep["mandatory_taxes"], "currency": "INR", "payment_timing": "included", "obligation": "mandatory", "description": "Taxes"})
                if rep.get("mandatory_fees", 0) > 0:
                    components.append({"component_type": "booking_fee", "amount_minor": rep["mandatory_fees"], "currency": "INR", "payment_timing": "payable_separately", "obligation": "mandatory", "description": "Platform / equipment mandatory fee"})

            adapted = {
                "id": exp.get("offer_id"),
                "supplier": supplier_name,
                "supplier_code": supplier_code,
                "supplier_product_id": exp.get("product_ref"),
                "destination": dest,
                "city": dest,
                "name": exp.get("variant_title"),
                "description": exp.get("description"),
                "attraction": exp.get("attraction_name"),
                "included_attractions": list(exp.get("covered_sites") or [exp.get("attraction_name")]),
                "lat": exp.get("lat"),
                "lng": exp.get("lng"),
                "duration_minutes": exp.get("duration_mins"),
                "start_minute": win.get("open"),
                "end_minute": win.get("close"),
                "transfers": has_transfers,
                "meal": meal,
                "guide": has_guide,
                "guide_languages": _first(exp, "guide_languages", "languages", "language_options"),
                "access": exp.get("access_tier"),
                "equipment": list(exp.get("equipment") or []),
                "interests": list(exp.get("interests") or []),
                "quality": exp.get("quality"),
                "base_price": rep["base_amount"] if rep else None,
                "taxes": rep["mandatory_taxes"] if rep else None,
                "mandatory_fees": rep["mandatory_fees"] if rep else None,
                "fee_basis": "per_booking" if exp.get("pricing_model") == "per_group" else "per_person",
                "currency": "INR",
                "cancellation": exp.get("cancellation_terms"),
                "refundable": cpol["refundable_status"] == "refundable" if cpol["refundable_status"] != "unknown" else None,
                "payment": exp.get("payment_terms", "Prepay"),
                "available": any(q["availability_status"] in ("available", "limited") and q["available_spots"] > 0 for q in dated_quotes),
                "verified_at": exp.get("verified_at") or FIXTURE_FX_EFFECTIVE_AT,
                "reliability": exp.get("reliability"),
                "day_hint": exp.get("day_hint", 0),
                "variant_meta": {
                    "experience_category": exp.get("category", "cultural_tour"),
                    "variant_name": exp.get("variant_title"),
                    "guide_type": exp.get("guide_mode", "group_guide" if has_guide else "self_guided"),
                    "activity_type": exp.get("activity_type", "group_excursion"),
                    "pickup_conditions": exp.get("pickup_policy"),
                    "group_size_min": exp.get("group_size_min", 1),
                    "group_size_max": exp.get("group_size_max", 20),
                    "minimum_age": exp.get("minimum_age", 0),
                    "physical_intensity": exp.get("physical_intensity", "moderate"),
                    "indoor_outdoor_type": exp.get("indoor_outdoor_type", "outdoor"),
                    "weather_sensitivity": exp.get("weather_sensitivity", "moderate"),
                    "activity_requirements": exp.get("activity_requirements") or {},
                    "cancellation_policy": cpol,
                    "payment_policy": ppol,
                    "inclusions_detail": inclusions_detail,
                    "pricing_unit": exp.get("pricing_model", "per_person"),
                    "group_pricing": exp.get("group_tiers") or {},
                },
                "price_components": components,
                "dated_quotes": dated_quotes,
            }
            records.append(RawRecord("experience", idx, deepcopy(exp), adapted))
        return records


class NomadDirectAdapter:
    """Adapter #6 — Nomad Local Direct: boutique direct stays & local private/guided experiences,
    clean full addresses, pay-at-property terms, rich accessibility & physical metadata."""

    adapter_name = "nomad_direct"
    adapter_version = "2.0"

    def extract(self, payload: dict) -> list[RawRecord]:
        records: list[RawRecord] = []
        supplier_name = payload.get("supplier_name") or "Nomad Local Direct"
        supplier_code = payload.get("supplier_code") or "SUP-NOMAD"
        for idx, stay in enumerate(payload.get("direct_stays") or []):
            if not isinstance(stay, dict):
                records.append(RawRecord("hotel", idx, stay, stay))
                continue
            dest = stay.get("destination") or "Bali"
            tz = stay.get("timezone") or "UTC"
            cpol = parse_cancellation_policy(stay.get("cancellation"), timezone=tz)
            ppol = parse_payment_policy(stay.get("payment", "Pay at property"))
            dated_quotes = []
            for q in stay.get("dates") or []:
                b, t, f = q.get("base_inr"), q.get("tax_inr", 0), q.get("fee_inr", 0)
                tot = (b + t + f) if all(is_whole(v) for v in (b, t, f)) else None
                dated_quotes.append({
                    "stay_date": q.get("date"),
                    "guest_occupancy": stay.get("room", {}).get("occupancy", 2),
                    "pricing_unit": "per_room_night",
                    "base_amount": b,
                    "mandatory_taxes": t,
                    "mandatory_fees": f,
                    "discount_amount": 0,
                    "total_payable_amount": tot,
                    "currency": "INR",
                    "available_inventory": q.get("rooms_left", 0),
                    "availability_status": q.get("status", "available"),
                    "restrictions": {"min_stay": stay.get("min_stay", 1)},
                    "quoted_at": stay.get("verified_at") or FIXTURE_FX_EFFECTIVE_AT,
                    "expires_at": q.get("expires_at"),
                    "source_type": "synthetic",
                })
            rep = _representative_quote(dated_quotes)
            adapted = {
                "id": stay.get("id"),
                "supplier": supplier_name,
                "supplier_code": supplier_code,
                "supplier_property_id": stay.get("direct_property_id"),
                "destination": dest,
                "city": dest,
                "name": stay.get("name"),
                "aliases": list(stay.get("aliases") or []),
                "address": stay.get("address"),
                "neighborhood": stay.get("neighborhood"),
                "lat": stay.get("lat"),
                "lng": stay.get("lng"),
                "quality": stay.get("quality"),
                "amenities": list(stay.get("amenities") or []),
                "room": deepcopy(stay.get("room") or {}),
                "base_price": rep["base_amount"] if rep else stay.get("base_price"),
                "taxes": rep["mandatory_taxes"] if rep else stay.get("taxes"),
                "mandatory_fees": rep["mandatory_fees"] if rep else stay.get("mandatory_fees", 0),
                "tax_inclusive": False,
                "fee_basis": "per_room_night",
                "currency": "INR",
                "meal": stay.get("meal"),
                "cancellation": stay.get("cancellation"),
                "refundable": cpol["refundable_status"] == "refundable" if cpol["refundable_status"] != "unknown" else None,
                "payment": stay.get("payment", "Pay at property"),
                "available": any(q["availability_status"] in ("available", "limited") and q["available_inventory"] > 0 for q in dated_quotes) if dated_quotes else stay.get("available", True),
                "verified_at": stay.get("verified_at") or FIXTURE_FX_EFFECTIVE_AT,
                "reliability": stay.get("reliability"),
                "hotel_meta": {
                    "property_type": stay.get("property_type", "boutique"),
                    "star_category": stay.get("stars"),
                    "description": stay.get("description"),
                    "check_in_time": stay.get("check_in_time", "14:00"),
                    "check_out_time": stay.get("check_out_time", "12:00"),
                    "unavailable_amenities": list(stay.get("unavailable_amenities") or []),
                    "media_url": stay.get("media_url"),
                    "coordinate_source": "synthetic",
                    "coordinate_precision": "rooftop",
                },
                "rate_plan_meta": {
                    "external_rate_plan_id": stay.get("rate_plan_code") or stay.get("id"),
                    "minimum_stay": stay.get("min_stay", 1),
                    "maximum_stay": stay.get("max_stay", 30),
                    "cancellation_policy": cpol,
                    "payment_policy": ppol,
                },
                "dated_quotes": dated_quotes,
            }
            records.append(RawRecord("hotel", idx, deepcopy(stay), adapted))

        for idx, exp in enumerate(payload.get("direct_experiences") or []):
            if not isinstance(exp, dict):
                records.append(RawRecord("experience", idx, exp, exp))
                continue
            dest = exp.get("destination") or "Bali"
            tz = exp.get("timezone") or "UTC"
            cpol = parse_cancellation_policy(exp.get("cancellation"), timezone=tz)
            ppol = parse_payment_policy(exp.get("payment", "Pay at property"))
            dated_quotes = []
            for q in exp.get("dates") or []:
                b, t, f = q.get("base_inr"), q.get("tax_inr", 0), q.get("fee_inr", 0)
                tot = (b + t + f) if all(is_whole(v) for v in (b, t, f)) else None
                dated_quotes.append({
                    "applicable_date": q.get("date"),
                    "pricing_unit": exp.get("pricing_unit", "per_person"),
                    "base_amount": b,
                    "child_amount": q.get("child_inr"),
                    "mandatory_taxes": t,
                    "mandatory_fees": f,
                    "discount_amount": 0,
                    "total_payable_amount": tot,
                    "currency": "INR",
                    "available_spots": q.get("spots_left", 0),
                    "availability_status": q.get("status", "available"),
                    "local_start_minute": q.get("start_minute", exp.get("start_minute", 540)),
                    "local_end_minute": q.get("end_minute", exp.get("end_minute", 960)),
                    "capacity": q.get("capacity", 10),
                    "quoted_at": exp.get("verified_at") or FIXTURE_FX_EFFECTIVE_AT,
                    "expires_at": q.get("expires_at"),
                    "timezone": tz,
                })
            rep = _representative_quote(dated_quotes, date_key="applicable_date")
            adapted = {
                "id": exp.get("id"),
                "supplier": supplier_name,
                "supplier_code": supplier_code,
                "supplier_product_id": exp.get("direct_product_id"),
                "destination": dest,
                "city": dest,
                "name": exp.get("name"),
                "description": exp.get("description"),
                "attraction": exp.get("attraction"),
                "included_attractions": list(exp.get("included_attractions") or [exp.get("attraction")]),
                "lat": exp.get("lat"),
                "lng": exp.get("lng"),
                "duration_minutes": exp.get("duration_minutes"),
                "start_minute": exp.get("start_minute"),
                "end_minute": exp.get("end_minute"),
                "transfers": exp.get("transfers"),
                "meal": exp.get("meal"),
                "guide": exp.get("guide"),
                "guide_languages": _first(exp, "guide_languages", "languages", "language_options"),
                "access": exp.get("access"),
                "equipment": list(exp.get("equipment") or []),
                "interests": list(exp.get("interests") or []),
                "quality": exp.get("quality"),
                "base_price": rep["base_amount"] if rep else exp.get("base_price"),
                "taxes": rep["mandatory_taxes"] if rep else exp.get("taxes", 0),
                "mandatory_fees": rep["mandatory_fees"] if rep else exp.get("mandatory_fees", 0),
                "currency": "INR",
                "cancellation": exp.get("cancellation"),
                "refundable": cpol["refundable_status"] == "refundable" if cpol["refundable_status"] != "unknown" else None,
                "payment": exp.get("payment", "Pay at property"),
                "available": any(q["availability_status"] in ("available", "limited") and q["available_spots"] > 0 for q in dated_quotes) if dated_quotes else exp.get("available", True),
                "verified_at": exp.get("verified_at") or FIXTURE_FX_EFFECTIVE_AT,
                "reliability": exp.get("reliability"),
                "day_hint": exp.get("day_hint", 0),
                "variant_meta": {
                    "experience_category": exp.get("category", "private_guided"),
                    "variant_name": exp.get("variant_name") or exp.get("name"),
                    "guide_type": exp.get("guide_type", "private_guide" if exp.get("guide") else "self_guided"),
                    "activity_type": exp.get("activity_type", "private_guided"),
                    "physical_intensity": exp.get("physical_intensity", "low"),
                    "indoor_outdoor_type": exp.get("indoor_outdoor_type", "mixed"),
                    "weather_sensitivity": exp.get("weather_sensitivity", "low"),
                    "activity_requirements": exp.get("activity_requirements") or {},
                    "cancellation_policy": cpol,
                    "payment_policy": ppol,
                    "inclusions_detail": exp.get("inclusions_detail") or [],
                },
                "dated_quotes": dated_quotes,
            }
            records.append(RawRecord("experience", idx, deepcopy(exp), adapted))
        return records


# ------------------------------------------------------------------ TBO Staging & Bulk CSV Adapters (Track 1 / Upgrade 1)

# Declarative field mapping so adapting to Pankaj's exact TBO staging Swagger/Postman
# payload requires updating ONLY this mapping dict (zero downstream pipeline changes).
TBO_FIELD_MAP: dict[str, tuple[str, ...]] = {
    "hotel_rows": ("HotelResult", "HotelResults", "Hotels", "hotels"),
    "sightseeing_rows": ("SightseeingResult", "SightseeingResults", "Activities", "experiences", "sightseeing"),
    "hotel_code": ("HotelCode", "TBOHotelCode", "hotel_code", "supplier_property_id", "property_id"),
    "hotel_name": ("HotelName", "PropertyName", "name", "hotel_name"),
    "hotel_address": ("Address", "HotelAddress", "address", "street_address"),
    "city": ("CityName", "City", "destination", "city"),
    "country": ("CountryName", "CountryCode", "country"),
    "map_coords": ("Map", "Coordinates", "GeoCode"),
    "lat": ("Latitude", "Lat", "lat"),
    "lng": ("Longitude", "Lng", "Lon", "lng", "lon"),
    "supplier": ("SupplierName", "Supplier", "Provider", "supplier", "vendor"),
    "star_rating": ("HotelRating", "StarRating", "Stars", "quality", "rating"),
    "rooms": ("Rooms", "RoomDetails", "rooms"),
    "room_code": ("BookingCode", "RoomCode", "RoomTypeCode", "id", "offer_id"),
    "room_name": ("Name", "RoomTypeName", "RoomName", "name", "room_name"),
    "room_inclusion": ("MealType", "BoardType", "Inclusion", "meal"),
    "room_refundable": ("IsRefundable", "Refundable", "refundable"),
    "total_fare": ("TotalFare", "PublishedPrice", "OfferedPrice", "total_price", "base_price"),
    "total_tax": ("TotalTax", "Tax", "taxes"),
    "currency": ("Currency", "CurrencyCode", "currency"),
    "check_in": ("CheckIn", "CheckInDate", "check_in"),
    "check_out": ("CheckOut", "CheckOutDate", "check_out"),
    "tour_id": ("ResultIndex", "TourId", "ActivityCode", "id", "offer_id"),
    "tour_code": ("TourCode", "ProductCode", "supplier_product_id", "activity_code"),
    "tour_name": ("TourName", "ActivityName", "Title", "name"),
    "tour_desc": ("TourDescription", "Description", "description"),
    "tour_attraction": ("AttractionName", "Landmark", "attraction"),
    "tour_duration": ("DurationMinutes", "Duration", "duration_minutes"),
}


def _tbo_get(mapping: dict, key: str, default=None):
    for candidate in TBO_FIELD_MAP.get(key, (key,)):
        if candidate in mapping and mapping[candidate] is not None:
            return mapping[candidate]
    return default


def _parse_lat_lng(source: dict) -> tuple[float | None, float | None]:
    raw_lat = _tbo_get(source, "lat")
    raw_lng = _tbo_get(source, "lng")
    if raw_lat is None and raw_lng is None:
        raw_map = _tbo_get(source, "map_coords")
        if isinstance(raw_map, str) and ("|" in raw_map or "," in raw_map):
            sep = "|" if "|" in raw_map else ","
            parts = [p.strip() for p in raw_map.split(sep, 1)]
            if len(parts) == 2:
                raw_lat, raw_lng = parts[0], parts[1]
        elif isinstance(raw_map, dict):
            raw_lat = raw_map.get("lat") if "lat" in raw_map else raw_map.get("latitude")
            raw_lng = raw_map.get("lng") if "lng" in raw_map else (raw_map.get("lon") if "lon" in raw_map else raw_map.get("longitude"))
    lat_val: float | None = None
    lng_val: float | None = None
    try:
        if raw_lat is not None and str(raw_lat).strip() != "":
            lat_val = float(raw_lat)
        if raw_lng is not None and str(raw_lng).strip() != "":
            lng_val = float(raw_lng)
    except (TypeError, ValueError):
        # Return raw bad values so strict quarantine catches INVALID_COORDINATES cleanly!
        return raw_lat, raw_lng
    return lat_val, lng_val


def _parse_money_int(raw) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return raw  # Let strict validator quarantine booleans cleanly!
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        return int(round(raw))
    if isinstance(raw, str):
        cleaned = raw.strip().replace(",", "")
        try:
            return int(round(float(cleaned)))
        except ValueError:
            return raw  # Preserve malformed string so strict quarantine records INVALID_PRICE_TYPE!
    return raw


def _parse_star_quality(raw) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    text = str(raw).strip().lower()
    word_map = {"one": 1.0, "two": 2.0, "three": 3.0, "four": 4.0, "five": 5.0, "onestar": 1.0, "twostar": 2.0, "threestar": 3.0, "fourstar": 4.0, "fivestar": 5.0}
    if text in word_map:
        return word_map[text]
    for word, val in word_map.items():
        if text.startswith(word):
            return val
    try:
        return float(text)
    except ValueError:
        return None


def _parse_money_float(raw) -> float | None | object:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        cleaned = raw.strip().replace(",", "")
        try:
            return float(cleaned)
        except ValueError:
            return raw
    return raw


def _fx_convert_decimal_to_inr(amount_val: float, currency: str) -> tuple[int | None, dict | None]:
    """Convert fractional currency units (e.g. $488.84 USD or 40 AED) to exact integer INR before rounding."""
    code = (currency or "INR").strip().upper()
    if code == "INR":
        return int(round(amount_val)), None
    micros, prov = fx.get_rate_micros(code)
    if micros is None:
        return None, None
    # Convert to integer minor cents first so arithmetic stays exact (cents * rate_micros / 100_000_000).
    cents = int(round(amount_val * 100))
    inr_val = (cents * micros + 50_000_000) // 100_000_000
    fx_meta = {
        "source_currency": code,
        "target_currency": "INR",
        "rate_micros": micros,
        "effective_at": prov["effective_at"],
        "source": prov["source"],
    }
    return inr_val, fx_meta


def _format_tbo_cancel_policies(policies: object, refundable: bool | None) -> str | None:
    if isinstance(policies, str) and policies.strip():
        return clean_text(policies)
    if not isinstance(policies, list) or not policies:
        return None
    parts: list[str] = []
    for item in policies[:3]:
        if not isinstance(item, dict):
            continue
        from_dt = clean_text(str(item.get("FromDate") or ""))[:10]
        ctype = clean_text(str(item.get("ChargeType") or ""))
        charge = item.get("CancellationCharge")
        if charge in (0, 0.0, "0"):
            if from_dt:
                parts.append(f"No fee from {from_dt}")
        elif charge is not None:
            unit = "%" if "percent" in ctype.lower() else f" {ctype}".strip()
            parts.append(f"{charge}{unit} penalty from {from_dt}" if from_dt else f"{charge}{unit} penalty")
    if parts:
        return "; ".join(parts)
    if refundable is True:
        return "Free cancellation"
    if refundable is False:
        return "Non-refundable"
    return None


def _extract_tbo_mandatory_supplements_inr(supplements: object, *, nights: int = 1) -> int:
    """Parse & deduplicate TBO `Supplements` (e.g. AtProperty AED City Tax), converting exact INR per night."""
    if not isinstance(supplements, list) or not supplements:
        return 0
    seen_keys: set[tuple] = set()
    total_fee_inr = 0
    for group in supplements:
        items = group if isinstance(group, list) else [group]
        for item in items:
            if not isinstance(item, dict):
                continue
            sup_type = str(item.get("Type") or "").strip().lower()
            desc = str(item.get("Description") or "").strip().lower()
            if sup_type != "atproperty" and "mandatory" not in desc and "tax" not in desc:
                continue
            price_val = _parse_money_float(item.get("Price"))
            if not isinstance(price_val, (int, float)) or isinstance(price_val, bool) or price_val <= 0:
                continue
            ccy = clean_text(str(item.get("Currency") or "INR")).upper() or "INR"
            # Deduplicate identical Index+Type+Price+Currency (TBO often emits both 'mandatory_tax' and 'City Tax' for Index 1!)
            dedup_key = (item.get("Index"), sup_type, round(float(price_val), 2), ccy)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            fee_inr, _ = _fx_convert_decimal_to_inr(float(price_val), ccy)
            if isinstance(fee_inr, int) and fee_inr > 0:
                total_fee_inr += fee_inr
    if nights > 1 and total_fee_inr > 0:
        return int(round(total_fee_inr / nights))
    return total_fee_inr


_TBO_QUOTE_SOURCES = frozenset({"live", "sample_fixture", "synthetic"})
_MAX_QUOTED_NIGHTS = 30


def _tbo_stay_window(*rows: dict) -> tuple[str, str, int] | None:
    """`(check_in, check_out, nights)` from the first row (room, hotel, then payload) carrying a valid stay window."""
    from datetime import date as _date

    for row in rows:
        if not isinstance(row, dict):
            continue
        ci_raw, co_raw = _tbo_get(row, "check_in"), _tbo_get(row, "check_out")
        if ci_raw is None or co_raw is None:
            continue
        try:
            ci, co = _date.fromisoformat(str(ci_raw)[:10]), _date.fromisoformat(str(co_raw)[:10])
        except ValueError:
            return None
        nights = (co - ci).days
        return (ci.isoformat(), co.isoformat(), nights) if 1 <= nights <= _MAX_QUOTED_NIGHTS else None
    return None


def _allocate_whole(total: int, weights: list[float]) -> list[int]:
    """Split a whole-number total across nights in proportion to `weights`; parts always sum to `total`."""
    n = len(weights)
    weight_sum = sum(weights)
    if weight_sum <= 0:
        weights, weight_sum = [1.0] * n, float(n)
    raw = [total * w / weight_sum for w in weights]
    parts = [int(x) for x in raw]
    for i in sorted(range(n), key=lambda i: (raw[i] - parts[i], -i), reverse=True)[: total - sum(parts)]:
        parts[i] += 1
    return parts


def _tbo_dated_quotes(
    room_row: dict,
    window: tuple[str, str, int],
    *,
    currency: str,
    total_f: object,
    tax_f: object,
    fee_f: object,
    supplement_fee_inr_per_night: int,
    occupancy: int | None,
    rooms: int,
    quoted_at: str | None,
    source_type: str,
) -> list[dict]:
    """Per-night INR quotes for exactly the searched stay, split by TBO `DayRates` and reconciled to the stay total."""
    from datetime import date as _date, timedelta as _td

    check_in, check_out, nights = window
    stay_dates = [(_date.fromisoformat(check_in) + _td(days=i)).isoformat() for i in range(nights)]
    day_rates = room_row.get("DayRates")
    weights = [1.0] * nights
    if isinstance(day_rates, list) and day_rates and isinstance(day_rates[0], list) and len(day_rates[0]) == nights:
        parsed = [_parse_money_float(d.get("BasePrice")) if isinstance(d, dict) else None for d in day_rates[0]]
        if all(isinstance(v, float) and v >= 0 for v in parsed):
            weights = parsed

    def to_inr(val: object) -> int | None:
        if val is None:
            return 0
        if not isinstance(val, float) or val < 0:
            return None
        return _fx_convert_decimal_to_inr(val, currency)[0]

    stay_total, stay_tax, stay_fee = to_inr(total_f), to_inr(tax_f), to_inr(fee_f)
    priced = total_f is not None and None not in (stay_total, stay_tax, stay_fee)
    if priced:
        stay_base = max(0, stay_total - stay_tax - stay_fee)
        bases, taxes, fees = (_allocate_whole(v, weights) for v in (stay_base, stay_tax, stay_fee))
    restrictions = {"min_stay": nights, "max_stay": nights, "check_in": check_in, "check_out": check_out, "rooms": rooms}
    quotes = []
    for i, stay_date in enumerate(stay_dates):
        if priced:
            fee_i = fees[i] + supplement_fee_inr_per_night
            amounts = {
                "base_amount": bases[i],
                "mandatory_taxes": taxes[i],
                "mandatory_fees": fee_i,
                "total_payable_amount": bases[i] + taxes[i] + fee_i,
                "currency": "INR",
            }
        else:
            amounts = {"base_amount": None, "mandatory_taxes": None, "mandatory_fees": None,
                       "total_payable_amount": None, "currency": currency if len(currency) == 3 else "INR"}
        quotes.append({
            "stay_date": stay_date,
            "checkout_date": check_out,
            "guest_occupancy": occupancy or 2,
            "pricing_unit": "per_room_night",
            "discount_amount": 0,
            **amounts,
            "available_inventory": rooms,
            "availability_status": "available",
            "restrictions": restrictions,
            "quoted_at": quoted_at,
            "expires_at": None,
            "source_type": source_type,
        })
    return quotes


class TboStagingAdapter:
    """Adapter for TBO Staging Multi-Supplier Hotel & Sightseeing JSON payloads (Upgrade 1 / #26)."""

    adapter_name = "tbo_staging"
    adapter_version = "1.1"

    def extract(self, payload: dict) -> list[RawRecord]:
        if not isinstance(payload, dict):
            return [RawRecord("unknown", 0, payload, payload)]
        records: list[RawRecord] = []

        # Build optional static hotel metadata lookup when paired with /TBOHotelCodeList
        static_lookup: dict[str, dict] = {}
        raw_static_map = payload.get("static_hotels_by_code")
        if isinstance(raw_static_map, dict):
            for k, v in raw_static_map.items():
                if isinstance(v, dict):
                    static_lookup[str(k)] = v
        for list_key in ("StaticHotels", "Hotels"):
            if list_key == "Hotels" and "HotelResult" not in payload:
                continue
            s_list = payload.get(list_key)
            if isinstance(s_list, list):
                for item in s_list:
                    if isinstance(item, dict) and item.get("HotelCode"):
                        static_lookup[str(item["HotelCode"])] = item

        requested_adults = payload.get("requested_adults")
        if not (is_whole(requested_adults) and int(requested_adults) > 0):
            requested_adults = None
        else:
            requested_adults = int(requested_adults)
        requested_rooms = payload.get("requested_rooms")
        requested_rooms = int(requested_rooms) if is_whole(requested_rooms) and int(requested_rooms) > 0 else 1
        # Search results are snapshots of one supplier search: 'live' when PRISM fetched them, else sample data.
        quote_source = payload.get("quote_source") if payload.get("quote_source") in _TBO_QUOTE_SOURCES else "sample_fixture"
        recorded_at = clean_text(str(payload["RecordedAt"])) if payload.get("RecordedAt") else None
        # A quarantined room must be independently replayable without copying the full
        # response into every raw row. Keep exactly the root defaults this adapter reads.
        context = {
            key: payload[key] for key in (
                *TBO_FIELD_MAP["check_in"], *TBO_FIELD_MAP["check_out"],
                "requested_adults", "requested_rooms", "RecordedAt", "quote_source",
                "supplier", "destination", "Currency",
            ) if key in payload
        }

        # 1. TBO Hotel Search / Static rows
        hotel_rows = _tbo_get(payload, "hotel_rows") or []
        idx_counter = 0
        for h in hotel_rows:
            if not isinstance(h, dict):
                records.append(RawRecord("hotel", idx_counter, h, h))
                idx_counter += 1
                continue
            hotel_code = clean_text(str(_tbo_get(h, "hotel_code") or ""))
            static_h = static_lookup.get(hotel_code) if hotel_code else None
            merged_h = {**static_h, **h} if isinstance(static_h, dict) else h

            hotel_name = clean_text(str(_tbo_get(merged_h, "hotel_name") or ""))
            address = clean_text(str(_tbo_get(merged_h, "hotel_address") or ""))
            city = clean_text(str(_tbo_get(merged_h, "city") or payload.get("destination") or "")) or "Dubai"
            country = clean_text(str(_tbo_get(merged_h, "country") or ""))
            lat, lng = _parse_lat_lng(merged_h)
            quality = _parse_star_quality(_tbo_get(merged_h, "star_rating"))
            default_supplier = clean_text(str(_tbo_get(merged_h, "supplier") or payload.get("supplier") or "TBO Staging")) or "TBO Staging"
            default_currency = clean_text(str(_tbo_get(merged_h, "currency") or payload.get("Currency") or "INR")) or "INR"
            rooms = _tbo_get(merged_h, "rooms")
            raw_hotel = merged_h
            if not isinstance(rooms, list) or not rooms:
                # Flat hotel row (one room inline or static-only hotel directory row)
                rooms = [merged_h]
            else:
                raw_hotel = {k: v for k, v in merged_h.items() if k not in TBO_FIELD_MAP["rooms"]}

            for r_idx, room_row in enumerate(rooms):
                if not isinstance(room_row, dict):
                    records.append(RawRecord("hotel", idx_counter, room_row, room_row))
                    idx_counter += 1
                    continue
                raw_name_val = _tbo_get(room_row, "room_name")
                if isinstance(raw_name_val, list):
                    raw_room_name = clean_text(" ".join(str(x) for x in raw_name_val if x))
                else:
                    raw_room_name = clean_text(str(raw_name_val or ""))
                supplier = clean_text(str(_tbo_get(room_row, "supplier") or default_supplier)) or default_supplier
                currency = clean_text(str(_tbo_get(room_row, "currency") or default_currency)) or default_currency
                raw_meal = clean_text(str(_tbo_get(room_row, "room_inclusion") or ""))
                raw_perks_str = clean_text(str(room_row.get("Inclusion") or ""))
                raw_ref = _tbo_get(room_row, "room_refundable")
                raw_cancel_str = clean_text(str(room_row.get("CancelPolicy") or room_row.get("cancellation") or ""))
                if not raw_cancel_str and room_row.get("CancelPolicies"):
                    raw_cancel_str = _format_tbo_cancel_policies(
                        room_row.get("CancelPolicies"),
                        raw_ref if isinstance(raw_ref, bool) else None,
                    ) or ""
                parsed_room = parse_room_descriptor(
                    raw_room_name,
                    category=clean_text(str(room_row.get("RoomCategory") or room_row.get("category") or "")),
                    bed=clean_text(str(room_row.get("BedType") or room_row.get("bed") or "")),
                    meal=raw_meal,
                    cancellation=raw_cancel_str,
                    view=clean_text(str(room_row.get("ViewType") or room_row.get("view_type") or "")),
                    smoking=clean_text(str(room_row.get("SmokingPreference") or room_row.get("smoking_policy") or "")),
                )

                # The searched stay window (CheckIn/CheckOut) is authoritative for the night count; otherwise detect
                # multi-night stays from TBO `DayRates` so PRISM stores accurate per-night INR rates.
                stay_window = _tbo_stay_window(room_row, merged_h, payload)
                day_rates = room_row.get("DayRates")
                nights = 1
                if stay_window is not None:
                    nights = stay_window[2]
                elif isinstance(day_rates, list) and day_rates and isinstance(day_rates[0], list) and len(day_rates[0]) > 1:
                    nights = len(day_rates[0])

                # Extract pricing with exact fractional FX conversion before integer rounding (zero cent loss!)
                raw_total_f = _parse_money_float(_tbo_get(room_row, "total_fare"))
                raw_tax_f = _parse_money_float(_tbo_get(room_row, "total_tax"))
                raw_fee_f = _parse_money_float(
                    room_row.get("MandatoryFees") if "MandatoryFees" in room_row else room_row.get("mandatory_fees", 0)
                )
                supp_fee_inr = _extract_tbo_mandatory_supplements_inr(room_row.get("Supplements"), nights=nights)

                if (
                    isinstance(raw_total_f, float)
                    and (raw_tax_f is None or isinstance(raw_tax_f, float))
                    and isinstance(raw_fee_f, float)
                    and raw_total_f >= 0
                ):
                    tax_f = float(raw_tax_f) if isinstance(raw_tax_f, float) else 0.0
                    per_night_total_f = raw_total_f / nights
                    per_night_tax_f = tax_f / nights
                    per_night_fee_f = raw_fee_f / nights
                    if currency != "INR" and _fx_supported(currency):
                        fare_plus_tax_inr, fx_meta = _fx_convert_decimal_to_inr(per_night_total_f, currency)
                        tax_inr, _ = _fx_convert_decimal_to_inr(per_night_tax_f, currency)
                        fee_inr_base, _ = _fx_convert_decimal_to_inr(per_night_fee_f, currency)
                        fee_inr = (fee_inr_base or 0) + supp_fee_inr
                        base_inr = max(0, (fare_plus_tax_inr or 0) - (tax_inr or 0) - (fee_inr_base or 0))
                        tot_inr = base_inr + (tax_inr or 0) + fee_inr
                        out_currency = "INR"
                    else:
                        raw_total_i = int(round(per_night_total_f))
                        tax_inr = int(round(per_night_tax_f))
                        fee_inr = int(round(per_night_fee_f)) + supp_fee_inr
                        base_inr = (
                            raw_total_i - tax_inr - int(round(per_night_fee_f))
                            if raw_total_i >= (tax_inr + int(round(per_night_fee_f)))
                            else raw_total_i
                        )
                        tot_inr = base_inr + tax_inr + fee_inr
                        fx_meta = None
                        out_currency = currency
                else:
                    # Keep raw invalid numbers/strings or None so strict validator quarantines bad prices!
                    base_inr = int(round(raw_total_f)) if isinstance(raw_total_f, float) else raw_total_f
                    tax_inr = (int(round(raw_tax_f)) if isinstance(raw_tax_f, float) else raw_tax_f) if raw_tax_f is not None else 0
                    fee_inr = int(round(raw_fee_f)) if isinstance(raw_fee_f, float) else raw_fee_f
                    tot_inr = base_inr
                    fx_meta = None
                    out_currency = currency

                if isinstance(raw_ref, bool):
                    refundable = raw_ref
                elif parsed_room["refundable_hint"] is not None:
                    refundable = parsed_room["refundable_hint"]
                else:
                    refundable = None

                raw_occ = room_row.get("MaxOccupancy") or room_row.get("Occupancy") or room_row.get("occupancy")
                occ = (
                    int(raw_occ)
                    if is_whole(raw_occ) and int(raw_occ) > 0
                    else (parsed_room["inferred_occupancy"] or requested_adults)
                )
                offer_id = clean_text(str(_tbo_get(room_row, "room_code") or ""))
                if not offer_id and hotel_code:
                    offer_id = f"tbo-{hotel_code}-r{r_idx}"
                if offer_id and len(offer_id) > 96:
                    from app.lib.catalog_identity import canonical_hash as _ch
                    offer_id = f"tbo-{hotel_code or 'h'}-{_ch({'bc': offer_id})[:16]}"

                room_dict: dict = {"name": raw_room_name or "Room"}
                if parsed_room["category"]:
                    room_dict["category"] = parsed_room["category"]
                if parsed_room["bed"]:
                    room_dict["bed"] = parsed_room["bed"]
                if occ is not None:
                    room_dict["occupancy"] = occ
                if parsed_room["view"]:
                    room_dict["view_type"] = parsed_room["view"]
                if parsed_room["smoking"]:
                    room_dict["smoking_policy"] = parsed_room["smoking"]
                if is_whole(room_row.get("SizeSqm") or room_row.get("size_sqm")):
                    room_dict["size_sqm"] = int(room_row.get("SizeSqm") or room_row.get("size_sqm"))
                if raw_perks_str and raw_perks_str.lower() != raw_meal.lower():
                    room_dict["amenities"] = [p.strip() for p in raw_perks_str.split(",") if p.strip()][:8]

                hotel_facilities = merged_h.get("HotelFacilities") or merged_h.get("Facilities") or merged_h.get("amenities") or []
                adapted: dict = {
                    "id": offer_id,
                    "supplier": supplier,
                    "supplier_property_id": hotel_code,
                    "destination": city,
                    "city": city,
                    "country": country,
                    "name": hotel_name,
                    "address": address,
                    "lat": lat,
                    "lng": lng,
                    "quality": quality,
                    "available": room_row.get("Available", room_row.get("available", True)),
                    "currency": out_currency,
                    "base_price": base_inr,
                    "taxes": tax_inr,
                    "mandatory_fees": fee_inr,
                    "total_price": tot_inr,
                    "refundable": refundable,
                    "cancellation": raw_cancel_str or ("Free cancellation" if refundable is True else "Non-refundable" if refundable is False else None),
                    "meal": parsed_room["board_meal"] or raw_meal,
                    "payment": clean_text(str(room_row.get("PaymentMode") or room_row.get("payment") or "")),
                    "room": room_dict,
                    "amenities": list(hotel_facilities) if isinstance(hotel_facilities, list) else [],
                    # When the supplier said it checked this rate; unknown stays None (never a placeholder date).
                    "verified_at": clean_text(str(merged_h.get("VerifiedAt"))) if merged_h.get("VerifiedAt") else recorded_at,
                    "gds_room_parse": parsed_room,
                }
                if fx_meta:
                    adapted["fx_metadata"] = fx_meta
                if nights > 1:
                    adapted["stay_nights_quoted"] = nights
                if stay_window is not None:
                    # Bind the rate to exactly the searched nights: PRISM prices it only for that stay.
                    adapted["dated_quotes"] = _tbo_dated_quotes(
                        room_row,
                        stay_window,
                        currency=currency,
                        total_f=raw_total_f,
                        tax_f=raw_tax_f,
                        fee_f=raw_fee_f,
                        supplement_fee_inr_per_night=supp_fee_inr,
                        occupancy=requested_adults or occ,
                        rooms=requested_rooms,
                        quoted_at=adapted["verified_at"],
                        source_type=quote_source,
                    )
                    adapted["rate_plan_meta"] = {
                        "external_rate_plan_id": offer_id,
                        "minimum_stay": stay_window[2],
                        "maximum_stay": stay_window[2],
                    }
                raw = {"hotel": raw_hotel, "room": room_row}
                if context:
                    raw["search_context"] = context
                if not _tbo_get(room_row, "room_code") and offer_id:
                    raw["fallback_offer_id"] = offer_id
                records.append(RawRecord("hotel", idx_counter, raw, adapted))
                idx_counter += 1

        # 2. TBO Sightseeing Search rows (parsed through negation-aware sightseeing_parser!)
        exp_rows = _tbo_get(payload, "sightseeing_rows") or []
        for e_idx, exp in enumerate(exp_rows):
            if not isinstance(exp, dict):
                records.append(RawRecord("experience", e_idx, exp, exp))
                continue
            tour_name = clean_text(str(_tbo_get(exp, "tour_name") or ""))
            tour_desc = clean_text(str(_tbo_get(exp, "tour_desc") or ""))
            raw_attr = clean_text(str(_tbo_get(exp, "tour_attraction") or ""))
            inclusions = exp.get("Inclusions") or exp.get("inclusions") or []
            exclusions = exp.get("Exclusions") or exp.get("exclusions") or []
            parsed = parse_sightseeing_text(
                tour_name,
                description=tour_desc,
                attraction=raw_attr,
                inclusions=inclusions,
                exclusions=exclusions,
            )
            city = clean_text(str(_tbo_get(exp, "city") or payload.get("destination") or "")) or "Dubai"
            supplier = clean_text(str(_tbo_get(exp, "supplier") or payload.get("supplier") or "TBO Sightseeing")) or "TBO Sightseeing"
            lat, lng = _parse_lat_lng(exp)

            price_block = exp.get("Price") if isinstance(exp.get("Price"), dict) else exp
            currency = clean_text(str(_tbo_get(price_block, "currency") or _tbo_get(exp, "currency") or "INR")) or "INR"
            raw_total = _parse_money_int(_tbo_get(price_block, "total_fare"))
            raw_tax = _parse_money_int(_tbo_get(price_block, "total_tax"))
            if raw_tax is None:
                raw_tax = 0
            if isinstance(raw_total, int) and isinstance(raw_tax, int) and raw_total >= 0:
                if currency != "INR" and _fx_supported(currency):
                    tot_inr, fx_meta = _fx_convert_money(raw_total, currency)
                    tax_inr, _ = _fx_convert_money(raw_tax, currency)
                    base_inr = max(0, (tot_inr or 0) - (tax_inr or 0))
                    out_currency = "INR"
                else:
                    tot_inr, tax_inr = raw_total, raw_tax
                    base_inr = max(0, raw_total - raw_tax)
                    fx_meta = None
                    out_currency = currency
            else:
                base_inr, tax_inr, tot_inr, fx_meta, out_currency = raw_total, raw_tax, raw_total, None, currency

            raw_dur = _tbo_get(exp, "tour_duration")
            duration_min = int(raw_dur) if is_whole(raw_dur) and int(raw_dur) > 0 else 150
            canonical_attr_display = raw_attr or (parsed.canonical_attraction.title() if parsed.canonical_attraction else tour_name)
            included_attrs = [canonical_attr_display] if canonical_attr_display else []
            for combo in parsed.combo_attractions:
                included_attrs.append(combo.replace("_", " ").title())

            transfers_val = exp.get("transfers") if "transfers" in exp else parsed.transfers_bool
            guide_val = exp.get("guide") if "guide" in exp else parsed.guide_bool
            meal_val = exp.get("meal") if "meal" in exp else (", ".join(parsed.meals) if parsed.meals else None)
            access_val = exp.get("access") if "access" in exp else (parsed.access_tier.replace("_", " ") if parsed.access_tier else None)

            oid = clean_text(str(_tbo_get(exp, "tour_id") or ""))
            pid = clean_text(str(_tbo_get(exp, "tour_code") or oid or ""))
            adapted_exp: dict = {
                "id": oid,
                "supplier": supplier,
                "supplier_product_id": pid,
                "destination": city,
                "city": city,
                "name": tour_name,
                "description": tour_desc,
                "attraction": canonical_attr_display,
                "included_attractions": included_attrs,
                "lat": lat,
                "lng": lng,
                "duration_minutes": duration_min,
                "start_minute": int(exp.get("start_minute") or (960 if parsed.time_slot_tier == "prime_sunset" else 540)),
                "end_minute": int(exp.get("end_minute") or (1200 if parsed.time_slot_tier == "prime_sunset" else 1080)),
                "transfers": transfers_val,
                "transfers_status": (
                    "included" if parsed.transfer_status in ("included_private", "included_shared", "included_one_way")
                    else parsed.transfer_status
                ),
                "meal": meal_val,
                "guide": guide_val,
                "guide_languages": _first(exp, "GuideLanguages", "guide_languages", "Languages", "languages", "language_options"),
                "access": access_val,
                "equipment": list(exp.get("equipment") or []),
                "group_mode": exp.get("group_mode") or parsed.group_mode,
                "interests": list(exp.get("interests") or ["culture", "architecture"]),
                "quality": _parse_star_quality(_tbo_get(exp, "star_rating")) or 4.5,
                "available": exp.get("Available", exp.get("available", True)),
                "currency": out_currency,
                "base_price": base_inr,
                "taxes": tax_inr,
                "mandatory_fees": 0,
                "total_price": tot_inr,
                "refundable": exp.get("IsRefundable") if isinstance(exp.get("IsRefundable"), bool) else exp.get("refundable"),
                "cancellation": clean_text(str(exp.get("CancelPolicy") or exp.get("cancellation") or "")),
                "payment": clean_text(str(exp.get("PaymentMode") or exp.get("payment") or "Prepaid")),
                "verified_at": clean_text(str(exp.get("VerifiedAt") or payload.get("RecordedAt"))) if (exp.get("VerifiedAt") or payload.get("RecordedAt")) else None,
                "parsed_sightseeing": parsed.to_dict(),
            }
            if fx_meta:
                adapted_exp["fx_metadata"] = fx_meta
            records.append(RawRecord("experience", e_idx, deepcopy(exp), adapted_exp))
        return records


class CsvStaticHotelAdapter:
    """Adapter for flat Kaggle hotel CSVs & TBO static hotel directory dumps (Upgrade 1 / #01)."""

    adapter_name = "csv_static_hotel"
    adapter_version = "1.0"

    def extract(self, payload: dict) -> list[RawRecord]:
        if not isinstance(payload, dict):
            return [RawRecord("unknown", 0, payload, payload)]
        rows = payload.get("rows") or payload.get("hotels") or []
        default_supplier = clean_text(str(payload.get("supplier") or "Static Directory CSV")) or "Static Directory CSV"
        default_dest = clean_text(str(payload.get("destination") or ""))
        records: list[RawRecord] = []

        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                records.append(RawRecord("hotel", idx, row, row))
                continue
            hotel_code = clean_text(str(
                row.get("HotelCode") or row.get("hotel_code") or row.get("hotel_id")
                or row.get("supplier_property_id") or row.get("id") or ""
            ))
            supplier = clean_text(str(
                row.get("SupplierName") or row.get("supplier_name")
                or row.get("Supplier") or row.get("supplier") or row.get("vendor") or default_supplier
            )) or default_supplier
            name = clean_text(str(row.get("HotelName") or row.get("hotel_name") or row.get("property_name") or row.get("name") or ""))
            address = clean_text(str(row.get("Address") or row.get("address") or row.get("street_address") or ""))
            city = clean_text(str(row.get("CityName") or row.get("city") or row.get("destination") or default_dest or "")) or "Unknown"
            country = clean_text(str(row.get("CountryName") or row.get("CountryCode") or row.get("country") or ""))
            lat, lng = _parse_lat_lng(row)
            raw_room = clean_text(str(row.get("RoomName") or row.get("room_type") or row.get("room_name") or ""))
            parsed_room = parse_room_descriptor(
                raw_room,
                category=clean_text(str(row.get("RoomCategory") or row.get("room_category") or "")),
                bed=clean_text(str(row.get("BedType") or row.get("bed") or "")),
                meal=clean_text(str(row.get("MealType") or row.get("meal") or "")),
            )

            raw_price = _parse_money_int(row.get("TotalFare") or row.get("total_price") or row.get("price") or row.get("base_price"))
            raw_tax = _parse_money_int(row.get("TotalTax") or row.get("taxes"))
            currency = clean_text(str(row.get("Currency") or row.get("currency") or "INR")) or "INR"
            if raw_price is None:
                base_p, tax_p, fee_p, tot_p = None, None, None, None
            elif isinstance(raw_price, int) and raw_price >= 0:
                tax_p = raw_tax if isinstance(raw_tax, int) and raw_tax >= 0 else 0
                fee_p = 0
                base_p = max(0, raw_price - tax_p)
                tot_p = raw_price
            else:
                base_p, tax_p, fee_p, tot_p = raw_price, raw_tax, 0, raw_price

            offer_id = clean_text(str(
                row.get("BookingCode") or row.get("booking_code")
                or row.get("offer_id") or row.get("id") or ""
            ))
            if not offer_id and hotel_code:
                sup_slug = "".join(ch for ch in supplier.lower() if ch.isalnum())[:12] or "csv"
                offer_id = f"csv-{sup_slug}-{hotel_code}-{idx}"

            room_dict: dict = {"name": raw_room or "Standard Room"}
            if parsed_room["category"]:
                room_dict["category"] = parsed_room["category"]
            if parsed_room["bed"]:
                room_dict["bed"] = parsed_room["bed"]
            if parsed_room["view"]:
                room_dict["view_type"] = parsed_room["view"]
            if parsed_room["smoking"]:
                room_dict["smoking_policy"] = parsed_room["smoking"]
            raw_occ = row.get("occupancy") or row.get("MaxOccupancy")
            if is_whole(raw_occ) and int(raw_occ) > 0:
                room_dict["occupancy"] = int(raw_occ)
            elif parsed_room["inferred_occupancy"] is not None:
                room_dict["occupancy"] = parsed_room["inferred_occupancy"]

            amenities_raw = row.get("Facilities") or row.get("amenities") or ""
            if isinstance(amenities_raw, str):
                amenities = [a.strip() for a in amenities_raw.replace("|", ",").split(",") if a.strip()]
            elif isinstance(amenities_raw, list):
                amenities = [str(a).strip() for a in amenities_raw if str(a).strip()]
            else:
                amenities = []

            adapted = {
                "id": offer_id,
                "supplier": supplier,
                "supplier_property_id": hotel_code,
                "destination": city,
                "city": city,
                "country": country,
                "name": name,
                "address": address,
                "lat": lat,
                "lng": lng,
                "quality": _parse_star_quality(row.get("HotelRating") or row.get("stars") or row.get("rating") or row.get("quality")),
                "available": True if tot_p is not None else None,
                "currency": currency,
                "base_price": base_p,
                "taxes": tax_p,
                "mandatory_fees": fee_p,
                "total_price": tot_p,
                "refundable": parsed_room["refundable_hint"],
                "meal": parsed_room["board_meal"],
                "room": room_dict,
                "amenities": amenities,
                "verified_at": clean_text(str(row["verified_at"])) if row.get("verified_at") else None,
            }
            records.append(RawRecord("hotel", idx, deepcopy(row), adapted))
        return records


ADAPTERS: dict[str, SupplierAdapter] = {
    "canonical": CanonicalFixtureAdapter(),
    "heterogeneous": HeterogeneousFeedAdapter(),
    "atlas_nested": AtlasNestedAdapter(),
    "bazaar_flat": BazaarFlatAdapter(),
    "meridian_text": MeridianTextAdapter(),
    "horizon_gds": HorizonGdsAdapter(),
    "kaleido_exp": KaleidoExperienceAdapter(),
    "nomad_direct": NomadDirectAdapter(),
    "tbo_staging": TboStagingAdapter(),
    "csv_static_hotel": CsvStaticHotelAdapter(),
}


def get_adapter(name: str) -> SupplierAdapter:
    adapter = ADAPTERS.get(name)
    if adapter is None:
        raise ValueError(f"Unknown supplier adapter '{name}'.")
    return adapter
