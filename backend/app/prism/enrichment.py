"""Feature #07 — Hotel & Experience Content Enrichment (pure domain logic + BK-tree perceptual deduplication).

Follows the Scalability Solutions Playbook (§21):
- Source-quality-weighted tri-state amenity resolution (AC-07.01): never blindly majority-votes conflicting claims;
  conflicting supplier assertions stay explicitly 'conflicting' until authoritative/operator evidence resolves them.
- Two-stage media deduplication per canonical property (AC-07.02): exact SHA-256 content_hash plus a 64-bit
  perceptual hash (dHash) indexed in a per-property BK-tree under Hamming distance (<= 3 exact variant, <= 7 crop).
- Strict separation between property-level amenities and room-specific attributes/inclusions (AC-07.03).
- Strictly fact-grounded canonical summaries: never fabricates amenities or claims.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import hashlib
from pathlib import Path
from typing import Any

from app.config import ROOT
from app.prism.normalize import clean_text, fold_text, normalize_amenity

IMAGES_ROOT = (ROOT / "images").resolve()

# Playbook §21 thresholds for 64-bit perceptual hash Hamming distance
EXACT_VARIANT_HAMMING = 3
NEAR_DUPLICATE_HAMMING = 7

# Source quality reliability weights (FR-07.03: resolve by source quality & review, not majority alone).
SOURCE_QUALITY_WEIGHTS: dict[str, float] = {
    "operator_verified": 1.00,
    "authorized_live": 0.92,
    "direct_connect": 0.90,
    "hotel direct": 0.90,
    "nomad local direct": 0.86,
    "atlas travel bedbank": 0.78,
    "horizon gds connect": 0.78,
    "bazaarstays wholesaler": 0.74,
    "meridian luxury partner": 0.80,
    "kaleido experiences": 0.78,
    "orbit sample": 0.72,
    "maple sample": 0.72,
    "supplier_feed": 0.70,
    "sample_fixture": 0.70,
    "inferred": 0.45,
}
CONFLICT_DOMINANCE_MARGIN = 0.25  # Only a substantially higher-authority source (or operator) overrides dissent.

AMENITY_LABELS: dict[str, str] = {
    "wi-fi": "Wi-Fi",
    "pool": "Swimming Pool",
    "spa": "Spa & Wellness",
    "breakfast": "On-site Breakfast Dining",
    "gym": "Fitness Center",
    "airport transfer": "Airport Transfer Service",
    "garden": "Garden",
    "restaurant": "On-site Restaurant",
    "parking": "Parking",
    "ac": "Air Conditioning",
    "beach access": "Beach Access",
    "concierge": "Concierge",
    "elevator": "Elevator",
    "family rooms": "Family Rooms",
    "room service": "Room Service",
    "kids club": "Kids Club",
    "wheelchair access": "Wheelchair Accessible Facilities",
    "bar": "Bar / Lounge",
    "laundry": "Laundry Service",
    "workspace": "Business / Workspace",
}

PROPERTY_AMENITY_DISCLAIMER = (
    "Property-level amenities describe shared hotel facilities and are not guaranteed inclusions "
    "for every room category or rate plan. Check room-specific attributes below."
)


def amenity_display_label(code: str) -> str:
    norm = normalize_amenity(code) or str(code or "").strip().lower()
    if norm in AMENITY_LABELS:
        return AMENITY_LABELS[norm]
    return norm.replace("_", " ").replace("-", " ").title()


def source_reliability_weight(source: str | None) -> float:
    raw = str(source or "").strip().lower()
    if not raw:
        return 0.60
    if raw.startswith("operator_verified"):
        return 1.00
    if raw in SOURCE_QUALITY_WEIGHTS:
        return SOURCE_QUALITY_WEIGHTS[raw]
    if "direct" in raw or "authorized" in raw:
        return 0.88
    if "gds" in raw or "atlas" in raw or "horizon" in raw:
        return 0.78
    if "inferred" in raw:
        return 0.45
    return 0.70


# ------------------------------------------------------------------ 64-bit Perceptual Hash & Per-Property BK-Tree (§21)

def hamming_distance_64(h1: int, h2: int) -> int:
    """Exact bit-level Hamming distance between two 64-bit perceptual hashes."""
    return ((h1 ^ h2) & ((1 << 64) - 1)).bit_count()


def parse_hex_hash64(value: str | None) -> int | None:
    """Parse a 16-hex-char 64-bit perceptual hash into an integer, or None if invalid."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower().removeprefix("0x")
    if not cleaned or len(cleaned) > 16:
        return None
    try:
        return int(cleaned, 16)
    except ValueError:
        return None


def format_hex_hash64(value: int) -> str:
    return f"{value & ((1 << 64) - 1):016x}"


class _BKNode:
    __slots__ = ("hash_val", "item_id", "children")

    def __init__(self, hash_val: int, item_id: str):
        self.hash_val = hash_val
        self.item_id = item_id
        self.children: dict[int, _BKNode] = {}


class BKTree:
    """Burkhard-Keller tree over 64-bit perceptual hashes under Hamming metric (Playbook §21)."""

    def __init__(self) -> None:
        self.root: _BKNode | None = None

    def insert(self, hash_val: int, item_id: str) -> None:
        if self.root is None:
            self.root = _BKNode(hash_val, item_id)
            return
        node = self.root
        while True:
            dist = hamming_distance_64(hash_val, node.hash_val)
            if dist == 0:
                return
            child = node.children.get(dist)
            if child is None:
                node.children[dist] = _BKNode(hash_val, item_id)
                return
            node = child

    def search(self, hash_val: int, max_distance: int) -> list[tuple[int, str]]:
        """Return [(hamming_distance, item_id), ...] for all entries within max_distance."""
        if self.root is None:
            return []
        matches: list[tuple[int, str]] = []
        stack = [self.root]
        while stack:
            node = stack.pop()
            dist = hamming_distance_64(hash_val, node.hash_val)
            if dist <= max_distance:
                matches.append((dist, node.item_id))
            lo = max(1, dist - max_distance)
            hi = dist + max_distance
            for edge_d, child in node.children.items():
                if lo <= edge_d <= hi:
                    stack.append(child)
        matches.sort(key=lambda pair: (pair[0], pair[1]))
        return matches


def compute_dhash64_from_bytes(raw_bytes: bytes) -> str:
    """Compute a 64-bit difference hash (dHash) over image bytes (uses Pillow if installed, else pure-Python gradient)."""
    if not raw_bytes:
        return format_hex_hash64(0)
    try:
        from io import BytesIO
        from PIL import Image  # type: ignore[import-not-found]

        with Image.open(BytesIO(raw_bytes)) as img:
            gray = img.convert("L").resize((9, 8))
            pixels = gray.tobytes()  # mode "L": one byte per pixel, row-major
            bits = 0
            for row in range(8):
                base = row * 9
                for col in range(8):
                    bits = (bits << 1) | (1 if pixels[base + col] > pixels[base + col + 1] else 0)
            return format_hex_hash64(bits)
    except Exception:
        # Deterministic stdlib 64-bit structural gradient signature sampled evenly across payload body
        # (skips tiny file header noise when large enough so metadata-only tweaks still stay close).
        body = raw_bytes[min(64, len(raw_bytes) // 8):] or raw_bytes
        buckets = 65
        step = max(1, len(body) // buckets)
        means = []
        for idx in range(buckets):
            start = min(idx * step, len(body) - 1)
            end = min(len(body), start + step)
            chunk = body[start:end]
            means.append(sum(chunk) / max(1, len(chunk)))
        bits = 0
        for idx in range(64):
            bits = (bits << 1) | (1 if means[idx] > means[idx + 1] else 0)
        return format_hex_hash64(bits)


def resolve_local_media_path(media_url: str | None) -> Path | None:
    """Resolve a project-local `images/...` asset strictly confined to ROOT/images; never allows traversal."""
    if not isinstance(media_url, str) or not media_url.strip():
        return None
    raw = media_url.strip()
    if raw.startswith(("http://", "https://", "data:", "/")):
        return None
    try:
        candidate = (ROOT / raw).resolve()
        candidate.relative_to(IMAGES_ROOT)
    except (OSError, ValueError):
        return None
    return candidate if candidate.is_file() else None


@lru_cache(maxsize=512)
def compute_local_asset_hashes(media_url: str) -> tuple[str | None, str | None, int | None]:
    """Return (sha256_hex, dhash64_hex, size_bytes) for a verified local image under images/ (cached)."""
    path = resolve_local_media_path(media_url)
    if path is None:
        return None, None, None
    try:
        data = path.read_bytes()
    except OSError:
        return None, None, None
    sha = hashlib.sha256(data).hexdigest()
    dhash = compute_dhash64_from_bytes(data)
    return sha, dhash, len(data)


# ------------------------------------------------------------------ Amenity Conflict Resolution (FR-07.03 / AC-07.01)

@dataclass(frozen=True)
class AmenityClaim:
    amenity_code: str
    status: str  # 'available' | 'unavailable' | 'unknown'
    source: str


def parse_stored_amenity_evidence(status: str, evidence_source: str | None) -> tuple[str, list[dict[str, Any]], bool]:
    """Decode persisted prism_hotel_amenities row into (effective_status, claims, operator_verified)."""
    ev = str(evidence_source or "supplier_feed")
    if ev.startswith("operator_verified:"):
        actor = ev.split(":", 1)[1] or "operator"
        return status, [{"source": f"Operator ({actor})", "claimed_status": status, "weight": 1.0}], True
    if ev.startswith("conflict:"):
        raw_claims = ev.split(":", 1)[1]
        claims = []
        for piece in raw_claims.split("|"):
            if "=" in piece:
                src, st = piece.rsplit("=", 1)
                claims.append({
                    "source": src.strip(),
                    "claimed_status": st.strip(),
                    "weight": source_reliability_weight(src.strip()),
                })
        return "conflicting", claims, False
    return status, [{"source": ev, "claimed_status": status, "weight": source_reliability_weight(ev)}], False


def encode_amenity_resolution(resolved: dict[str, Any]) -> tuple[str, str]:
    """Encode resolved amenity into SQLite prism_hotel_amenities (status, evidence_source) honoring CHECK constraint."""
    st = resolved["status"]
    if resolved.get("operator_verified"):
        src = resolved.get("authoritative_source") or "operator_verified:operator"
        if not src.startswith("operator_verified:"):
            src = f"operator_verified:{src}"
        return (st if st in ("available", "unavailable", "unknown") else "unknown"), src
    if st == "conflicting":
        parts = [f"{c['source']}={c['claimed_status']}" for c in resolved.get("claims") or []]
        return "unknown", "conflict:" + "|".join(parts[:6])
    return (st if st in ("available", "unavailable", "unknown") else "unknown"), (
        resolved.get("authoritative_source") or "supplier_feed"
    )


def resolve_amenity_claims(
    claims: list[AmenityClaim],
    *,
    operator_override: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Resolve corroborating or conflicting claims for a single amenity by source quality & review (AC-07.01)."""
    if not claims and operator_override is None:
        return {
            "amenity_code": "",
            "label": "",
            "status": "unknown",
            "confidence": 0.0,
            "authoritative_source": None,
            "operator_verified": False,
            "claims": [],
        }

    code = normalize_amenity(claims[0].amenity_code) if claims else ""
    dedup: dict[tuple[str, str], dict[str, Any]] = {}
    for c in claims:
        if c.status not in ("available", "unavailable", "unknown"):
            continue
        w = source_reliability_weight(c.source)
        dedup[(c.source, c.status)] = {
            "source": c.source,
            "claimed_status": c.status,
            "weight": round(w, 2),
        }
    claim_list = sorted(dedup.values(), key=lambda x: (-x["weight"], x["source"], x["claimed_status"]))

    if operator_override is not None:
        op_status, op_source = operator_override
        return {
            "amenity_code": code,
            "label": amenity_display_label(code),
            "status": op_status,
            "confidence": 1.0,
            "authoritative_source": op_source,
            "operator_verified": True,
            "claims": claim_list,
        }

    avail_claims = [c for c in claim_list if c["claimed_status"] == "available"]
    unavail_claims = [c for c in claim_list if c["claimed_status"] == "unavailable"]

    if avail_claims and unavail_claims:
        best_a = max(c["weight"] for c in avail_claims)
        best_u = max(c["weight"] for c in unavail_claims)
        # Only a strictly higher-authority source (e.g. operator/authorized vs low-confidence inferred) overrides dissent.
        if best_a - best_u >= CONFLICT_DOMINANCE_MARGIN and best_a >= 0.90:
            winner = avail_claims[0]
            return {
                "amenity_code": code,
                "label": amenity_display_label(code),
                "status": "available",
                "confidence": round(min(0.95, best_a - 0.1), 2),
                "authoritative_source": winner["source"],
                "operator_verified": False,
                "claims": claim_list,
            }
        if best_u - best_a >= CONFLICT_DOMINANCE_MARGIN and best_u >= 0.90:
            winner = unavail_claims[0]
            return {
                "amenity_code": code,
                "label": amenity_display_label(code),
                "status": "unavailable",
                "confidence": round(min(0.95, best_u - 0.1), 2),
                "authoritative_source": winner["source"],
                "operator_verified": False,
                "claims": claim_list,
            }
        # Comparable suppliers disagree -> stays unresolved ('conflicting') per AC-07.01!
        return {
            "amenity_code": code,
            "label": amenity_display_label(code),
            "status": "conflicting",
            "confidence": 0.5,
            "authoritative_source": None,
            "operator_verified": False,
            "claims": claim_list,
        }

    if avail_claims:
        best = avail_claims[0]
        corroboration_boost = min(0.15, 0.05 * (len(avail_claims) - 1))
        return {
            "amenity_code": code,
            "label": amenity_display_label(code),
            "status": "available",
            "confidence": round(min(0.98, best["weight"] + corroboration_boost), 2),
            "authoritative_source": best["source"],
            "operator_verified": False,
            "claims": claim_list,
        }

    if unavail_claims:
        best = unavail_claims[0]
        corroboration_boost = min(0.15, 0.05 * (len(unavail_claims) - 1))
        return {
            "amenity_code": code,
            "label": amenity_display_label(code),
            "status": "unavailable",
            "confidence": round(min(0.98, best["weight"] + corroboration_boost), 2),
            "authoritative_source": best["source"],
            "operator_verified": False,
            "claims": claim_list,
        }

    return {
        "amenity_code": code,
        "label": amenity_display_label(code),
        "status": "unknown",
        "confidence": 0.0,
        "authoritative_source": None,
        "operator_verified": False,
        "claims": claim_list,
    }


def resolve_property_amenities(
    stored_rows: list[dict[str, Any]],
    supplier_offers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble and resolve all property-level amenities across stored rows and active supplier offers."""
    claims_by_code: dict[str, list[AmenityClaim]] = defaultdict(list)
    operator_by_code: dict[str, tuple[str, str]] = {}

    for row in stored_rows:
        code = normalize_amenity(row.get("amenity_code"))
        if not code:
            continue
        eff_status, parsed_claims, is_op = parse_stored_amenity_evidence(
            row.get("status", "unknown"), row.get("evidence_source")
        )
        if is_op:
            operator_by_code[code] = (eff_status, row.get("evidence_source") or "operator_verified:operator")
        for pc in parsed_claims:
            claims_by_code[code].append(AmenityClaim(code, pc["claimed_status"], pc["source"]))

    for offer in supplier_offers:
        supplier = clean_text(offer.get("supplier")) or "supplier_feed"
        for raw_am in offer.get("amenities") or []:
            code = normalize_amenity(raw_am)
            if code:
                claims_by_code[code].append(AmenityClaim(code, "available", supplier))
        ometa = offer.get("hotel_meta") if isinstance(offer.get("hotel_meta"), dict) else {}
        for raw_unav in ometa.get("unavailable_amenities") or []:
            code = normalize_amenity(raw_unav)
            if code:
                claims_by_code[code].append(AmenityClaim(code, "unavailable", supplier))
        # Also support explicit tri-state offer.unavailable_amenities if supplied by an adapter
        for raw_unav in offer.get("unavailable_amenities") or []:
            code = normalize_amenity(raw_unav)
            if code:
                claims_by_code[code].append(AmenityClaim(code, "unavailable", supplier))

    resolved_items: list[dict[str, Any]] = []
    for code in sorted(set(claims_by_code.keys()) | set(operator_by_code.keys())):
        item = resolve_amenity_claims(claims_by_code.get(code, []), operator_override=operator_by_code.get(code))
        item["amenity_code"] = code
        item["label"] = amenity_display_label(code)
        resolved_items.append(item)

    return {
        "scope": "property_level",
        "room_guarantee_disclaimer": PROPERTY_AMENITY_DISCLAIMER,
        "verified_available": [x for x in resolved_items if x["status"] == "available"],
        "conflicting": [x for x in resolved_items if x["status"] == "conflicting"],
        "verified_unavailable": [x for x in resolved_items if x["status"] == "unavailable"],
        "unknown": [x for x in resolved_items if x["status"] == "unknown"],
        "all": resolved_items,
    }


# ------------------------------------------------------------------ Media Deduplication Gallery (FR-07.02 / AC-07.02)

def _is_permitted_license(license_info: str | None) -> bool:
    raw = str(license_info or "").strip().lower()
    if not raw or raw in ("unknown", "unlicensed", "restricted", "scraped", "none"):
        return False
    return True


def deduplicate_media_gallery(
    media_rows: list[dict[str, Any]],
    *,
    near_duplicate_threshold: int = NEAR_DUPLICATE_HAMMING,
) -> dict[str, Any]:
    """Filter licensed media and deduplicate via exact SHA-256 + per-property 64-bit perceptual BK-tree (AC-07.02)."""
    permitted: list[dict[str, Any]] = []
    excluded_unlicensed = 0
    excluded_missing_local = 0

    for row in media_rows:
        vstatus = str(row.get("verification_status") or "unverified").lower()
        if vstatus == "placeholder":
            continue
        if not _is_permitted_license(row.get("license_info")):
            excluded_unlicensed += 1
            continue
        url = str(row.get("media_url") or "").strip()
        if not url:
            continue
        is_external_url = url.startswith(("https://", "http://"))
        local_path = None if is_external_url else resolve_local_media_path(url)
        # AC-07.02: Broken/missing local file references MUST be rejected so missing media falls back to placeholder!
        if not is_external_url and local_path is None:
            excluded_missing_local += 1
            continue
        sha = row.get("content_hash")
        phash_hex = row.get("perceptual_hash") or row.get("dhash")
        size_bytes = None
        if local_path is not None:
            l_sha, l_dhash, size_bytes = compute_local_asset_hashes(url)
            sha = sha or l_sha
            phash_hex = phash_hex or l_dhash
        serve_url = f"/api/prism/media/{row['media_id']}/image" if local_path is not None else None
        permitted.append({
            "media_id": row["media_id"],
            "media_url": url,
            "serve_url": serve_url,
            "is_local_asset": local_path is not None,
            "is_external_reference": is_external_url,
            "media_type": row.get("media_type") or "photo",
            "original_source": row.get("original_source") or "supplier_feed",
            "license_info": row.get("license_info"),
            "attribution": row.get("attribution"),
            "verification_status": vstatus,
            "content_hash": sha,
            "perceptual_hash": phash_hex,
            "size_bytes": size_bytes,
            "display_order": int(row.get("display_order") or 0),
        })

    # Prefer verified assets, local verified files, larger quality/bytes, then deterministic display_order & id.
    permitted.sort(key=lambda m: (
        0 if m["verification_status"] == "verified" else 1,
        0 if m["is_local_asset"] else 1,
        m["display_order"],
        -(m["size_bytes"] or 0),
        m["media_id"],
    ))

    seen_sha: dict[str, str] = {}
    seen_url: dict[str, str] = {}
    bk_tree = BKTree()
    unique_items: list[dict[str, Any]] = []
    suppressed_duplicates: list[dict[str, Any]] = []

    for item in permitted:
        mid = item["media_id"]
        sha = item["content_hash"]
        norm_url = item["media_url"].lower()

        if sha and sha in seen_sha:
            suppressed_duplicates.append({
                "media_id": mid,
                "duplicate_of": seen_sha[sha],
                "reason": "exact_content_hash",
                "hamming_distance": 0,
            })
            continue
        if norm_url in seen_url:
            suppressed_duplicates.append({
                "media_id": mid,
                "duplicate_of": seen_url[norm_url],
                "reason": "exact_media_url",
                "hamming_distance": 0,
            })
            continue

        ph_int = parse_hex_hash64(item["perceptual_hash"])
        if ph_int is not None:
            near = bk_tree.search(ph_int, near_duplicate_threshold)
            if near:
                dist, rep_id = near[0]
                suppressed_duplicates.append({
                    "media_id": mid,
                    "duplicate_of": rep_id,
                    "reason": "exact_perceptual_variant" if dist <= EXACT_VARIANT_HAMMING else "near_duplicate_crop",
                    "hamming_distance": dist,
                })
                continue
            bk_tree.insert(ph_int, mid)

        if sha:
            seen_sha[sha] = mid
        seen_url[norm_url] = mid
        unique_items.append(item)

    has_media = len(unique_items) > 0
    return {
        "has_verified_media": has_media,
        "primary_image": unique_items[0] if has_media else None,
        "images": unique_items,
        "duplicates_suppressed_count": len(suppressed_duplicates),
        "suppressed_duplicates": suppressed_duplicates,
        "excluded_unlicensed_count": excluded_unlicensed,
        "excluded_missing_local_count": excluded_missing_local,
        "deduplication_method": "sha256_and_bktree_hamming64",
        "placeholder": None if has_media else {
            "active": True,
            "reason": "No licensed supplier photos available for this property; displaying neutral placeholder.",
            "fallback_kind": "property_placeholder",
        },
    }


# ------------------------------------------------------------------ Fact-Grounded Summaries (FR-07 tech req)

def build_grounded_property_summary(
    canonical_name: str,
    destination: str,
    property_type: str | None,
    star_category: int | None,
    verified_available: list[dict[str, Any]],
    room_groups: list[dict[str, Any]],
    supplier_count: int,
) -> dict[str, Any]:
    """Build a strictly fact-grounded summary using ONLY accepted verified facts (never fabricates amenities)."""
    parts = []
    descriptor = f"{star_category}-star " if isinstance(star_category, int) and 1 <= star_category <= 5 else ""
    ptype = (property_type or "hotel").replace("_", " ")
    parts.append(f"{canonical_name} is a {descriptor}{ptype} in {destination}")
    if supplier_count > 1:
        parts[-1] += f" corroborated across {supplier_count} sample suppliers."
    else:
        parts[-1] += "."
    if verified_available:
        names = [a["label"] for a in verified_available[:5]]
        parts.append("Verified property-level facilities include " + ", ".join(names) + ".")
    if room_groups:
        parts.append(
            f"{len(room_groups)} canonical room {'category is' if len(room_groups) == 1 else 'categories are'} mapped separately."
        )
    return {
        "text": " ".join(parts),
        "grounded_in_verified_facts_only": True,
        "verified_fact_count": len(verified_available) + len(room_groups) + (1 if star_category else 0),
    }


def build_grounded_experience_summary(
    canonical_name: str,
    destination: str,
    category: str | None,
    variants: list[dict[str, Any]],
    activity_requirements: dict[str, Any] | None,
) -> dict[str, Any]:
    """Build a strictly fact-grounded experience summary from accepted canonical facts."""
    cat_label = (category or "experience").replace("_", " ")
    parts = [f"{canonical_name} is a {cat_label} activity in {destination} with {len(variants)} mapped {'variant' if len(variants) == 1 else 'variants'}."]
    if activity_requirements:
        req_bits = []
        if activity_requirements.get("physical_intensity"):
            req_bits.append(f"{activity_requirements['physical_intensity']} physical intensity")
        if activity_requirements.get("walking_distance_m") is not None:
            req_bits.append(f"~{activity_requirements['walking_distance_m']:,}m walking")
        if activity_requirements.get("wheelchair_accessible") is True:
            req_bits.append("wheelchair accessible")
        elif activity_requirements.get("wheelchair_accessible") is False:
            req_bits.append("not wheelchair accessible")
        if req_bits:
            parts.append("Structured requirements: " + ", ".join(req_bits) + ".")
    return {
        "text": " ".join(parts),
        "grounded_in_verified_facts_only": True,
    }
