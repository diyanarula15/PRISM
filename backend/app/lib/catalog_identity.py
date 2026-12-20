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


def catalog_fingerprint(catalog) -> str:
    """Content identity of the read-only source catalog, independent of its filesystem path."""
    return canonical_hash(asdict(catalog.catalog))
