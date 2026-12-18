"""Lightweight OpenTelemetry tracing helper for PRISM hot paths (Wave 3 O7).

Wraps `opentelemetry.trace` cleanly with safe no-op fallback so production deployments
can attach any OTLP exporter / TracerProvider and measure live spans across:
  1. prism.snapshot.load
  2. prism.quotes.overlay
  3. prism.planner.search
  4. prism.planner.dp
  5. prism.reopt.cache_get
  6. prism.matching.recluster_hotels
  7. prism.http.discover
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

try:
    from opentelemetry import trace as _otel_trace
except ImportError:  # pragma: no cover - optional fallback when opentelemetry-api is absent
    _otel_trace = None


class _NoOpSpan:
    """Zero-overhead fallback span when OpenTelemetry is unavailable."""

    def set_attribute(self, key: str, value: Any) -> None:
        return None


def _coerce_attr(value: Any) -> str | int | float | bool | None:
    if value is None:
        return None
    if isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def set_span_attributes(span: Any, attributes: dict[str, Any] | None) -> None:
    """Attach safe primitive attributes onto an active OTel span."""
    if not attributes or span is None:
        return
    for key, raw in attributes.items():
        coerced = _coerce_attr(raw)
        if coerced is not None:
            span.set_attribute(key, coerced)


@contextmanager
def prism_span(name: str, attributes: dict[str, Any] | None = None) -> Iterator[Any]:
    """Start an OpenTelemetry span for a PRISM hot path and yield the active span."""
    if _otel_trace is None:
        yield _NoOpSpan()
        return
    tracer = _otel_trace.get_tracer("prism")
    with tracer.start_as_current_span(name) as span:
        set_span_attributes(span, attributes)
        yield span
