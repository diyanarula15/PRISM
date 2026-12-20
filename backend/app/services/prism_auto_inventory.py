"""Automatic checks on a submitted PRISM search. SQLite remains the planner's source."""

from concurrent.futures import Future, ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import logging
from threading import Lock
from time import monotonic
from typing import Mapping

from app.db import db_path
from app.prism.schemas import Preferences
from app.services import prism_connectivity as connector, prism_operator as operator

_COUNTRIES = {"Dubai": "AE", "Bali": "ID", "Bangkok": "TH", "Jaipur": "IN", "Singapore": "SG", "Kyoto": "JP"}
_CONNECTOR = "tbo-staging-api"
_LOCAL = ("local", None)
_WAIT_SECONDS = 8
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="prism-stays")
_lock = Lock()
_pending: tuple[tuple, Future] | None = None
_last_failure: tuple[tuple, float] | None = None


def search_allowed(host: str | None, headers: Mapping[str, str]) -> bool:
    """Only the loopback demo can spend supplier quota without an operator session."""
    return (
        headers.get("x-prism-search") == "1"
        and host in {"127.0.0.1", "::1", "localhost", "testclient"}
        and not operator.has_proxy_forwarding_headers(headers)
        and operator.operator_auth_status()["mode"] == "demo_local"
    )


def _check(destination: str, start: date, nights: int, adults: int) -> tuple[str, str | None]:
    def fetch(endpoint, **params):
        result = connector.sync_connector(
            _CONNECTOR, mode="cache_first", endpoint=endpoint, search_params=params,
            actor="prism-traveler-search", automatic=True,
        )
        return result if result["status"] == "ok" else {}

    cities = fetch("city_list", CountryCode=_COUNTRIES[destination]).get("cities", [])
    matches = [city["code"] for city in cities if city["name"].casefold() == destination.casefold()]
    if len(matches) != 1:
        return _LOCAL
    city = matches[0]
    directory = fetch("hotel_static", CityCode=city, IsDetailedResponse="true")
    if not directory:
        return _LOCAL
    codes = connector.cached_tbo_hotel_codes(
        _CONNECTOR, city, cache_key=directory["cache"]["cache_key"], limit=10,
    )
    if not codes:
        return _LOCAL
    result = fetch(
        "hotel_search", CityCode=city, HotelCodes=",".join(codes),
        CheckIn=start.isoformat(), CheckOut=(start + timedelta(days=nights)).isoformat(),
        GuestNationality="IN", PaxRooms=[{"Adults": adults, "Children": 0, "ChildrenAges": []}],
    )
    source = {"live_tbo_staging": "live", "replay_cache": "cached"}.get(result.get("source"))
    return (source, result["cache"]["recorded_at"]) if source else _LOCAL


def _refresh(key: tuple) -> tuple[str, str | None]:
    global _last_failure
    try:
        result = _check(*key[1:])
    except Exception as exc:
        # Supplier errors can contain secrets. Only the exception type is useful here.
        logging.getLogger(__name__).warning("Hotel check unavailable (%s)", type(exc).__name__)
        result = _LOCAL
    if result == _LOCAL:
        with _lock:
            _last_failure = (key, monotonic())
    return result


def check_stays(prefs: Preferences) -> tuple[str, str | None]:
    """Join identical work. A slow upstream may warm the next search without queuing work."""
    global _pending
    start = date.fromisoformat(prefs.start_date)
    today = datetime.now(timezone.utc).date()
    if not connector.tbo_staging_ready() or not 0 <= (start - today).days <= 365:
        return _LOCAL
    key = (str(db_path()), prefs.destination, start, prefs.days - 1, prefs.adults)
    with _lock:
        if _last_failure and _last_failure[0] == key and monotonic() - _last_failure[1] < 20:
            return _LOCAL
        if _pending and not _pending[1].done():
            if _pending[0] != key:
                return _LOCAL
        else:
            _pending = (key, _executor.submit(_refresh, key))
        future = _pending[1]
    try:
        return future.result(timeout=_WAIT_SECONDS)
    except TimeoutError:
        return _LOCAL
