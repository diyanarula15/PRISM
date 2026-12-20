"""Read-only TBO Air availability for a single nonstop route and departure date."""

from __future__ import annotations

import json
import os
import re
from collections import OrderedDict, deque
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from threading import BoundedSemaphore, Lock
from time import monotonic

import httpx

_AUTH_URL = "https://xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency"
_SEARCH_URL = "https://xmloutapi.tboair.com/API/V1/Search/Search"
_CALL_LIMIT = 10
_CALL_WINDOW = 3600
_CACHE_TTL = 180
_TOKEN_TTL = 600
_AUTH_TIMEOUT = 60
_SEARCH_TIMEOUT = 20
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024

_lock = Lock()
# Permit one waiter to reuse a slow login without occupying the whole API thread pool.
_slots = BoundedSemaphore(2)
_calls: deque[float] = deque()
_cache: OrderedDict[tuple, tuple[float, dict]] = OrderedDict()
_credentials: tuple[str, str] | None = None
_token: tuple[float, str] | None = None


def _offline() -> dict:
    return {"source": "offline", "checked_at": None, "options": []}


def _post(client: httpx.Client, url: str, payload: dict) -> dict:
    now = monotonic()
    while _calls and now - _calls[0] >= _CALL_WINDOW:
        _calls.popleft()
    if len(_calls) >= _CALL_LIMIT:
        return {}
    _calls.append(now)
    timeout = _AUTH_TIMEOUT if url == _AUTH_URL else _SEARCH_TIMEOUT
    with client.stream("POST", url, json=payload, timeout=httpx.Timeout(timeout, connect=4)) as response:
        response.raise_for_status()
        content = bytearray()
        for chunk in response.iter_bytes():
            if monotonic() - now > timeout or len(content) + len(chunk) > _MAX_RESPONSE_BYTES:
                return {}
            content.extend(chunk)
    body = json.loads(content, parse_float=Decimal)
    return body if isinstance(body, dict) and body.get("IsSuccess") is True and not body.get("Errors") else {}


def _fare(result: dict) -> tuple[str | None, str | None]:
    fare = result.get("Fare")
    if not isinstance(fare, dict):
        return None, None
    amount = fare.get("TotalFare")
    currency = fare.get("AgentPreferredCurrency")
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        return None, None
    if type(amount) not in (int, str, Decimal) or len(str(amount)) > 40:
        return None, None
    try:
        value = Decimal(amount)
    except InvalidOperation:
        return None, None
    if not value.is_finite() or value < 0 or abs(value.as_tuple().exponent) > 20:
        return None, None
    return format(value, "f"), currency


def _options(results: list, origin: str, destination: str, departure_date: date) -> list[dict]:
    options = []
    seen = set()
    for result in results:
        if not isinstance(result, dict) or result.get("JourneyType") not in (None, 1):
            continue
        legs = result.get("Segments")
        if not isinstance(legs, list) or len(legs) != 1:
            continue
        segments = legs[0]
        if not isinstance(segments, list) or len(segments) != 1 or not isinstance(segments[0], dict):
            continue
        segment = segments[0]
        if type(segment.get("Stops")) is not int or segment["Stops"] != 0 or segment.get("StopOver") is not False:
            continue
        if any(
            not isinstance(airport, dict) or airport.get("AirportCode") != code
            for airport, code in ((segment.get("Origin"), origin), (segment.get("Destination"), destination))
        ):
            continue
        airline, flight_number = segment.get("Airline"), segment.get("FlightNumber")
        if not isinstance(airline, str) or not re.fullmatch(r"[A-Z0-9]{2,3}", airline):
            continue
        if not isinstance(flight_number, str) or not re.fullmatch(r"[0-9]{1,5}[A-Z]?", flight_number):
            continue
        depart, arrive = segment.get("DepartureTime"), segment.get("ArrivalTime")
        try:
            depart_at = datetime.fromisoformat(depart)
            arrive_at = datetime.fromisoformat(arrive)
        except (TypeError, ValueError):
            continue
        if depart_at.date() != departure_date or "T" not in depart or "T" not in arrive:
            continue
        if arrive_at.date() == date.min:
            continue
        key = (airline, flight_number, depart, arrive)
        if key in seen:
            continue
        seen.add(key)
        fare, currency = _fare(result)
        options.append({
            "airline": airline, "flight_number": flight_number, "origin": origin,
            "destination": destination, "depart": depart_at.isoformat(), "arrive": arrive_at.isoformat(),
            "fare": fare, "currency": currency,
        })
        if len(options) == 3:
            break
    return options


def _search(origin: str, destination: str, departure_date: date, adults: int, child_ages: tuple[int, ...]) -> dict:
    global _token
    infants = sum(age < 2 for age in child_ages)
    children = sum(2 <= age <= 11 for age in child_ages)
    air_adults = adults + len(child_ages) - children - infants
    with httpx.Client(follow_redirects=False, trust_env=False) as client:
        if _token is None or monotonic() >= _token[0]:
            username, password = _credentials
            auth = _post(client, _AUTH_URL, {"BookingMode": "API", "UserName": username, "Password": password})
            token = auth.get("TokenId")
            if not isinstance(token, str) or not token.strip() or len(token) > 256:
                return _offline()
            _token = (monotonic() + _TOKEN_TTL, token)
        midnight = departure_date.isoformat() + "T00:00:00"
        body = _post(client, _SEARCH_URL, {
            "TokenId": _token[1],
            "PointOfSale": "IN",
            "RequestOrigin": "India",
            "JourneyType": 1,
            "DirectFlight": True,
            "AdultCount": air_adults,
            "ChildCount": children,
            "InfantCount": infants,
            "FlightCabinClass": 1,
            "Segment": [{
                "Origin": origin, "Destination": destination,
                "PreferredAirlines": [],
                "PreferredDepartureTime": midnight, "PreferredArrivalTime": midnight,
            }],
        })
    results = body.get("Results")
    if not isinstance(results, list) or (results and (len(results) != 1 or not isinstance(results[0], list))):
        _token = None
        return _offline()
    return {
        "source": "live",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "options": _options(results[0] if results else [], origin, destination, departure_date),
    }


def search_air(origin: str, destination: str, departure_date: date, adults: int, child_ages: tuple[int, ...]) -> dict:
    """Return a bounded snapshot of supplier availability for the supplied party."""
    global _credentials, _token
    enabled = os.getenv("PRISM_ENABLE_LIVE_CONNECTORS", "").strip().lower() in {"1", "true", "yes"}
    auth_url = os.getenv("TBO_AIR_AUTH_URL", "").strip()
    credentials = (os.getenv("TBO_AIR_USERNAME", "").strip(), os.getenv("TBO_AIR_PASSWORD", "").strip())
    if not enabled or auth_url.lower() != _AUTH_URL.lower() or not all(credentials):
        return _offline()
    if not all(isinstance(code, str) and re.fullmatch(r"[A-Z]{3}", code) for code in (origin, destination)):
        return _offline()
    if origin == destination or type(departure_date) is not date or type(adults) is not int or not 1 <= adults <= 9:
        return _offline()
    if not isinstance(child_ages, tuple) or adults + len(child_ages) > 9:
        return _offline()
    if any(type(age) is not int or not 0 <= age <= 17 for age in child_ages):
        return _offline()
    if sum(age < 2 for age in child_ages) > adults:
        return _offline()

    # Serializing the bounded supplier calls also coalesces identical requests.
    if not _slots.acquire(blocking=False):
        return _offline()
    if not _lock.acquire(timeout=_AUTH_TIMEOUT + _SEARCH_TIMEOUT):
        _slots.release()
        return _offline()
    try:
        if credentials != _credentials:
            _cache.clear()
            _token = None
            _credentials = credentials
        key = (origin, destination, departure_date, adults, tuple(sorted(child_ages)))
        cached = _cache.get(key)
        if cached and monotonic() < cached[0]:
            _cache.move_to_end(key)
            result = deepcopy(cached[1])
            if result["source"] == "live":
                result["source"] = "cached"
            return result
        try:
            result = _search(*key)
        except (httpx.HTTPError, ValueError, RecursionError):
            _token = None
            result = _offline()
        ttl = _CACHE_TTL if result["source"] == "live" else 15
        _cache[key] = (monotonic() + ttl, deepcopy(result))
        _cache.move_to_end(key)
        if len(_cache) > 64:
            _cache.popitem(last=False)
        return result
    finally:
        _lock.release()
        _slots.release()
