"""Read-only TBO Air search for one route and date: every fare TBO returns, best first.

TBO's login is slow (about a minute) and a search takes about ten seconds, so the login runs in the
background at start-up and is reused until TBO refuses it, answers are kept for 15 minutes, and the
last good answer per route is saved for a day so a slow login never leaves the traveller waiting.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections import OrderedDict, deque
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from threading import BoundedSemaphore, Lock
from time import monotonic

import httpx

from app.lib.catalog_identity import canonical_hash
from app.prism import fx
from app.services import prism_connectivity as connector

_AUTH_URL = "https://xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency"
_SEARCH_URL = "https://xmloutapi.tboair.com/API/V1/Search/Search"
_CALL_LIMIT = 60
_CALL_WINDOW = 3600
_CACHE_TTL = 900
_AUTH_TIMEOUT = 120
_SEARCH_TIMEOUT = 45
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_MAX_LEGS = 3
_SAVED_FOR = timedelta(days=1)
_HOUR_VALUE_INR = 600  # what "best value" counts an hour of one traveller's time as
_CONNECTOR, _ENDPOINT = "tbo_air", "air_search"

REASONS = {
    "not_configured": "This server was started without the TBO flight login. Start it with ./start.sh.",
    "request": "TBO can search for up to nine travellers, with no more infants than adults.",
    "limit": f"The demo has used its {_CALL_LIMIT} TBO calls for this hour.",
    "login": "TBO’s flight login did not answer.",
    "search": "TBO did not answer this flight search.",
    "busy": "Another TBO flight search is still running.",
}

_lock = Lock()
# Permit one waiter to reuse a slow login without occupying the whole API thread pool.
_slots = BoundedSemaphore(2)
_calls: deque[float] = deque()
_cache: OrderedDict[tuple, tuple[float, dict]] = OrderedDict()
_credentials: tuple[str, str] | None = None
_token: str | None = None


class _Unavailable(Exception):
    """The reason code TBO flights cannot be shown."""


def offline(reason: str) -> dict:
    return {"source": "offline", "reason": reason, "message": REASONS[reason], "checked_at": None,
            "options": [], "rate": None}


def _post(client: httpx.Client, url: str, payload: dict) -> dict:
    now = monotonic()
    while _calls and now - _calls[0] >= _CALL_WINDOW:
        _calls.popleft()
    if len(_calls) >= _CALL_LIMIT:
        raise _Unavailable("limit")
    _calls.append(now)
    timeout = _AUTH_TIMEOUT if url == _AUTH_URL else _SEARCH_TIMEOUT
    with client.stream("POST", url, json=payload, timeout=httpx.Timeout(timeout, connect=6)) as response:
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


def _one_way_rows(value) -> list | None:
    """Accept flat rows or a single journey wrapper. Never combine multiple legs."""
    if not isinstance(value, list):
        return None
    if len(value) == 1 and isinstance(value[0], list):
        return value[0]
    return None if any(isinstance(row, list) for row in value) else value


# ------------------------------------------------------------------ one TBO result -> one option


def _text(value) -> str | None:
    return value.strip()[:80] or None if isinstance(value, str) else None


def _minutes(value) -> int | None:
    """TBO writes "04:10:00", and "1.02:35:00" for a day or longer."""
    match = re.fullmatch(r"(?:(\d{1,2})\.)?(\d{1,2}):(\d{2}):\d{2}", value) if isinstance(value, str) else None
    if not match:
        return None
    total = int(match[1] or 0) * 1440 + int(match[2]) * 60 + int(match[3])
    return total or None


def _bag(value) -> str | None:
    match = re.fullmatch(r"(\d{1,3})\s*(KG|PC\(s\)|PC)", value.strip(), re.I) if isinstance(value, str) else None
    if not match:
        return None
    amount = int(match[1])
    if match[2].upper() == "KG":
        return f"{amount} kg"
    return "none" if amount == 0 else f"{amount} bag{'s' if amount != 1 else ''}"


def _place(airport) -> dict | None:
    if not isinstance(airport, dict) or not re.fullmatch(r"[A-Z]{3}", str(airport.get("AirportCode"))):
        return None
    return {"code": airport["AirportCode"], "city": _text(airport.get("CityName")),
            "name": _text(airport.get("AirportName")), "terminal": _text(airport.get("Terminal"))}


def _leg(segment) -> dict | None:
    if not isinstance(segment, dict) or type(segment.get("Stops")) is not int or segment.get("StopOver") is not False:
        return None
    code, number = segment.get("Airline"), segment.get("FlightNumber")
    if not isinstance(code, str) or not re.fullmatch(r"[A-Z0-9]{2,3}", code):
        return None
    if not isinstance(number, str) or not re.fullmatch(r"[0-9]{1,5}[A-Z]?", number):
        return None
    start, end = _place(segment.get("Origin")), _place(segment.get("Destination"))
    try:
        depart, arrive = (datetime.fromisoformat(segment[k]) for k in ("DepartureTime", "ArrivalTime"))
    except (KeyError, TypeError, ValueError):
        return None
    if not start or not end or arrive.year < 2000 or depart.year < 2000:
        return None
    operator = segment.get("OperatingCarrier")
    seats = segment.get("NoOfSeatAvailable")
    return {
        "airline_code": code, "airline": _text(segment.get("AirlineName")) or code, "flight_number": f"{code} {number}",
        "operated_by": operator if isinstance(operator, str) and re.fullmatch(r"[A-Z0-9]{2,3}", operator) and operator != code else None,
        "from": start, "to": end, "depart": depart.isoformat(), "arrive": arrive.isoformat(),
        "duration_minutes": _minutes(segment.get("Duration")), "technical_stops": max(0, segment["Stops"]),
        "cabin": _text(segment.get("CabinClass")), "checked_bag": _bag(segment.get("IncludedBaggage")),
        "cabin_bag": _bag(segment.get("CabinBaggage")),
        "seats_left": seats if type(seats) is int and seats >= 0 else None,
    }


def _fee(result: dict, kind: str) -> int | None:
    """The change or cancellation fee TBO quotes in rupees; None when it only points at the fare rules."""
    for group in result.get("MiniFareRules") or []:
        for rule in group if isinstance(group, list) else []:
            if isinstance(rule, dict) and rule.get("Type") == kind:
                match = re.fullmatch(r"INR (\d{1,7})\*?", str(rule.get("Details")).strip())
                return int(match[1]) if match else None
    return None


def _inr(value, rate_micros: int | None) -> int | None:
    if value is None or rate_micros is None:
        return None
    return int((Decimal(value) * rate_micros / 1_000_000).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _option(result, origin: str, destination: str, departure_date: date, party: list, rates: dict) -> dict | None:
    if not isinstance(result, dict) or result.get("JourneyType") not in (None, 1):
        return None
    segments = _one_way_rows(result.get("Segments"))
    if not segments or len(segments) > _MAX_LEGS:
        return None
    legs = [_leg(s) for s in segments]
    if not all(legs):
        return None
    route = [legs[0]["from"]["code"], *(leg["to"]["code"] for leg in legs)]
    if route[0] != origin or route[-1] != destination or any(a["to"]["code"] != b["from"]["code"] for a, b in zip(legs, legs[1:])):
        return None
    times = [datetime.fromisoformat(leg[k]) for leg in legs for k in ("depart", "arrive")]
    # Both ends of a connection are at one airport, so its two local times can be subtracted.
    waits = [int((times[i + 1] - times[i]).total_seconds() // 60) for i in range(1, len(times) - 1, 2)]
    if times[0].date() != departure_date or any(w <= 0 for w in waits):
        return None
    for leg, wait in zip(legs, [None, *waits]):
        leg["layover_minutes"] = wait
    flown = [leg["duration_minutes"] for leg in legs]
    seats = [leg["seats_left"] for leg in legs]
    total, currency = _fare(result)
    fare = result.get("Fare") if isinstance(result.get("Fare"), dict) else {}
    if currency and currency not in rates:
        rates[currency] = 1_000_000 if currency == "INR" else fx.get_rate_micros(currency)[0]
    refundable = result.get("IsRefundAllowed")
    option = {
        "airlines": list(dict.fromkeys(leg["airline"] for leg in legs)),
        "flight_number": " + ".join(leg["flight_number"] for leg in legs),
        "origin": origin, "destination": destination,
        "depart": legs[0]["depart"], "arrive": legs[-1]["arrive"],
        "duration_minutes": sum(flown) + sum(waits) if all(flown) else None,
        "stops": len(legs) - 1 + sum(leg["technical_stops"] for leg in legs), "via": route[1:-1], "legs": legs,
        "cabin": legs[0]["cabin"], "checked_bag": legs[0]["checked_bag"], "cabin_bag": legs[0]["cabin_bag"],
        "seats_left": min(seats) if None not in seats else None,
        "refundable": refundable if isinstance(refundable, bool) else None,
        "change_fee_inr": _fee(result, "Reissue"), "cancel_fee_inr": _fee(result, "Cancellation"),
        "ticket_by": _text(result.get("LastTicketDate")),
        "fare": total, "currency": currency, "fare_inr": _inr(total, rates.get(currency)),
        "tax_inr": _inr(fare.get("Tax") if isinstance(fare.get("Tax"), (int, Decimal)) else None, rates.get(currency)),
        "party": party,
    }
    return {"id": "TBO-" + canonical_hash(option)[:20], **option}


# ------------------------------------------------------------------ ordering them


def _beats(a: dict, b: dict) -> bool:
    """a costs no more, takes no longer and is no harder to cancel than b, and is better at one of them."""
    x, y = ((o["fare_inr"], o["duration_minutes"], not o["refundable"]) for o in (a, b))
    return x != y and all(i <= j for i, j in zip(x, y))


def rank(options: list[dict], travelers: int) -> list[dict]:
    """Every flight in the order to show it: the best pick, the other flights nothing beats, the rest by price,
    and last the ones with a `problem`. `tags` say what a flight is best at."""
    for o in options:
        o["tags"] = []
    usable = [o for o in options if not o["problem"] and o["duration_minutes"]]
    good = [o for o in usable if not any(_beats(other, o) for other in usable)]
    if good:
        best = min(good, key=lambda o: (o["fare_inr"] + o["duration_minutes"] * _HOUR_VALUE_INR * travelers // 60, o["fare_inr"]))
        best["tags"].append("Best pick")
        min(good, key=lambda o: (o["fare_inr"], o["duration_minutes"]))["tags"].append("Cheapest")
        min(good, key=lambda o: (o["duration_minutes"], o["fare_inr"]))["tags"].append("Fastest")
    return sorted(options, key=lambda o: (o["problem"] is not None, "Best pick" not in o["tags"], not o["tags"],
                                          not any(o is g for g in good), o["fare_inr"] or 0))


def _result(rows: list, key: tuple) -> dict:
    origin, destination, day, adults, ages = key
    rates: dict = {}
    options = {}
    for row in rows:
        option = _option(row, origin, destination, day, [adults, *ages], rates)
        if option:
            options.setdefault(option["id"], option)
    found = sorted(options.values(), key=lambda o: (o["fare_inr"] is None, o["fare_inr"] or 0, o["duration_minutes"] or 0, o["depart"]))
    foreign = next((c for c in rates if c != "INR" and rates[c]), None)
    return {"source": "live", "reason": None, "message": None,
            "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "options": found,
            "rate": {"currency": foreign, "inr": str(Decimal(rates[foreign]) / 1_000_000)} if foreign else None}


# ------------------------------------------------------------------ talking to TBO


def _login(client: httpx.Client) -> None:
    global _token
    _token = None
    username, password = _credentials
    try:
        token = _post(client, _AUTH_URL, {"BookingMode": "API", "UserName": username, "Password": password}).get("TokenId")
    except (httpx.HTTPError, ValueError, RecursionError):
        token = None
    if not isinstance(token, str) or not token.strip() or len(token) > 256:
        raise _Unavailable("login")
    _token = token


def _search(key: tuple) -> dict:
    origin, destination, departure_date, adults, child_ages = key
    infants = sum(age < 2 for age in child_ages)
    children = sum(2 <= age <= 11 for age in child_ages)
    midnight = departure_date.isoformat() + "T00:00:00"
    with httpx.Client(follow_redirects=False, trust_env=False) as client:
        fresh = _token is None
        if fresh:
            _login(client)
        while True:
            body = _post(client, _SEARCH_URL, {
                "TokenId": _token,
                # The package route only permits direct loopback demo requests.
                # Never trust forwarded IPs or pass the browser fingerprint to TBO.
                "IPAddress": "127.0.0.1",
                "EndUserBrowserAgent": "PRISM/1.0",
                "PointOfSale": "IN",
                "RequestOrigin": "India",
                "JourneyType": 1,
                "DirectFlight": False,
                "AdultCount": adults + len(child_ages) - children - infants,
                "ChildCount": children,
                "InfantCount": infants,
                "FlightCabinClass": 1,
                "Segment": [{
                    "Origin": origin, "Destination": destination,
                    "PreferredAirlines": [],
                    "PreferredDepartureTime": midnight, "PreferredArrivalTime": midnight,
                }],
            })
            rows = _one_way_rows(body.get("Results"))
            if rows is not None:
                return _result(rows, key)
            if fresh:
                raise _Unavailable("search")
            _login(client)  # the reused login may have expired
            fresh = True


def _configured() -> bool:
    """True when the live login is set up; a changed login forgets the old one's answers."""
    global _credentials, _token
    enabled = os.getenv("PRISM_ENABLE_LIVE_CONNECTORS", "").strip().lower() in {"1", "true", "yes"}
    auth_url = os.getenv("TBO_AIR_AUTH_URL", "").strip()
    credentials = (os.getenv("TBO_AIR_USERNAME", "").strip(), os.getenv("TBO_AIR_PASSWORD", "").strip())
    if not enabled or auth_url.lower() != _AUTH_URL.lower() or not all(credentials):
        return False
    if credentials != _credentials:
        _cache.clear()
        _token = None
        _credentials = credentials
    return True


def warm() -> None:
    """Log in before the first search needs it. Runs in the background at start-up."""
    with _lock:
        if not _configured() or _token is not None:
            return
        try:
            with httpx.Client(follow_redirects=False, trust_env=False) as client:
                _login(client)
        except _Unavailable:
            pass  # the first search tries again and reports the reason


def _saved(key: tuple) -> dict | None:
    """The last good answer for this exact search, up to a day old. Only reads, so it is safe inside a package write."""
    payload = connector._load_replay_body(connector._build_replay_cache_key(_CONNECTOR, _ENDPOINT, _params(key)))
    if not isinstance(payload, dict) or not payload.get("options"):
        return None
    age = datetime.now(timezone.utc) - datetime.fromisoformat(payload["checked_at"])
    return {**payload, "source": "saved"} if age < _SAVED_FOR else None


def _params(key: tuple) -> dict:
    origin, destination, day, adults, ages = key
    return {"origin": origin, "destination": destination, "date": day.isoformat(), "adults": adults, "ages": list(ages)}


def _cached(key: tuple) -> dict | None:
    hit = _cache.get(key)
    if not hit or monotonic() >= hit[0]:
        return None
    result = deepcopy(hit[1])
    if result["source"] == "live":
        result["source"] = "cached"
    return result


def _key(origin, destination, departure_date, adults, child_ages) -> tuple | None:
    if not all(isinstance(code, str) and re.fullmatch(r"[A-Z]{3}", code) for code in (origin, destination)):
        return None
    if origin == destination or type(departure_date) is not date or type(adults) is not int or not 1 <= adults <= 9:
        return None
    if not isinstance(child_ages, tuple) or adults + len(child_ages) > 9:
        return None
    if any(type(age) is not int or not 0 <= age <= 17 for age in child_ages) or sum(age < 2 for age in child_ages) > adults:
        return None
    return origin, destination, departure_date, adults, tuple(sorted(child_ages))


def find_offer(offer_id: str, origin: str, destination: str, departure_date: date, adults: int, child_ages: tuple[int, ...]) -> dict | None:
    """The fare the traveller picked, from what TBO last answered for this same search. Never calls TBO."""
    key = _key(origin, destination, departure_date, adults, child_ages)
    if key is None:
        return None
    for held in (_cached, _saved):
        result = held(key) or {}
        offer = next((o for o in result.get("options", []) if o["id"] == offer_id), None)
        if offer:
            return {**offer, "checked_at": result["checked_at"]}
    return None


def search_air(origin: str, destination: str, departure_date: date, adults: int, child_ages: tuple[int, ...]) -> dict:
    """Every fare TBO offers this party on this route and day, or the reason there are none."""
    key = _key(origin, destination, departure_date, adults, child_ages)
    if key is None:
        return offline("request")
    if not _configured():
        return offline("not_configured")
    if not _slots.acquire(blocking=False):
        return _saved(key) or offline("busy")
    queued_at = monotonic()
    try:
        if _token is None and (saved := _saved(key)):
            # Show the saved fares now and log in behind them, so asking again gets fresh ones.
            threading.Thread(target=warm, name="tbo-air-login", daemon=True).start()
            return saved
        if not _lock.acquire(timeout=_AUTH_TIMEOUT + _SEARCH_TIMEOUT):
            return offline("busy")
        try:
            if hit := _cached(key):
                _cache.move_to_end(key)
                return hit
            # Avoid starting another slow login after most of the browser wait has already elapsed.
            if _token is None and monotonic() - queued_at > 3:
                return offline("login")
            started = monotonic()
            try:
                result = _search(key)
                if result["options"]:
                    connector._put_replay_cache_entry(
                        connector_id=_CONNECTOR, endpoint_name=_ENDPOINT, search_params=_params(key), http_status=200,
                        response_headers=None, payload=result, latency_ms=int((monotonic() - started) * 1000))
            except _Unavailable as e:
                result = offline(str(e))
            except (httpx.HTTPError, ValueError, RecursionError):
                result = offline("search")
            if result["source"] == "offline":
                result = _saved(key) or result
            _cache[key] = (monotonic() + (_CACHE_TTL if result["source"] == "live" else 15), deepcopy(result))
            _cache.move_to_end(key)
            if len(_cache) > 64:
                _cache.popitem(last=False)
            return result
        finally:
            _lock.release()
    finally:
        _slots.release()
