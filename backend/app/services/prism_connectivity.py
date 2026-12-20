"""PRISM Feature #26 — Live Multi-Supplier Connectivity Framework (Playbook §20).

Provides an isolated, resilient, capability-declared multi-supplier connector boundary:
- Declared capabilities per supplier (`fetch_inventory`, `quote_retrieve`, `availability_recheck`,
  `pagination`, `booking_handoff=False`) — FR-26.01, FR-26.02.
- Per-supplier Token-Bucket Rate Limiter and Circuit Breaker (`closed` / `open` / `half_open`)
  so one supplier outage or 429 burst never blocks or erases other suppliers' records — FR-26.03.
- Paginated, idempotent sandbox partner connectors (1 hotel sandbox + 1 sightseeing sandbox)
  exercising real `ingest_batch` ingestion + Trust Radar operational event logging — AC-26.01.
- Authorized-live partner connector template strictly gated behind server-side env vars
  (`PRISM_ENABLE_LIVE_CONNECTORS=true` + credential presence check ONLY — secret values are
  NEVER returned in API responses, stored in SQLite, or written to logs) — AC-26.02.
- Honest outage & freshness surfacing (`verified_sandbox`, `stale_fallback`, `circuit_open`,
  `rate_limited`, `unconfigured_live`) with timestamps; never fabricates availability — AC-26.03.
"""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import islice
import json
import os
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit
import zlib

from app.db import _file_identity, connect, db_path
from app.lib.catalog_identity import canonical_hash
from app.prism.generator.tbo_stress_fixture import build_tbo_stress_payload
from app.prism.telemetry import prism_span
from app.repositories import prism_catalogue as cat_repo
from app.services.prism_ingestion import ingest_batch

CONNECTIVITY_VERSION = "prism-connectivity-v2"

_SENSITIVE_KEY_TOKENS = (
    "key",
    "secret",
    "token",
    "password",
    "passwd",
    "auth",
    "cookie",
    "credential",
    "enduserip",
    "bearer",
)

_TBO_ENDPOINT_PATHS: dict[str, tuple[str, str]] = {
    "hotel_search": ("PRISM_TBO_HOTEL_SEARCH_PATH", "/Search"),
    "sightseeing_search": ("PRISM_TBO_SIGHTSEEING_SEARCH_PATH", "/Sightseeing/Search"),
    "hotel_static": ("PRISM_TBO_HOTEL_STATIC_PATH", "/TBOHotelCodeList"),
    "city_list": ("PRISM_TBO_CITY_LIST_PATH", "/CityList"),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _quota_window_today() -> str:
    return _now_dt().strftime("%Y-%m-%d")


def _scrub_sensitive(value: Any) -> Any:
    """Recursively remove sensitive credential/token keys before any SQLite, cache, or API write."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            kl = str(k).lower()
            if any(tok in kl for tok in _SENSITIVE_KEY_TOKENS):
                continue
            out[k] = _scrub_sensitive(v)
        return out
    if isinstance(value, list):
        return [_scrub_sensitive(item) for item in value]
    return value


class TokenBucketRateLimiter:
    """Thread-safe & cross-worker-serializable per-supplier token-bucket rate limiter (Playbook §20, Wave 3 O7)."""

    def __init__(self, *, capacity: int = 10, refill_per_sec: float = 0.5) -> None:
        self.capacity = max(1, int(capacity))
        self.refill_per_sec = max(0.01, float(refill_per_sec))
        self._tokens = float(self.capacity)
        self._last = time.time()
        self._lock = threading.Lock()

    def _refill_locked(self) -> None:
        now = time.time()
        elapsed = max(0.0, now - self._last)
        self._tokens = min(float(self.capacity), self._tokens + elapsed * self.refill_per_sec)
        self._last = now

    def try_acquire(self, cost: float = 1.0) -> tuple[bool, float]:
        with self._lock:
            self._refill_locked()
            if self._tokens >= cost:
                self._tokens -= cost
                return True, 0.0
            needed = cost - self._tokens
            retry_after = round(needed / self.refill_per_sec, 2)
            return False, retry_after

    def exhaust(self) -> None:
        with self._lock:
            self._tokens = 0.0
            self._last = time.time()

    def reset(self) -> None:
        with self._lock:
            self._tokens = float(self.capacity)
            self._last = time.time()

    def snapshot_state(self) -> dict[str, Any]:
        with self._lock:
            self._refill_locked()
            return {"tokens": self._tokens, "last_epoch": self._last}

    def restore_state(self, data: dict[str, Any] | None) -> None:
        with self._lock:
            if not isinstance(data, dict):
                self._tokens = float(self.capacity)
                self._last = time.time()
                return
            self._tokens = min(float(self.capacity), max(0.0, float(data.get("tokens", self.capacity))))
            self._last = float(data.get("last_epoch", time.time()))
            self._refill_locked()

    def status(self) -> dict[str, Any]:
        with self._lock:
            self._refill_locked()
            return {
                "capacity": self.capacity,
                "tokens_available": round(self._tokens, 2),
                "refill_per_sec": self.refill_per_sec,
            }


class CircuitBreaker:
    """Thread-safe & cross-worker-serializable per-supplier circuit breaker (Playbook §20, Wave 3 O7)."""

    def __init__(self, *, failure_threshold: int = 2, cooldown_seconds: float = 60.0) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_seconds = max(1.0, float(cooldown_seconds))
        self._state = "closed"
        self._failures = 0
        self._opened_at: float | None = None
        self._last_error: str | None = None
        self._lock = threading.Lock()

    def allow_request(self) -> tuple[bool, str]:
        with self._lock:
            if self._state == "closed":
                return True, "closed"
            if self._state == "open":
                if self._opened_at is not None and (time.time() - self._opened_at) >= self.cooldown_seconds:
                    self._state = "half_open"
                    return True, "half_open"
                return False, "open"
            return True, "half_open"

    def record_success(self) -> None:
        with self._lock:
            self._state = "closed"
            self._failures = 0
            self._opened_at = None
            self._last_error = None

    def record_failure(self, error_msg: str) -> str:
        with self._lock:
            self._failures += 1
            self._last_error = error_msg
            if self._failures >= self.failure_threshold:
                self._state = "open"
                self._opened_at = time.time()
            return self._state

    def reset(self) -> None:
        with self._lock:
            self._state = "closed"
            self._failures = 0
            self._opened_at = None
            self._last_error = None

    def snapshot_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "failures": self._failures,
                "opened_at_epoch": self._opened_at,
                "last_error": self._last_error,
            }

    def restore_state(self, data: dict[str, Any] | None) -> None:
        with self._lock:
            if not isinstance(data, dict):
                self._state = "closed"
                self._failures = 0
                self._opened_at = None
                self._last_error = None
                return
            self._state = str(data.get("state") or "closed")
            self._failures = max(0, int(data.get("failures") or 0))
            opened = data.get("opened_at_epoch")
            self._opened_at = float(opened) if opened is not None else None
            self._last_error = data.get("last_error")

    def status(self) -> dict[str, Any]:
        with self._lock:
            remaining = 0.0
            if self._state == "open" and self._opened_at is not None:
                remaining = max(0.0, round(self.cooldown_seconds - (time.time() - self._opened_at), 1))
            return {
                "state": self._state,
                "consecutive_failures": self._failures,
                "failure_threshold": self.failure_threshold,
                "cooldown_remaining_sec": remaining,
                "last_error": self._last_error,
            }


@dataclass
class SupplierConnectorConfig:
    connector_id: str
    supplier_name: str
    supplier_id: str
    kind: str  # 'hotel' | 'experience'
    adapter_name: str
    mode: str  # 'sandbox_contract' | 'authorized_live'
    capabilities: dict[str, bool]
    required_env_vars: tuple[str, ...] = ()
    timeout_ms: int = 3000
    rollout_flag: str = "sandbox_enabled"
    rate_limiter: TokenBucketRateLimiter = field(default_factory=TokenBucketRateLimiter)
    circuit_breaker: CircuitBreaker = field(default_factory=CircuitBreaker)
    last_verified_at: str | None = None
    last_sync_status: str = "never_synced"
    freshness_state: str = "never_synced"
    last_cursor: str | None = None


# Deterministic contract-test sandbox pages (1 hotel sandbox + 1 sightseeing sandbox — FR-26.01, AC-26.01)
_SANDBOX_HOTEL_PAGES: dict[str, dict[str, Any]] = {
    "page-1": {
        "next_cursor": "page-2",
        "records": [
            {
                "id": "sbx-hotel-ubud-1",
                "supplier": "Sandbox Hotel Partner",
                "supplier_property_id": "sbx-prop-ubud-01",
                "destination": "Bali",
                "name": "Ubud Canopy Sanctuary Sandbox",
                "address": "Jalan Raya Campuhan 42, Ubud, Bali",
                "lat": -8.5032,
                "lng": 115.2541,
                "quality": 4.5,
                "reliability": 0.91,
                "available": True,
                "currency": "INR",
                "base_price": 5100,
                "taxes": 612,
                "mandatory_fees": 0,
                "total_price": 5712,
                "refundable": True,
                "cancellation": "Free cancellation up to 48 hours before check-in",
                "meal": "Breakfast included",
                "payment": "Pay later",
                "room": {"name": "Garden King Suite", "category": "suite", "bed": "king", "occupancy": 2, "size_sqm": 42},
                "amenities": ["Wi-Fi", "Pool", "Breakfast", "Spa"],
            }
        ],
    },
    "page-2": {
        "next_cursor": None,
        "records": [
            {
                "id": "sbx-hotel-ubud-2",
                "supplier": "Sandbox Hotel Partner",
                "supplier_property_id": "sbx-prop-ubud-01",
                "destination": "Bali",
                "name": "Ubud Canopy Sanctuary Sandbox",
                "address": "Jalan Raya Campuhan 42, Ubud, Bali",
                "lat": -8.5032,
                "lng": 115.2541,
                "quality": 4.5,
                "reliability": 0.91,
                "available": True,
                "currency": "INR",
                "base_price": 4650,
                "taxes": 558,
                "mandatory_fees": 0,
                "total_price": 5208,
                "refundable": False,
                "cancellation": "Non-refundable promotional rate",
                "meal": "Room only",
                "payment": "Prepaid",
                "room": {"name": "Garden King Suite", "category": "suite", "bed": "king", "occupancy": 2, "size_sqm": 42},
                "amenities": ["Wi-Fi", "Pool", "Spa"],
            }
        ],
    },
}

_SANDBOX_SIGHTSEEING_PAGES: dict[str, dict[str, Any]] = {
    "page-1": {
        "next_cursor": None,
        "records": [
            {
                "id": "sbx-exp-tirta-1",
                "supplier": "Sandbox Sightseeing Partner",
                "supplier_product_id": "sbx-exp-tirta",
                "destination": "Bali",
                "name": "Tirta Empul Morning Heritage Walk (Sandbox)",
                "attraction": "Tirta Empul Temple",
                "lat": -8.4157,
                "lng": 115.3156,
                "quality": 4.6,
                "reliability": 0.92,
                "available": True,
                "currency": "INR",
                "base_price": 1700,
                "taxes": 204,
                "mandatory_fees": 0,
                "total_price": 1904,
                "refundable": True,
                "cancellation": "Free cancellation 24h prior",
                "transfers": True,
                "guide": True,
                "duration_minutes": 180,
                "start_minute": 510,
                "end_minute": 900,
                "interests": ["culture", "history", "nature"],
                "description": "Guided morning walk through Tirta Empul springs and surrounding terraces.",
            }
        ],
    },
}


def _build_default_connectors() -> dict[str, SupplierConnectorConfig]:
    return {
        "sandbox-hotel-partner": SupplierConnectorConfig(
            connector_id="sandbox-hotel-partner",
            supplier_name="Sandbox Hotel Partner",
            supplier_id="sup-sandbox-hotel",
            kind="hotel",
            adapter_name="canonical",
            mode="sandbox_contract",
            capabilities={
                "fetch_inventory": True,
                "quote_retrieve": True,
                "availability_recheck": True,
                "pagination": True,
                "booking_handoff": False,
            },
            required_env_vars=(),
            timeout_ms=2500,
            rollout_flag="sandbox_enabled",
            rate_limiter=TokenBucketRateLimiter(capacity=8, refill_per_sec=1.0),
            circuit_breaker=CircuitBreaker(failure_threshold=2, cooldown_seconds=45.0),
        ),
        "sandbox-sightseeing-partner": SupplierConnectorConfig(
            connector_id="sandbox-sightseeing-partner",
            supplier_name="Sandbox Sightseeing Partner",
            supplier_id="sup-sandbox-sightseeing",
            kind="experience",
            adapter_name="canonical",
            mode="sandbox_contract",
            capabilities={
                "fetch_inventory": True,
                "quote_retrieve": True,
                "availability_recheck": True,
                "pagination": True,
                "booking_handoff": False,
            },
            required_env_vars=(),
            timeout_ms=2500,
            rollout_flag="sandbox_enabled",
            rate_limiter=TokenBucketRateLimiter(capacity=8, refill_per_sec=1.0),
            circuit_breaker=CircuitBreaker(failure_threshold=2, cooldown_seconds=45.0),
        ),
        "tbo-staging-api": SupplierConnectorConfig(
            connector_id="tbo-staging-api",
            supplier_name="TBO Staging Multi-Supplier API",
            supplier_id="sup-tbo-staging",
            kind="mixed",
            adapter_name="tbo_staging",
            mode="tbo_staging",
            capabilities={
                "fetch_inventory": True,
                "quote_retrieve": True,
                "availability_recheck": True,
                "pagination": True,
                "replay_cache": True,
                "hard_quota_guard": True,
                "booking_handoff": False,
            },
            # Presence-only server env checks — secret values NEVER read into API payloads, SQLite, or logs!
            required_env_vars=(
                "PRISM_ENABLE_LIVE_CONNECTORS",
                "PRISM_TBO_STAGING_BASE_URL",
                "PRISM_TBO_STAGING_API_KEY",
            ),
            timeout_ms=30000,
            rollout_flag="replay_and_quota_guarded",
            rate_limiter=TokenBucketRateLimiter(capacity=10, refill_per_sec=0.5),
            circuit_breaker=CircuitBreaker(failure_threshold=3, cooldown_seconds=120.0),
            freshness_state="replay_ready",
            last_sync_status="ready_for_replay",
        ),
        "authorized-live-hotel-partner": SupplierConnectorConfig(
            connector_id="authorized-live-hotel-partner",
            supplier_name="Authorized Live Hotel API (Partner Slot)",
            supplier_id="sup-live-hotel-slot",
            kind="hotel",
            adapter_name="atlas_nested",
            mode="authorized_live",
            capabilities={
                "fetch_inventory": True,
                "quote_retrieve": True,
                "availability_recheck": True,
                "pagination": True,
                "booking_handoff": False,
            },
            # AC-26.02: Presence-only server env checks — secret values NEVER read into API payloads or logs!
            required_env_vars=("PRISM_ENABLE_LIVE_CONNECTORS", "PRISM_LIVE_HOTEL_API_URL", "PRISM_LIVE_HOTEL_API_KEY"),
            timeout_ms=4000,
            rollout_flag="disabled_until_authorized_contract",
            rate_limiter=TokenBucketRateLimiter(capacity=20, refill_per_sec=2.0),
            circuit_breaker=CircuitBreaker(failure_threshold=3, cooldown_seconds=120.0),
            freshness_state="unconfigured_live",
            last_sync_status="unconfigured",
        ),
    }


_CONNECTOR_LOCK = threading.RLock()
_CONNECTORS: dict[str, SupplierConnectorConfig] = _build_default_connectors()


def _hotel_base_url() -> str:
    base = os.getenv("PRISM_TBO_STAGING_BASE_URL", "").strip().rstrip("/")
    try:
        url = urlsplit(base)
        if (url.scheme == "https" and url.hostname and url.username is None
                and not url.query and not url.fragment and not any(c.isspace() for c in base)):
            return base
    except ValueError:
        pass
    return ""


def tbo_staging_ready() -> bool:
    return bool(_hotel_base_url()) and _credentials_configured(_CONNECTORS["tbo-staging-api"])


def _credentials_configured(cfg: SupplierConnectorConfig) -> bool:
    """Check server-side env var presence ONLY; never returns or logs secret values (AC-26.02)."""
    if cfg.mode == "sandbox_contract":
        return True
    if os.environ.get("PRISM_ENABLE_LIVE_CONNECTORS", "").strip().lower() not in {"1", "true", "yes"}:
        return False
    if cfg.mode == "tbo_staging":
        base_ok = bool(os.environ.get("PRISM_TBO_STAGING_BASE_URL", "").strip())
        key_ok = bool(os.environ.get("PRISM_TBO_STAGING_API_KEY", "").strip())
        basic_ok = bool(
            os.environ.get("PRISM_TBO_STAGING_USERNAME", "").strip()
            and os.environ.get("PRISM_TBO_STAGING_PASSWORD", "").strip()
        )
        return base_ok and (key_ok or basic_ok)
    return all(bool(os.environ.get(var, "").strip()) for var in cfg.required_env_vars)


def _daily_limit_for(cfg: SupplierConnectorConfig) -> int:
    if cfg.mode == "tbo_staging":
        raw = os.environ.get("PRISM_TBO_DAILY_CALL_LIMIT", "100").strip()
    else:
        raw = os.environ.get("PRISM_CONNECTOR_DAILY_CALL_LIMIT", "500").strip()
    try:
        return max(1, int(raw))
    except Exception:
        return 100 if cfg.mode == "tbo_staging" else 500


def _finale_reserve_for(cfg: SupplierConnectorConfig, daily_limit: int) -> int:
    if cfg.mode != "tbo_staging":
        return 0
    raw = os.environ.get("PRISM_TBO_FINALE_RESERVE", "15").strip()
    try:
        reserve = max(0, int(raw))
    except Exception:
        reserve = 15
    return min(reserve, max(0, daily_limit - 1)) if daily_limit > 1 else 0


def _replay_ttl_seconds(endpoint_name: str) -> int:
    ep = str(endpoint_name or "").strip().lower()
    if any(tok in ep for tok in ("static", "details", "city", "hotel_list")):
        raw = os.environ.get("PRISM_TBO_STATIC_TTL_SEC", str(86400 * 7))
        fallback = 86400 * 7
    else:
        raw = os.environ.get("PRISM_TBO_SEARCH_TTL_SEC", str(86400))
        fallback = 86400
    try:
        return max(60, int(raw))
    except Exception:
        return fallback


def _build_replay_cache_key(connector_id: str, endpoint_name: str, search_params: dict[str, Any] | None) -> str:
    safe_params = _scrub_sensitive(dict(search_params or {}))
    return canonical_hash({
        "connector_id": connector_id,
        "endpoint_name": str(endpoint_name or "hotel_search").strip().lower(),
        "params": safe_params,
    })


def _put_replay_cache_entry(
    *,
    connector_id: str,
    endpoint_name: str,
    search_params: dict[str, Any] | None,
    http_status: int,
    response_headers: dict[str, Any] | None,
    payload: dict[str, Any],
    latency_ms: int,
    is_fixture_seed: bool = False,
) -> dict[str, Any]:
    """Compress (zlib) and persist a scrubbed supplier response in V8 `prism_connector_replay_cache`."""
    cat_repo.ensure_schema()
    safe_params = _scrub_sensitive(dict(search_params or {}))
    safe_headers = _scrub_sensitive(dict(response_headers or {}))
    safe_payload = _scrub_sensitive(payload)

    cache_key = _build_replay_cache_key(connector_id, endpoint_name, safe_params)
    raw_bytes = json.dumps(safe_payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
    compressed = zlib.compress(raw_bytes, level=6)
    now_dt = _now_dt()
    # Two live directory refreshes can have the same byte counts within a second.
    is_directory = endpoint_name.strip().lower() == "hotel_static"
    now_iso = now_dt.isoformat(timespec="microseconds" if is_directory else "seconds")
    ttl_sec = _replay_ttl_seconds(endpoint_name)
    expires_iso = (now_dt + timedelta(seconds=ttl_sec)).isoformat(timespec="seconds")

    with connect(immediate=True) as conn:
        conn.execute(
            """INSERT INTO prism_connector_replay_cache
               (cache_key, connector_id, endpoint_name, request_params_json, http_status,
                response_headers_json, response_body_gzip, raw_bytes, compressed_bytes,
                latency_ms, recorded_at, expires_at, hit_count, last_replayed_at, is_fixture_seed)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?)
               ON CONFLICT(cache_key) DO UPDATE SET
                 http_status = excluded.http_status,
                 response_headers_json = excluded.response_headers_json,
                 response_body_gzip = excluded.response_body_gzip,
                 raw_bytes = excluded.raw_bytes,
                 compressed_bytes = excluded.compressed_bytes,
                 latency_ms = excluded.latency_ms,
                 recorded_at = excluded.recorded_at,
                 expires_at = excluded.expires_at,
                 is_fixture_seed = excluded.is_fixture_seed""",
            (
                cache_key,
                connector_id,
                str(endpoint_name or "hotel_search").strip().lower(),
                json.dumps(safe_params, sort_keys=True),
                max(100, min(599, int(http_status))),
                json.dumps(safe_headers, sort_keys=True),
                compressed,
                len(raw_bytes),
                len(compressed),
                max(0, int(latency_ms)),
                now_iso,
                expires_iso,
                1 if is_fixture_seed else 0,
            ),
        )
    if is_directory and isinstance(safe_payload, dict) and len(raw_bytes) <= _MAX_DIRECTORY_BYTES:
        # safe_payload is a private copy. Prime from it before discarding the just-fetched body.
        _remember_directory(_directory_key(cache_key, now_iso), safe_payload)
    return {
        "cache_key": cache_key,
        "endpoint_name": str(endpoint_name or "hotel_search").strip().lower(),
        "raw_bytes": len(raw_bytes),
        "compressed_bytes": len(compressed),
        "compression_ratio": round(len(raw_bytes) / max(1, len(compressed)), 2),
        "recorded_at": now_iso,
        "expires_at": expires_iso,
        "is_fixture_seed": bool(is_fixture_seed),
    }


def _load_replay_body(cache_key: str, *, recorded_at: str | None = None) -> Any:
    """Decompress one response, optionally requiring the version found in an earlier metadata lookup."""
    with connect() as conn:
        row = conn.execute(
            """SELECT response_body_gzip FROM prism_connector_replay_cache
               WHERE cache_key = ? AND (? IS NULL OR recorded_at = ?)""",
            (cache_key, recorded_at, recorded_at),
        ).fetchone()
    if row is None:
        return None
    try:
        return json.loads(zlib.decompress(row["response_body_gzip"]).decode("utf-8"))
    except Exception:
        return None


def _get_replay_cache_entry(
    cache_key: str, *, ignore_expiry: bool = False, load_body: bool = True, allow_fixture: bool = True
) -> dict[str, Any] | None:
    """Load a cached response from `prism_connector_replay_cache` (body optional), updating hit counters."""
    cat_repo.ensure_schema()
    now_iso = _now()
    with connect(immediate=True) as conn:
        row = conn.execute(
            """SELECT cache_key, connector_id, endpoint_name, request_params_json, http_status,
                      response_headers_json, {body} raw_bytes, compressed_bytes,
                      latency_ms, recorded_at, expires_at, hit_count, last_replayed_at, is_fixture_seed
               FROM prism_connector_replay_cache
               WHERE cache_key = ?""".format(body="response_body_gzip," if load_body else ""),
            (cache_key,),
        ).fetchone()
        if row is None or (row["is_fixture_seed"] and not allow_fixture):
            return None
        expires_at = row["expires_at"]
        is_expired = bool(expires_at and str(expires_at) <= now_iso)
        if is_expired and not ignore_expiry:
            return None
        new_hits = int(row["hit_count"] or 0) + 1
        conn.execute(
            """UPDATE prism_connector_replay_cache
               SET hit_count = ?, last_replayed_at = ?
               WHERE cache_key = ?""",
            (new_hits, now_iso, cache_key),
        )
    payload = None
    if load_body:
        try:
            payload = json.loads(zlib.decompress(row["response_body_gzip"]).decode("utf-8"))
        except Exception:
            return None
    try:
        request_params = json.loads(row["request_params_json"] or "{}")
    except (TypeError, ValueError):
        request_params = {}
    return {
        "cache_key": row["cache_key"],
        "connector_id": row["connector_id"],
        "endpoint_name": row["endpoint_name"],
        "request_params": request_params if isinstance(request_params, dict) else {},
        "http_status": int(row["http_status"]),
        "raw_bytes": int(row["raw_bytes"]),
        "compressed_bytes": int(row["compressed_bytes"]),
        "latency_ms": int(row["latency_ms"]),
        "recorded_at": row["recorded_at"],
        "expires_at": expires_at,
        "hit_count": new_hits,
        "last_replayed_at": now_iso,
        "is_fixture_seed": bool(row["is_fixture_seed"]),
        "stale": is_expired,
        "payload": payload,
    }


def _replay_ingest_meta_key(cache_key: str) -> str:
    return f"replay_ingested:{cache_key}"


# Bump when `_replay_payload` changes how a cached response is turned into an ingest payload.
REPLAY_PAYLOAD_VERSION = 2


def _replay_fingerprint(cached: dict[str, Any]) -> str:
    """Identity of a cached response row: it only changes when the row is re-recorded (O(1), no body decode)."""
    return f"{cached['recorded_at']}|{cached['raw_bytes']}|{cached['compressed_bytes']}|v{REPLAY_PAYLOAD_VERSION}"


def _replay_reingest_skip_result(cache_key: str, fingerprint: str, *, force: bool) -> dict[str, Any] | None:
    """Return a synthetic ingest result when this exact cached response is already ingested at the current revision.

    Skips only when the stored row fingerprint matches, the stored catalogue revision equals the live revision,
    and the caller did not request `force_reingest`. Returns None when ingestion must run.
    """
    if force:
        return None
    with connect() as conn:
        raw = cat_repo._get_meta(conn, _replay_ingest_meta_key(cache_key))
        current_revision = int(cat_repo._get_meta(conn, "catalogue_revision") or "0")
    if not raw:
        return None
    try:
        stored = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(stored, dict) or stored.get("fingerprint") != fingerprint:
        return None
    if stored.get("catalogue_revision") != current_revision:
        return None
    return {"run_id": stored.get("run_id"), "counts": {}, "catalogue_revision": current_revision}


def _record_replay_ingest(cache_key: str, fingerprint: str, ingest_res: dict[str, Any]) -> None:
    """Remember which cached response was ingested at which catalogue revision for this replay cache key."""
    stored = {
        "fingerprint": fingerprint,
        "catalogue_revision": ingest_res.get("catalogue_revision"),
        "run_id": ingest_res.get("run_id"),
    }
    with connect() as conn:
        cat_repo._set_meta(conn, _replay_ingest_meta_key(cache_key), json.dumps(stored, sort_keys=True), _now())


def _record_replay_hit(connector_id: str, endpoint_name: str, *, calls_limit: int) -> None:
    cat_repo.ensure_schema()
    window = _quota_window_today()
    ep = str(endpoint_name or "hotel_search").strip().lower()
    now_iso = _now()
    with connect(immediate=True) as conn:
        conn.execute(
            """INSERT INTO prism_connector_quota_ledger
               (connector_id, quota_window, endpoint_name, calls_used, calls_limit, replay_hits, blocked_calls, updated_at)
               VALUES (?, ?, ?, 0, ?, 1, 0, ?)
               ON CONFLICT(connector_id, quota_window, endpoint_name) DO UPDATE SET
                 replay_hits = replay_hits + 1,
                 calls_limit = excluded.calls_limit,
                 updated_at = excluded.updated_at""",
            (connector_id, window, ep, max(1, int(calls_limit)), now_iso),
        )


def _reserve_quota_slot(
    connector_id: str,
    endpoint_name: str,
    *,
    calls_limit: int,
    finale_reserve: int,
    allow_finale_reserve: bool = False,
) -> dict[str, Any]:
    """Atomically reserve 1 outbound API call inside a `BEGIN IMMEDIATE` SQLite transaction.

    Enforces both the daily call cap (`calls_limit`) and the protected finale demo reserve
    (`finale_reserve`) unless the operator explicitly opts in with `allow_finale_reserve=True`.
    """
    cat_repo.ensure_schema()
    window = _quota_window_today()
    ep = str(endpoint_name or "hotel_search").strip().lower()
    now_iso = _now()
    cap = max(1, int(calls_limit))
    reserve = max(0, min(int(finale_reserve), cap - 1)) if cap > 1 else 0
    effective_limit = cap if allow_finale_reserve else max(0, cap - reserve)

    with connect(immediate=True) as conn:
        conn.execute(
            """INSERT OR IGNORE INTO prism_connector_quota_ledger
               (connector_id, quota_window, endpoint_name, calls_used, calls_limit, replay_hits, blocked_calls, updated_at)
               VALUES (?, ?, ?, 0, ?, 0, 0, ?)""",
            (connector_id, window, ep, cap, now_iso),
        )
        agg = conn.execute(
            """SELECT COALESCE(SUM(calls_used), 0) AS total_used
               FROM prism_connector_quota_ledger
               WHERE connector_id = ? AND quota_window = ?""",
            (connector_id, window),
        ).fetchone()
        total_used = int(agg["total_used"] if agg else 0)
        if total_used >= effective_limit:
            conn.execute(
                """UPDATE prism_connector_quota_ledger
                   SET blocked_calls = blocked_calls + 1, calls_limit = ?, updated_at = ?
                   WHERE connector_id = ? AND quota_window = ? AND endpoint_name = ?""",
                (cap, now_iso, connector_id, window, ep),
            )
            reason = "finale_reserve_protected" if (not allow_finale_reserve and total_used < cap) else "daily_quota_exhausted"
            return {
                "granted": False,
                "reason": reason,
                "quota_window": window,
                "calls_used": total_used,
                "calls_limit": cap,
                "finale_reserve": reserve,
                "effective_limit": effective_limit,
            }
        conn.execute(
            """UPDATE prism_connector_quota_ledger
               SET calls_used = calls_used + 1, calls_limit = ?, updated_at = ?
               WHERE connector_id = ? AND quota_window = ? AND endpoint_name = ?""",
            (cap, now_iso, connector_id, window, ep),
        )
        return {
            "granted": True,
            "reason": "granted",
            "quota_window": window,
            "calls_used": total_used + 1,
            "calls_limit": cap,
            "finale_reserve": reserve,
            "effective_limit": effective_limit,
        }


def _get_connector_quota_status_for_cfg(cfg: SupplierConnectorConfig) -> dict[str, Any]:
    """Compute today's atomic call-quota usage, finale reserve protection, and replay-cache savings."""
    connector_id = cfg.connector_id
    cat_repo.ensure_schema()
    window = _quota_window_today()
    daily_limit = _daily_limit_for(cfg)
    finale_reserve = _finale_reserve_for(cfg, daily_limit)
    dev_budget = max(0, daily_limit - finale_reserve)

    with connect() as conn:
        rows = conn.execute(
            """SELECT endpoint_name, calls_used, calls_limit, replay_hits, blocked_calls, updated_at
               FROM prism_connector_quota_ledger
               WHERE connector_id = ? AND quota_window = ?
               ORDER BY endpoint_name""",
            (connector_id, window),
        ).fetchall()
        cache_agg = conn.execute(
            """SELECT COUNT(*) AS entries,
                      COALESCE(SUM(raw_bytes), 0) AS total_raw_bytes,
                      COALESCE(SUM(compressed_bytes), 0) AS total_compressed_bytes,
                      COALESCE(SUM(hit_count), 0) AS lifetime_cache_hits
               FROM prism_connector_replay_cache
               WHERE connector_id = ?""",
            (connector_id,),
        ).fetchone()

    calls_used = sum(int(r["calls_used"] or 0) for r in rows)
    replay_hits = sum(int(r["replay_hits"] or 0) for r in rows)
    blocked_calls = sum(int(r["blocked_calls"] or 0) for r in rows)
    total_served = calls_used + replay_hits
    calls_saved_pct = round(100.0 * replay_hits / total_served, 1) if total_served > 0 else 0.0
    total_raw = int(cache_agg["total_raw_bytes"] or 0) if cache_agg else 0
    total_comp = int(cache_agg["total_compressed_bytes"] or 0) if cache_agg else 0

    return {
        "connector_id": connector_id,
        "quota_window": window,
        "calls_used": calls_used,
        "calls_limit": daily_limit,
        "finale_reserve": finale_reserve,
        "dev_budget": dev_budget,
        "dev_remaining": max(0, dev_budget - calls_used),
        "total_remaining": max(0, daily_limit - calls_used),
        "replay_hits": replay_hits,
        "blocked_calls": blocked_calls,
        "calls_saved_pct": calls_saved_pct,
        "replay_cache_entries": int(cache_agg["entries"] or 0) if cache_agg else 0,
        "replay_cache_raw_bytes": total_raw,
        "replay_cache_compressed_bytes": total_comp,
        "replay_cache_compression_ratio": round(total_raw / max(1, total_comp), 2) if total_comp > 0 else 0.0,
        "lifetime_cache_hits": int(cache_agg["lifetime_cache_hits"] or 0) if cache_agg else 0,
        "by_endpoint": [
            {
                "endpoint_name": r["endpoint_name"],
                "calls_used": int(r["calls_used"] or 0),
                "replay_hits": int(r["replay_hits"] or 0),
                "blocked_calls": int(r["blocked_calls"] or 0),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ],
    }


def get_connector_quota_status(connector_id: str) -> dict[str, Any]:
    """Return today's atomic call-quota usage, finale reserve protection, and replay-cache savings."""
    with _CONNECTOR_LOCK:
        cfg = _CONNECTORS.get(connector_id)
        if cfg is None:
            raise LookupError(f"Unknown connector '{connector_id}'.")
    return _get_connector_quota_status_for_cfg(cfg)


def list_replay_cache(connector_id: str, *, limit: int = 50) -> dict[str, Any]:
    """List recorded/replayed cache metadata for a connector (never returns secrets or raw blobs)."""
    with _CONNECTOR_LOCK:
        if connector_id not in _CONNECTORS:
            raise LookupError(f"Unknown connector '{connector_id}'.")
    cat_repo.ensure_schema()
    now_iso = _now()
    lim = max(1, min(200, int(limit)))
    with connect() as conn:
        rows = conn.execute(
            """SELECT cache_key, connector_id, endpoint_name, request_params_json, http_status,
                      raw_bytes, compressed_bytes, latency_ms, recorded_at, expires_at,
                      hit_count, last_replayed_at, is_fixture_seed
               FROM prism_connector_replay_cache
               WHERE connector_id = ?
               ORDER BY recorded_at DESC
               LIMIT ?""",
            (connector_id, lim),
        ).fetchall()
    items = []
    for r in rows:
        try:
            params = json.loads(r["request_params_json"]) if r["request_params_json"] else {}
        except Exception:
            params = {}
        raw_b = int(r["raw_bytes"] or 0)
        comp_b = int(r["compressed_bytes"] or 0)
        items.append({
            "cache_key": r["cache_key"],
            "connector_id": r["connector_id"],
            "endpoint_name": r["endpoint_name"],
            "request_params": _scrub_sensitive(params),
            "http_status": int(r["http_status"]),
            "raw_bytes": raw_b,
            "compressed_bytes": comp_b,
            "compression_ratio": round(raw_b / max(1, comp_b), 2) if comp_b > 0 else 0.0,
            "latency_ms": int(r["latency_ms"] or 0),
            "recorded_at": r["recorded_at"],
            "expires_at": r["expires_at"],
            "is_expired": bool(r["expires_at"] and str(r["expires_at"]) <= now_iso),
            "hit_count": int(r["hit_count"] or 0),
            "last_replayed_at": r["last_replayed_at"],
            "is_fixture_seed": bool(r["is_fixture_seed"]),
        })
    return {
        "connector_id": connector_id,
        "count": len(items),
        "items": items,
    }


def clear_replay_cache(
    connector_id: str,
    *,
    include_fixtures: bool = False,
    actor: str = "operator",
) -> dict[str, Any]:
    """Purge cached replay responses for a connector (preserves fixture seeds by default)."""
    with _CONNECTOR_LOCK:
        if connector_id not in _CONNECTORS:
            raise LookupError(f"Unknown connector '{connector_id}'.")
    cat_repo.ensure_schema()
    now_iso = _now()
    with connect(immediate=True) as conn:
        if include_fixtures:
            cur = conn.execute(
                "DELETE FROM prism_connector_replay_cache WHERE connector_id = ?",
                (connector_id,),
            )
        else:
            cur = conn.execute(
                "DELETE FROM prism_connector_replay_cache WHERE connector_id = ? AND is_fixture_seed = 0",
                (connector_id,),
            )
        deleted = int(cur.rowcount or 0)
        cat_repo._audit(
            conn,
            "supplier_connector",
            connector_id,
            "clear_replay_cache",
            None,
            {"deleted_entries": deleted, "include_fixtures": bool(include_fixtures)},
            now_iso,
            actor=actor,
        )
    if connector_id == "tbo-staging-api":
        with _DIRECTORY_LOCK:
            _DIRECTORIES.clear()
    return {
        "connector_id": connector_id,
        "deleted_entries": deleted,
        "include_fixtures": bool(include_fixtures),
    }


def _tbo_body_status(payload: Any) -> tuple[int | None, str | None]:
    """Return TBO's in-body `Status.Code` / `Status.Description`.

    The TBO Holidays Hotel API answers errors (bad credentials, no availability, validation failures)
    with HTTP 200 and the real outcome in `{"Status": {"Code": ..., "Description": ...}}`; `200` is success.
    Unknown shapes return `(None, None)` so non-TBO payloads keep the plain HTTP-status handling.
    """
    status = payload.get("Status") if isinstance(payload, dict) else None
    if not isinstance(status, dict):
        return None, None
    code = status.get("Code")
    try:
        code_int = int(code) if code is not None and not isinstance(code, bool) else None
    except (TypeError, ValueError):
        code_int = None
    description = status.get("Description")
    return code_int, (str(description)[:200] if description is not None else None)


def _execute_tbo_http_request(
    cfg: SupplierConnectorConfig,
    *,
    endpoint: str,
    search_params: dict[str, Any],
    automatic: bool = False,
) -> tuple[int, dict[str, Any], dict[str, Any], int]:
    """Execute one bounded, retry-safe live HTTP call to TBO Staging (max 1 retry on 502/503; NEVER retry 429)."""
    import httpx

    base_url = _hotel_base_url()
    if not base_url:
        raise RuntimeError("A secure HTTPS staging URL is required.")
    ep_key = str(endpoint or "hotel_search").strip().lower()
    env_path_name, default_path = _TBO_ENDPOINT_PATHS.get(ep_key, ("", f"/{ep_key.lstrip('/')}"))
    rel_path = os.environ.get(env_path_name, default_path).strip() if env_path_name else default_path
    url = f"{base_url}/{rel_path.lstrip('/')}"

    api_key = os.environ.get("PRISM_TBO_STAGING_API_KEY", "").strip()
    username = os.environ.get("PRISM_TBO_STAGING_USERNAME", "").strip()
    password = os.environ.get("PRISM_TBO_STAGING_PASSWORD", "").strip()
    auth_mode = os.environ.get("PRISM_TBO_STAGING_AUTH_MODE", "bearer").strip().lower()

    headers: dict[str, str] = {"Accept": "application/json", "Content-Type": "application/json"}
    auth_tuple: tuple[str, str] | None = None
    if auth_mode == "basic" or (username and password and not api_key):
        auth_tuple = (username, password)
    elif auth_mode == "api_key_header" and api_key:
        headers["X-API-Key"] = api_key
    elif api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    safe_body = _scrub_sensitive(dict(search_params or {}))
    timeout_sec = max(1.0, float(cfg.timeout_ms) / 1000.0)
    started = time.perf_counter()

    with httpx.Client(timeout=min(timeout_sec, 6) if automatic else timeout_sec) as client:
        for attempt in range(1 if automatic else 2):
            resp = client.post(url, json=safe_body, headers=headers, auth=auth_tuple)
            latency_ms = int(round((time.perf_counter() - started) * 1000.0))
            if not automatic and resp.status_code in (502, 503) and attempt == 0:
                time.sleep(0.35)
                continue
            resp_headers = _scrub_sensitive(dict(resp.headers))
            try:
                parsed = resp.json()
                if not isinstance(parsed, dict):
                    parsed = {"records": parsed}
            except Exception:
                parsed = {"raw_text_preview": resp.text[:400]}
            return resp.status_code, resp_headers, _scrub_sensitive(parsed), latency_ms

    return 503, {}, {"error": "upstream_unavailable"}, int(round((time.perf_counter() - started) * 1000.0))


def _ensure_supplier_and_log_event(
    cfg: SupplierConnectorConfig,
    *,
    event_type: str,
    latency_ms: int,
    status_code: str,
    details: dict[str, Any],
    is_synthetic: bool | None = None,
) -> None:
    """Persist supplier metadata (zero secrets) and log operational event into Trust Radar."""
    cat_repo.ensure_schema()
    now = _now()
    # Defensive recursive secret scrubbing before any DB write (AC-26.02)
    safe_details = _scrub_sensitive(dict(details or {}))
    is_live_mode = cfg.mode in ("authorized_live", "tbo_staging")
    syn_flag = (0 if is_live_mode else 1) if is_synthetic is None else (1 if is_synthetic else 0)
    with connect(immediate=True) as conn:
        row = conn.execute(
            "SELECT supplier_id FROM prism_suppliers WHERE name = ? OR supplier_id = ? LIMIT 1",
            (cfg.supplier_name, cfg.supplier_id),
        ).fetchone()
        resolved_supplier_id = row["supplier_id"] if row else cfg.supplier_id
        if row is None:
            conn.execute(
                """INSERT INTO prism_suppliers
                   (supplier_id, supplier_code, name, adapter_name, integration_type,
                    data_source_type, active, last_synced_at, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                (
                    resolved_supplier_id,
                    cfg.connector_id.replace("-", "_"),
                    cfg.supplier_name,
                    cfg.adapter_name,
                    "rest_api" if is_live_mode else "simulated_feed",
                    "authorized_live" if is_live_mode else "synthetic",
                    now,
                    now,
                    now,
                ),
            )
        else:
            conn.execute(
                "UPDATE prism_suppliers SET last_synced_at = ?, updated_at = ? WHERE supplier_id = ?",
                (now, now, resolved_supplier_id),
            )
        conn.execute(
            """INSERT INTO prism_supplier_operational_events
               (supplier_id, destination_id, event_type, offer_id, latency_ms, price_delta_inr, status_code, details_json, is_synthetic, occurred_at)
               VALUES (?, NULL, ?, NULL, ?, NULL, ?, ?, ?, ?)""",
            (
                resolved_supplier_id,
                event_type,
                max(0, int(latency_ms)),
                status_code,
                json.dumps(safe_details, sort_keys=True),
                syn_flag,
                now,
            ),
        )


def _connector_meta_key(connector_id: str) -> str:
    return f"connector_runtime:{connector_id}"


def _default_sync_status(cfg: SupplierConnectorConfig) -> tuple[str, str]:
    if cfg.mode == "authorized_live":
        return "unconfigured", "unconfigured_live"
    if cfg.mode == "tbo_staging":
        return "ready_for_replay", "replay_ready"
    return "never_synced", "never_synced"


def _hydrate_connector_from_db(cfg: SupplierConnectorConfig) -> None:
    """Hydrate cross-worker circuit-breaker & token-bucket state from SQLite `prism_catalogue_meta` (Wave 3 O7)."""
    cat_repo.ensure_schema()
    with connect() as conn:
        raw = cat_repo._get_meta(conn, _connector_meta_key(cfg.connector_id))
    def_status, def_fresh = _default_sync_status(cfg)
    if not raw:
        cfg.rate_limiter.restore_state(None)
        cfg.circuit_breaker.restore_state(None)
        cfg.last_verified_at = None
        cfg.last_sync_status = def_status
        cfg.freshness_state = def_fresh
        cfg.last_cursor = None
        return
    try:
        state = json.loads(raw)
    except Exception:
        return
    cfg.rate_limiter.restore_state(state.get("rate_limiter"))
    cfg.circuit_breaker.restore_state(state.get("circuit_breaker"))
    cfg.last_verified_at = state.get("last_verified_at")
    cfg.last_sync_status = state.get("last_sync_status") or def_status
    cfg.freshness_state = state.get("freshness_state") or def_fresh
    cfg.last_cursor = state.get("last_cursor")


def _persist_connector_to_db(cfg: SupplierConnectorConfig) -> None:
    """Persist connector circuit-breaker & token-bucket controls to SQLite for multi-worker consistency (Wave 3 O7)."""
    cat_repo.ensure_schema()
    payload = json.dumps({
        "rate_limiter": cfg.rate_limiter.snapshot_state(),
        "circuit_breaker": cfg.circuit_breaker.snapshot_state(),
        "last_verified_at": cfg.last_verified_at,
        "last_sync_status": cfg.last_sync_status,
        "freshness_state": cfg.freshness_state,
        "last_cursor": cfg.last_cursor,
    }, sort_keys=True)
    with connect(immediate=True) as conn:
        cat_repo._set_meta(conn, _connector_meta_key(cfg.connector_id), payload, _now())


def _serialize_connector(cfg: SupplierConnectorConfig) -> dict[str, Any]:
    configured = _credentials_configured(cfg)
    rollout = cfg.rollout_flag
    if cfg.mode == "authorized_live" and configured:
        rollout = "live_enabled"
    elif cfg.mode == "tbo_staging" and configured:
        rollout = "live_and_replay_enabled"
    out: dict[str, Any] = {
        "connector_id": cfg.connector_id,
        "supplier_name": cfg.supplier_name,
        "supplier_id": cfg.supplier_id,
        "kind": cfg.kind,
        "adapter_name": cfg.adapter_name,
        "mode": cfg.mode,
        "capabilities": dict(cfg.capabilities),
        "credentials_configured": configured,
        "required_env_var_names": list(cfg.required_env_vars),  # names only, NEVER values!
        "rollout_flag": rollout,
        "timeout_ms": cfg.timeout_ms,
        "rate_limiter": cfg.rate_limiter.status(),
        "circuit_breaker": cfg.circuit_breaker.status(),
        "last_verified_at": cfg.last_verified_at,
        "last_sync_status": cfg.last_sync_status,
        "freshness_state": cfg.freshness_state,
        "last_cursor": cfg.last_cursor,
        "booking_payment_note": "Booking & payment processing requires separate commercial and PCI/security onboarding (FR-26.04).",
    }
    if cfg.mode == "tbo_staging":
        out["quota"] = _get_connector_quota_status_for_cfg(cfg)
    return out


def list_connectors() -> dict[str, Any]:
    """List all registered supplier connectors, capabilities, circuit/rate states & freshness without secrets."""
    with _CONNECTOR_LOCK:
        items = []
        for cfg in _CONNECTORS.values():
            _hydrate_connector_from_db(cfg)
            items.append(_serialize_connector(cfg))
    return {
        "connectivity_version": CONNECTIVITY_VERSION,
        "demo_has_no_live_side_effects": True,
        "connectors": items,
    }


def reset_connector_controls(connector_id: str, *, actor: str = "operator") -> dict[str, Any]:
    """Reset a connector's circuit breaker and token bucket after recovery."""
    with _CONNECTOR_LOCK:
        cfg = _CONNECTORS.get(connector_id)
        if cfg is None:
            raise LookupError(f"Unknown connector '{connector_id}'.")
        _hydrate_connector_from_db(cfg)
        cfg.circuit_breaker.reset()
        cfg.rate_limiter.reset()
        if cfg.mode == "sandbox_contract":
            cfg.freshness_state = "ready_after_reset"
        elif cfg.mode == "tbo_staging":
            cfg.freshness_state = "replay_ready"
        else:
            cfg.freshness_state = "unconfigured_live"
        cfg.last_sync_status = "circuit_reset"
        _persist_connector_to_db(cfg)
        serialized = _serialize_connector(cfg)
    cat_repo.ensure_schema()
    with connect(immediate=True) as conn:
        cat_repo._audit(conn, "supplier_connector", connector_id, "reset_circuit", None, {"state": "closed"}, _now(), actor=actor)
    return serialized


def _attach_tbo_search_context(
    payload: Any,
    search_params: dict[str, Any] | None,
    *,
    recorded_at: str | None,
    quote_source: str,
) -> Any:
    """Stamp a TBO `/Search` response with the request context its rates depend on (never overwriting payload keys).

    TBO prices a room for one stay (CheckIn..CheckOut, PaxRooms) and does not echo that stay back, so PRISM keeps it
    beside the response; the adapter then binds each rate to exactly those nights. `RecordedAt` is when PRISM
    fetched the response, and `quote_source` says whether it came from the live API or sample data.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("HotelResult"), list):
        return payload
    params = search_params if isinstance(search_params, dict) else {}
    context: dict[str, Any] = {"quote_source": quote_source}
    if recorded_at:
        context["RecordedAt"] = recorded_at
    for key in ("CheckIn", "CheckOut"):
        if params.get(key):
            context[key] = str(params[key])
    pax_rooms = params.get("PaxRooms")
    if isinstance(pax_rooms, list) and pax_rooms and all(isinstance(r, dict) for r in pax_rooms):
        context["requested_rooms"] = len(pax_rooms)
        adults = pax_rooms[0].get("Adults")
        if isinstance(adults, int) and not isinstance(adults, bool) and adults > 0:
            context["requested_adults"] = adults
    missing = {k: v for k, v in context.items() if k not in payload}
    return {**payload, **missing} if missing else payload


# Only the decoded hotel lookup is memoized. SQLite controls row existence, version and TTL.
_MAX_DIRECTORY_BYTES = 8 * 1024 * 1024  # uncompressed JSON per retained directory
_DIRECTORIES: OrderedDict[tuple, dict[str, dict]] = OrderedDict()
_DIRECTORY_LOCK = threading.Lock()


def _directory_key(cache_key: str, recorded_at: str) -> tuple:
    path = db_path()
    return str(path), _file_identity(path), cache_key, recorded_at


def _remember_directory(key: tuple, payload: dict, *, retain: bool = True) -> dict[str, dict]:
    hotels = payload.get("Hotels") or payload.get("HotelDetails")
    index = {}
    for row in hotels if isinstance(hotels, list) else ():
        if isinstance(row, dict) and (code := str(row.get("HotelCode") or "").strip()):
            index.setdefault(code, row)
    if retain:
        with _DIRECTORY_LOCK:
            _DIRECTORIES[key] = index
            _DIRECTORIES.move_to_end(key)
            while len(_DIRECTORIES) > 4:
                _DIRECTORIES.popitem(last=False)
    return index


def _hotel_directories(connector_id: str, city_code: str, *, offline: bool, cache_key: str | None = None):
    """Yield the requested city or, for code-only searches, lazily try the five latest directories."""
    cat_repo.ensure_schema()
    where = ["connector_id = ?", "endpoint_name = 'hotel_static'"]
    args = [connector_id]
    if cache_key is not None:
        where.append("cache_key = ?")
        args.append(cache_key)
    if city_code:
        where.append("CAST(json_extract(request_params_json, '$.CityCode') AS TEXT) = ?")
        args.append(city_code)
    if not offline:
        where.append("is_fixture_seed = 0 AND (expires_at IS NULL OR expires_at > ?)")
        args.append(_now())
    with connect() as conn:
        rows = conn.execute(
            f"""SELECT cache_key, recorded_at, raw_bytes FROM prism_connector_replay_cache
                WHERE {" AND ".join(where)} ORDER BY recorded_at DESC LIMIT ?""",
            (*args, 1 if city_code else 5),
        ).fetchall()
    for row in rows:
        key = _directory_key(row["cache_key"], row["recorded_at"])
        with _DIRECTORY_LOCK:
            index = _DIRECTORIES.get(key)
            if index is not None:
                _DIRECTORIES.move_to_end(key)
        if index is None:
            payload = _load_replay_body(row["cache_key"], recorded_at=row["recorded_at"])
            if not isinstance(payload, dict):
                continue
            index = _remember_directory(key, payload, retain=row["raw_bytes"] <= _MAX_DIRECTORY_BYTES)
        yield index


def cached_tbo_hotel_codes(
    connector_id: str, city_code: str, *, cache_key: str | None = None, offline: bool = False, limit: int | None = None,
) -> list[str]:
    """Distinct codes in supplier order, optionally pinned to one exact static-directory request."""
    city = str(city_code or "").strip()
    if not city:
        return []
    directory = next(_hotel_directories(connector_id, city, offline=offline, cache_key=cache_key), {})
    return list(islice(directory, limit))


def _enrich_tbo_hotel_results_from_static_cache(
    connector_id: str,
    payload: dict[str, Any],
    search_params: dict[str, Any],
    *,
    offline: bool = False,
) -> dict[str, Any]:
    """Hydrate TBO `/Search` HotelResult rows with cached `/TBOHotelCodeList` static metadata (0 extra API calls)."""
    hotel_results = payload.get("HotelResult")
    if not isinstance(hotel_results, list) or not hotel_results:
        return payload

    # Propagate requested adult count from TBO PaxRooms when room entries omit MaxOccupancy
    pax_rooms = search_params.get("PaxRooms")
    if isinstance(pax_rooms, list) and pax_rooms and isinstance(pax_rooms[0], dict):
        adults = pax_rooms[0].get("Adults")
        if isinstance(adults, int) and adults > 0 and "requested_adults" not in payload:
            payload = {**payload, "requested_adults": adults}

    # Check if HotelResult entries already carry HotelName (e.g. shadow_fixture or pre-hydrated payloads)
    missing_codes = {
        str(h["HotelCode"])
        for h in hotel_results
        if isinstance(h, dict) and h.get("HotelCode") and not h.get("HotelName")
    }
    if not missing_codes or isinstance(payload.get("static_hotels_by_code"), dict):
        return payload

    city = str(search_params.get("CityCode") or "").strip()
    matched_static: dict[str, dict[str, Any]] = {}
    for directory in _hotel_directories(connector_id, city, offline=offline):
        for code in missing_codes - matched_static.keys():
            if code in directory:
                matched_static[code] = deepcopy(directory[code])
        if len(matched_static) == len(missing_codes):
            break

    if matched_static:
        payload = {**payload, "static_hotels_by_code": matched_static}
    return payload


# TBO Hotel `/Search` request contract: HotelCodes (max 100 per call), CheckIn, CheckOut, GuestNationality,
# PaxRooms[{Adults, Children, ChildrenAges}], ResponseTime, IsDetailedResponse, Filters. CityCode is not a
# Search field: a CityCode-only request is resolved to HotelCodes from the cached `/TBOHotelCodeList` response.
TBO_SEARCH_MAX_HOTEL_CODES = 100
_TBO_SEARCH_DEFAULTS: dict[str, Any] = {
    "ResponseTime": 23.0,
    "IsDetailedResponse": True,
    "Filters": {"Refundable": False, "NoOfRooms": 0, "MealType": "All"},
}


def normalize_tbo_hotel_search_params(
    connector_id: str, params: dict[str, Any], *, outbound: bool
) -> dict[str, Any]:
    """Shape operator search params into a valid TBO `/Search` body (also the replay cache key).

    Resolves a CityCode-only request to the first 100 cached hotel codes of that city, drops CityCode,
    accepts `ChildAges` as an alias of `ChildrenAges`, and fills TBO's ResponseTime / IsDetailedResponse /
    Filters defaults. Params that are not a Search body (no HotelCodes after resolution) are returned as is,
    except that an outbound call (`outbound=True`) with an unresolvable CityCode raises ValueError instead of
    spending a quota call on a request TBO rejects.
    """
    out = dict(params)
    codes_raw = out.get("HotelCodes")
    if isinstance(codes_raw, (list, tuple)):
        codes_raw = ",".join(str(c) for c in codes_raw)
    codes = [c.strip() for c in str(codes_raw or "").split(",") if c.strip()]
    city = str(out.get("CityCode") or "").strip()
    if not codes and city:
        codes = cached_tbo_hotel_codes(connector_id, city, offline=not outbound, limit=TBO_SEARCH_MAX_HOTEL_CODES)
        if not codes:
            if outbound:
                raise ValueError(
                    f"TBO Search needs HotelCodes. No hotel list is cached for CityCode {city}: run the "
                    "hotel_static (TBOHotelCodeList) endpoint for that city first, or enter hotel codes."
                )
            return out
    if not codes:
        return out
    if len(codes) > TBO_SEARCH_MAX_HOTEL_CODES:
        raise ValueError(f"TBO Search accepts at most {TBO_SEARCH_MAX_HOTEL_CODES} hotel codes per call; got {len(codes)}.")
    out.pop("CityCode", None)
    out["HotelCodes"] = ",".join(codes)
    rooms = out.get("PaxRooms")
    if isinstance(rooms, list):
        fixed = []
        for room in rooms:
            if not isinstance(room, dict):
                fixed.append(room)
                continue
            r = dict(room)
            if "ChildrenAges" not in r and "ChildAges" in r:
                r["ChildrenAges"] = r.pop("ChildAges")
            r.setdefault("Children", 0)
            r.setdefault("ChildrenAges", [])
            fixed.append(r)
        out["PaxRooms"] = fixed
    for key, value in _TBO_SEARCH_DEFAULTS.items():
        out.setdefault(key, dict(value) if isinstance(value, dict) else value)
    return out


def _replay_payload(cached: dict[str, Any], endpoint: str) -> Any:
    """Cached response as it should be re-ingested: search context restored from the cached request (deterministic)."""
    if endpoint != "hotel_search":
        return cached["payload"]
    payload = _attach_tbo_search_context(
        cached["payload"],
        cached.get("request_params"),
        recorded_at=cached.get("recorded_at"),
        quote_source="sample_fixture" if cached.get("is_fixture_seed") else "live",
    )
    return _enrich_tbo_hotel_results_from_static_cache(
        cached["connector_id"], payload, cached.get("request_params") or {}, offline=True,
    )


def _sync_tbo_staging(
    cfg: SupplierConnectorConfig,
    *,
    mode: str = "replay_only",
    endpoint: str = "hotel_search",
    search_params: dict[str, Any] | None = None,
    allow_finale_reserve: bool = False,
    simulate_fault: str | None = None,
    actor: str = "operator",
    http_fetcher: Callable[[str, dict[str, Any]], tuple[int, dict[str, Any], dict[str, Any], int]] | None = None,
    force_reingest: bool = False,
    automatic: bool = False,
) -> dict[str, Any]:
    """Quota-guarded, replay-cached TBO Staging multi-supplier sync (`shadow_fixture`, `replay_only`, `cache_first`, `live_refresh`)."""
    req_mode = str(mode or "replay_only").strip().lower()
    if req_mode not in {"shadow_fixture", "replay_only", "cache_first", "live_refresh"}:
        raise ValueError(f"Unsupported TBO staging sync mode '{mode}'. Use shadow_fixture, replay_only, cache_first, or live_refresh.")
    ep = str(endpoint or "hotel_search").strip().lower()
    safe_params = _scrub_sensitive(dict(search_params or {}))
    # Replays also look under the params exactly as given, for responses cached before normalization existed.
    raw_params = safe_params
    if ep == "hotel_search" and req_mode != "shadow_fixture" and safe_params:
        safe_params = normalize_tbo_hotel_search_params(
            cfg.connector_id, safe_params, outbound=req_mode in {"cache_first", "live_refresh"}
        )
    daily_limit = _daily_limit_for(cfg)
    finale_reserve = _finale_reserve_for(cfg, daily_limit)

    with prism_span("prism.tbo_staging.sync", {"mode": req_mode, "endpoint": ep}):
        # Mode 1: Shadow 70-supplier + 150 Burj Khalifa stress fixture (0 outbound API calls!)
        if req_mode == "shadow_fixture":
            started = time.perf_counter()
            seed_val = int(safe_params.get("seed", 2026))
            sup_count = int(safe_params.get("hotel_suppliers", 70))
            burj_count = int(safe_params.get("burj_variants", 150))
            include_bad = bool(safe_params.get("include_malformed", True))
            stress = build_tbo_stress_payload(
                seed=seed_val,
                hotel_suppliers=sup_count,
                burj_variants=burj_count,
                include_malformed=include_bad,
            )
            cache_meta = _put_replay_cache_entry(
                connector_id=cfg.connector_id,
                endpoint_name=ep,
                search_params=safe_params or {"scenario": "tbo_70_supplier_150_burj_stress"},
                http_status=200,
                response_headers={"x-prism-source": "shadow_fixture"},
                payload=stress["payload"],
                latency_ms=1,
                is_fixture_seed=True,
            )
            # Ingest exactly what a replay of this seed rebuilds, and record it: the first replay is then a no-op.
            seeded = {
                "connector_id": cfg.connector_id,
                "payload": _scrub_sensitive(stress["payload"]),
                "request_params": safe_params or {"scenario": "tbo_70_supplier_150_burj_stress"},
                "recorded_at": cache_meta["recorded_at"],
                "is_fixture_seed": True,
            }
            ingest_res = ingest_batch(
                _replay_payload(seeded, ep),
                source_name=f"connector:{cfg.connector_id}:shadow_fixture",
                adapter_name=cfg.adapter_name,
                data_mode="sample_feed",
                policy="strict",
            )
            _record_replay_ingest(cache_meta["cache_key"], _replay_fingerprint(cache_meta), ingest_res)
            latency_ms = int(round((time.perf_counter() - started) * 1000.0))
            now = _now()
            cfg.circuit_breaker.record_success()
            cfg.freshness_state = "verified_shadow_fixture"
            cfg.last_sync_status = "ok_shadow_fixture"
            cfg.last_verified_at = now
            _ensure_supplier_and_log_event(
                cfg,
                event_type="search_succeeded",
                latency_ms=latency_ms,
                status_code="200",
                details={"mode": req_mode, "endpoint": ep, "summary": stress["summary"]},
                is_synthetic=True,
            )
            _persist_connector_to_db(cfg)
            counts = ingest_res.get("counts") or {}
            return {
                "connector_id": cfg.connector_id,
                "status": "ok",
                "mode": req_mode,
                "source": "shadow_fixture",
                "endpoint": ep,
                "freshness_state": cfg.freshness_state,
                "last_verified_at": now,
                "live_side_effects": False,
                "live_api_calls_used": 0,
                "cache_hit": False,
                "cache": cache_meta,
                "stress_summary": stress["summary"],
                "ingestion": {
                    "run_id": ingest_res.get("run_id"),
                    "inserted": counts.get("inserted", 0),
                    "updated": counts.get("updated", 0),
                    "unchanged": counts.get("unchanged", 0),
                    "quarantined": counts.get("quarantined", 0),
                    "catalogue_revision": ingest_res.get("catalogue_revision"),
                },
                "quota": get_connector_quota_status(cfg.connector_id),
                "connector": _serialize_connector(cfg),
            }

        cache_lookup_params = safe_params or (
            {"scenario": "tbo_70_supplier_150_burj_stress"} if req_mode == "replay_only" else {}
        )
        cache_key = _build_replay_cache_key(cfg.connector_id, ep, cache_lookup_params)

        # Mode 2: Strict replay_only (ZERO outbound calls — ideal for development & finale demo!)
        if req_mode == "replay_only":
            cached = _get_replay_cache_entry(cache_key, ignore_expiry=True, load_body=False)
            if cached is None and raw_params and raw_params != safe_params:
                cached = _get_replay_cache_entry(
                    _build_replay_cache_key(cfg.connector_id, ep, raw_params), ignore_expiry=True, load_body=False
                )
            if cached is None and not safe_params:
                # Fallback to most recent recorded entry for this endpoint when caller sends empty params
                with connect() as conn:
                    latest = conn.execute(
                        """SELECT cache_key FROM prism_connector_replay_cache
                           WHERE connector_id = ? AND endpoint_name = ?
                           ORDER BY recorded_at DESC LIMIT 1""",
                        (cfg.connector_id, ep),
                    ).fetchone()
                if latest is not None:
                    cached = _get_replay_cache_entry(latest["cache_key"], ignore_expiry=True, load_body=False)
            if cached is None:
                return {
                    "connector_id": cfg.connector_id,
                    "status": "replay_cache_miss",
                    "mode": req_mode,
                    "source": "none",
                    "endpoint": ep,
                    "freshness_state": cfg.freshness_state,
                    "live_side_effects": False,
                    "live_api_calls_used": 0,
                    "cache_hit": False,
                    "message": (
                        "No recorded TBO Staging response exists in SQLite replay cache for these parameters. "
                        "Zero outbound calls made. Run mode='shadow_fixture' to seed the 70-supplier + 150 Burj "
                        "fixture or mode='cache_first' when staging credentials are active."
                    ),
                    "quota": get_connector_quota_status(cfg.connector_id),
                    "connector": _serialize_connector(cfg),
                }
            started = time.perf_counter()
            _record_replay_hit(cfg.connector_id, ep, calls_limit=daily_limit)
            should_ingest_rep = ep not in ("city_list", "hotel_static") or bool(safe_params.get("ingest_static"))
            reingest_skipped = False
            if should_ingest_rep:
                fingerprint = _replay_fingerprint(cached)
                ingest_res = _replay_reingest_skip_result(cached["cache_key"], fingerprint, force=force_reingest)
                if ingest_res is not None:
                    reingest_skipped = True
                else:
                    replay_payload = _replay_payload({**cached, "payload": _load_replay_body(cached["cache_key"])}, ep)
                    ingest_res = ingest_batch(
                        replay_payload,
                        source_name=f"connector:{cfg.connector_id}:replay",
                        adapter_name=cfg.adapter_name,
                        data_mode="sample_feed" if cached["is_fixture_seed"] else "live",
                        policy="strict",
                    )
                    _record_replay_ingest(cached["cache_key"], fingerprint, ingest_res)
            else:
                ingest_res = {"run_id": None, "counts": {}, "catalogue_revision": None}
            latency_ms = int(round((time.perf_counter() - started) * 1000.0))
            now = _now()
            cfg.freshness_state = "replayed_cache"
            cfg.last_sync_status = "ok_replay"
            cfg.last_verified_at = cached["recorded_at"]
            _ensure_supplier_and_log_event(
                cfg,
                event_type="search_succeeded",
                latency_ms=latency_ms,
                status_code="200",
                details={"mode": req_mode, "endpoint": ep, "cache_key": cached["cache_key"], "cache_hit": True},
                is_synthetic=cached["is_fixture_seed"],
            )
            _persist_connector_to_db(cfg)
            counts = ingest_res.get("counts") or {}
            return {
                "connector_id": cfg.connector_id,
                "status": "ok",
                "mode": req_mode,
                "source": "replay_cache",
                "endpoint": ep,
                "freshness_state": cfg.freshness_state,
                "last_verified_at": cfg.last_verified_at,
                "live_side_effects": False,
                "live_api_calls_used": 0,
                "cache_hit": True,
                "cache": {
                    "cache_key": cached["cache_key"],
                    "recorded_at": cached["recorded_at"],
                    "expires_at": cached["expires_at"],
                    "hit_count": cached["hit_count"],
                    "stale": cached["stale"],
                    "raw_bytes": cached["raw_bytes"],
                    "compressed_bytes": cached["compressed_bytes"],
                },
                "ingestion": {
                    "run_id": ingest_res.get("run_id"),
                    "inserted": counts.get("inserted", 0),
                    "updated": counts.get("updated", 0),
                    "unchanged": counts.get("unchanged", 0),
                    "quarantined": counts.get("quarantined", 0),
                    "catalogue_revision": ingest_res.get("catalogue_revision"),
                    "reingest_skipped": reingest_skipped,
                },
                "quota": get_connector_quota_status(cfg.connector_id),
                "connector": _serialize_connector(cfg),
            }

        # Mode 3: cache_first — check unexpired replay cache BEFORE spending any quota or network!
        if req_mode == "cache_first":
            cached = _get_replay_cache_entry(
                cache_key, load_body=False, allow_fixture=not automatic and ep not in ("hotel_static", "city_list"),
            )
            if cached is not None:
                started = time.perf_counter()
                _record_replay_hit(cfg.connector_id, ep, calls_limit=daily_limit)
                should_ingest_cf = ep not in ("city_list", "hotel_static") or bool(safe_params.get("ingest_static"))
                reingest_skipped = False
                if should_ingest_cf:
                    fingerprint = _replay_fingerprint(cached)
                    ingest_res = _replay_reingest_skip_result(cached["cache_key"], fingerprint, force=force_reingest)
                    if ingest_res is not None:
                        reingest_skipped = True
                    else:
                        replay_payload = _replay_payload({**cached, "payload": _load_replay_body(cached["cache_key"])}, ep)
                        ingest_res = ingest_batch(
                            replay_payload,
                            source_name=f"connector:{cfg.connector_id}:replay",
                            adapter_name=cfg.adapter_name,
                            data_mode="sample_feed" if cached["is_fixture_seed"] else "live",
                            policy="strict",
                        )
                        _record_replay_ingest(cached["cache_key"], fingerprint, ingest_res)
                else:
                    ingest_res = {"run_id": None, "counts": {}, "catalogue_revision": None}
                latency_ms = int(round((time.perf_counter() - started) * 1000.0))
                cfg.freshness_state = "replayed_cache"
                cfg.last_sync_status = "ok_replay"
                cfg.last_verified_at = cached["recorded_at"]
                _ensure_supplier_and_log_event(
                    cfg,
                    event_type="search_succeeded",
                    latency_ms=latency_ms,
                    status_code="200",
                    details={"mode": req_mode, "endpoint": ep, "cache_key": cached["cache_key"], "cache_hit": True},
                    is_synthetic=cached["is_fixture_seed"],
                )
                _persist_connector_to_db(cfg)
                counts = ingest_res.get("counts") or {}
                return {
                    "connector_id": cfg.connector_id,
                    "status": "ok",
                    "mode": req_mode,
                    "source": "replay_cache",
                    "endpoint": ep,
                    "freshness_state": cfg.freshness_state,
                    "last_verified_at": cfg.last_verified_at,
                    "live_side_effects": False,
                    "live_api_calls_used": 0,
                    "cache_hit": True,
                    "cache": {
                        "cache_key": cached["cache_key"],
                        "recorded_at": cached["recorded_at"],
                        "expires_at": cached["expires_at"],
                        "hit_count": cached["hit_count"],
                        "raw_bytes": cached["raw_bytes"],
                        "compressed_bytes": cached["compressed_bytes"],
                    },
                    "ingestion": {
                        "run_id": ingest_res.get("run_id"),
                        "inserted": counts.get("inserted", 0),
                        "updated": counts.get("updated", 0),
                        "unchanged": counts.get("unchanged", 0),
                        "quarantined": counts.get("quarantined", 0),
                        "catalogue_revision": ingest_res.get("catalogue_revision"),
                        "reingest_skipped": reingest_skipped,
                    },
                    "quota": get_connector_quota_status(cfg.connector_id),
                    "connector": _serialize_connector(cfg),
                }

        # Live path (`cache_first` miss OR `live_refresh`): verify credentials first!
        if not _credentials_configured(cfg):
            cfg.freshness_state = "unconfigured_live"
            cfg.last_sync_status = "blocked_unconfigured"
            _persist_connector_to_db(cfg)
            return {
                "connector_id": cfg.connector_id,
                "status": "unconfigured_live",
                "mode": req_mode,
                "endpoint": ep,
                "freshness_state": cfg.freshness_state,
                "live_side_effects": False,
                "live_api_calls_used": 0,
                "message": (
                    "TBO Staging credentials (PRISM_ENABLE_LIVE_CONNECTORS=true, PRISM_TBO_STAGING_BASE_URL, "
                    "and API key or username/password) are not configured. Zero outbound calls made."
                ),
                "quota": get_connector_quota_status(cfg.connector_id),
                "connector": _serialize_connector(cfg),
            }

        # Circuit breaker guard
        allowed, _cb_state = cfg.circuit_breaker.allow_request()
        if not allowed:
            cfg.freshness_state = "stale_fallback" if cfg.last_verified_at else "unavailable"
            cfg.last_sync_status = "circuit_open"
            _persist_connector_to_db(cfg)
            return {
                "connector_id": cfg.connector_id,
                "status": "circuit_open",
                "mode": req_mode,
                "endpoint": ep,
                "freshness_state": cfg.freshness_state,
                "last_verified_at": cfg.last_verified_at,
                "live_side_effects": False,
                "live_api_calls_used": 0,
                "fallback_preserves_existing_records": True,
                "message": "TBO Staging circuit breaker is OPEN. Existing cached catalogue preserved with 0 live calls.",
                "quota": get_connector_quota_status(cfg.connector_id),
                "connector": _serialize_connector(cfg),
            }

        # Token-bucket rate limiter guard
        if simulate_fault == "rate_limit":
            cfg.rate_limiter.exhaust()
        acquired, retry_after = cfg.rate_limiter.try_acquire()
        if not acquired:
            cfg.freshness_state = "stale_fallback" if cfg.last_verified_at else "rate_limited"
            cfg.last_sync_status = "rate_limited"
            _ensure_supplier_and_log_event(
                cfg, event_type="search_failed", latency_ms=5, status_code="429",
                details={"mode": req_mode, "endpoint": ep, "reason": "token_bucket_rate_limited"},
                is_synthetic=False,
            )
            _persist_connector_to_db(cfg)
            return {
                "connector_id": cfg.connector_id,
                "status": "rate_limited",
                "mode": req_mode,
                "endpoint": ep,
                "retry_after_sec": retry_after,
                "freshness_state": cfg.freshness_state,
                "live_side_effects": False,
                "live_api_calls_used": 0,
                "fallback_preserves_existing_records": True,
                "message": f"TBO Staging token-bucket rate limit active. Retry after {retry_after}s; 0 API calls spent.",
                "quota": get_connector_quota_status(cfg.connector_id),
                "connector": _serialize_connector(cfg),
            }

        # Atomic hard daily call-quota + finale reserve ledger check!
        slot = _reserve_quota_slot(
            cfg.connector_id,
            ep,
            calls_limit=daily_limit,
            finale_reserve=finale_reserve,
            allow_finale_reserve=allow_finale_reserve,
        )
        if not slot["granted"]:
            cfg.freshness_state = "quota_protected"
            cfg.last_sync_status = slot["reason"]
            _ensure_supplier_and_log_event(
                cfg,
                event_type="search_failed",
                latency_ms=2,
                status_code="429",
                details={"mode": req_mode, "endpoint": ep, "reason": slot["reason"], "calls_used": slot["calls_used"]},
                is_synthetic=False,
            )
            _persist_connector_to_db(cfg)
            return {
                "connector_id": cfg.connector_id,
                "status": slot["reason"],
                "mode": req_mode,
                "endpoint": ep,
                "freshness_state": cfg.freshness_state,
                "live_side_effects": False,
                "live_api_calls_used": 0,
                "fallback_preserves_existing_records": True,
                "message": (
                    f"Hard quota guard blocked live TBO Staging call ({slot['reason']}: "
                    f"{slot['calls_used']}/{slot['calls_limit']} used, finale reserve={slot['finale_reserve']}). "
                    "Use mode='replay_only' or set allow_finale_reserve=true during live judging."
                ),
                "quota": get_connector_quota_status(cfg.connector_id),
                "connector": _serialize_connector(cfg),
            }

        # Execute bounded live fetch (slot already atomically charged)
        try:
            if http_fetcher is not None:
                http_status, resp_headers, raw_payload, http_latency_ms = http_fetcher(ep, safe_params)
            else:
                http_status, resp_headers, raw_payload, http_latency_ms = _execute_tbo_http_request(
                    cfg, endpoint=ep, search_params=safe_params, automatic=automatic
                )
        except Exception as exc:
            new_cb = cfg.circuit_breaker.record_failure(type(exc).__name__)
            cfg.freshness_state = "stale_fallback" if cfg.last_verified_at else "unavailable"
            cfg.last_sync_status = "upstream_error"
            _ensure_supplier_and_log_event(
                cfg,
                event_type="timeout",
                latency_ms=cfg.timeout_ms,
                status_code="504",
                details={"mode": req_mode, "endpoint": ep, "circuit_state": new_cb, "error": type(exc).__name__},
                is_synthetic=False,
            )
            _persist_connector_to_db(cfg)
            return {
                "connector_id": cfg.connector_id,
                "status": "outage_timeout",
                "mode": req_mode,
                "endpoint": ep,
                "circuit_state": new_cb,
                "freshness_state": cfg.freshness_state,
                "live_side_effects": True,
                "live_api_calls_used": 1,
                "fallback_preserves_existing_records": True,
                "message": f"TBO Staging request failed ({type(exc).__name__}); circuit={new_cb}. Existing catalogue preserved.",
                "quota": get_connector_quota_status(cfg.connector_id),
                "connector": _serialize_connector(cfg),
            }

        if http_status == 429:
            cfg.freshness_state = "rate_limited"
            cfg.last_sync_status = "upstream_429"
            _ensure_supplier_and_log_event(
                cfg,
                event_type="search_failed",
                latency_ms=http_latency_ms,
                status_code="429",
                details={"mode": req_mode, "endpoint": ep, "reason": "upstream_429_no_retry"},
                is_synthetic=False,
            )
            _persist_connector_to_db(cfg)
            return {
                "connector_id": cfg.connector_id,
                "status": "rate_limited",
                "mode": req_mode,
                "endpoint": ep,
                "http_status": 429,
                "freshness_state": cfg.freshness_state,
                "live_side_effects": True,
                "live_api_calls_used": 1,
                "fallback_preserves_existing_records": True,
                "message": "TBO Staging returned HTTP 429 Too Many Requests (never retried automatically). Existing records preserved.",
                "quota": get_connector_quota_status(cfg.connector_id),
                "connector": _serialize_connector(cfg),
            }

        # TBO reports most failures as HTTP 200 + a non-200 in-body `Status.Code`; never cache or ingest those.
        supplier_code, supplier_message = _tbo_body_status(raw_payload)
        supplier_failed = http_status < 400 and supplier_code is not None and supplier_code != 200
        expected_list = {"city_list": "CityList", "hotel_static": "Hotels", "hotel_search": "HotelResult"}.get(ep)
        invalid_response = automatic and (
            not 200 <= http_status < 300 or not isinstance(raw_payload, dict)
            or not isinstance(raw_payload.get(expected_list), list)
        )
        if http_status >= 400 or supplier_failed or invalid_response:
            failure_code = supplier_code if supplier_failed else http_status
            new_cb = cfg.circuit_breaker.record_failure(f"HTTP {failure_code}") if failure_code >= 500 else cfg.circuit_breaker.status()["state"]
            cfg.freshness_state = "stale_fallback" if cfg.last_verified_at else "unavailable"
            cfg.last_sync_status = f"supplier_{failure_code}" if supplier_failed else f"http_{http_status}"
            _ensure_supplier_and_log_event(
                cfg,
                event_type="search_failed",
                latency_ms=http_latency_ms,
                status_code=str(failure_code),
                details={
                    "mode": req_mode,
                    "endpoint": ep,
                    "circuit_state": new_cb,
                    "http_status": http_status,
                    "supplier_status_code": supplier_code,
                    "supplier_message": supplier_message,
                },
                is_synthetic=False,
            )
            _persist_connector_to_db(cfg)
            detail = f"status {supplier_code} ({supplier_message})" if supplier_failed else f"HTTP {http_status}"
            return {
                "connector_id": cfg.connector_id,
                "status": "upstream_error",
                "mode": req_mode,
                "endpoint": ep,
                "http_status": http_status,
                "supplier_status_code": supplier_code,
                "supplier_message": supplier_message,
                "latency_ms": http_latency_ms,
                "circuit_state": new_cb,
                "freshness_state": cfg.freshness_state,
                "live_side_effects": True,
                "live_api_calls_used": 1,
                "fallback_preserves_existing_records": True,
                "message": f"TBO Staging returned {detail}. Nothing cached or ingested; existing records preserved.",
                "quota": get_connector_quota_status(cfg.connector_id),
                "connector": _serialize_connector(cfg),
            }

        # 2xx success: scrub, enrich search rows with cached static hotel directory, compress & cache!
        # Directory-only payloads are already scrubbed by _put_replay_cache_entry before persistence.
        should_ingest = ep not in ("city_list", "hotel_static") or bool(safe_params.get("ingest_static"))
        scrubbed_payload = _scrub_sensitive(raw_payload) if should_ingest else raw_payload
        if ep == "hotel_search":
            scrubbed_payload = _attach_tbo_search_context(
                scrubbed_payload, safe_params, recorded_at=_now(), quote_source="live"
            )
            scrubbed_payload = _enrich_tbo_hotel_results_from_static_cache(
                cfg.connector_id, scrubbed_payload, raw_params
            )
        cache_meta = _put_replay_cache_entry(
            connector_id=cfg.connector_id,
            endpoint_name=ep,
            search_params=safe_params,
            http_status=http_status,
            response_headers=resp_headers,
            payload=scrubbed_payload,
            latency_ms=http_latency_ms,
            is_fixture_seed=False,
        )
        ingest_started = time.perf_counter()
        if should_ingest:
            ingest_res = ingest_batch(
                scrubbed_payload,
                source_name=f"connector:{cfg.connector_id}:live",
                adapter_name=cfg.adapter_name,
                data_mode="live",
                policy="strict",
            )
            # The cached response is exactly what was just ingested: a later cache_first/replay of it is a no-op.
            _record_replay_ingest(cache_meta["cache_key"], _replay_fingerprint(cache_meta), ingest_res)
        else:
            ingest_res = {"run_id": None, "counts": {}, "catalogue_revision": None}
        ingest_ms = round((time.perf_counter() - ingest_started) * 1000.0, 2)
        now = _now()
        cfg.circuit_breaker.record_success()
        cfg.freshness_state = "verified_live"
        cfg.last_sync_status = "ok_live"
        cfg.last_verified_at = now
        _ensure_supplier_and_log_event(
            cfg,
            event_type="search_succeeded",
            latency_ms=http_latency_ms,
            status_code=str(http_status),
            details={"mode": req_mode, "endpoint": ep, "cache_key": cache_meta["cache_key"], "actor": actor},
            is_synthetic=False,
        )
        _persist_connector_to_db(cfg)
        counts = ingest_res.get("counts") or {}
        return {
            "connector_id": cfg.connector_id,
            "status": "ok",
            "mode": req_mode,
            "source": "live_tbo_staging",
            "endpoint": ep,
            "http_status": http_status,
            "http_latency_ms": http_latency_ms,
            "ingest_latency_ms": ingest_ms,
            "ingest_timings_ms": ingest_res.get("timings_ms"),
            "freshness_state": cfg.freshness_state,
            "last_verified_at": now,
            "live_side_effects": True,
            "live_api_calls_used": 1,
            "cache_hit": False,
            "cache": cache_meta,
            "ingestion": {
                "run_id": ingest_res.get("run_id"),
                "inserted": counts.get("inserted", 0),
                "updated": counts.get("updated", 0),
                "unchanged": counts.get("unchanged", 0),
                "quarantined": counts.get("quarantined", 0),
                "catalogue_revision": ingest_res.get("catalogue_revision"),
            },
            "quota": get_connector_quota_status(cfg.connector_id),
            "connector": _serialize_connector(cfg),
        }


def sync_connector(
    connector_id: str,
    *,
    simulate_fault: str | None = None,
    mode: str | None = None,
    endpoint: str = "hotel_search",
    search_params: dict[str, Any] | None = None,
    allow_finale_reserve: bool = False,
    actor: str = "operator",
    _http_fetcher: Callable[[str, dict[str, Any]], tuple[int, dict[str, Any], dict[str, Any], int]] | None = None,
    force_reingest: bool = False,
    automatic: bool = False,
) -> dict[str, Any]:
    """Execute a paginated, idempotent, rate-limited, circuit-breaker-protected connector sync (AC-26.01..03).

    For `tbo-staging-api`, supports quota-guarded modes (`replay_only`, `cache_first`, `live_refresh`,
    `shadow_fixture`) backed by V8 SQLite replay cache and atomic daily call-quota ledger.
    """
    with _CONNECTOR_LOCK:
        cfg = _CONNECTORS.get(connector_id)
        if cfg is None:
            raise LookupError(f"Unknown connector '{connector_id}'.")
        _hydrate_connector_from_db(cfg)

    if cfg.mode == "tbo_staging":
        result = _sync_tbo_staging(
            cfg,
            mode=mode or "replay_only",
            endpoint=endpoint,
            search_params=search_params,
            allow_finale_reserve=allow_finale_reserve,
            simulate_fault=simulate_fault,
            actor=actor,
            http_fetcher=_http_fetcher,
            force_reingest=force_reingest,
            automatic=automatic,
        )
        if result.get("endpoint") == "city_list" and result.get("status") == "ok":
            # The operator can choose a city without receiving the full supplier response.
            cache = result["cache"]
            body = _load_replay_body(cache["cache_key"], recorded_at=cache["recorded_at"])
            rows = body.get("CityList") if isinstance(body, dict) else None
            cities = {}
            for row in rows if isinstance(rows, list) else ():
                if not isinstance(row, dict) or not isinstance(row.get("Name"), str):
                    continue
                code = row.get("Code")
                if type(code) in (int, str) and str(code).strip() and row["Name"].strip():
                    cities.setdefault(str(code).strip(), row["Name"].strip())
            result["cities"] = [{"code": code, "name": name} for code, name in cities.items()]
        return result

    if cfg.mode == "authorized_live" and not _credentials_configured(cfg):
        cfg.freshness_state = "unconfigured_live"
        cfg.last_sync_status = "blocked_unconfigured"
        _persist_connector_to_db(cfg)
        return {
            "connector_id": connector_id,
            "status": "unconfigured_live",
            "freshness_state": "unconfigured_live",
            "live_side_effects": False,
            "message": (
                "Authorized live partner credentials and PRISM_ENABLE_LIVE_CONNECTORS=true are not configured. "
                "Demo/sample inventory remains active with zero outbound calls (AC-26.02)."
            ),
            "connector": _serialize_connector(cfg),
        }

    # 1. Circuit breaker guard (Playbook §20 / AC-26.03)
    allowed, cb_state = cfg.circuit_breaker.allow_request()
    if not allowed:
        cfg.freshness_state = "stale_fallback" if cfg.last_verified_at else "unavailable"
        cfg.last_sync_status = "circuit_open"
        _persist_connector_to_db(cfg)
        return {
            "connector_id": connector_id,
            "status": "circuit_open",
            "freshness_state": cfg.freshness_state,
            "last_verified_at": cfg.last_verified_at,
            "fallback_preserves_existing_records": True,
            "message": (
                "Supplier circuit breaker is OPEN due to consecutive outages. "
                "Serving prior verified records as stale fallback — no fake availability generated (AC-26.03)."
            ),
            "connector": _serialize_connector(cfg),
        }

    # 2. Token-bucket rate limiter guard (Playbook §20 / AC-26.01)
    if simulate_fault == "rate_limit":
        cfg.rate_limiter.exhaust()
    acquired, retry_after = cfg.rate_limiter.try_acquire()
    if not acquired:
        cfg.freshness_state = "stale_fallback" if cfg.last_verified_at else "rate_limited"
        cfg.last_sync_status = "rate_limited"
        _ensure_supplier_and_log_event(
            cfg, event_type="search_failed", latency_ms=12, status_code="429", details={"reason": "rate_limited"}
        )
        _persist_connector_to_db(cfg)
        return {
            "connector_id": connector_id,
            "status": "rate_limited",
            "retry_after_sec": retry_after,
            "freshness_state": cfg.freshness_state,
            "last_verified_at": cfg.last_verified_at,
            "fallback_preserves_existing_records": True,
            "message": f"Supplier rate limit reached (429). Retry after {retry_after}s; existing catalogue preserved.",
            "connector": _serialize_connector(cfg),
        }

    # 3. Simulated partner timeout / outage contract test (AC-26.03)
    if simulate_fault == "timeout":
        new_cb = cfg.circuit_breaker.record_failure(f"Upstream timeout after {cfg.timeout_ms}ms")
        cfg.freshness_state = "stale_fallback" if cfg.last_verified_at else "unavailable"
        cfg.last_sync_status = "timeout"
        _ensure_supplier_and_log_event(
            cfg, event_type="timeout", latency_ms=cfg.timeout_ms, status_code="504", details={"circuit_state": new_cb}
        )
        _persist_connector_to_db(cfg)
        return {
            "connector_id": connector_id,
            "status": "outage_timeout",
            "circuit_state": new_cb,
            "freshness_state": cfg.freshness_state,
            "last_verified_at": cfg.last_verified_at,
            "fallback_preserves_existing_records": True,
            "message": (
                f"Partner request timed out after {cfg.timeout_ms}ms (circuit: {new_cb}). "
                "Existing records preserved as stale fallback; zero fake availability emitted (AC-26.03)."
            ),
            "connector": _serialize_connector(cfg),
        }

    # 4. Paginated fetch & idempotent ingestion via existing PRISM ingestion pipeline (AC-26.01)
    started = time.perf_counter()
    pages = _SANDBOX_HOTEL_PAGES if cfg.kind == "hotel" else _SANDBOX_SIGHTSEEING_PAGES
    cursor: str | None = "page-1"
    collected_records: list[dict[str, Any]] = []
    pages_fetched = 0
    partial_errors: list[str] = []

    while cursor is not None:
        if simulate_fault == "partial_error" and pages_fetched >= 1:
            partial_errors.append(f"Partner returned 502 Bad Gateway on cursor '{cursor}'; page 1 records preserved.")
            break
        page_data = pages.get(cursor)
        if page_data is None:
            break
        collected_records.extend(page_data["records"])
        pages_fetched += 1
        cfg.last_cursor = cursor
        cursor = page_data.get("next_cursor")

    payload = {
        "hotels": collected_records if cfg.kind == "hotel" else [],
        "experiences": collected_records if cfg.kind == "experience" else [],
    }
    ingest_res = ingest_batch(
        payload,
        source_name=f"connector:{cfg.connector_id}",
        adapter_name=cfg.adapter_name,
        data_mode="sample_feed",
        policy="strict",
    )
    ingest_counts = ingest_res.get("counts") or {}
    latency_ms = int(round((time.perf_counter() - started) * 1000.0))
    now = _now()

    if partial_errors:
        cfg.freshness_state = "degraded_partial"
        cfg.last_sync_status = "partial_success"
        cfg.last_verified_at = now
        _ensure_supplier_and_log_event(
            cfg, event_type="search_failed", latency_ms=latency_ms, status_code="206", details={"partial_errors": partial_errors}
        )
        _persist_connector_to_db(cfg)
    else:
        cfg.circuit_breaker.record_success()
        cfg.freshness_state = "verified_sandbox"
        cfg.last_sync_status = "ok"
        cfg.last_verified_at = now
        _ensure_supplier_and_log_event(
            cfg, event_type="search_succeeded", latency_ms=latency_ms, status_code="200", details={"pages": pages_fetched}
        )
        _persist_connector_to_db(cfg)

    return {
        "connector_id": connector_id,
        "status": "partial_success" if partial_errors else "ok",
        "freshness_state": cfg.freshness_state,
        "last_verified_at": cfg.last_verified_at,
        "pages_fetched": pages_fetched,
        "records_fetched": len(collected_records),
        "partial_errors": partial_errors,
        "live_side_effects": False,
        "ingestion": {
            "run_id": ingest_res.get("run_id"),
            "inserted": ingest_counts.get("inserted", 0),
            "updated": ingest_counts.get("updated", 0),
            "unchanged": ingest_counts.get("unchanged", 0),
            "quarantined": ingest_counts.get("quarantined", 0),
            "catalogue_revision": ingest_res.get("catalogue_revision"),
        },
        "connector": _serialize_connector(cfg),
    }
