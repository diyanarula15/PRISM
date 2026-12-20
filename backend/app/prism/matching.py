"""Conservative, explainable supplier matching for properties, rooms, and experiences (Features #02, #03, #04, #17).

All text folding, address/bed/room normalization, coordinate validation, blocking keys, and
Haversine math are imported from app.prism.normalize so ingestion, matching, persistence,
operator review, and planning never diverge.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import combinations
import os
import re

from app.prism.normalize import (
    coordinates as _coordinates,
    distinctive_name_tokens as _distinctive_tokens,
    distance_km as _distance_km,
    haversine_km as _haversine_km,
    expand_hotel_abbrevs as _expand_hotel,
    experience_coverage as _coverage,
    extract_bed_from_room as _extract_bed,
    fold_text as _text,
    geo_cell_key as _geo_cell_key,
    geo_cell as _geo_cell,
    geo_neighbor_keys as _geo_neighbor_keys,
    is_finite_number,
    normalize_address as _address_text,
    normalize_amenities as _norm_amenities,
    normalize_bed as _bed,
    normalize_inclusion_value as _inclusion,
    normalize_names as _names,
    normalize_room_category as _room_category,
    numbered_street as _numbered_street,
    offer_destination as _offer_destination,
    parse_room_descriptor as _parse_room,
    text_similarity as _text_sim,
)
from app.prism.sightseeing_parser import parse_sightseeing_offer as _parse_sightseeing

ALGORITHM_VERSION = "prism-match-v3"

_LANDMARK_SUFFIX_RE = re.compile(r"\b(?:near|by|next to|opposite|beside|at)\b.*$")

EXPERIENCE_CLASS_LABELS = {
    "equivalent": "Exact equivalent variant",
    "different_inclusions": "Same core experience, different variant",
    "related": "Related experience",
    "different": "Different experience",
    "insufficient_evidence": "Uncertain equivalence (incomplete details)",
}


@lru_cache(maxsize=65536)
def _strip_landmark_phrase(name: str) -> str:
    """Remove trailing 'near <landmark>' / 'by <landmark>' suffix for secondary comparison only."""
    expanded = _expand_hotel(name)
    cleaned = _LANDMARK_SUFFIX_RE.sub("", expanded).strip()
    return cleaned if len(cleaned.split()) >= 2 else expanded


@lru_cache(maxsize=65536)
def _word_ratio(word_a: str, word_b: str) -> float:
    return SequenceMatcher(None, word_a, word_b).ratio()


def _similar_names(first: str, second: str) -> bool:
    """Allow reordered words, common hotel abbreviations, or one likely spelling variation.

    Different short words or property numbers distinguish separate hotels even at the same address.
    """
    fa, fb = _expand_hotel(first), _expand_hotel(second)
    if not fa or not fb:
        return False
    a, b = fa.split(), fb.split()
    if sorted(a) == sorted(b):
        return True
    # Landmark-stripped equality (e.g., "Ubud Teak Boutique near Monkey Forest" vs "Ubud Teak Boutique")
    sa, sb = _strip_landmark_phrase(first), _strip_landmark_phrase(second)
    if sa and sb and sorted(sa.split()) == sorted(sb.split()) and len(sa.split()) >= 2:
        return True
    only_a, only_b = set(a) - set(b), set(b) - set(a)
    if len(a) != len(b) or len(only_a) != 1 or len(only_b) != 1 or len(set(a) & set(b)) < 2:
        return False
    word_a, word_b = sorted(only_a | only_b)
    return (
        word_a.isalpha() and word_b.isalpha()
        and _word_ratio(word_a, word_b) >= 0.85
    )


def _property_category(offer: dict) -> str:
    meta = offer.get("hotel_meta") if isinstance(offer.get("hotel_meta"), dict) else {}
    return _text(offer.get("property_type") or meta.get("property_type"))


def _country(offer: dict) -> str:
    meta = offer.get("hotel_meta") if isinstance(offer.get("hotel_meta"), dict) else {}
    return _text(offer.get("country_code") or offer.get("country") or meta.get("country_code"))


def _neighborhood(offer: dict) -> str:
    meta = offer.get("hotel_meta") if isinstance(offer.get("hotel_meta"), dict) else {}
    return _text(offer.get("neighborhood") or meta.get("neighborhood"))


@dataclass(frozen=True, slots=True)
class _HotelFeatures:
    """Precomputed immutable property identity features so batch clustering avoids repeated text/geo parsing."""
    offer_id: str
    names: frozenset[str]
    expanded: frozenset[str]
    expanded_tuple: tuple[str, ...]
    stripped_tuple: tuple[str, ...]
    token_entries: tuple[tuple[int, frozenset[str]], ...]
    sorted_tokens: frozenset[tuple[str, ...]]
    stripped_sorted_tokens: frozenset[tuple[str, ...]]
    primary: str
    supplier: str
    prop_id: object
    city: str
    country: str
    neighborhood: str
    category: str
    street: tuple[str, str] | None
    address: str
    coords: tuple[float, float] | None
    identity_sig: tuple


def _extract_hotel_features(offer: dict) -> _HotelFeatures:
    names = frozenset(_names(offer))
    expanded_list = sorted({_expand_hotel(n) for n in names if n})
    expanded = frozenset(expanded_list)
    stripped_list = sorted({_strip_landmark_phrase(n) for n in names if n})
    sorted_toks = []
    tok_entries = []
    for fa in expanded_list:
        if not fa:
            continue
        parts = fa.split()
        sorted_toks.append(tuple(sorted(parts)))
        tok_entries.append((len(parts), frozenset(parts)))
    stripped_sorted = [
        tuple(sorted(parts))
        for sa in stripped_list
        if sa and len(parts := sa.split()) >= 2
    ]
    primary = _expand_hotel(offer.get("name") or "")
    supplier = _text(offer.get("supplier"))
    prop_id = offer.get("supplier_property_id")
    city = _text(offer.get("city") or offer.get("destination"))
    country = _country(offer)
    neighborhood = _neighborhood(offer)
    category = _property_category(offer)
    raw_addr = offer.get("address")
    street = _numbered_street(raw_addr)
    address = _address_text(raw_addr)
    coords = _coordinates(offer)
    identity_sig = (
        supplier, prop_id, primary, expanded, city, country,
        neighborhood, category, street, address, coords,
    )
    return _HotelFeatures(
        offer_id=offer.get("id") or "",
        names=names,
        expanded=expanded,
        expanded_tuple=tuple(expanded_list),
        stripped_tuple=tuple(stripped_list),
        token_entries=tuple(tok_entries),
        sorted_tokens=frozenset(sorted_toks),
        stripped_sorted_tokens=frozenset(stripped_sorted),
        primary=primary,
        supplier=supplier,
        prop_id=prop_id,
        city=city,
        country=country,
        neighborhood=neighborhood,
        category=category,
        street=street,
        address=address,
        coords=coords,
        identity_sig=identity_sig,
    )


def _similar_features(fa: _HotelFeatures, fb: _HotelFeatures) -> bool:
    if not fa.expanded_tuple or not fb.expanded_tuple:
        return False
    if fa.sorted_tokens & fb.sorted_tokens:
        return True
    if fa.stripped_sorted_tokens & fb.stripped_sorted_tokens:
        return True
    for len_a, set_a in fa.token_entries:
        for len_b, set_b in fb.token_entries:
            if len_a != len_b:
                continue
            only_a = set_a - set_b
            if len(only_a) != 1:
                continue
            only_b = set_b - set_a
            if len(only_b) != 1 or len(set_a & set_b) < 2:
                continue
            w1 = next(iter(only_a))
            w2 = next(iter(only_b))
            word_a, word_b = (w1, w2) if w1 <= w2 else (w2, w1)
            if word_a.isalpha() and word_b.isalpha() and _word_ratio(word_a, word_b) >= 0.85:
                return True
    return False


def _best_name_similarity(fa: _HotelFeatures, fb: _HotelFeatures) -> float:
    best = 0.0
    for na in fa.expanded_tuple:
        for nb in fb.expanded_tuple:
            sim = _text_sim(na, nb)
            if sim > best:
                best = sim
                if best >= 1.0:
                    return 1.0
    for sa in fa.stripped_tuple:
        for sb in fb.stripped_tuple:
            sim = _text_sim(sa, sb)
            if sim > best:
                best = sim
                if best >= 1.0:
                    return 1.0
    return best


# ------------------------------------------------------------------ Feature #02: Hotel Entity Resolution

def _compare_hotel_features(fa: _HotelFeatures, fb: _HotelFeatures) -> dict:
    """Fast exact property identity comparator operating on precomputed `_HotelFeatures`.

    Computes string similarity lazily ONLY when hard conflict checks, same-supplier IDs,
    and exact name+location rules have not already determined the outcome.
    """
    direct_name_match = bool(fa.primary and fa.primary == fb.primary)
    alias_name_match = bool((fa.names & fb.names) or (fa.expanded & fb.expanded)) and not direct_name_match
    matching_name = direct_name_match or alias_name_match

    same_supplier = bool(fa.supplier and fa.supplier == fb.supplier)
    same_address = bool(fa.street and fa.street == fb.street and fa.address == fb.address)
    same_street_number = bool(fa.street and fa.street == fb.street)
    distance = (
        _haversine_km(fa.coords, fb.coords)
        if (fa.coords is not None and fb.coords is not None)
        else None
    )
    close = distance is not None and distance <= 0.15
    near = distance is not None and distance <= 0.25

    evidence: list[str] = []
    reason_codes: list[str] = []
    matching_attrs: list[str] = []
    conflicting_attrs: list[str] = []
    missing_attrs: list[str] = []
    hard_rules: list[str] = []

    if fa.city and fb.city and fa.city == fb.city:
        matching_attrs.append("destination")
    if direct_name_match:
        evidence.append("Property names or supplier aliases match.")
        reason_codes.append("NAME_AGREEMENT")
        matching_attrs.append("name")
    elif alias_name_match:
        evidence.append("Property names or supplier aliases match.")
        reason_codes.append("ALIAS_AGREEMENT")
        matching_attrs.append("aliases")

    if close:
        evidence.append("Map pins are within 150 m.")
        reason_codes.append("GEO_PROXIMITY")
        matching_attrs.append("coordinates")
    elif near:
        evidence.append("Map pins are within 250 m.")
        reason_codes.append("GEO_PROXIMITY")
        matching_attrs.append("coordinates")

    if same_address:
        evidence.append("Numbered street addresses match.")
        reason_codes.append("ADDRESS_AGREEMENT")
        matching_attrs.append("address")
    elif same_street_number:
        evidence.append("Numbered street tokens match.")
        reason_codes.append("STREET_NUMBER_AGREEMENT")
        matching_attrs.append("street_number")

    if fa.neighborhood and fb.neighborhood and fa.neighborhood == fb.neighborhood:
        matching_attrs.append("neighborhood")

    if distance is None:
        missing_attrs.append("coordinates")
        reason_codes.append("MISSING_COORDINATES")
    if not fa.address or not fb.address:
        missing_attrs.append("address")
        reason_codes.append("MISSING_ADDRESS")

    # Hard contradiction checks — any conflict strictly blocks automatic merging.
    conflicts: list[str] = []
    if fa.country and fb.country and fa.country != fb.country:
        conflicts.append("The supplier listings belong to different countries.")
        reason_codes.append("COUNTRY_CONFLICT")
        conflicting_attrs.append("country")
        hard_rules.append("BLOCK_COUNTRY_CONFLICT")
    if fa.city and fb.city and fa.city != fb.city:
        conflicts.append("The supplier listings name different cities.")
        reason_codes.append("DESTINATION_CONFLICT")
        conflicting_attrs.append("destination")
        hard_rules.append("BLOCK_DESTINATION_CONFLICT")
    if same_supplier and fa.prop_id and fb.prop_id and fa.prop_id != fb.prop_id:
        conflicts.append("The supplier uses separate property IDs.")
        reason_codes.append("SAME_SUPPLIER_DIFFERENT_ID")
        conflicting_attrs.append("supplier_property_id")
        hard_rules.append("BLOCK_SUPPLIER_ID_CONFLICT")
    if distance is not None and distance > 0.5:
        conflicts.append(f"Map pins are {distance:.1f} km apart.")
        reason_codes.append("GEO_DISTANCE_CONFLICT")
        conflicting_attrs.append("coordinates")
        hard_rules.append("BLOCK_GEO_DISTANCE_GT_500M")
    if fa.street and fb.street and fa.street != fb.street:
        conflicts.append("Numbered street addresses differ.")
        reason_codes.append("STREET_NUMBER_CONFLICT")
        conflicting_attrs.append("address")
        hard_rules.append("BLOCK_STREET_NUMBER_CONFLICT")
    if fa.neighborhood and fb.neighborhood and fa.neighborhood != fb.neighborhood and not same_address and (distance is None or distance > 0.35):
        conflicts.append(f"Neighborhoods differ ({fa.neighborhood} vs {fb.neighborhood}).")
        reason_codes.append("NEIGHBORHOOD_CONFLICT")
        conflicting_attrs.append("neighborhood")
        hard_rules.append("BLOCK_NEIGHBORHOOD_CONFLICT")
    if fa.category and fb.category and fa.category != fb.category and {fa.category, fb.category} <= {"budget", "luxury", "resort", "apartment"} and not (same_address and close):
        conflicts.append(f"Property categories conflict ({fa.category} vs {fb.category}).")
        reason_codes.append("PROPERTY_CATEGORY_CONFLICT")
        conflicting_attrs.append("property_type")

    if conflicts:
        return {
            "merge": False,
            "classification": "distinct",
            "confidence": 0.0,
            "evidence": evidence + conflicts,
            "reason_codes": list(dict.fromkeys(reason_codes)),
            "matching_attributes": list(dict.fromkeys(matching_attrs)),
            "conflicting_attributes": list(dict.fromkeys(conflicting_attrs)),
            "missing_attributes": list(dict.fromkeys(missing_attrs)),
            "applied_hard_rules": hard_rules,
            "algorithm_version": ALGORITHM_VERSION,
        }

    if same_supplier and fa.prop_id and fa.prop_id == fb.prop_id:
        evidence.append("The offers share a supplier property ID.")
        reason_codes.append("SAME_SUPPLIER_PROPERTY_ID")
        matching_attrs.append("supplier_property_id")
        return {
            "merge": True,
            "classification": "confirmed_equivalent",
            "confidence": 1.0,
            "evidence": evidence,
            "reason_codes": list(dict.fromkeys(reason_codes)),
            "matching_attributes": list(dict.fromkeys(matching_attrs)),
            "conflicting_attributes": [],
            "missing_attributes": list(dict.fromkeys(missing_attrs)),
            "applied_hard_rules": ["ACCEPT_SAME_SUPPLIER_PROPERTY_ID"],
            "algorithm_version": ALGORITHM_VERSION,
        }

    if matching_name and (same_address or same_street_number or close):
        confidence = 0.99 if same_address and close else 0.94
        return {
            "merge": True,
            "classification": "confirmed_equivalent",
            "confidence": confidence,
            "evidence": evidence,
            "reason_codes": list(dict.fromkeys(reason_codes)),
            "matching_attributes": list(dict.fromkeys(matching_attrs)),
            "conflicting_attributes": [],
            "missing_attributes": list(dict.fromkeys(missing_attrs)),
            "applied_hard_rules": ["ACCEPT_NAME_AND_LOCATION_CORROBORATED"],
            "algorithm_version": ALGORITHM_VERSION,
        }

    similar = _similar_features(fa, fb)
    if (close or near) and (same_address or same_street_number) and similar:
        evidence.append("Near-identical property names are corroborated by the address and pins.")
        reason_codes.append("SIMILAR_NAME_MATCH")
        matching_attrs.append("name")
        return {
            "merge": True,
            "classification": "confirmed_equivalent",
            "confidence": 0.91 if close else 0.87,
            "evidence": evidence,
            "reason_codes": list(dict.fromkeys(reason_codes)),
            "matching_attributes": list(dict.fromkeys(matching_attrs)),
            "conflicting_attributes": [],
            "missing_attributes": list(dict.fromkeys(missing_attrs)),
            "applied_hard_rules": ["ACCEPT_SIMILAR_NAME_WITH_ADDRESS_AND_GEO"],
            "algorithm_version": ALGORITHM_VERSION,
        }

    # Lazy similarity: computed ONLY for the rare fallback rules below!
    best_name_sim: float | None = None

    # Landmark-augmented or slightly abbreviated name corroborated by BOTH exact street address and close pins
    if close and same_address:
        best_name_sim = _best_name_similarity(fa, fb)
        if best_name_sim >= 0.72:
            evidence.append("Property names align after abbreviation/landmark normalization and match on address and pins.")
            reason_codes.append("SIMILAR_NAME_MATCH")
            matching_attrs.append("name")
            return {
                "merge": True,
                "classification": "confirmed_equivalent",
                "confidence": 0.89,
                "evidence": evidence,
                "reason_codes": list(dict.fromkeys(reason_codes)),
                "matching_attributes": list(dict.fromkeys(matching_attrs)),
                "conflicting_attributes": [],
                "missing_attributes": list(dict.fromkeys(missing_attrs)),
                "applied_hard_rules": ["ACCEPT_NORMALIZED_NAME_WITH_EXACT_LOCATION"],
                "algorithm_version": ALGORITHM_VERSION,
            }

    # High-similarity name corroborated by BOTH identical numbered street (number + street name) and nearby pins (<=250m).
    # Resolves multi-supplier GDS variants ("JW Marriott Marquis Hotel Dubai" vs "JW MARRIOTT MARQUIS DUBAI",
    # "68 Sheikh Zayed Rd, Business Bay" vs "Sheikh Zayed Road No. 68, Dubai") while keeping lookalike traps separate.
    if (close or near) and same_street_number:
        if best_name_sim is None:
            best_name_sim = _best_name_similarity(fa, fb)
        if best_name_sim >= 0.78:
            evidence.append("High-similarity property names are corroborated by matching numbered street and nearby pins.")
            reason_codes.append("SIMILAR_NAME_MATCH")
            matching_attrs.append("name")
            return {
                "merge": True,
                "classification": "confirmed_equivalent",
                "confidence": 0.90 if close else 0.87,
                "evidence": evidence,
                "reason_codes": list(dict.fromkeys(reason_codes)),
                "matching_attributes": list(dict.fromkeys(matching_attrs)),
                "conflicting_attributes": [],
                "missing_attributes": list(dict.fromkeys(missing_attrs)),
                "applied_hard_rules": ["ACCEPT_SIMILAR_NAME_WITH_NUMBERED_STREET_AND_GEO"],
                "algorithm_version": ALGORITHM_VERSION,
            }

    # Possible rebrand: exact same street address + very close pins (<100m), but divergent names -> UNCERTAIN!
    if same_address and distance is not None and distance <= 0.10:
        if best_name_sim is None:
            best_name_sim = _best_name_similarity(fa, fb)
        if best_name_sim < 0.72:
            evidence.append("Exact street address and rooftop pins agree, but property names differ (possible rebrand).")
            reason_codes.append("REBRAND_OR_NAME_DIVERGENCE")
            return {
                "merge": False,
                "classification": "uncertain",
                "confidence": 0.0,
                "evidence": evidence,
                "reason_codes": list(dict.fromkeys(reason_codes)),
                "matching_attributes": list(dict.fromkeys(matching_attrs)),
                "conflicting_attributes": ["name"],
                "missing_attributes": list(dict.fromkeys(missing_attrs)),
                "applied_hard_rules": ["ESCALATE_POSSIBLE_REBRAND"],
                "algorithm_version": ALGORITHM_VERSION,
            }

    # Uncertain when names agree or are strongly similar, but location/address corroboration is missing or ambiguous.
    if distance is None or (0.15 < distance <= 0.5) or not fa.address or not fb.address:
        name_strong = matching_name or similar
        if not name_strong:
            if best_name_sim is None:
                best_name_sim = _best_name_similarity(fa, fb)
            name_strong = best_name_sim >= 0.78
        if name_strong:
            evidence.append("Property identity lacks corroborating name and location evidence.")
            reason_codes.append("INSUFFICIENT_EVIDENCE")
            return {
                "merge": False,
                "classification": "uncertain",
                "confidence": 0.0,
                "evidence": evidence,
                "reason_codes": list(dict.fromkeys(reason_codes)),
                "matching_attributes": list(dict.fromkeys(matching_attrs)),
                "conflicting_attributes": [],
                "missing_attributes": list(dict.fromkeys(missing_attrs)),
                "applied_hard_rules": ["ESCALATE_INSUFFICIENT_LOCATION_EVIDENCE"],
                "algorithm_version": ALGORITHM_VERSION,
            }

    evidence.append("Property identity lacks corroborating name and location evidence.")
    reason_codes.append("INSUFFICIENT_EVIDENCE")
    return {
        "merge": False,
        "classification": "distinct",
        "confidence": 0.0,
        "evidence": evidence,
        "reason_codes": list(dict.fromkeys(reason_codes)),
        "matching_attributes": list(dict.fromkeys(matching_attrs)),
        "conflicting_attributes": [],
        "missing_attributes": list(dict.fromkeys(missing_attrs)),
        "applied_hard_rules": ["REJECT_INSUFFICIENT_EVIDENCE"],
        "algorithm_version": ALGORITHM_VERSION,
    }


def compare_hotels(a: dict, b: dict) -> dict:
    """Compare property identity without comparing rooms, rates, or booking terms.

    Backward-compatible with PRISM_CONTRACT (`merge`, `confidence`, `evidence`) and enriched
    with typed reason codes, structured matching/conflicting/missing attributes, hard rules,
    and explicit `confirmed_equivalent` / `uncertain` / `distinct` classification.
    """
    return _compare_hotel_features(_extract_hotel_features(a), _extract_hotel_features(b))


def _hotel_field_comparisons(a: dict, b: dict) -> list[dict]:
    """Structured field-by-field comparison rows for the side-by-side Operator Review UI."""
    dist_km = _distance_km(a, b)
    dist_label = f"{round(dist_km * 1000)} m apart" if dist_km is not None else "Unknown (missing coordinates)"
    coords_a = _coordinates(a)
    coords_b = _coordinates(b)
    street_a, street_b = _numbered_street(a.get("address")), _numbered_street(b.get("address"))
    addr_state = (
        "unknown" if not a.get("address") or not b.get("address")
        else "conflict" if (street_a and street_b and street_a != street_b)
        else "match" if _address_text(a.get("address")) == _address_text(b.get("address"))
        else "different"
    )
    geo_state = (
        "unknown" if dist_km is None
        else "conflict" if dist_km > 0.5
        else "match" if dist_km <= 0.15
        else "different"
    )
    dest_a, dest_b = _offer_destination(a), _offer_destination(b)
    dest_state = "match" if _text(dest_a) == _text(dest_b) else "conflict"
    name_state = (
        "match" if (_names(a) & _names(b)) or ({_expand_hotel(n) for n in _names(a)} & {_expand_hotel(n) for n in _names(b)})
        else "different"
    )
    nb_a, nb_b = _neighborhood(a), _neighborhood(b)
    nb_state = "unknown" if not nb_a or not nb_b else ("match" if nb_a == nb_b else "conflict")
    sup_same = _text(a.get("supplier")) == _text(b.get("supplier"))
    sup_id_state = (
        "match" if sup_same and a.get("supplier_property_id") == b.get("supplier_property_id")
        else "conflict" if sup_same and a.get("supplier_property_id") != b.get("supplier_property_id")
        else "different"
    )
    return [
        {"field": "name", "label": "Property name", "left": a.get("name"), "right": b.get("name"), "state": name_state},
        {"field": "normalized_name", "label": "Normalized name", "left": _expand_hotel(a.get("name") or ""), "right": _expand_hotel(b.get("name") or ""), "state": name_state},
        {"field": "destination", "label": "Destination", "left": dest_a, "right": dest_b, "state": dest_state},
        {"field": "neighborhood", "label": "Neighborhood", "left": a.get("neighborhood") or None, "right": b.get("neighborhood") or None, "state": nb_state},
        {"field": "address", "label": "Street address", "left": a.get("address"), "right": b.get("address"), "state": addr_state},
        {
            "field": "coordinates",
            "label": f"Coordinates ({dist_label})",
            "left": f"{coords_a[0]:.5f}, {coords_a[1]:.5f}" if coords_a else None,
            "right": f"{coords_b[0]:.5f}, {coords_b[1]:.5f}" if coords_b else None,
            "state": geo_state,
        },
        {"field": "supplier_property_id", "label": "Supplier property ID", "left": f"{a.get('supplier')} · {a.get('supplier_property_id')}", "right": f"{b.get('supplier')} · {b.get('supplier_property_id')}", "state": sup_id_state},
        {"field": "aliases", "label": "Aliases", "left": ", ".join(a.get("aliases") or []) or None, "right": ", ".join(b.get("aliases") or []) or None, "state": "match" if (_names(a) & _names(b)) else "different"},
    ]


def evaluate_hotel_pair(a: dict, b: dict) -> dict:
    """Compute structured match evidence, typed reason codes, decision, and review-queue flag for a hotel pair."""
    result = compare_hotels(a, b)
    name_sim = max(
        (_text_sim(_expand_hotel(na), _expand_hotel(nb)) for na in _names(a) for nb in _names(b)),
        default=0.0,
    )
    addr_sim = _text_sim(_address_text(a.get("address")), _address_text(b.get("address")))
    dist_km = _distance_km(a, b)
    dist_m = round(dist_km * 1000.0, 1) if dist_km is not None else None
    r_a, r_b = a.get("room") or {}, b.get("room") or {}
    cat_a, cat_b = _room_category(r_a.get("category"), r_a.get("name")), _room_category(r_b.get("category"), r_b.get("name"))
    bed_a, bed_b = _extract_bed(r_a), _extract_bed(r_b)
    occ_a, occ_b = r_a.get("occupancy"), r_b.get("occupancy")
    room_cat_ok = int(bool(cat_a and cat_a == cat_b)) if (cat_a and cat_b) else None
    bed_ok = int(bool(bed_a and bed_a == bed_b)) if (bed_a and bed_b) else None
    occ_ok = int(occ_a == occ_b) if (type(occ_a) is int and type(occ_b) is int) else None

    conflicts = [
        line for line in result["evidence"]
        if any(tok in line.lower() for tok in ("differ", "apart", "separate property", "different cities", "different countries", "conflict"))
    ]
    needs_review = False
    review_reason = None
    if result["merge"]:
        classification = "merge"
        display_classification = "confirmed_equivalent"
        similarity_score = round(float(result["confidence"]), 4)
    elif result["classification"] == "uncertain":
        classification = "uncertain"
        display_classification = "uncertain"
        similarity_score = round(min(0.75, 0.5 * name_sim + 0.25 * addr_sim + (0.2 if dist_m is not None and dist_m <= 150 else 0.0)), 4)
        needs_review = True
        if "REBRAND_OR_NAME_DIVERGENCE" in result["reason_codes"]:
            review_reason = "Exact street address and close pins match, but property names differ (possible rebrand)."
        else:
            review_reason = (
                "High name similarity with missing/ambiguous coordinates or address corroboration."
                if not conflicts else f"High name similarity with conflicting signals: {'; '.join(conflicts)}"
            )
    elif name_sim >= 0.80 and conflicts:
        classification = "separate"
        display_classification = "distinct"
        similarity_score = round(min(0.45, 0.4 * name_sim), 4)
        needs_review = True
        review_reason = f"Similar property names blocked from auto-merge by conflict: {'; '.join(conflicts)}"
    else:
        classification = "separate"
        display_classification = "distinct"
        similarity_score = round(min(0.35, 0.3 * name_sim + 0.1 * addr_sim), 4)

    traveler_explanation = (
        "Confirmed same physical hotel across suppliers based on corroborated name and location."
        if classification == "merge"
        else "Uncertain hotel match held for operator verification before consolidation."
        if classification == "uncertain"
        else "Kept as separate hotels due to distinct identity or conflicting location evidence."
    )

    return {
        "classification": classification,
        "display_classification": display_classification,
        "confidence": float(result["confidence"]) if result["merge"] else similarity_score,
        "decision_score": similarity_score,
        "score_note": "Uncalibrated heuristic similarity score; not a calibrated probability of correctness.",
        "name_similarity": name_sim,
        "address_similarity": addr_sim,
        "geo_distance_m": dist_m,
        "room_category_compatible": room_cat_ok,
        "occupancy_compatible": occ_ok,
        "bed_compatible": bed_ok,
        "matching_attributes": result["matching_attributes"],
        "conflicting_attributes": result["conflicting_attributes"],
        "missing_attributes": result["missing_attributes"],
        "applied_hard_rules": result["applied_hard_rules"],
        "reason_codes": result["reason_codes"],
        "conflicting_evidence": conflicts,
        "evidence": result["evidence"],
        "traveler_explanation": traveler_explanation,
        "field_comparisons": _hotel_field_comparisons(a, b),
        "algorithm_version": ALGORITHM_VERSION,
        "needs_review": needs_review,
        "review_reason": review_reason,
    }


# ------------------------------------------------------------------ Feature #03: Room & Rate-Plan Equivalence

def evaluate_room_pair(a: dict, b: dict) -> dict:
    """Compare rooms within a hotel with explicit equivalent / uncertain / separate classification and evidence."""
    first = a.get("room") if isinstance(a.get("room"), dict) else {}
    second = b.get("room") if isinstance(b.get("room"), dict) else {}

    prop_a = a.get("canonical_id") or a.get("canonical_property_id")
    prop_b = b.get("canonical_id") or b.get("canonical_property_id")
    # Also guard if hotel names/addresses clearly contradict when canonical_id isn't attached yet.
    hotel_conflict = False
    if prop_a and prop_b and prop_a != prop_b:
        hotel_conflict = True
    elif a.get("name") and b.get("name") and a.get("supplier") and b.get("supplier"):
        if not prop_a and not prop_b and compare_hotels(a, b)["classification"] == "distinct":
            hotel_conflict = True

    parsed_a = _parse_room(
        first.get("name"),
        category=first.get("category"),
        bed=first.get("bed") if "bed" in first else None,
        view=first.get("view_type") or first.get("view"),
        smoking=first.get("smoking_policy") or first.get("smoking"),
    )
    parsed_b = _parse_room(
        second.get("name"),
        category=second.get("category"),
        bed=second.get("bed") if "bed" in second else None,
        view=second.get("view_type") or second.get("view"),
        smoking=second.get("smoking_policy") or second.get("smoking"),
    )
    cat_a = parsed_a["category"]
    cat_b = parsed_b["category"]
    bed_a = _extract_bed(first)
    bed_b = _extract_bed(second)
    occ_a, occ_b = first.get("occupancy"), second.get("occupancy")
    adults_a = first.get("max_adults") if type(first.get("max_adults")) is int else (occ_a if type(occ_a) is int else parsed_a["inferred_occupancy"])
    adults_b = second.get("max_adults") if type(second.get("max_adults")) is int else (occ_b if type(occ_b) is int else parsed_b["inferred_occupancy"])
    children_a = first.get("max_children") if type(first.get("max_children")) is int else None
    children_b = second.get("max_children") if type(second.get("max_children")) is int else None
    size_a, size_b = first.get("size_sqm"), second.get("size_sqm")
    view_a, view_b = parsed_a["view"], parsed_b["view"]
    smoke_a, smoke_b = parsed_a["smoking"], parsed_b["smoking"]
    am_a, am_b = set(_norm_amenities(first.get("amenities") or [])), set(_norm_amenities(second.get("amenities") or []))

    evidence: list[str] = []
    reason_codes: list[str] = []
    matching_attrs: list[str] = []
    conflicting_attrs: list[str] = []
    missing_attrs: list[str] = []
    conflicts: list[str] = []

    if hotel_conflict:
        conflicts.append("Rooms belong to different physical hotels.")
        reason_codes.append("CROSS_PROPERTY_CONFLICT")
        conflicting_attrs.append("property")

    if not cat_a or not cat_b:
        missing_attrs.append("room_category")
        reason_codes.append("MISSING_ROOM_CATEGORY")
    elif (cat_a == "run_of_house") != (cat_b == "run_of_house"):
        conflicts.append(f"Run-of-house allocation cannot merge with fixed category ({cat_a} vs {cat_b}).")
        reason_codes.extend(["ROOM_CATEGORY_CONFLICT", "ROH_TIER_INCOMPATIBLE"])
        conflicting_attrs.append("room_category")
    elif cat_a == cat_b:
        matching_attrs.append("room_category")
        reason_codes.append("ROOM_CATEGORY_AGREEMENT")
        evidence.append(f"Normalized room category matches ({cat_a}).")
    else:
        conflicts.append(f"Room categories differ ({cat_a} vs {cat_b}).")
        reason_codes.append("ROOM_CATEGORY_CONFLICT")
        conflicting_attrs.append("room_category")

    if not bed_a or not bed_b:
        missing_attrs.append("bed_configuration")
        reason_codes.append("MISSING_BED_CONFIGURATION")
    elif bed_a == bed_b:
        matching_attrs.append("bed_configuration")
        reason_codes.append("BED_CONFIGURATION_AGREEMENT")
        evidence.append(f"Bed configuration matches ({bed_a}).")
    else:
        conflicts.append(f"Bed configurations differ ({bed_a} vs {bed_b}).")
        reason_codes.append("BED_CONFIGURATION_CONFLICT")
        conflicting_attrs.append("bed_configuration")

    if adults_a is None or adults_b is None:
        missing_attrs.append("occupancy")
        reason_codes.append("MISSING_OCCUPANCY")
    elif adults_a == adults_b and (children_a is None or children_b is None or children_a == children_b):
        matching_attrs.append("occupancy")
        reason_codes.append("OCCUPANCY_AGREEMENT")
        evidence.append(f"Room occupancy matches ({adults_a} adults).")
    else:
        conflicts.append(f"Room occupancy differs ({adults_a} vs {adults_b}).")
        reason_codes.append("OCCUPANCY_CONFLICT")
        conflicting_attrs.append("occupancy")

    if is_finite_number(size_a) and size_a > 0 and is_finite_number(size_b) and size_b > 0:
        if max(size_a, size_b) > 1.2 * min(size_a, size_b):
            conflicts.append(f"Room sizes differ materially ({size_a} m² vs {size_b} m²).")
            reason_codes.append("ROOM_SIZE_CONFLICT")
            conflicting_attrs.append("size_sqm")
        else:
            matching_attrs.append("size_sqm")
            reason_codes.append("ROOM_SIZE_AGREEMENT")
    else:
        missing_attrs.append("size_sqm")

    if view_a and view_b:
        if view_a == view_b:
            matching_attrs.append("view_type")
            reason_codes.append("VIEW_AGREEMENT")
        else:
            conflicts.append(f"Room views differ ({view_a} vs {view_b}).")
            reason_codes.append("VIEW_CONFLICT")
            conflicting_attrs.append("view_type")

    if smoke_a and smoke_b:
        if smoke_a == smoke_b:
            matching_attrs.append("smoking_policy")
            reason_codes.append("SMOKING_AGREEMENT")
        else:
            conflicts.append(f"Smoking policies differ ({smoke_a} vs {smoke_b}).")
            reason_codes.append("SMOKING_CONFLICT")
            conflicting_attrs.append("smoking_policy")

    if am_a and am_b and (am_a & am_b):
        matching_attrs.append("room_amenities")

    field_comparisons = [
        {"field": "property", "label": "Hotel property", "left": a.get("name"), "right": b.get("name"), "state": "conflict" if hotel_conflict else "match"},
        {"field": "room_name", "label": "Room label", "left": first.get("name"), "right": second.get("name"), "state": "match" if _text(first.get("name")) == _text(second.get("name")) else "different"},
        {"field": "room_category", "label": "Normalized category", "left": cat_a or None, "right": cat_b or None, "state": "unknown" if not cat_a or not cat_b else ("match" if cat_a == cat_b else "conflict")},
        {"field": "bed", "label": "Bed configuration", "left": first.get("bed") or (bed_a or None), "right": second.get("bed") or (bed_b or None), "state": "unknown" if not bed_a or not bed_b else ("match" if bed_a == bed_b else "conflict")},
        {"field": "occupancy", "label": "Max occupancy", "left": adults_a, "right": adults_b, "state": "unknown" if adults_a is None or adults_b is None else ("match" if adults_a == adults_b else "conflict")},
        {"field": "size_sqm", "label": "Room size (m²)", "left": size_a, "right": size_b, "state": "unknown" if not (size_a and size_b) else ("conflict" if "size_sqm" in conflicting_attrs else "match")},
        {"field": "meal", "label": "Meal plan (commercial)", "left": a.get("meal"), "right": b.get("meal"), "state": "match" if _text(a.get("meal")) == _text(b.get("meal")) else "different"},
        {"field": "cancellation", "label": "Cancellation (commercial)", "left": a.get("cancellation"), "right": b.get("cancellation"), "state": "match" if _text(a.get("cancellation")) == _text(b.get("cancellation")) else "different"},
    ]

    needs_review = False
    review_reason = None
    if conflicts:
        classification = "separate"
        compatible = False
        score = 0.1
    elif not missing_attrs or (set(missing_attrs) <= {"size_sqm"} and cat_a and bed_a and adults_a is not None):
        classification = "equivalent"
        compatible = True
        score = 0.96 if "size_sqm" in matching_attrs else 0.92
    else:
        # Missing critical attribute (bed, occupancy, or category) with zero contradictions -> UNCERTAIN!
        classification = "uncertain"
        compatible = False
        score = 0.55
        reason_codes.append("INSUFFICIENT_EVIDENCE")
        evidence.append(f"Room equivalence is uncertain because {', '.join(missing_attrs)} is missing.")
        if not hotel_conflict and (cat_a == cat_b or _text_sim(first.get("name"), second.get("name")) >= 0.65):
            needs_review = True
            review_reason = f"Missing room attributes ({', '.join(missing_attrs)}) prevented automatic room grouping."

    commercial_diffs = []
    if _text(a.get("meal")) != _text(b.get("meal")):
        commercial_diffs.append("meal plan")
    if a.get("refundable") != b.get("refundable") or _text(a.get("cancellation")) != _text(b.get("cancellation")):
        commercial_diffs.append("cancellation policy")
    if _text(a.get("payment")) != _text(b.get("payment")):
        commercial_diffs.append("payment terms")

    if classification == "equivalent":
        if commercial_diffs:
            traveler_explanation = (
                f"Same hotel and compatible room type, but {' and '.join(commercial_diffs)} differ."
            )
        else:
            traveler_explanation = "Same hotel, compatible room type, and matching commercial terms."
    elif classification == "uncertain":
        traveler_explanation = (
            f"Same hotel, but room equivalence is unverified because {', '.join(missing_attrs)} is missing."
        )
    else:
        traveler_explanation = (
            "Different hotels; rooms are not comparable."
            if hotel_conflict
            else f"Different room types ({'; '.join(conflicts)})."
        )

    return {
        "classification": classification,
        "compatible": compatible,
        "confidence": score,
        "decision_score": score,
        "name_similarity": _text_sim(first.get("name"), second.get("name")),
        "room_category_compatible": 1 if "room_category" in matching_attrs else (0 if "room_category" in conflicting_attrs else None),
        "occupancy_compatible": 1 if "occupancy" in matching_attrs else (0 if "occupancy" in conflicting_attrs else None),
        "bed_compatible": 1 if "bed_configuration" in matching_attrs else (0 if "bed_configuration" in conflicting_attrs else None),
        "matching_attributes": matching_attrs,
        "conflicting_attributes": conflicting_attrs,
        "missing_attributes": missing_attrs,
        "commercial_differences": commercial_diffs,
        "reason_codes": list(dict.fromkeys(reason_codes)),
        "conflicting_evidence": conflicts,
        "evidence": evidence + conflicts,
        "traveler_explanation": traveler_explanation,
        "field_comparisons": field_comparisons,
        "algorithm_version": ALGORITHM_VERSION,
        "needs_review": needs_review,
        "review_reason": review_reason,
    }


@dataclass(frozen=True, slots=True)
class _RoomConstraints:
    """Known values and size extremes encode every member's physical restrictions."""

    property_id: str | None
    view: str | None
    smoking: str | None
    smallest: int | float | None
    largest: int | float | None

    def combine(self, other: _RoomConstraints) -> _RoomConstraints | None:
        if self.property_id and other.property_id and self.property_id != other.property_id:
            return None
        if self.view and other.view and self.view != other.view:
            return None
        if self.smoking and other.smoking and self.smoking != other.smoking:
            return None
        low, high = self.smallest, self.largest
        if other.smallest is not None:
            if low is None:
                low, high = other.smallest, other.largest
            else:
                low, high = min(low, other.smallest), max(high, other.largest)
                if high > 1.2 * low:
                    return None
        return _RoomConstraints(self.property_id or other.property_id, self.view or other.view,
                                self.smoking or other.smoking, low, high)


def _room_features(offer: dict) -> tuple[tuple[str, str, int] | None, _RoomConstraints]:
    room = offer.get("room") or {}
    parsed = _parse_room(
        room.get("name"),
        category=room.get("category"),
        bed=room.get("bed"),
        view=room.get("view_type") or room.get("view"),
        smoking=room.get("smoking_policy") or room.get("smoking"),
    )
    category = parsed["category"]
    bed = _extract_bed(room)
    occupancy = room.get("occupancy") if type(room.get("occupancy")) is int else parsed["inferred_occupancy"]
    key = (category, bed, occupancy) if category and bed and type(occupancy) is int and occupancy > 0 else None
    size = room.get("size_sqm")
    if not is_finite_number(size) or size <= 0:
        size = None
    return key, _RoomConstraints(
        offer.get("canonical_id") or offer.get("canonical_property_id"), parsed["view"], parsed["smoking"], size, size,
    )


def room_compatible(a: dict, b: dict) -> bool:
    """Boolean compatibility check for room grouping within a canonical hotel."""
    key_a, first = _room_features(a)
    key_b, second = _room_features(b)
    return key_a is not None and key_a == key_b and first.combine(second) is not None


def _group_rooms(ordered: list[dict]) -> list[list[dict]]:
    """Group in offer-ID order, admitting an offer only when exactly one group fits."""
    groups: list[list[dict]] = []
    blocks: dict[tuple[str, str, int], dict[int, _RoomConstraints]] = defaultdict(dict)
    for offer in ordered:
        key, features = _room_features(offer)
        if key is None:
            groups.append([offer])
            continue
        candidates = blocks[key]
        match = None
        for index, constraints in candidates.items():
            combined = constraints.combine(features)
            if combined is None:
                continue
            if match is not None:
                match = None  # Ambiguous bridge. Preserve both existing groups.
                break
            match = (index, combined)
        if match is None:
            candidates[len(groups)] = features
            groups.append([offer])
        else:
            index, combined = match
            candidates[index] = combined
            groups[index].append(offer)
    return groups


def evaluate_rate_plan_comparability(
    a: dict,
    b: dict,
    *,
    context_a: dict | None = None,
    context_b: dict | None = None,
) -> dict:
    """Check whether two hotel offers share compatible booking context & explain commercial differences."""
    ctx_a = context_a or {}
    ctx_b = context_b or {}
    context_mismatches: list[str] = []
    reason_codes: list[str] = []

    if ctx_a.get("start_date") and ctx_b.get("start_date") and ctx_a["start_date"] != ctx_b["start_date"]:
        context_mismatches.append(f"Different check-in dates ({ctx_a['start_date']} vs {ctx_b['start_date']}).")
        reason_codes.append("DATE_CONTEXT_MISMATCH")
    if ctx_a.get("nights") and ctx_b.get("nights") and ctx_a["nights"] != ctx_b["nights"]:
        context_mismatches.append(f"Different stay lengths ({ctx_a['nights']} vs {ctx_b['nights']} nights).")
        reason_codes.append("STAY_LENGTH_MISMATCH")
    if ctx_a.get("adults") and ctx_b.get("adults") and ctx_a["adults"] != ctx_b["adults"]:
        context_mismatches.append(f"Different guest counts ({ctx_a['adults']} vs {ctx_b['adults']} adults).")
        reason_codes.append("OCCUPANCY_CONTEXT_MISMATCH")
    if ctx_a.get("rooms") and ctx_b.get("rooms") and ctx_a["rooms"] != ctx_b["rooms"]:
        context_mismatches.append(f"Different room counts ({ctx_a['rooms']} vs {ctx_b['rooms']}).")
        reason_codes.append("ROOM_QUANTITY_MISMATCH")
    cur_a, cur_b = a.get("currency"), b.get("currency")
    if cur_a and cur_b and cur_a != cur_b:
        context_mismatches.append(f"Currency mismatch ({cur_a} vs {cur_b}).")
        reason_codes.append("CURRENCY_MISMATCH")
    if a.get("total_price") is None or b.get("total_price") is None:
        context_mismatches.append("Missing all-in payable price on at least one offer.")
        reason_codes.append("INCOMPLETE_PRICE_CONTEXT")

    room_ev = evaluate_room_pair(a, b)
    if not room_ev["compatible"]:
        context_mismatches.append(room_ev["traveler_explanation"])
        reason_codes.extend(room_ev["reason_codes"])

    commercial_diffs: list[str] = []
    if _text(a.get("meal")) != _text(b.get("meal")):
        commercial_diffs.append(f"Meal plan ({a.get('meal') or 'Not provided'} vs {b.get('meal') or 'Not provided'})")
        reason_codes.append("MEAL_PLAN_DIFFERENCE")
    if a.get("refundable") != b.get("refundable") or _text(a.get("cancellation")) != _text(b.get("cancellation")):
        commercial_diffs.append(f"Cancellation ({a.get('cancellation') or 'Not provided'} vs {b.get('cancellation') or 'Not provided'})")
        reason_codes.append("CANCELLATION_POLICY_DIFFERENCE")
    if _text(a.get("payment")) != _text(b.get("payment")):
        commercial_diffs.append(f"Payment terms ({a.get('payment') or 'Not provided'} vs {b.get('payment') or 'Not provided'})")
        reason_codes.append("PAYMENT_TERMS_DIFFERENCE")
    if (a.get("mandatory_fees") or 0) != (b.get("mandatory_fees") or 0):
        commercial_diffs.append("Mandatory fees differ")
        reason_codes.append("MANDATORY_FEE_DIFFERENCE")

    comparable = len(context_mismatches) == 0
    if not comparable:
        summary = "Offers are not directly comparable: " + " ".join(context_mismatches)
    elif commercial_diffs:
        summary = "Comparable room and booking context; rate plans differ on " + ", ".join(commercial_diffs) + "."
    else:
        summary = "Directly comparable room, booking context, and commercial rate terms."

    return {
        "directly_comparable": comparable,
        "context_mismatches": context_mismatches,
        "commercial_differences": commercial_diffs,
        "reason_codes": list(dict.fromkeys(reason_codes)),
        "summary": summary,
    }


# ------------------------------------------------------------------ Feature #04: Experience Fingerprint

def _experience_group_mode(offer: dict) -> str | None:
    """Distinguish private vs group experience mode without guessing when unspecified."""
    vmeta = offer.get("variant_meta") if isinstance(offer.get("variant_meta"), dict) else {}
    explicit = _text(offer.get("group_mode") or vmeta.get("activity_type") or vmeta.get("guide_type"))
    if "private" in explicit:
        return "private"
    if "group" in explicit or "shared" in explicit:
        return "group"
    name_txt = _text(offer.get("name"))
    if "private" in name_txt.split():
        return "private"
    if "shared" in name_txt.split() or "group" in name_txt.split():
        return "group"
    return None


def _experience_transfer_status(offer: dict) -> str | None:
    """Return 'included', 'excluded', 'optional_paid', or None (unknown)."""
    vmeta = offer.get("variant_meta") if isinstance(offer.get("variant_meta"), dict) else {}
    for inc in vmeta.get("inclusions_detail") or []:
        if inc.get("inclusion_type") in ("hotel_pickup", "return_transfer"):
            st = inc.get("status")
            if st in ("included", "excluded", "optional_paid"):
                return st
    if offer.get("transfers_status") in ("included", "excluded", "optional_paid"):
        return offer["transfers_status"]
    if offer.get("transfers") is True:
        return "included"
    if offer.get("transfers") is False:
        return "excluded"
    return None


def _same_attraction_anchor(a: dict, b: dict, pa, pb, *, nearby: bool) -> bool:
    """Align core sightseeing attraction across supplier naming variations without exact-string fragility."""
    attr_a, attr_b = _text(a.get("attraction")), _text(b.get("attraction"))
    if attr_a and attr_a == attr_b:
        return True
    if pa.canonical_attraction and pa.canonical_attraction == pb.canonical_attraction:
        return True
    if nearby and pa.anchor_tokens and pb.anchor_tokens:
        ta, tb = set(pa.anchor_tokens), set(pb.anchor_tokens)
        jacc = len(ta & tb) / len(ta | tb)
        if jacc >= 0.72:
            return True
    return False


def _canonical_experience_coverage(offer: dict, parsed) -> set[str]:
    """Normalize included attractions so phrasing variants of the same landmark align while combos stay distinct."""
    cov = set()
    if parsed.canonical_attraction:
        cov.add(parsed.canonical_attraction)
    for combo in parsed.combo_attractions:
        cov.add(combo.replace("_", " "))
    raw_attr = _text(offer.get("attraction"))
    for extra in offer.get("included_attractions") or ():
        folded = _text(extra)
        if not folded or folded == raw_attr or folded == parsed.canonical_attraction:
            continue
        cov.add(folded)
    return cov or _coverage(offer)


def _resolved_transfer_status(offer: dict, parsed) -> str | None:
    explicit = _experience_transfer_status(offer)
    if explicit is not None:
        return explicit
    if parsed.transfer_status in ("included_private", "included_shared", "included_one_way"):
        return "included"
    if parsed.transfer_status in ("excluded", "optional_paid"):
        return parsed.transfer_status
    return None


def _resolved_meal_key(offer: dict, parsed) -> str | None:
    raw = _inclusion(offer, "meal")
    if raw not in (None, ""):
        # Canonicalize free-text meal descriptions like 'Buffet dinner at Burj Club' -> 'dinner' when parsed cleanly.
        if parsed.meals:
            return "+".join(parsed.meals)
        return str(raw)
    if parsed.meals:
        return "+".join(parsed.meals)
    if parsed.meal_excluded:
        return "__none__"
    return None


def _resolved_access_key(offer: dict, parsed) -> str | None:
    if parsed.access_tier:
        return parsed.access_tier
    raw = _inclusion(offer, "access")
    return str(raw) if raw not in (None, "") else None


def _resolved_guide_key(offer: dict, parsed):
    raw = _inclusion(offer, "guide")
    if raw is not None and raw != "":
        return raw
    if parsed.guide_bool is not None:
        return parsed.guide_bool
    return None


def build_experience_fingerprint(a: dict, b: dict, *, classification: str, reason_codes: list[str]) -> dict:
    """Build compact structured Experience Fingerprint comparison (Shared / Different / Unknown / Commercial / Result)."""
    pa, pb = _parse_sightseeing(a), _parse_sightseeing(b)
    shared: list[str] = []
    different: list[str] = []
    unknown: list[str] = []
    commercial_differences: list[str] = []

    dist = _distance_km(a, b)
    same_anchor = _same_attraction_anchor(a, b, pa, pb, nearby=(dist is not None and dist <= 1.0))
    if same_anchor:
        label = a.get("attraction") or pa.canonical_attraction.title()
        shared.append(f"Same attraction ({label})")
    elif _canonical_experience_coverage(a, pa) & _canonical_experience_coverage(b, pb):
        shared.append("Shared admission coverage")
    else:
        different.append(f"Different attractions ({a.get('attraction') or pa.canonical_attraction or 'Unknown'} vs {b.get('attraction') or pb.canonical_attraction or 'Unknown'})")

    acc_a, acc_b = _resolved_access_key(a, pa), _resolved_access_key(b, pb)
    if not acc_a or not acc_b:
        unknown.append("Admission/access type")
    elif acc_a == acc_b:
        shared.append(f"Access ({acc_a.replace('_', ' ')})")
    else:
        different.append(f"Access ({acc_a.replace('_', ' ')} vs {acc_b.replace('_', ' ')})")

    if pa.time_slot_tier or pb.time_slot_tier:
        if pa.time_slot_tier == pb.time_slot_tier:
            shared.append(f"Time slot ({pa.time_slot_tier.replace('_', ' ')})")
        else:
            different.append(f"Time slot ({pa.time_slot_tier or 'unspecified'} vs {pb.time_slot_tier or 'unspecified'})")

    if pa.show_addons or pb.show_addons:
        if pa.show_addons == pb.show_addons:
            shared.append("Show add-ons (" + ", ".join(s.replace("_", " ") for s in pa.show_addons) + ")")
        else:
            different.append(
                f"Show add-ons ({', '.join(pa.show_addons) or 'none'} vs {', '.join(pb.show_addons) or 'none'})"
            )

    if pa.combo_attractions or pb.combo_attractions:
        if pa.combo_attractions == pb.combo_attractions:
            shared.append("Combo (" + ", ".join(c.replace("_", " ") for c in pa.combo_attractions) + ")")
        else:
            different.append(
                f"Combo ({', '.join(pa.combo_attractions) or 'none'} vs {', '.join(pb.combo_attractions) or 'none'})"
            )
        shared.append(f"Same admission area ({a.get('access')})")
    else:
        different.append(f"Admission/access ({a.get('access')} vs {b.get('access')})")

    g_a, g_b = a.get("guide"), b.get("guide")
    if g_a is None or g_b is None:
        unknown.append("Guide service")
    elif g_a == g_b:
        shared.append("Guided service" if g_a else "Self-guided access")
    else:
        different.append("Guided vs self-guided")

    gm_a, gm_b = _experience_group_mode(a), _experience_group_mode(b)
    if gm_a and gm_b:
        if gm_a == gm_b:
            shared.append(f"{gm_a.title()} format")
        else:
            different.append(f"Format ({gm_a} vs {gm_b})")

    tr_a, tr_b = _experience_transfer_status(a), _experience_transfer_status(b)
    if tr_a is None or tr_b is None:
        unknown.append("Hotel transfers")
    elif tr_a == tr_b:
        shared.append("Hotel transfers included" if tr_a == "included" else f"Transfers ({tr_a.replace('_', ' ')})")
    else:
        different.append(f"Hotel transfers ({tr_a.replace('_', ' ')} vs {tr_b.replace('_', ' ')})")

    dur_a, dur_b = a.get("duration_minutes"), b.get("duration_minutes")
    if dur_a is None or dur_b is None:
        unknown.append("Duration")
    elif dur_a == dur_b:
        shared.append(f"Duration ({dur_a} min)")
    else:
        different.append(f"Duration ({dur_a} min vs {dur_b} min)")

    meal_a, meal_b = _inclusion(a, "meal"), _inclusion(b, "meal")
    if "meal" not in a or "meal" not in b:
        unknown.append("Included meal")
    elif meal_a != meal_b:
        different.append(f"Meal ({a.get('meal') or 'None'} vs {b.get('meal') or 'None'})")
    elif meal_a:
        shared.append(f"Included meal ({a.get('meal')})")

    eq_a, eq_b = _inclusion(a, "equipment"), _inclusion(b, "equipment")
    if "equipment" not in a or "equipment" not in b or a.get("equipment") is None or b.get("equipment") is None:
        unknown.append("Equipment")
    elif eq_a != eq_b:
        different.append("Included equipment")
    elif eq_a:
        shared.append("Included equipment")

    if _coverage(a) != _coverage(b):
        different.append("Included attractions / bundle scope")

    # Commercial terms kept cleanly separate from experience identity!
    if a.get("refundable") != b.get("refundable") or _text(a.get("cancellation")) != _text(b.get("cancellation")):
        commercial_differences.append(f"Cancellation ({a.get('cancellation') or 'Not provided'} vs {b.get('cancellation') or 'Not provided'})")
    if _text(a.get("payment")) != _text(b.get("payment")):
        commercial_differences.append(f"Payment ({a.get('payment') or 'Not provided'} vs {b.get('payment') or 'Not provided'})")
    if a.get("total_price") is not None and b.get("total_price") is not None and a["total_price"] != b["total_price"]:
        commercial_differences.append(f"All-in price (₹{a['total_price']:,} vs ₹{b['total_price']:,})")

    result_label = EXPERIENCE_CLASS_LABELS.get(classification, classification)
    if classification == "equivalent":
        summary = (
            "Equivalent experience variant; only commercial terms differ."
            if commercial_differences
            else "Equivalent experience variant with matching entitlements."
        )
    elif classification == "different_inclusions":
        summary = f"Same core attraction, different variant ({'; '.join(different[:3])})."
    elif classification == "insufficient_evidence":
        summary = f"Uncertain equivalence: {', '.join(unknown[:3])} not provided."
    elif classification == "related":
        summary = "Related attraction or bundle; not directly interchangeable."
    else:
        summary = "Different experiences."

    return {
        "shared": shared,
        "different": different,
        "unknown": unknown,
        "commercial_differences": commercial_differences,
        "classification": classification,
        "result_label": result_label,
        "reason_codes": list(dict.fromkeys(reason_codes)),
        "traveler_summary": summary,
        "variant_signatures": {"left": pa.variant_signature, "right": pb.variant_signature},
    }


def classify_experiences(a: dict, b: dict) -> dict:
    """Compare the same attraction separately from what its supplier rate includes.

    Returns backward-compatible `classification` and `evidence`, plus `reason_codes` and
    structured `fingerprint`. Uses `sightseeing_parser` for fuzzy landmark alignment and
    negation-aware free-text inclusion extraction when supplier feeds omit structured booleans.
    """
    dest_a = _text(a.get("destination") or a.get("city"))
    dest_b = _text(b.get("destination") or b.get("city"))
    if dest_a and dest_b and dest_a != dest_b:
        codes = ["DESTINATION_CONFLICT", "DIFFERENT_ATTRACTION"]
        return {
            "classification": "different",
            "evidence": ["The listings belong to different destinations."],
            "reason_codes": codes,
            "fingerprint": build_experience_fingerprint(a, b, classification="different", reason_codes=codes),
        }

    pa, pb = _parse_sightseeing(a), _parse_sightseeing(b)
    distance = _distance_km(a, b)
    nearby = distance is not None and distance <= 1.0
    same_attraction = _same_attraction_anchor(a, b, pa, pb, nearby=nearby)

    if not same_attraction:
        if _canonical_experience_coverage(a, pa) & _canonical_experience_coverage(b, pb):
            codes = ["SHARED_COVERAGE_BUNDLE"]
            return {
                "classification": "related",
                "evidence": ["The offers cover an attraction in common."],
                "reason_codes": codes,
                "fingerprint": build_experience_fingerprint(a, b, classification="related", reason_codes=codes),
            }
        if nearby and set(a.get("interests") or []) & set(b.get("interests") or []):
            codes = ["NEARBY_SHARED_INTEREST"]
            return {
                "classification": "related",
                "evidence": ["Nearby attractions share an interest."],
                "reason_codes": codes,
                "fingerprint": build_experience_fingerprint(a, b, classification="related", reason_codes=codes),
            }
        codes = ["DIFFERENT_ATTRACTION"]
        return {
            "classification": "different",
            "evidence": ["The core attractions differ."],
            "reason_codes": codes,
            "fingerprint": build_experience_fingerprint(a, b, classification="different", reason_codes=codes),
        }

    if distance is None:
        codes = ["ATTRACTION_AGREEMENT", "MISSING_COORDINATES", "INSUFFICIENT_EVIDENCE"]
        return {
            "classification": "related",
            "evidence": ["Attraction names match, with incomplete map pins."],
            "reason_codes": codes,
            "fingerprint": build_experience_fingerprint(a, b, classification="insufficient_evidence", reason_codes=codes),
        }
    if not nearby:
        codes = ["GEO_DISTANCE_CONFLICT", "DIFFERENT_ATTRACTION"]
        return {
            "classification": "different",
            "evidence": [f"Attraction pins are {distance:.1f} km apart."],
            "reason_codes": codes,
            "fingerprint": build_experience_fingerprint(a, b, classification="different", reason_codes=codes),
        }

    evidence = ["The attraction anchor and nearby map pins match."]
    reason_codes = ["ATTRACTION_AGREEMENT", "GEO_PROXIMITY"]

    fields = {
        "transfers": ("Included transfers", "TRANSFER_INCLUSION_DIFFERENCE"),
        "meal": ("Included meal", "MEAL_DIFFERENCE"),
        "guide": ("Guide service", "GUIDE_DIFFERENCE"),
        "access": ("Admission and access", "ACCESS_TYPE_DIFFERENCE"),
        "equipment": ("Included equipment", "EQUIPMENT_DIFFERENCE"),
        "duration_minutes": ("Duration", "DURATION_DIFFERENCE"),
    }
    tr_a, tr_b = _resolved_transfer_status(a, pa), _resolved_transfer_status(b, pb)
    meal_a, meal_b = _resolved_meal_key(a, pa), _resolved_meal_key(b, pb)
    guide_a, guide_b = _resolved_guide_key(a, pa), _resolved_guide_key(b, pb)
    acc_a, acc_b = _resolved_access_key(a, pa), _resolved_access_key(b, pb)

    incomplete: set[str] = set()
    for key in fields:
        if key == "transfers":
            if tr_a is None or tr_b is None:
                incomplete.add(key)
        elif key == "meal":
            if ("meal" not in a and meal_a is None) or ("meal" not in b and meal_b is None):
                incomplete.add(key)
        elif key == "guide":
            if guide_a is None or guide_b is None:
                incomplete.add(key)
        elif key == "access":
            if not acc_a or not acc_b:
                incomplete.add(key)
        elif key == "equipment":
            if a.get("equipment") is None and "equipment" in a:
                incomplete.add(key)
            elif b.get("equipment") is None and "equipment" in b:
                incomplete.add(key)
        elif key not in a or key not in b:
            incomplete.add(key)
        elif _inclusion(a, key) in (None, "") or _inclusion(b, key) in (None, ""):
            incomplete.add(key)

    differences: list[str] = []
    for key, (label, code) in fields.items():
        if key in incomplete:
            continue
        if key == "transfers":
            if tr_a != tr_b:
                differences.append(label)
                reason_codes.append(code)
            elif (
                pa.transfer_status in ("included_private", "included_shared", "included_one_way")
                and pb.transfer_status in ("included_private", "included_shared", "included_one_way")
                and pa.transfer_status != pb.transfer_status
            ):
                differences.append("Transfer mode (private vs shared)")
                reason_codes.append("TRANSFER_MODE_DIFFERENCE")
        elif key == "meal":
            if meal_a != meal_b:
                differences.append(label)
                reason_codes.append(code)
        elif key == "guide":
            if guide_a != guide_b:
                differences.append(label)
                reason_codes.append(code)
        elif key == "access":
            if acc_a != acc_b:
                differences.append(label)
                reason_codes.append(code)
                if pa.access_tier and pb.access_tier and pa.access_tier != pb.access_tier:
                    reason_codes.append("ACCESS_TIER_DIFFERENCE")
        elif _inclusion(a, key) != _inclusion(b, key):
            differences.append(label)
            reason_codes.append(code)

    if pa.time_slot_tier != pb.time_slot_tier and (pa.time_slot_tier or pb.time_slot_tier):
        differences.append("Time-slot tier (prime vs non-prime)")
        reason_codes.append("TIME_SLOT_TIER_DIFFERENCE")

    if pa.show_addons != pb.show_addons:
        differences.append("Included show or entertainment")
        reason_codes.append("SHOW_ADDON_DIFFERENCE")

    if pa.combo_attractions != pb.combo_attractions:
        differences.append("Bundled combo attractions")
        reason_codes.append("COMBO_SCOPE_DIFFERENCE")

    gm_a = _experience_group_mode(a) or pa.group_mode
    gm_b = _experience_group_mode(b) or pb.group_mode
    if gm_a and gm_b and gm_a != gm_b:
        differences.append("Private vs group format")
        reason_codes.append("GROUP_MODE_DIFFERENCE")

    if _canonical_experience_coverage(a, pa) != _canonical_experience_coverage(b, pb):
        differences.append("Attractions covered")
        reason_codes.append("COVERAGE_DIFFERENCE")

    classification = "equivalent"
    if differences:
        classification = "different_inclusions"
        evidence.append(f"Differences include {', '.join(differences).lower()}.")
    elif incomplete:
        classification = "related"
        reason_codes.append("INSUFFICIENT_EVIDENCE")
    else:
        evidence.append("Listed inclusions and duration match.")
        reason_codes.append("ENTITLEMENTS_AGREEMENT")

    if incomplete:
        names = ", ".join(fields[key][0].lower() for key in fields if key in incomplete)
        evidence.append(f"Supplier inclusion details are incomplete for {names}.")
    if a.get("meal") is None and b.get("meal") is None and "meal" not in incomplete:
        evidence.append("Meal inclusion is unspecified in both listings.")
    if (a.get("start_minute"), a.get("end_minute")) != (b.get("start_minute"), b.get("end_minute")):
        evidence.append("Booking windows differ.")

    fp_class = "insufficient_evidence" if (incomplete and classification == "related") else classification
    return {
        "classification": classification,
        "evidence": evidence,
        "reason_codes": list(dict.fromkeys(reason_codes)),
        "fingerprint": build_experience_fingerprint(a, b, classification=fp_class, reason_codes=reason_codes),
    }


def _experience_field_comparisons(a: dict, b: dict) -> list[dict]:
    tr_a, tr_b = _experience_transfer_status(a), _experience_transfer_status(b)
    gm_a, gm_b = _experience_group_mode(a), _experience_group_mode(b)
    dur_a, dur_b = a.get("duration_minutes"), b.get("duration_minutes")
    return [
        {"field": "attraction", "label": "Core attraction", "left": a.get("attraction"), "right": b.get("attraction"), "state": "match" if _text(a.get("attraction")) == _text(b.get("attraction")) else "conflict"},
        {"field": "access", "label": "Admission / access", "left": a.get("access"), "right": b.get("access"), "state": "unknown" if not a.get("access") or not b.get("access") else ("match" if _inclusion(a, "access") == _inclusion(b, "access") else "different")},
        {"field": "guide", "label": "Guide service", "left": a.get("guide"), "right": b.get("guide"), "state": "unknown" if a.get("guide") is None or b.get("guide") is None else ("match" if a.get("guide") == b.get("guide") else "different")},
        {"field": "group_mode", "label": "Group vs private", "left": gm_a, "right": gm_b, "state": "unknown" if not gm_a or not gm_b else ("match" if gm_a == gm_b else "different")},
        {"field": "transfers", "label": "Hotel transfers", "left": tr_a, "right": tr_b, "state": "unknown" if tr_a is None or tr_b is None else ("match" if tr_a == tr_b else "different")},
        {"field": "duration_minutes", "label": "Duration (min)", "left": dur_a, "right": dur_b, "state": "unknown" if dur_a is None or dur_b is None else ("match" if dur_a == dur_b else "different")},
        {"field": "meal", "label": "Included meal", "left": a.get("meal"), "right": b.get("meal"), "state": "match" if _inclusion(a, "meal") == _inclusion(b, "meal") else "different"},
        {"field": "included_attractions", "label": "Included attractions", "left": ", ".join(a.get("included_attractions") or []) or None, "right": ", ".join(b.get("included_attractions") or []) or None, "state": "match" if _coverage(a) == _coverage(b) else "different"},
        {"field": "cancellation", "label": "Cancellation (commercial)", "left": a.get("cancellation"), "right": b.get("cancellation"), "state": "match" if _text(a.get("cancellation")) == _text(b.get("cancellation")) else "different"},
    ]


def evaluate_experience_pair(a: dict, b: dict) -> dict:
    """Compute structured experience comparison evidence, 5-way classification, fingerprint, and review flag."""
    result = classify_experiences(a, b)
    cls = result["classification"]
    name_sim = _text_sim(a.get("attraction") or a.get("name"), b.get("attraction") or b.get("name"))
    dist_km = _distance_km(a, b)
    dist_m = round(dist_km * 1000.0, 1) if dist_km is not None else None
    dur_a, dur_b = a.get("duration_minutes"), b.get("duration_minutes")
    dur_diff = abs(dur_a - dur_b) if (type(dur_a) is int and type(dur_b) is int) else None
    inc_ok = 1 if cls == "equivalent" else 0 if cls == "different_inclusions" else None
    incomplete = any("incomplete" in e.lower() for e in result["evidence"]) or "INSUFFICIENT_EVIDENCE" in result.get("reason_codes", [])
    mapped_cls = "insufficient_evidence" if (incomplete and cls == "related") else cls
    needs_review = mapped_cls == "insufficient_evidence" and name_sim >= 0.80
    score_map = {
        "equivalent": 0.97,
        "different_inclusions": 0.88,
        "related": 0.55,
        "insufficient_evidence": 0.50,
        "different": 0.10,
    }
    return {
        "classification": mapped_cls,
        "confidence": score_map.get(mapped_cls, 0.5),
        "decision_score": score_map.get(mapped_cls, 0.5),
        "name_similarity": name_sim,
        "geo_distance_m": dist_m,
        "inclusion_compatible": inc_ok,
        "duration_diff_min": dur_diff,
        "reason_codes": result.get("reason_codes") or [],
        "fingerprint": result.get("fingerprint"),
        "conflicting_evidence": [e for e in result["evidence"] if "differ" in e.lower() or "apart" in e.lower()],
        "evidence": result["evidence"],
        "traveler_explanation": (result.get("fingerprint") or {}).get("traveler_summary"),
        "field_comparisons": _experience_field_comparisons(a, b),
        "algorithm_version": ALGORITHM_VERSION,
        "needs_review": needs_review,
        "review_reason": "Incomplete supplier inclusion or location attributes prevented automatic equivalence." if needs_review else None,
    }


# ------------------------------------------------------------------ Candidate Generation & Anti-Transitive Clustering

def _hotel_blocks(offer: dict, *, include_geo_neighbors: bool = False) -> set[tuple]:
    dest = _text(_offer_destination(offer)) or "bali"
    keys = {("name", dest, name) for name in _names(offer)}
    keys |= {("name", dest, _expand_hotel(name)) for name in _names(offer)}
    for name in _names(offer):
        for tok in _distinctive_tokens(name, limit=2):
            keys.add(("tok", dest, tok))
    supplier = _text(offer.get("supplier"))
    property_id = offer.get("supplier_property_id")
    if supplier and property_id:
        keys.add(("supplier", dest, supplier, property_id))
    street = _numbered_street(offer.get("address"))
    if street:
        keys.add(("street", dest, *street))
    coords = _coordinates(offer)
    if coords is not None:
        if include_geo_neighbors:
            for gkey in _geo_neighbor_keys(coords):
                keys.add(("geo", dest, gkey))
        else:
            gkey = _geo_cell_key(_geo_cell(coords))
            if gkey:
                keys.add(("geo", dest, gkey))
    return keys


def _experience_blocks(offer: dict, *, include_geo_neighbors: bool = False) -> set[tuple]:
    dest = _text(_offer_destination(offer)) or "bali"
    keys: set[tuple] = set()
    parsed = _parse_sightseeing(offer)
    attraction = _text(offer.get("attraction"))
    if attraction:
        keys.add(("attraction", dest, attraction))
        for tok in _distinctive_tokens(attraction, limit=2):
            keys.add(("atok", dest, tok))
    if parsed.canonical_attraction:
        keys.add(("exp_anchor", dest, parsed.canonical_attraction))
        for tok in parsed.anchor_tokens[:2]:
            keys.add(("atok", dest, tok))
    for cov in _canonical_experience_coverage(offer, parsed):
        keys.add(("coverage", dest, cov))
    coords = _coordinates(offer)
    if coords is not None:
        if include_geo_neighbors:
            for gkey in _geo_neighbor_keys(coords):
                keys.add(("geo", dest, gkey))
        else:
            gkey = _geo_cell_key(_geo_cell(coords))
            if gkey:
                keys.add(("geo", dest, gkey))
    return keys or {("fallback", dest, offer.get("id", ""))}


def _read_max_block_bucket() -> int:
    raw = os.environ.get("PRISM_MAX_BLOCK_BUCKET")
    try:
        value = int(raw) if raw is not None else 150
    except ValueError:
        value = 150
    return value if value > 0 else 150


# Buckets larger than this are no longer expanded to all O(B^2) pairs (see candidate generation below).
MAX_BLOCK_BUCKET = _read_max_block_bucket()

# Diagnostics for the most recent candidate-generation call (also fillable via the `diagnostics` argument).
LAST_CANDIDATE_DIAGNOSTICS: dict[str, dict[str, int]] = {}


def generate_hotel_candidate_pairs(
    offers: list[dict],
    *,
    diagnostics: dict | None = None,
) -> set[tuple[str, str]]:
    """Generate unique sorted (offer_id_a, offer_id_b) candidate pairs using indexed blocking keys.

    Generic token ("tok") buckets larger than `MAX_BLOCK_BUCKET` emit a pair only when the two
    offers also share a non-token key (geo cell / geo neighbour, name, supplier id, street).
    Such pairs are already produced by those other buckets, which stay uncapped, so an oversized
    token bucket is skipped outright instead of being expanded to B*(B-1)/2 pairs.
    """
    cap = MAX_BLOCK_BUCKET
    buckets: dict[tuple, list[str]] = defaultdict(list)
    for o in offers:
        for key in _hotel_blocks(o, include_geo_neighbors=False):
            buckets[key].append(o["id"])
    oversized_tok = {k for k, ids in buckets.items() if k[0] == "tok" and len(ids) > cap}
    pairs: set[tuple[str, str]] = set()
    for o in offers:
        oid = o["id"]
        for key in _hotel_blocks(o, include_geo_neighbors=True):
            if key in oversized_tok:
                continue
            for other in buckets.get(key, ()):
                if other != oid:
                    pairs.add((oid, other) if oid < other else (other, oid))
    diag = {
        "offers": len(offers),
        "max_block_bucket": cap,
        "oversized_token_buckets": len(oversized_tok),
        "token_bucket_pairs_skipped": sum(len(buckets[k]) * (len(buckets[k]) - 1) // 2 for k in oversized_tok),
        "candidate_pairs": len(pairs),
    }
    LAST_CANDIDATE_DIAGNOSTICS["hotel"] = diag
    if diagnostics is not None:
        diagnostics.update(diag)
    return pairs


def generate_experience_candidate_pairs(
    offers: list[dict],
    *,
    diagnostics: dict | None = None,
) -> set[tuple[str, str]]:
    """Generate unique sorted experience candidate pairs using attraction/coverage/geo blocking keys.

    Within a bucket larger than `MAX_BLOCK_BUCKET`, offers are grouped by parsed `variant_signature`
    (O(N)); every member of the same signature group is paired, while across different signature
    groups only one representative (lowest id) per group is paired. Cross-signature pairs classify
    as `different_inclusions`/`related`, so one representative per variant group preserves the
    variant relationship at O(G^2) instead of O(B^2) cost.
    Buckets at or below the cap are expanded exhaustively as before.
    """
    cap = MAX_BLOCK_BUCKET
    buckets: dict[tuple, list[str]] = defaultdict(list)
    sig_of: dict[str, str] = {}
    for o in offers:
        sig_of[o["id"]] = _parse_sightseeing(o).variant_signature
        for key in _experience_blocks(o, include_geo_neighbors=False):
            buckets[key].append(o["id"])
    big: dict[tuple, tuple[dict[str, list[str]], list[str]]] = {}
    skipped = 0
    for key, ids in buckets.items():
        if len(ids) <= cap:
            continue
        groups: dict[str, list[str]] = defaultdict(list)
        for oid in ids:
            groups[sig_of[oid]].append(oid)
        for members in groups.values():
            members.sort()
        reps = sorted(members[0] for members in groups.values())
        big[key] = (groups, reps)
        n = len(ids)
        kept = sum(len(m) * (len(m) - 1) // 2 for m in groups.values()) + len(reps) * (len(reps) - 1) // 2
        skipped += n * (n - 1) // 2 - kept
    pairs: set[tuple[str, str]] = set()
    for o in offers:
        oid = o["id"]
        sig = sig_of[oid]
        for key in _experience_blocks(o, include_geo_neighbors=True):
            if key in big:
                groups, reps = big[key]
                same_sig, cross_reps = groups.get(sig, ()), reps
            else:
                same_sig, cross_reps = buckets.get(key, ()), ()
            for other in same_sig:
                if other != oid:
                    pairs.add((oid, other) if oid < other else (other, oid))
            for other in cross_reps:
                if other != oid and sig_of[other] != sig:
                    pairs.add((oid, other) if oid < other else (other, oid))
    diag = {
        "offers": len(offers),
        "max_block_bucket": cap,
        "oversized_buckets": len(big),
        "bucket_pairs_skipped": skipped,
        "candidate_pairs": len(pairs),
    }
    LAST_CANDIDATE_DIAGNOSTICS["experience"] = diag
    if diagnostics is not None:
        diagnostics.update(diag)
    return pairs


def _cluster_consistent_for_hotel(offer: dict, cluster: list[dict]) -> tuple[bool, list[dict]]:
    """Verify offer is pairwise compatible with EVERY member AND respects cluster-level invariants.

    Prevents transitive A-B-C false merges: if offer matches member B yet contradicts member A
    (or expands geo diameter past 500 m), returns (False, conflict_diagnostics).
    """
    matched_members: list[str] = []
    conflicted_members: list[tuple[str, list[str]]] = []
    for member in cluster:
        cmp = compare_hotels(offer, member)
        if cmp["merge"]:
            matched_members.append(member["id"])
        elif cmp["conflicting_attributes"] or cmp["classification"] == "distinct":
            conflicted_members.append((member["id"], cmp["reason_codes"]))
        else:
            # Uncertain against an existing member -> cannot silently merge into cluster.
            conflicted_members.append((member["id"], cmp["reason_codes"]))

    if len(matched_members) == len(cluster) and not conflicted_members:
        # Cluster-level geographic span guard (prevent slow drift across >500m diameter).
        pin = _coordinates(offer)
        if pin is not None:
            for member in cluster:
                dist = _distance_km(offer, member)
                if dist is not None and dist > 0.5:
                    return False, [{
                        "offer_id": offer["id"],
                        "conflicting_member_id": member["id"],
                        "matched_member_ids": matched_members,
                        "reason_codes": ["TRANSITIVE_CLUSTER_CONFLICT", "GEO_DISTANCE_CONFLICT"],
                        "reason": f"Adding {offer['id']} would exceed 500m cluster diameter against {member['id']} ({dist:.2f} km).",
                    }]
        return True, []

    diagnostics = []
    if matched_members and conflicted_members:
        diagnostics.append({
            "offer_id": offer["id"],
            "matched_member_ids": matched_members,
            "conflicting_member_ids": [m for m, _ in conflicted_members],
            "reason_codes": ["TRANSITIVE_CLUSTER_CONFLICT", *[c for _, codes in conflicted_members for c in codes]],
            "reason": (
                f"Blocked transitive false merge: {offer['id']} matched {matched_members} "
                f"but conflicted with {[m for m, _ in conflicted_members]}."
            ),
        })
    return False, diagnostics


def cluster_hotels_with_diagnostics(
    offers: list[dict],
    *,
    forbidden_pairs: set[tuple[str, str]] | None = None,
) -> tuple[list[list[dict]], list[dict]]:
    """Property-level hotel clustering with precomputed features and constrained union-find (O4).

    1. Collapses rate-offers sharing identical `(supplier, supplier_property_id)` (and no conflicts
       or operator keep-separate locks) into supplier-property units BEFORE blocking (~30x fewer pairs).
    2. Evaluates each candidate unit pair at most once via precomputed `_HotelFeatures`.
    3. Merges via constrained union-find (`comp_cannot` conflict set per root) with strict
       all-members consistency, 500 m cluster diameter guard, and anti-transitive diagnostics.
    """
    if not offers:
        return [], []
    blocked_pairs = forbidden_pairs or set()
    ordered = sorted(offers, key=lambda item: item["id"])
    feats = [_extract_hotel_features(o) for o in ordered]

    # Step 1: Collapse offers into supplier-property units (O(N)).
    units_offers: list[list[dict]] = []
    units_feats: list[_HotelFeatures] = []
    units_ids: list[set[str]] = []
    by_supplier_prop: dict[tuple[str, object], list[int]] = defaultdict(list)

    for offer, feat in zip(ordered, feats):
        oid = offer["id"]
        attached = False
        if feat.supplier and feat.prop_id:
            sp_key = (feat.supplier, feat.prop_id)
            for uidx in by_supplier_prop.get(sp_key, ()):
                if blocked_pairs and any(
                    (oid, mid) in blocked_pairs or (mid, oid) in blocked_pairs
                    for mid in units_ids[uidx]
                ):
                    continue
                rep_feat = units_feats[uidx]
                if feat.identity_sig == rep_feat.identity_sig:
                    units_offers[uidx].append(offer)
                    units_ids[uidx].add(oid)
                    attached = True
                    break
            if not attached:
                uidx = len(units_offers)
                units_offers.append([offer])
                units_feats.append(feat)
                units_ids.append({oid})
                by_supplier_prop[sp_key].append(uidx)
        else:
            uidx = len(units_offers)
            units_offers.append([offer])
            units_feats.append(feat)
            units_ids.append({oid})

    num_units = len(units_offers)
    if num_units == 1:
        return [units_offers[0]], []

    # Step 2: Property-level inverted blocking index.
    store_buckets: dict[tuple, list[int]] = defaultdict(list)
    unit_query_keys: list[set[tuple]] = []
    for u in range(num_units):
        rep_offer = units_offers[u][0]
        skeys = _hotel_blocks(rep_offer, include_geo_neighbors=False)
        qkeys = _hotel_blocks(rep_offer, include_geo_neighbors=True)
        for k in skeys:
            store_buckets[k].append(u)
        unit_query_keys.append(qkeys)

    cand_pairs: set[tuple[int, int]] = set()
    for u in range(num_units):
        for k in unit_query_keys[u]:
            for v in store_buckets.get(k, ()):
                if v < u:
                    cand_pairs.add((v, u))
                elif u < v:
                    cand_pairs.add((u, v))

    # Step 3: Evaluate each candidate unit pair at most once.
    adj_merge: list[set[int]] = [set() for _ in range(num_units)]
    cannot: list[set[int]] = [set() for _ in range(num_units)]
    pair_conflict_codes: dict[tuple[int, int], list[str]] = {}
    pair_forbidden: set[tuple[int, int]] = set()
    diagnostics: list[dict] = []

    def _is_pair_forbidden(u: int, v: int) -> bool:
        if not blocked_pairs:
            return False
        return any(
            (ou, ov) in blocked_pairs or (ov, ou) in blocked_pairs
            for ou in units_ids[u]
            for ov in units_ids[v]
        )

    for u, v in sorted(cand_pairs):
        if _is_pair_forbidden(u, v):
            cannot[u].add(v)
            cannot[v].add(u)
            pair_forbidden.add((u, v))
            continue
        cmp = _compare_hotel_features(units_feats[u], units_feats[v])
        if cmp["merge"]:
            adj_merge[v].add(u)
            adj_merge[u].add(v)
        else:
            cannot[u].add(v)
            cannot[v].add(u)
            pair_conflict_codes[(u, v)] = cmp["reason_codes"]

    # Step 4: Constrained Union-Find in deterministic ascending unit order.
    parent = list(range(num_units))
    comp_members: list[list[int]] = [[u] for u in range(num_units)]
    comp_cannot: list[set[int]] = [set(cannot[u]) for u in range(num_units)]

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _check_pair(m: int, u: int) -> tuple[bool, list[str]]:
        lo, hi = (m, u) if m < u else (u, m)
        if m in adj_merge[u]:
            return True, []
        if m in cannot[u]:
            return False, pair_conflict_codes.get((lo, hi), [])
        if _is_pair_forbidden(lo, hi):
            cannot[u].add(m)
            cannot[m].add(u)
            pair_forbidden.add((lo, hi))
            return False, ["OPERATOR_KEPT_SEPARATE"]
        cmp = _compare_hotel_features(units_feats[lo], units_feats[hi])
        if cmp["merge"]:
            adj_merge[u].add(m)
            adj_merge[m].add(u)
            return True, []
        cannot[u].add(m)
        cannot[m].add(u)
        pair_conflict_codes[(lo, hi)] = cmp["reason_codes"]
        return False, cmp["reason_codes"]

    for u in range(num_units):
        # Emit operator keep-separate diagnostics for earlier forbidden candidate roots.
        earlier_forbidden_roots: set[int] = set()
        for v in cannot[u]:
            if v < u and (v, u) in pair_forbidden:
                earlier_forbidden_roots.add(_find(v))
        for r in sorted(earlier_forbidden_roots):
            diagnostics.append({
                "offer_id": units_offers[u][0]["id"],
                "conflicting_member_ids": [o["id"] for m in comp_members[r] for o in units_offers[m]],
                "reason_codes": ["OPERATOR_KEPT_SEPARATE"],
                "reason": f"Preserved operator keep-separate decision for {units_offers[u][0]['id']}.",
            })

        cand_roots = sorted({_find(v) for v in adj_merge[u] if v < u})
        if not cand_roots:
            continue

        compatible_roots: list[int] = []
        u_coords = units_feats[u].coords
        u_oid = units_offers[u][0]["id"]

        for r in cand_roots:
            members = comp_members[r]
            if r in earlier_forbidden_roots or any(
                (min(m, u), max(m, u)) in pair_forbidden for m in members
            ):
                continue

            # Fast O(1) root conflict check via comp_cannot[r], then collect diagnostics if conflicted.
            has_known_conflict = (u in comp_cannot[r])
            matched_ids: list[str] = []
            conflicted: list[tuple[str, list[str]]] = []
            for m in members:
                ok_pair, codes = _check_pair(m, u)
                m_oid = units_offers[m][0]["id"]
                if ok_pair:
                    matched_ids.append(m_oid)
                else:
                    conflicted.append((m_oid, codes))

            if not conflicted and not has_known_conflict and len(matched_ids) == len(members):
                # Cluster-level geographic span guard (prevent drift across >500 m diameter).
                geo_violation = None
                if u_coords is not None:
                    for m in members:
                        mc = units_feats[m].coords
                        if mc is not None:
                            dist = _haversine_km(u_coords, mc)
                            if dist > 0.5:
                                geo_violation = (units_offers[m][0]["id"], dist)
                                break
                if geo_violation is not None:
                    mid, dist = geo_violation
                    diagnostics.append({
                        "offer_id": u_oid,
                        "conflicting_member_id": mid,
                        "matched_member_ids": matched_ids,
                        "reason_codes": ["TRANSITIVE_CLUSTER_CONFLICT", "GEO_DISTANCE_CONFLICT"],
                        "reason": f"Adding {u_oid} would exceed 500m cluster diameter against {mid} ({dist:.2f} km).",
                    })
                    continue
                compatible_roots.append(r)
            elif matched_ids and conflicted:
                diagnostics.append({
                    "offer_id": u_oid,
                    "matched_member_ids": matched_ids,
                    "conflicting_member_ids": [m for m, _ in conflicted],
                    "reason_codes": ["TRANSITIVE_CLUSTER_CONFLICT", *[c for _, codes in conflicted for c in codes]],
                    "reason": (
                        f"Blocked transitive false merge: {u_oid} matched {matched_ids} "
                        f"but conflicted with {[m for m, _ in conflicted]}."
                    ),
                })

        if len(compatible_roots) == 1:
            target = compatible_roots[0]
            parent[u] = target
            comp_members[target].append(u)
            comp_cannot[target].update(cannot[u])
        elif len(compatible_roots) > 1:
            diagnostics.append({
                "offer_id": u_oid,
                "matched_clusters": compatible_roots,
                "reason_codes": ["TRANSITIVE_CLUSTER_CONFLICT"],
                "reason": f"Ambiguous bridge offer {u_oid} matched multiple distinct clusters; kept separate to prevent transitive merge.",
            })

    # Step 5: Expand roots back to sorted offer lists in deterministic anchor order.
    groups: list[list[dict]] = []
    for u in range(num_units):
        if parent[u] == u:
            merged_offers = [o for m in comp_members[u] for o in units_offers[m]]
            merged_offers.sort(key=lambda item: item["id"])
            groups.append(merged_offers)
    groups.sort(key=lambda g: g[0]["id"])
    return groups, diagnostics


def _group_offers(
    offers: list[dict],
    compatible: Callable[[dict, dict], bool],
    block_keys: Callable[[dict], set[tuple]] | None = None,
    *,
    forbidden_pairs: set[tuple[str, str]] | None = None,
) -> list[list[dict]]:
    blocked = forbidden_pairs or set()
    groups: list[list[dict]] = []
    candidate_groups = defaultdict(set)
    for offer in sorted(offers, key=lambda item: item["id"]):
        keys = block_keys(offer) if block_keys else {()}
        candidates = sorted({index for key in keys for index in candidate_groups[key]})
        matches = [
            index for index in candidates
            if not any((offer["id"], m["id"]) in blocked or (m["id"], offer["id"]) in blocked for m in groups[index])
            and all(compatible(offer, member) for member in groups[index])
        ]
        index = matches[0] if len(matches) == 1 else len(groups)
        if index == len(groups):
            groups.append([])
        groups[index].append(offer)
        for key in keys:
            candidate_groups[key].add(index)
    return groups


_SUPPLIER_SUFFIX_RE = re.compile(
    r"\s*\((?:Meridian|Atlas|AtlasBed|Bazaar|BazaarStays|Horizon|Kaleido|Nomad|Direct|Orbit|Maple|Sample)[^)]*\)\s*$",
    re.IGNORECASE,
)
_DISPLAY_ABBREV_MAP = (
    (re.compile(r"\bBtq\.?\s+Htl\.?\b", re.IGNORECASE), "Boutique Hotel"),
    (re.compile(r"\bHtl\.?\b", re.IGNORECASE), "Hotel"),
    (re.compile(r"\bRst\.?\b", re.IGNORECASE), "Resort"),
    (re.compile(r"\bStes\.?\b", re.IGNORECASE), "Suites"),
    (re.compile(r"\bBtq\.?\b", re.IGNORECASE), "Boutique"),
)


def clean_display_name(name: str | None) -> str:
    """Strip supplier-injected suffixes and expand noisy display abbreviations without mutating raw payloads."""
    text = " ".join((name or "").split())
    if not text:
        return ""
    text = _SUPPLIER_SUFFIX_RE.sub("", text).strip()
    for pattern, repl in _DISPLAY_ABBREV_MAP:
        text = pattern.sub(repl, text)
    return " ".join(text.split())


def choose_canonical_hotel_name(offers: list[dict], existing_name: str | None = None) -> str:
    """Pick the cleanest human-facing canonical hotel name across supplier variants.

    Penalizes noisy abbreviations (Htl, Btq, Rst), trailing parenthetical supplier tags,
    and inverted leading articles ('Maha Inn Al' vs 'Al Maha Inn').
    """
    candidates = [o.get("name") for o in offers if o.get("name")]
    if existing_name:
        candidates.append(existing_name)
    if not candidates:
        return ""

    def _quality_rank(item: tuple[int, str]) -> tuple:
        idx, raw = item
        stripped = " ".join(raw.split())
        has_supplier_tag = int(bool(_SUPPLIER_SUFFIX_RE.search(stripped)))
        has_abbrev = int(any(p.search(stripped) for p, _ in _DISPLAY_ABBREV_MAP))
        tokens = stripped.split()
        # Penalize inverted trailing articles like 'Maha Inn Al' or 'Palace Hotel The'
        inverted_article = int(len(tokens) >= 2 and tokens[-1].lower() in {"al", "the", "le", "la", "el"})
        has_punctuation_noise = int("," in stripped or " - " in stripped)
        # Prefer clean names without noise; preserve anchor/existing ordering on ties!
        return (has_supplier_tag, has_abbrev, inverted_article, has_punctuation_noise, idx)

    best = min(enumerate(candidates), key=_quality_rank)[1]
    return clean_display_name(best)


def build_hotel_group(offers: list[dict], *, group_id: str | None = None) -> dict:
    """Build one canonical hotel property group + compatible room groups with traveler & operator evidence."""
    ordered = sorted(offers, key=lambda item: item["id"])
    anchor = ordered[0]
    canonical_name = choose_canonical_hotel_name(ordered)

    # Deduplicate identical supplier-property rate offers before computing group-level hotel comparisons (O4).
    feats = [_extract_hotel_features(o) for o in ordered]
    rep_feats: list[_HotelFeatures] = []
    seen_sig: dict[tuple, int] = {}
    intra_pair_samples: list[tuple[_HotelFeatures, _HotelFeatures]] = []
    for f in feats:
        idx = seen_sig.get(f.identity_sig)
        if idx is None:
            seen_sig[f.identity_sig] = len(rep_feats)
            rep_feats.append(f)
        elif len(intra_pair_samples) == 0 or (f.supplier, f.prop_id) != (
            intra_pair_samples[-1][0].supplier, intra_pair_samples[-1][0].prop_id
        ):
            intra_pair_samples.append((rep_feats[idx], f))

    comparisons = [_compare_hotel_features(fa, fb) for fa, fb in combinations(rep_feats, 2)]
    for fa, fb in intra_pair_samples:
        comparisons.append(_compare_hotel_features(fa, fb))

    room_clusters = _group_rooms(ordered)
    room_ids = {
        offer["id"]: f"room-{room[0]['id']}"
        for room in room_clusters
        for offer in room
    }
    room_summaries: dict[str, dict] = {}
    for room in room_clusters:
        rg_id = f"room-{room[0]['id']}"
        if len(room) == 1:
            room_summaries[rg_id] = {
                "traveler_explanation": "Single supplier offer for this room type.",
                "reason_codes": [],
                "commercial_differences": [],
            }
        else:
            ev = evaluate_room_pair(room[0], room[1])
            diffs: list[str] = []
            if len({_text(o.get("meal")) for o in room}) > 1:
                diffs.append("meal plan")
            if len({(o.get("refundable"), _text(o.get("cancellation"))) for o in room}) > 1:
                diffs.append("cancellation policy")
            if len({_text(o.get("payment")) for o in room}) > 1:
                diffs.append("payment terms")
            traveler_msg = (
                f"These offers refer to the same hotel and compatible room type, but {' and '.join(diffs)} differ."
                if diffs
                else "These offers refer to the same hotel, compatible room type, and matching commercial terms."
            )
            room_summaries[rg_id] = {
                "traveler_explanation": traveler_msg,
                "reason_codes": ev["reason_codes"],
                "commercial_differences": diffs,
            }

    all_codes = list(dict.fromkeys(code for res in comparisons for code in res.get("reason_codes", [])))
    suppliers = sorted({o.get("supplier") for o in ordered if o.get("supplier")})
    traveler_summary = (
        f"Consolidated {len(ordered)} offers from {len(suppliers)} {'supplier' if len(suppliers) == 1 else 'suppliers'} "
        f"for the same physical hotel across {len(room_clusters)} compatible room {'type' if len(room_clusters) == 1 else 'types'}."
        if len(ordered) > 1
        else "Single supplier listing for this hotel."
    )
    resolved_id = group_id or f"hotel-{anchor['id']}"
    return {
        "id": resolved_id,
        "name": canonical_name or anchor["name"],
        "offers": [
            dict(
                deepcopy(offer),
                canonical_id=resolved_id,
                canonical_name=canonical_name or anchor["name"],
                room_group_id=room_ids[offer["id"]],
            )
            for offer in ordered
        ],
        "confidence": min((result["confidence"] for result in comparisons), default=1.0),
        "evidence": list(dict.fromkeys(
            line for result in comparisons for line in result["evidence"]
        )) or ["One sample listing for this property."],
        "reason_codes": all_codes,
        "traveler_explanation": traveler_summary,
        "room_explanations": room_summaries,
        "algorithm_version": ALGORITHM_VERSION,
    }


def hotel_groups(inventory: dict, *, forbidden_pairs: set[tuple[str, str]] | None = None) -> list[dict]:
    clusters, _ = cluster_hotels_with_diagnostics(inventory["hotels"], forbidden_pairs=forbidden_pairs)
    return [build_hotel_group(offers) for offers in clusters]


def build_experience_group(offers: list[dict], *, group_id: str | None = None) -> dict:
    """Build one canonical experience group + pairwise relations and structured fingerprints."""
    ordered = sorted(offers, key=lambda item: item["id"])
    anchor = min(ordered, key=lambda offer: (offer.get("duration_minutes") or float("inf"), offer["id"]))
    relations = []
    for offer in ordered:
        comparison = classify_experiences(anchor, offer)
        if offer is anchor and comparison["classification"] == "equivalent":
            comparison["evidence"] = ["Reference offer for comparing inclusions."]
        relations.append({
            "offer_id": offer["id"],
            "classification": comparison["classification"],
            "evidence": comparison["evidence"],
            "reason_codes": comparison.get("reason_codes", []),
            "fingerprint": comparison.get("fingerprint"),
        })
    variant_classes = {r["classification"] for r in relations}
    traveler_summary = (
        "Grouped under the same core attraction; compare inclusions, guide, transfers, and duration before switching."
        if "different_inclusions" in variant_classes
        else "Equivalent experience entitlements across listed supplier offers."
        if len(ordered) > 1
        else "Single supplier listing for this experience."
    )
    resolved_id = group_id or f"experience-{ordered[0]['id']}"
    canon_exp_name = clean_display_name(anchor.get("attraction") or anchor.get("name"))
    return {
        "id": resolved_id,
        "name": canon_exp_name or anchor["attraction"],
        "offers": [
            dict(
                deepcopy(offer),
                canonical_id=resolved_id,
                canonical_name=canon_exp_name or anchor["attraction"],
                display_name=clean_display_name(offer.get("name")),
            )
            for offer in ordered
        ],
        "confidence": 0.97 if len(ordered) > 1 else 1.0,
        "evidence": ["Offers share the attraction name and nearby map pins."] if len(ordered) > 1
        else ["One sample listing for this attraction."],
        "traveler_explanation": traveler_summary,
        "algorithm_version": ALGORITHM_VERSION,
        "relations": relations,
    }


def experience_groups(inventory: dict, *, forbidden_pairs: set[tuple[str, str]] | None = None) -> list[dict]:
    def same_attraction(a: dict, b: dict) -> bool:
        return classify_experiences(a, b)["classification"] in {"equivalent", "different_inclusions"}

    return [
        build_experience_group(offers)
        for offers in _group_offers(
            inventory["experiences"],
            same_attraction,
            _experience_blocks,
            forbidden_pairs=forbidden_pairs,
        )
    ]
