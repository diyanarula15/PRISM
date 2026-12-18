"""Active INR exchange-rate lookup backed by the `prism_exchange_rates` table.

Lookup order for a currency: the row with the latest `effective_at <= at` (default: now) and
`target_currency = 'INR'` in `prism_exchange_rates`. If the table is missing, empty, or has no
row for the currency, the reproducible fixture rates in `policies.CURRENCY_SPECS` are used.

Rows are stored with canonical UTC timestamps (`YYYY-MM-DDTHH:MM:SSZ`) so string comparison in
SQL orders them correctly. Results are cached in-process for 60 seconds per (db path, currency);
every write (`upsert_exchange_rate(s)`) clears the cache.

Ways rates get in (all write `data_origin='live'` rows):
  * `POST /api/prism/fx/rates` and `scripts/prism_db.py fx-set` / `fx-import` (operator-entered or a provider file);
  * `refresh_rates_from_feed()` (`POST /api/prism/fx/refresh`, `prism_db.py fx-refresh`): GETs `PRISM_FX_FEED_URL`,
    any provider answering `{"base": ..., "rates": {...}, "date"|"time_last_update_utc"|"timestamp": ...}`.
Rates apply to offers ingested afterwards; an ingested offer keeps the rate it was converted at (its `fx` meta).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from app.db import connect, db_path
from app.prism.policies import (
    CURRENCY_SPECS,
    FIXTURE_FX_EFFECTIVE_AT,
    FIXTURE_FX_SOURCE,
)

CACHE_TTL_SECONDS = 60.0
DEFAULT_MAX_AGE_HOURS = 72.0
FIXTURE_DATA_ORIGINS = ("sample_fixture", "synthetic")
ORIGIN_DB = "db"
ORIGIN_FALLBACK = "fixture_fallback"

_LATEST_RATE_SQL = """
    SELECT rate_micros, effective_at, source, data_origin
    FROM prism_exchange_rates
    WHERE source_currency = ? AND target_currency = 'INR' AND effective_at <= ?
    ORDER BY effective_at DESC, id DESC
    LIMIT 1
"""

_cache: dict[tuple[str, str], tuple[float, tuple[int | None, dict[str, Any]]]] = {}
_cache_lock = threading.Lock()
_cache_generation = 0


def _normalize_code(currency: str) -> str:
    return (currency or "").strip().upper()


def _parse_ts(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if text[-1:] in ("Z", "z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _max_age_hours() -> float:
    raw = os.environ.get("PRISM_FX_MAX_AGE_HOURS")
    if raw is None or raw.strip() == "":
        return DEFAULT_MAX_AGE_HOURS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_MAX_AGE_HOURS
    return value if value >= 0 else DEFAULT_MAX_AGE_HOURS


def _fallback(code: str) -> tuple[int | None, dict[str, Any]]:
    """Use the reproducible fixture rates. Fixture reference data is never flagged stale."""
    spec = CURRENCY_SPECS.get(code)
    if spec is None:
        return None, {"source": None, "effective_at": None, "stale": False, "origin": None, "data_origin": None}
    return int(spec["rate_micros"]), {
        "source": FIXTURE_FX_SOURCE,
        "effective_at": FIXTURE_FX_EFFECTIVE_AT,
        "stale": False,
        "origin": ORIGIN_FALLBACK,
        "data_origin": "sample_fixture",
    }


def _lookup(code: str, at: str | None) -> tuple[int | None, dict[str, Any]]:
    now = datetime.now(timezone.utc)
    cutoff = _format_ts(_parse_ts(at) if at is not None else now)
    try:
        with connect() as conn:
            row = conn.execute(_LATEST_RATE_SQL, (code, cutoff)).fetchone()
    except sqlite3.OperationalError as exc:
        # Only a missing table means "no DB rates yet"; any other error (locked, unreadable)
        # must surface rather than silently serve fixture rates.
        if "no such table" not in str(exc).lower():
            raise
        row = None
    if row is None:
        return _fallback(code)

    data_origin = row["data_origin"]
    is_fixture = data_origin in FIXTURE_DATA_ORIGINS or row["source"] == FIXTURE_FX_SOURCE
    effective = _parse_ts(row["effective_at"])
    stale = False if is_fixture else (now - effective) > timedelta(hours=_max_age_hours())
    return int(row["rate_micros"]), {
        "source": row["source"],
        "effective_at": row["effective_at"],
        "stale": stale,
        "origin": ORIGIN_DB,
        "data_origin": data_origin,
    }


def get_rate_micros(currency: str, *, at: str | None = None) -> tuple[int | None, dict[str, Any]]:
    """Return `(rate_micros, provenance)` for `currency` -> INR.

    `rate_micros` is INR per 1 source unit times 1,000,000, or None when the currency is unknown
    to both the table and `CURRENCY_SPECS`. Provenance keys: source, effective_at, stale, origin
    ("db" | "fixture_fallback"), data_origin. Only lookups without `at` use the 60 s cache.
    """
    code = _normalize_code(currency)
    if at is not None:
        return _lookup(code, at)

    key = (str(db_path()), code)
    mono = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        generation = _cache_generation
    if hit is not None and mono - hit[0] < CACHE_TTL_SECONDS:
        rate, prov = hit[1]
        return rate, dict(prov)

    result = _lookup(code, None)
    with _cache_lock:
        # Skip caching if an upsert cleared the cache while this lookup was in flight.
        if generation == _cache_generation:
            _cache[key] = (mono, result)
    rate, prov = result
    return rate, dict(prov)


def clear_fx_cache() -> None:
    """Drop every cached FX lookup (called after any rate write)."""
    global _cache_generation
    with _cache_lock:
        _cache.clear()
        _cache_generation += 1


def _checked_code(currency: str) -> str:
    code = _normalize_code(currency)
    if len(code) != 3 or not code.isalpha():
        raise ValueError(f"Currency must be a 3-letter code, got {currency!r}.")
    if code == "INR":
        raise ValueError("INR is the target currency and has no exchange rate row.")
    return code


def rate_to_micros(rate: Any) -> int:
    """INR per 1 unit as an exact decimal ("84.50", 84.5, 84) -> integer micros (84_500_000), half-up."""
    if isinstance(rate, bool):
        raise ValueError(f"Exchange rate must be a positive number, got {rate!r}.")
    try:
        value = Decimal(str(rate).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"Exchange rate must be a positive number, got {rate!r}.") from None
    if not value.is_finite() or value <= 0:
        raise ValueError(f"Exchange rate must be a positive number, got {rate!r}.")
    micros = int((value * 1_000_000).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if micros <= 0:
        raise ValueError(f"Exchange rate {rate!r} is below 0.000001 INR.")
    return micros


def upsert_exchange_rates(
    rates_micros: Mapping[str, int],
    *,
    effective_at: str | datetime,
    source: str,
) -> int:
    """Record INR rates for several currencies in one transaction; returns the number of rows written.

    Every row is validated before anything is written, so a bad entry writes nothing. Stores
    `data_origin='live'`; re-writing the same (currency, effective_at, source) updates the rate in place,
    honouring the table's UNIQUE key. Clears the in-process FX cache.
    """
    src = (source or "").strip()
    if not src:
        raise ValueError("source is required for an exchange rate row.")
    eff = _format_ts(_parse_ts(effective_at))
    rows = []
    for currency, micros in rates_micros.items():
        code = _checked_code(currency)
        if type(micros) is not int or micros <= 0:
            raise ValueError(f"rate_micros must be a positive integer, got {micros!r} for {code}.")
        rows.append((code, micros, eff, src))
    if not rows:
        return 0
    with connect(immediate=True) as conn:
        conn.executemany(
            """
            INSERT INTO prism_exchange_rates
                (source_currency, target_currency, rate_micros, effective_at, source, data_origin)
            VALUES (?, 'INR', ?, ?, ?, 'live')
            ON CONFLICT (source_currency, target_currency, effective_at, source)
            DO UPDATE SET rate_micros = excluded.rate_micros, data_origin = excluded.data_origin
            """,
            rows,
        )
    clear_fx_cache()
    return len(rows)


def upsert_exchange_rate(
    currency: str,
    rate_micros: int,
    *,
    effective_at: str | datetime,
    source: str,
) -> None:
    """Record one INR rate for `currency` in `prism_exchange_rates` (see `upsert_exchange_rates`)."""
    upsert_exchange_rates({currency: rate_micros}, effective_at=effective_at, source=source)


def list_active_rates() -> list[dict[str, Any]]:
    """Every currency with an INR rate now (table rows and fixture fallbacks), with provenance and staleness."""
    codes = set(CURRENCY_SPECS) - {"INR"}
    try:
        with connect() as conn:
            codes |= {
                r[0] for r in conn.execute(
                    "SELECT DISTINCT source_currency FROM prism_exchange_rates WHERE target_currency = 'INR'"
                )
            }
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc).lower():
            raise
    out = []
    for code in sorted(codes):
        micros, prov = _lookup(code, None)
        if micros is None:
            continue
        out.append({"currency": code, "rate_micros": micros, "inr_per_unit": str(Decimal(micros) / 1_000_000), **prov})
    return out


def _feed_effective_at(doc: Mapping[str, Any]) -> str:
    for key in ("time_last_update_utc", "date", "timestamp", "time_last_updated"):
        value = doc.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return _format_ts(datetime.fromtimestamp(float(value), tz=timezone.utc))
        text = str(value).strip()
        try:
            return _format_ts(_parse_ts(text))
        except ValueError:
            try:
                return _format_ts(datetime.strptime(text, "%a, %d %b %Y %H:%M:%S %z"))
            except ValueError:
                continue
    raise ValueError("FX feed has no date/timestamp; refusing to stamp rates with an invented time.")


def rates_from_feed(doc: Mapping[str, Any]) -> tuple[dict[str, int], str]:
    """INR rates (micros) and their effective time from a `{"base", "rates", "date"}` feed document.

    Works for any base: with base INR a rate r means 1 INR = r units, so INR per unit = 1 / r; with another
    base B and an INR entry, INR per unit of X = rates[INR] / rates[X] (and INR per B = rates[INR]).
    """
    if not isinstance(doc, Mapping):
        raise ValueError("FX feed must be a JSON object.")
    base = _normalize_code(str(doc.get("base") or doc.get("base_code") or doc.get("source") or ""))
    raw = doc.get("rates") or doc.get("conversion_rates")
    if len(base) != 3 or not isinstance(raw, Mapping) or not raw:
        raise ValueError('FX feed needs a 3-letter "base" and a non-empty "rates" object.')
    rates: dict[str, Decimal] = {}
    for code, value in raw.items():
        try:
            dec = Decimal(str(value))
        except (InvalidOperation, ValueError):
            continue
        if dec.is_finite() and dec > 0:
            rates[_normalize_code(str(code))] = dec
    if base == "INR":
        inr_per = {code: 1 / r for code, r in rates.items() if code != "INR"}
    elif "INR" in rates:
        inr = rates["INR"]
        inr_per = {code: inr / r for code, r in rates.items() if code not in ("INR", base)}
        inr_per[base] = inr
    else:
        raise ValueError(f"FX feed with base {base} has no INR rate, so no INR conversion can be derived.")
    micros = {}
    for code, value in inr_per.items():
        if len(code) == 3 and code.isalpha():
            try:
                micros[code] = rate_to_micros(value)
            except ValueError:
                continue
    return micros, _feed_effective_at(doc)


def refresh_rates_from_feed(
    url: str | None = None,
    *,
    fetcher: Callable[[str], Mapping[str, Any]] | None = None,
    only: set[str] | None = None,
) -> dict[str, Any]:
    """Fetch `url` (default `$PRISM_FX_FEED_URL`), parse it with `rates_from_feed`, and upsert the rates.

    `only` limits the write to those currencies (default: every currency PRISM already knows). No URL is
    built in: without one configured this raises ValueError rather than calling a provider nobody chose.
    """
    target = (url or os.environ.get("PRISM_FX_FEED_URL", "")).strip()
    if not target:
        raise ValueError("No FX feed configured: set PRISM_FX_FEED_URL (or pass a URL).")
    if fetcher is None:
        import httpx

        def fetcher(u: str) -> Mapping[str, Any]:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(u, headers={"Accept": "application/json"})
                resp.raise_for_status()
                return json.loads(resp.content)

    doc = fetcher(target)
    micros, effective_at = rates_from_feed(doc)
    wanted = {_normalize_code(c) for c in (only or (set(CURRENCY_SPECS) | {r["currency"] for r in list_active_rates()}))}
    selected = {code: v for code, v in micros.items() if code in wanted and code != "INR"}
    source = f"feed:{target.split('://', 1)[-1].split('/', 1)[0]}"
    written = upsert_exchange_rates(selected, effective_at=effective_at, source=source)
    return {"source": source, "effective_at": effective_at, "written": written, "currencies": sorted(selected)}
