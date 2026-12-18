"""Pure-ASGI HTTP guards: request body size cap and per-client-IP rate limiting.

No third-party dependencies. Both middlewares are registered in ``app.main``.
"""

from __future__ import annotations

from collections import OrderedDict
import ipaddress
import math
import os
import re
import threading
import time

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

DEFAULT_MAX_REQUEST_BYTES = 10 * 1024 * 1024  # 10 MB
DEFAULT_RATE_CAPACITY = 30
DEFAULT_RATE_REFILL_PER_SEC = 3.0
DEFAULT_WRITE_RATE_CAPACITY = 120
DEFAULT_WRITE_RATE_REFILL_PER_SEC = 10.0
DEFAULT_PARSE_RATE_CAPACITY = 150
DEFAULT_PARSE_RATE_REFILL_PER_SEC = 25.0
MAX_TRACKED_CLIENTS = 10_000

# "heavy" tier: requests that run the planner/solver, call a supplier or speech provider, or ingest data.
# Every other state-changing request under /api/ (POST/PUT/PATCH/DELETE) is in the larger "write" tier.
HEAVY_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (method, re.compile(pattern))
    for method, pattern in (
        ("POST", r"/api/prism/(discover|ripple|what-if|what-if/apply|ingest|fx/refresh|lab/runs)"),
        ("GET", r"/api/prism/(demo|knowledge-graph/paths)"),
        ("POST", r"/api/prism/connectors/[^/]+/sync"),
        ("POST", r"/api/prism/itineraries/[^/]+/revalidate"),
        ("POST", r"/api/(package-options|packages|trip-alternatives|date-prices)"),
        ("POST", r"/api/packages/[^/]+/(delay-scenarios|preview-change|apply-change)"),
        ("POST", r"/api/speech/transcribe"),
    )
)
# Fast read-only NLP parsing & lightweight TTS synthesis get their own generous bucket
# so rapid voice/text fills never starve or get throttled by the planner/STT heavy tier.
PARSE_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (method, re.compile(pattern))
    for method, pattern in (
        ("POST", r"/api/(parse-trip-request|prism/parse-request)"),
        ("POST", r"/api/speech/speak"),
    )
)
# Kept for callers that imported the old constant; every one of these is in the heavy tier.
RATE_LIMITED_PATHS = frozenset({"/api/prism/discover", "/api/prism/ripple", "/api/prism/what-if", "/api/package-options"})
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def rate_limit_tier(method: str, path: str) -> str | None:
    """'heavy', 'parse', 'write' or None (not limited) for one request."""
    for route_method, pattern in HEAVY_ROUTES:
        if method == route_method and pattern.fullmatch(path):
            return "heavy"
    for route_method, pattern in PARSE_ROUTES:
        if method == route_method and pattern.fullmatch(path):
            return "parse"
    if method in _WRITE_METHODS and path.startswith("/api/"):
        return "write"
    return None


def _parse_networks(raw: str | None) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    nets = []
    for item in (raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            nets.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
    return tuple(nets)


def _in_networks(address: str, networks) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip in net for net in networks)


def client_address(scope: Scope, trusted_proxies) -> str:
    """The client a request is rate-limited as.

    The socket peer, unless that peer is a configured trusted proxy (``RATE_LIMIT_TRUSTED_PROXIES``, comma-separated
    IPs/CIDRs): then the right-most ``X-Forwarded-For`` hop that is not itself a trusted proxy. Only hops added by
    trusted proxies are believed, so a client cannot pick its own bucket by sending the header.
    """
    client = scope.get("client")
    peer = client[0] if client else "unknown"
    if not trusted_proxies or not _in_networks(peer, trusted_proxies):
        return peer
    forwarded: list[str] = []
    for key, value in scope.get("headers", []):
        if key == b"x-forwarded-for":
            forwarded.extend(part.strip() for part in value.decode("latin-1").split(","))
    for hop in reversed([h for h in forwarded if h]):
        if not _in_networks(hop, trusted_proxies):
            return hop
    return peer


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) and value >= 0 else default


class _BodyTooLarge(Exception):
    pass


class BodySizeLimitMiddleware:
    """Reject request bodies larger than ``MAX_REQUEST_BYTES`` with HTTP 413.

    Checks the declared Content-Length first; for requests without one (or with a
    lying header) it counts streamed bytes and aborts once the cap is exceeded.
    """

    def __init__(self, app: ASGIApp, max_bytes: int | None = None) -> None:
        self.app = app
        self.max_bytes = (
            max_bytes
            if max_bytes is not None
            else _env_int("MAX_REQUEST_BYTES", DEFAULT_MAX_REQUEST_BYTES)
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        for key, value in scope.get("headers", []):
            if key == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    break
                if declared > self.max_bytes:
                    await self._reject(scope, receive, send)
                    return
                break

        received = 0

        async def counting_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _BodyTooLarge()
            return message

        try:
            await self.app(scope, counting_receive, tracked_send)
        except _BodyTooLarge:
            if response_started:
                raise
            await self._reject(scope, receive, send)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse({"detail": "Request body too large."}, status_code=413)
        await response(scope, receive, send)


class _TokenBucketStore:
    """Thread-safe per-key token buckets with a bounded LRU of tracked keys."""

    def __init__(self, capacity: float, refill_per_sec: float, max_keys: int = MAX_TRACKED_CLIENTS) -> None:
        self.capacity = float(capacity)
        self.refill_per_sec = float(refill_per_sec)
        self.max_keys = max_keys
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self._lock = threading.Lock()

    def consume(self, key: str, now: float | None = None) -> tuple[bool, int]:
        """Try to take one token. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            tokens, last = self._buckets.get(key, (self.capacity, now))
            tokens = min(self.capacity, tokens + max(0.0, now - last) * self.refill_per_sec)
            if tokens >= 1.0:
                allowed = True
                tokens -= 1.0
                retry_after = 0
            else:
                allowed = False
                if self.refill_per_sec > 0:
                    retry_after = max(1, math.ceil((1.0 - tokens) / self.refill_per_sec))
                else:
                    retry_after = 60
            self._buckets[key] = (tokens, now)
            self._buckets.move_to_end(key)
            while len(self._buckets) > self.max_keys:
                self._buckets.popitem(last=False)
        return allowed, retry_after


class RateLimitMiddleware:
    """Per-client token buckets: a "heavy" tier (planner, supplier, speech, ingest) and a "write" tier (all other
    state-changing /api/ requests). See ``rate_limit_tier`` and ``client_address``.

    Disabled when ``RATE_LIMIT_ENABLED`` is "0"/"false", or while ``PYTEST_CURRENT_TEST`` is set (checked per
    request). Env: RATE_LIMIT_CAPACITY / RATE_LIMIT_REFILL_PER_SEC (heavy), RATE_LIMIT_WRITE_CAPACITY /
    RATE_LIMIT_WRITE_REFILL_PER_SEC (write), RATE_LIMIT_TRUSTED_PROXIES.
    """

    def __init__(
        self,
        app: ASGIApp,
        capacity: int | None = None,
        refill_per_sec: float | None = None,
        *,
        write_capacity: int | None = None,
        write_refill_per_sec: float | None = None,
        parse_capacity: int | None = None,
        parse_refill_per_sec: float | None = None,
        trusted_proxies: str | None = None,
    ) -> None:
        self.app = app
        cap = capacity if capacity is not None else _env_int("RATE_LIMIT_CAPACITY", DEFAULT_RATE_CAPACITY)
        refill = (
            refill_per_sec
            if refill_per_sec is not None
            else _env_float("RATE_LIMIT_REFILL_PER_SEC", DEFAULT_RATE_REFILL_PER_SEC)
        )
        w_cap = (
            write_capacity
            if write_capacity is not None
            else _env_int("RATE_LIMIT_WRITE_CAPACITY", DEFAULT_WRITE_RATE_CAPACITY)
        )
        w_refill = (
            write_refill_per_sec
            if write_refill_per_sec is not None
            else _env_float("RATE_LIMIT_WRITE_REFILL_PER_SEC", DEFAULT_WRITE_RATE_REFILL_PER_SEC)
        )
        p_cap = (
            parse_capacity
            if parse_capacity is not None
            else _env_int("RATE_LIMIT_PARSE_CAPACITY", DEFAULT_PARSE_RATE_CAPACITY)
        )
        p_refill = (
            parse_refill_per_sec
            if parse_refill_per_sec is not None
            else _env_float("RATE_LIMIT_PARSE_REFILL_PER_SEC", DEFAULT_PARSE_RATE_REFILL_PER_SEC)
        )
        self.stores = {
            "heavy": _TokenBucketStore(capacity=cap, refill_per_sec=refill),
            "parse": _TokenBucketStore(capacity=p_cap, refill_per_sec=p_refill),
            "write": _TokenBucketStore(capacity=w_cap, refill_per_sec=w_refill),
        }
        self.store = self.stores["heavy"]
        self.trusted_proxies = _parse_networks(
            trusted_proxies if trusted_proxies is not None else os.environ.get("RATE_LIMIT_TRUSTED_PROXIES")
        )

    @staticmethod
    def _enabled() -> bool:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return False
        flag = os.environ.get("RATE_LIMIT_ENABLED", "1").strip().lower()
        return flag not in {"0", "false"}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        tier = rate_limit_tier(scope.get("method", ""), scope.get("path", "")) if scope["type"] == "http" else None
        if tier is None or not self._enabled():
            await self.app(scope, receive, send)
            return

        allowed, retry_after = self.stores[tier].consume(client_address(scope, self.trusted_proxies))
        if allowed:
            await self.app(scope, receive, send)
            return

        response = JSONResponse(
            {"detail": "Too many requests."},
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )
        await response(scope, receive, send)
