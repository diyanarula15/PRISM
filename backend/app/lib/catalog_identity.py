"""Content identity and deterministic canonical hashing shared across catalog and PRISM."""
from dataclasses import asdict
import hashlib
import json


def canonical_json(value) -> str:
    """Deterministic UTF-8 JSON representation suitable for hashing and dedupe."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_hash(value) -> str:
    """SHA-256 hex digest of a JSON-serializable structure."""
    return canonical_json_digest(canonical_json(value))


def canonical_json_digest(encoded: str) -> str:
    """Hash the exact canonical JSON already prepared for persistence."""
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _planning_identity(data: dict) -> str:
    # Work on the detached asdict snapshot. Photo paths never affect a booking.
    for group in ("attractions", "hotels"):
        for record in data[group]:
            record.pop("image", None)
    return canonical_hash(data)


def catalog_fingerprint(catalog) -> str:
    """Identity of the planning inputs, independent of presentation images."""
    return _planning_identity(asdict(catalog.catalog))


def matches_package_catalog(saved: str | None, catalog) -> bool:
    """Recognize both legacy full snapshots and the image-independent identity."""
    if not saved:
        return False
    if saved == catalog_fingerprint(catalog):
        return True
    data = asdict(catalog.catalog)
    if saved == canonical_hash(data):
        return True
    # Before these two photos were added, both fields were null. Reproduce
    # that exact old document, still comparing every price, date and rule.
    for record in data["attractions"]:
        if record["attraction_id"] in {"ATT-HKT-007", "ATT-DAD-010"}:
            record["image"] = None
    return saved == canonical_hash(data)
