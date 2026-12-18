"""PRISM Feature #28 — Change-Aware Reoptimization & Dependency Cache (Playbook §25).

Reduces recalculation cost by reusing provably unchanged route matrices, schedule DP
layouts, and exact discovery fingerprints across related requests while falling back
automatically to full reoptimization whenever global bounds, dates, locks, or revisions
change (FR-28.01..04, AC-28.01..03).

Dependency Invalidation Contract (Playbook §25):
- Route Matrix Layer: keyed by (db_key, catalogue_revision, destination, hotel_pin).
  Survives budget, preference, lock, cancellation, and soft-DNA changes.
  Invalidates on structural/catalogue revision bump or hotel pin change.
- Schedule DP Layer: keyed by (db_key, catalogue_revision, destination, start_date, days,
  pace, max_daily_travel_cap, sorted_outings_signature).
  Survives cancellation, soft-DNA, budget, and same-property rate-plan changes.
  Invalidates on dates, duration, pace, hard daily-transit cap, or outing change.
- Discovery Fingerprint Layer: keyed by exact canonical SHA-256 `input_fingerprint`
  covering (db_key, catalogue_revision, destination, canonical_preferences, ranking_version).
  Guarantees 100% identical feasibility & objective results vs full solve (AC-28.01) and
  invalidates deterministically on any budget, lock, objective, or catalogue change (AC-28.02).
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future, wait
import gzip
from hashlib import sha256
import json
import threading
from typing import Any

from app.lib.catalog_identity import canonical_json
from app.prism.explanations import RANKING_VERSION
from app.prism.telemetry import prism_span

REOPT_VERSION = "prism-reopt-v1"
_MAX_DISCOVERY_CACHE = 64
_MAX_HTTP_FLIGHTS = 64
_HTTP_WAIT_SECONDS = 10
_MAX_SCHEDULE_CACHE = 4096
_MAX_ROUTE_CACHE = 8192
_HttpEntry = tuple[bytes, bytes, dict[str, Any]]


class DiscoveryBusy(Exception):
    """A new search would exceed capacity or waiting for another caller took too long."""


class ReoptimizationCache:
    """Thread-safe bounded dependency cache powering Feature #28 change-aware reoptimization."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Store lightweight top-level-isolated discovery payloads (O(1) put/get; zero 2.5MB deepcopy/re-parse!)
        self._discovery: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._discovery_dest: dict[str, str | None] = {}
        # Pre-encoded UTF-8 JSON bytes + pre-gzipped bytes + lightweight telemetry summary (O1 + B4)
        self._http_discovery: OrderedDict[str, _HttpEntry] = OrderedDict()
        self._http_dest: dict[str, str | None] = {}
        self._http_flights: dict[str, tuple[str, Future[_HttpEntry]]] = {}
        self._schedules: OrderedDict[tuple, Any] = OrderedDict()
        self._routes: OrderedDict[tuple, tuple[int, int | None]] = OrderedDict()
        self.stats = {
            "discovery_hits": 0,
            "discovery_misses": 0,
            "http_discovery_hits": 0,
            "http_discovery_misses": 0,
            "http_discovery_coalesced": 0,
            "schedule_hits": 0,
            "schedule_misses": 0,
            "route_hits": 0,
            "route_misses": 0,
        }

    @staticmethod
    def _clone_discovery_envelope(payload: dict[str, Any]) -> dict[str, Any]:
        """Shallow-isolate mutable envelope fields (top-level keys, diagnostics, solver_stats, plan lists) in O(1)."""
        cloned = dict(payload)
        if isinstance(payload.get("diagnostics"), list):
            cloned["diagnostics"] = list(payload["diagnostics"])
        if isinstance(payload.get("solver_stats"), dict):
            cloned["solver_stats"] = dict(payload["solver_stats"])
        if isinstance(payload.get("plans"), list):
            cloned["plans"] = [dict(p) for p in payload["plans"]]
        if isinstance(payload.get("recommended"), dict):
            cloned["recommended"] = dict(payload["recommended"])
        return cloned

    @staticmethod
    def _extract_telemetry_meta(payload: dict[str, Any]) -> dict[str, Any]:
        stats = payload.get("solver_stats") or {}
        plans = payload.get("plans") or []
        return {
            "status": payload.get("status", "FOUND"),
            "optimality_scope": payload.get("optimality_scope", "exact"),
            "pruned_count": payload.get("pruned_count", stats.get("pruned", 0)),
            "solver_stats": dict(stats),
            "feasible_count": len(plans),
            "ranking_version": payload.get("ranking_version"),
            "ranking_mode": payload.get("ranking_mode"),
            "match_algorithm_version": payload.get("match_algorithm_version"),
        }

    def clear(self, *, destination: str | None = None) -> None:
        with self._lock:
            if destination is None:
                self._discovery.clear()
                self._discovery_dest.clear()
                self._http_discovery.clear()
                self._http_dest.clear()
                self._http_flights.clear()
                self._schedules.clear()
                self._routes.clear()
                return
            norm_dest = destination.strip().lower()
            # Detach invalidated work. Existing callers finish against their original
            # revision, but a late result cannot repopulate the cache after a clear.
            for fp in [k for k, (d, _) in self._http_flights.items() if d == norm_dest]:
                self._http_flights.pop(fp)
            for fp in [k for k, d in self._discovery_dest.items() if d is None or d == norm_dest]:
                self._discovery.pop(fp, None)
                self._discovery_dest.pop(fp, None)
            for fp in [k for k, d in self._http_dest.items() if d is None or d == norm_dest]:
                self._http_discovery.pop(fp, None)
                self._http_dest.pop(fp, None)
            for k in [k for k in self._schedules if len(k) > 2 and str(k[2]).strip().lower() == norm_dest]:
                self._schedules.pop(k, None)
            for k in [k for k in self._routes if len(k) > 2 and str(k[2]).strip().lower() == norm_dest]:
                self._routes.pop(k, None)

    def get_discovery(self, fingerprint: str) -> dict[str, Any] | None:
        with prism_span("prism.reopt.cache_get", {"prism.cache_layer": "discovery"}) as span:
            with self._lock:
                val = self._discovery.get(fingerprint)
                if val is not None:
                    self._discovery.move_to_end(fingerprint)
                    self.stats["discovery_hits"] += 1
                    span.set_attribute("prism.cache_hit", True)
                    return self._clone_discovery_envelope(val)
                self.stats["discovery_misses"] += 1
                span.set_attribute("prism.cache_hit", False)
                return None

    def put_discovery(self, fingerprint: str, payload: dict[str, Any], *, destination: str | None = None) -> None:
        stored = self._clone_discovery_envelope(payload)
        dest_val = destination or (payload.get("preferences") or {}).get("destination")
        norm_dest = str(dest_val).strip().lower() if dest_val else None
        with self._lock:
            self._discovery[fingerprint] = stored
            self._discovery_dest[fingerprint] = norm_dest
            self._discovery.move_to_end(fingerprint)
            while len(self._discovery) > _MAX_DISCOVERY_CACHE:
                old_fp, _ = self._discovery.popitem(last=False)
                self._discovery_dest.pop(old_fp, None)

    def _lookup_http_locked(self, fingerprint: str) -> _HttpEntry | None:
        val = self._http_discovery.get(fingerprint)
        if val is not None:
            self._http_discovery.move_to_end(fingerprint)
            self.stats["http_discovery_hits"] += 1
            self.stats["discovery_hits"] += 1
        else:
            self.stats["http_discovery_misses"] += 1
        return val

    def get_http_discovery_with_meta(self, fingerprint: str) -> _HttpEntry | None:
        with prism_span("prism.reopt.cache_get", {"prism.cache_layer": "http_discovery"}) as span:
            with self._lock:
                val = self._lookup_http_locked(fingerprint)
            span.set_attribute("prism.cache_hit", val is not None)
            return val

    def resolve_http_discovery(
        self, fingerprint: str, destination: str, build: Callable[[], dict[str, Any]]
    ) -> tuple[_HttpEntry, str]:
        """Atomically look up or claim one solve per fingerprint in this worker."""
        with prism_span("prism.reopt.cache_get", {"prism.cache_layer": "http_discovery"}) as span:
            with self._lock:
                entry = self._lookup_http_locked(fingerprint)
                if entry is None:
                    current = self._http_flights.get(fingerprint)
                    if current is None:
                        if len(self._http_flights) >= _MAX_HTTP_FLIGHTS:
                            raise DiscoveryBusy
                        future: Future[_HttpEntry] = Future()
                        self._http_flights[fingerprint] = (destination.strip().lower(), future)
                    else:
                        _, future = current
                        self.stats["http_discovery_coalesced"] += 1
            span.set_attribute("prism.cache_hit", entry is not None)
        if entry is not None:
            return entry, "HIT"

        # Never hold the cache lock during SQL, planning, compression or waiting.
        if current is not None:
            if not wait([future], timeout=_HTTP_WAIT_SECONDS).done:
                raise DiscoveryBusy
            return future.result(), "COALESCED"
        try:
            entry = self._store_http_discovery(fingerprint, build(), destination, future)
            future.set_result(entry)
            return entry, "MISS"
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self._lock:
                active = self._http_flights.get(fingerprint)
                if active and active[1] is future:
                    del self._http_flights[fingerprint]

    def get_http_discovery(self, fingerprint: str) -> tuple[bytes, bytes] | None:
        hit = self.get_http_discovery_with_meta(fingerprint)
        return (hit[0], hit[1]) if hit is not None else None

    def put_http_discovery(
        self,
        fingerprint: str,
        payload: dict[str, Any],
        *,
        destination: str | None = None,
    ) -> tuple[bytes, bytes]:
        raw, gz, _ = self._store_http_discovery(fingerprint, payload, destination)
        return raw, gz

    def _store_http_discovery(
        self, fingerprint: str, payload: dict[str, Any], destination: str | None,
        future: Future[_HttpEntry] | None = None,
    ) -> _HttpEntry:
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        gz = gzip.compress(raw, compresslevel=5)
        entry = (raw, gz, self._extract_telemetry_meta(payload))
        dest_val = destination or (payload.get("preferences") or {}).get("destination")
        norm_dest = str(dest_val).strip().lower() if dest_val else None
        with self._lock:
            if future is not None and self._http_flights.get(fingerprint) != (norm_dest, future):
                return entry
            self._http_discovery[fingerprint] = entry
            self._http_dest[fingerprint] = norm_dest
            self._http_discovery.move_to_end(fingerprint)
            while len(self._http_discovery) > _MAX_DISCOVERY_CACHE:
                old_fp, _ = self._http_discovery.popitem(last=False)
                self._http_dest.pop(old_fp, None)
        return entry

    def get_schedule(self, key: tuple) -> Any:
        with self._lock:
            val = self._schedules.get(key)
            if val is not None:
                self._schedules.move_to_end(key)
                self.stats["schedule_hits"] += 1
                return val
            self.stats["schedule_misses"] += 1
            return None

    def put_schedule(self, key: tuple, value: Any) -> None:
        with self._lock:
            self._schedules[key] = value
            self._schedules.move_to_end(key)
            while len(self._schedules) > _MAX_SCHEDULE_CACHE:
                self._schedules.popitem(last=False)

    def get_route(self, key: tuple) -> tuple[int, int | None] | None:
        with self._lock:
            val = self._routes.get(key)
            if val is not None:
                self._routes.move_to_end(key)
                self.stats["route_hits"] += 1
                return val
            self.stats["route_misses"] += 1
            return None

    def put_route(self, key: tuple, value: tuple[int, int | None]) -> None:
        with self._lock:
            self._routes[key] = value
            self._routes.move_to_end(key)
            while len(self._routes) > _MAX_ROUTE_CACHE:
                self._routes.popitem(last=False)

    def snapshot_stats(self) -> dict[str, int]:
        with self._lock:
            return {
                **self.stats,
                "discovery_entries": len(self._discovery),
                "http_discovery_entries": len(self._http_discovery),
                "http_discovery_inflight": len(self._http_flights),
                "schedule_entries": len(self._schedules),
                "route_entries": len(self._routes),
            }


REOPT_CACHE = ReoptimizationCache()


def clear_reoptimization_cache(*, destination: str | None = None) -> None:
    """Clear change-aware reoptimization dependency caches (globally or for one destination)."""
    REOPT_CACHE.clear(destination=destination)


def compute_input_fingerprint(
    *,
    db_key: str,
    catalogue_revision: int | str | None,
    preferences: dict[str, Any],
    ranking_version: str = RANKING_VERSION,
    ranking_mode: str = "deterministic",
    ml_artifact_fingerprint: str | None = None,
    locks: tuple[str, ...] = (),
    compact: bool = False,
) -> str:
    """Deterministic SHA-256 input fingerprint matching V5 `prism_optimization_runs.input_fingerprint`."""
    seed = {
        "v": REOPT_VERSION,
        "db": db_key,
        "rev": catalogue_revision,
        "rv": ranking_version,
        "rm": ranking_mode,
        "ml_fp": ml_artifact_fingerprint,
        "prefs": preferences,
        "locks": sorted(locks),
        **({"compact": True} if compact else {}),
    }
    return "reopt-" + sha256(canonical_json(seed).encode("utf-8")).hexdigest()[:20]


def classify_reoptimization_change(
    before_prefs: dict[str, Any] | None,
    after_prefs: dict[str, Any],
    *,
    before_hotel_pin: tuple[float, float] | None = None,
    after_hotel_pin: tuple[float, float] | None = None,
    locks_changed: bool = False,
) -> dict[str, Any]:
    """Classify changed dependencies and choose provably safe solve_mode ('incremental' | 'fallback_full' | 'full')."""
    if before_prefs is None:
        return {
            "solve_mode": "full",
            "changed_dimensions": ["initial_request"],
            "reused_layers": [],
            "invalidated_layers": ["route_matrix", "schedule_memo", "search_frontier"],
            "fallback_reason": None,
        }

    changed: list[str] = []
    for k in ("destination", "start_date", "days", "adults", "budget", "pace", "min_quality",
              "flexible_cancellation", "interests", "travel_dna", "required_amenities"):
        default = [] if k == "required_amenities" else None
        if before_prefs.get(k, default) != after_prefs.get(k, default):
            changed.append(k)
    if locks_changed:
        changed.append("locks")
    if before_hotel_pin != after_hotel_pin and (before_hotel_pin is not None or after_hotel_pin is not None):
        changed.append("hotel_location")

    if not changed:
        return {
            "solve_mode": "incremental",
            "changed_dimensions": [],
            "reused_layers": ["route_matrix", "schedule_memo", "discovery_result"],
            "invalidated_layers": [],
            "fallback_reason": None,
        }

    # Global geometry/calendar changes require fallback_full (AC-28.03)
    global_breakers = {"destination", "start_date", "days", "adults", "hotel_location"}
    if set(changed) & global_breakers:
        return {
            "solve_mode": "fallback_full",
            "changed_dimensions": changed,
            "reused_layers": ["route_matrix"] if "destination" not in changed and "hotel_location" not in changed else [],
            "invalidated_layers": ["schedule_memo", "search_frontier", "discovery_result"],
            "fallback_reason": "Global date, occupancy, destination, or hotel-location change requires full reoptimization.",
        }

    # Budget / locks / pace / hard constraints invalidate global search frontier, while reusing route_matrix (and schedule_memo if pace & travel_dna unchanged)
    if set(changed) & {"budget", "locks", "pace", "min_quality", "travel_dna", "required_amenities"}:
        reused = ["route_matrix"]
        invalidated = ["search_frontier", "discovery_result"]
        if "pace" not in changed and "travel_dna" not in changed:
            reused.append("schedule_memo")
        else:
            invalidated.append("schedule_memo")
        return {
            "solve_mode": "incremental",
            "changed_dimensions": changed,
            "reused_layers": reused,
            "invalidated_layers": invalidated,
            "fallback_reason": None,
        }

    # Soft-only / cancellation / interests change: routes AND schedules stay 100% reusable!
    return {
        "solve_mode": "incremental",
        "changed_dimensions": changed,
        "reused_layers": ["route_matrix", "schedule_memo"],
        "invalidated_layers": ["ranking", "search_frontier", "discovery_result"],
        "fallback_reason": None,
    }
