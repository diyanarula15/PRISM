import json
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.catalog.load import load_catalog
from app.db import create_tables
from app.lib.money import rupees
from app.main import app
from app.services import prism_air
from app.validate.validate_trip import validate_trip
from test_prism_reaudit_fixes import isolated  # noqa: F401

_DAY = date(2030, 4, 10)
_AUTH = prism_air._AUTH_URL
_SEARCH = prism_air._SEARCH_URL


@pytest.fixture
def air(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "air.db"))
    create_tables()
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("TBO_AIR_AUTH_URL", _AUTH.lower())
    monkeypatch.setenv("TBO_AIR_USERNAME", "test-user")
    monkeypatch.setenv("TBO_AIR_PASSWORD", "test-password")
    monkeypatch.setattr(prism_air, "_credentials", None)
    monkeypatch.setattr(prism_air, "_token", None)
    monkeypatch.setattr(prism_air.fx, "get_rate_micros", lambda currency: (84_500_000, {}))
    prism_air._calls.clear()
    prism_air._cache.clear()
    yield prism_air
    prism_air._calls.clear()
    prism_air._cache.clear()


_REAL_CLIENT = httpx.Client


def _http(monkeypatch, air, respond):
    monkeypatch.setattr(air.httpx, "Client", lambda **kwargs: _REAL_CLIENT(transport=httpx.MockTransport(respond)))


def _ok_auth(request, token="test-token"):
    return httpx.Response(200, json={"IsSuccess": True, "TokenId": token})


def _seg(frm, to, depart, arrive, number, airline="6E", **extra):
    return {"Origin": {"AirportCode": frm}, "Destination": {"AirportCode": to},
            "DepartureTime": depart, "ArrivalTime": arrive, "Airline": airline, "FlightNumber": number,
            "Stops": 0, "StopOver": False, "Duration": "02:10:00", "NoOfSeatAvailable": 9,
            "IncludedBaggage": "25 KG", "CabinBaggage": "7 KG", "CabinClass": "Economy",
            "AirlineName": "IndiGo", **extra}


def _result(segments, fare="100", **extra):
    return {"Segments": [segments], "Fare": {"TotalFare": fare, "AgentPreferredCurrency": "USD"},
            "IsRefundAllowed": False, **extra}


def _nonstop():
    return _result([_seg("DEL", "BOM", "2030-04-10T23:00:00", "2030-04-11T01:10:00", "789")], fare="100")


# ------------------------------------------------------------------ search and normalising


def test_search_returns_nonstop_and_one_stop_and_drops_unusable_results(air, monkeypatch):
    first = _seg("DEL", "HYD", "2030-04-10T06:00:00", "2030-04-10T08:00:00", "123", Duration="02:00:00")
    second = _seg("HYD", "BOM", "2030-04-10T09:30:00", "2030-04-10T10:45:00", "456", Duration="01:15:00")
    one_stop = _result([first, second], fare="80", IsRefundAllowed=True, MiniFareRules=[[
        {"Type": "Reissue", "Details": "INR 12000*"}, {"Type": "Cancellation", "Details": "INR 5000*"}]])
    broken = _result([first, dict(second, DepartureTime="2030-04-10T07:00:00", ArrivalTime="2030-04-10T07:40:00")])
    stopover = _result([dict(_seg("DEL", "BOM", "2030-04-10T23:00:00", "2030-04-11T01:10:00", "999"), StopOver=True)])
    wrong_date = _result([_seg("DEL", "BOM", "2030-04-09T23:00:00", "2030-04-10T01:10:00", "998")])
    wrong_airport = _result([_seg("DEL", "PNQ", "2030-04-10T23:00:00", "2030-04-11T01:10:00", "997")])
    calls = []

    def respond(request):
        payload = json.loads(request.content)
        calls.append(str(request.url))
        if str(request.url) == _AUTH:
            return _ok_auth(request)
        assert payload["TokenId"] == "test-token"
        assert payload["DirectFlight"] is False
        body = [[one_stop, _nonstop(), broken, stopover, wrong_date, wrong_airport]]
        return httpx.Response(200, json={"IsSuccess": True, "Results": body})

    _http(monkeypatch, air, respond)
    live = air.search_air("DEL", "BOM", _DAY, 1, ())
    assert live["source"] == "live"
    by_number = {o["flight_number"]: o for o in live["options"]}
    assert set(by_number) == {"6E 123 + 6E 456", "6E 789"}

    stop = by_number["6E 123 + 6E 456"]
    assert (stop["via"], stop["stops"], stop["duration_minutes"]) == (["HYD"], 1, 285)
    assert stop["legs"][1]["layover_minutes"] == 90
    assert (stop["checked_bag"], stop["refundable"]) == ("25 kg", True)
    assert (stop["change_fee_inr"], stop["cancel_fee_inr"]) == (12000, 5000)
    assert (stop["fare"], stop["currency"], stop["fare_inr"]) == ("80", "USD", 6760)

    direct = by_number["6E 789"]
    assert (direct["via"], direct["stops"], direct["refundable"]) == ([], 0, False)
    assert direct["fare_inr"] == 8450

    count = len(calls)
    again = air.search_air("DEL", "BOM", _DAY, 1, ())
    assert again["source"] == "cached"
    assert again["checked_at"] == live["checked_at"]
    assert len(calls) == count  # no new HTTP call


# ------------------------------------------------------------------ choosing the shortlist


def _fare(id_, fare, duration, refundable=False, problem=None):
    return {"id": id_, "fare_inr": fare, "duration_minutes": duration, "refundable": refundable, "problem": problem}


def test_rank_keeps_every_flight_in_order_and_tags_the_picks():
    options = [
        _fare("A", 5000, 900),                    # cheapest, slow
        _fare("B", 9000, 200),                    # dear and fast: best pick and fastest
        _fare("C", 9500, 1000),                   # dearer and slower than A and B: beaten, so untagged
        _fare("D", 9600, 1000, refundable=True),  # dearer, but refundable: nothing beats it
        _fare("E", 1000, 100, problem="Not enough seats for your party."),  # cheap and quick, but not possible
    ]
    ranked = prism_air.rank(options, 1)
    assert [o["id"] for o in ranked] == ["B", "A", "D", "C", "E"]
    assert [o["tags"] for o in ranked] == [["Best pick", "Fastest"], ["Cheapest"], [], [], []]


def test_rank_puts_impossible_flights_last_and_never_tags_them():
    options = [
        _fare("A", 5000, 900),
        _fare("B", None, 200, problem="No confirmed fare in rupees."),
        _fare("C", 6000, None),  # no duration: cannot be compared, so no tag
    ]
    ranked = prism_air.rank(options, 1)
    assert [o["id"] for o in ranked] == ["A", "C", "B"]
    assert ranked[0]["tags"] == ["Best pick", "Cheapest", "Fastest"]
    assert ranked[1]["tags"] == [] and ranked[2]["tags"] == []


# ------------------------------------------------------------------ logins and limits


def test_expired_login_is_renewed_once_and_the_search_retried(air, monkeypatch):
    monkeypatch.setattr(air, "_credentials", ("test-user", "test-password"))  # already logged in with these
    monkeypatch.setattr(air, "_token", "old")
    calls, tokens = [], []

    def respond(request):
        calls.append(str(request.url))
        if str(request.url) == _AUTH:
            return _ok_auth(request, "new")
        payload = json.loads(request.content)
        tokens.append(payload["TokenId"])
        if payload["TokenId"] == "old":
            return httpx.Response(200, json={"IsSuccess": False})
        return httpx.Response(200, json={"IsSuccess": True, "Results": [[_nonstop()]]})

    _http(monkeypatch, air, respond)
    live = air.search_air("DEL", "BOM", _DAY, 1, ())
    assert live["source"] == "live"
    assert [o["flight_number"] for o in live["options"]] == ["6E 789"]
    assert tokens == ["old", "new"]
    assert calls == [_SEARCH, _AUTH, _SEARCH]


@pytest.mark.parametrize("url", [
    "http://xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency",
    "https://xmloutapi.tboair.com.evil.example/API/V1/Authenticate/ValidateAgency",
    "https://xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency?key=value",
])
def test_air_rejects_unapproved_auth_urls(air, monkeypatch, url):
    monkeypatch.setenv("TBO_AIR_AUTH_URL", url)

    def unexpected_call(**kwargs):
        pytest.fail("Invalid Air configuration reached the HTTP client")

    monkeypatch.setattr(air.httpx, "Client", unexpected_call)
    assert air.search_air("DEL", "BOM", _DAY, 1, ()) == prism_air.offline("not_configured")


def test_failed_login_is_offline_and_hides_the_upstream_text(air, monkeypatch):
    def respond(request):
        return httpx.Response(200, json={"IsSuccess": False, "Errors": [{"UserMessage": "sensitive upstream details"}]})

    _http(monkeypatch, air, respond)
    result = air.search_air("DEL", "BOM", _DAY, 1, ())
    assert result == air.offline("login")
    assert result["source"] == "offline" and result["reason"] == "login"
    assert "sensitive" not in json.dumps(result)


def test_search_stops_at_the_hourly_tbo_call_limit(air, monkeypatch):
    monkeypatch.setattr(air, "_CALL_LIMIT", 3)
    calls = []

    def respond(request):
        calls.append(str(request.url))
        if str(request.url) == _AUTH:
            return _ok_auth(request)
        return httpx.Response(200, json={"IsSuccess": True, "Results": []})

    _http(monkeypatch, air, respond)
    results = [air.search_air("DEL", "BOM", _DAY.replace(day=d), 1, ()) for d in (1, 2, 3)]
    assert [r["source"] for r in results] == ["live", "live", "offline"]
    assert results[2] == air.offline("limit")
    assert len(calls) == 3


# ------------------------------------------------------------------ saved answers


def test_saved_answer_is_served_without_tbo_and_expires_after_a_day(air, monkeypatch):
    calls = []

    def respond(request):
        calls.append(str(request.url))
        if str(request.url) == _AUTH:
            return _ok_auth(request)
        return httpx.Response(200, json={"IsSuccess": True, "Results": [[_nonstop()]]})

    _http(monkeypatch, air, respond)
    live = air.search_air("DEL", "BOM", _DAY, 1, ())
    assert live["source"] == "live"

    air._cache.clear()
    monkeypatch.setattr(air, "_token", None)
    monkeypatch.setattr(air, "warm", lambda: None)
    calls.clear()
    saved = air.search_air("DEL", "BOM", _DAY, 1, ())
    assert saved["source"] == "saved"
    assert saved["options"] == live["options"]
    assert calls == []

    class TwoDaysLater(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(days=2)

    air._cache.clear()
    monkeypatch.setattr(air, "_token", None)
    monkeypatch.setattr(air, "datetime", TwoDaysLater)
    calls.clear()

    def tbo_down(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"IsSuccess": False})

    _http(monkeypatch, air, tbo_down)
    stale = air.search_air("DEL", "BOM", _DAY, 1, ())
    assert stale == air.offline("login")  # the day-old answer is not used
    assert calls == [_AUTH]


# ------------------------------------------------------------------ through the API client


@pytest.fixture
def client(isolated, monkeypatch):  # noqa: F811
    for name in ("PRISM_OPERATOR_TOKEN", "PRISM_HOST", "HOST", "UVICORN_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PRISM_OPERATOR_MODE", "demo_local")
    with TestClient(app) as http:
        yield http


@pytest.fixture
def holiday(client):
    body = dict(departure="BLR", country="Indonesia", start_date="2027-04-10", nights=4, adults=2,
                child_ages=[], budget=400000)
    return client.post("/api/packages", json=body).json()["package"]


def test_held_tbo_fare_is_booked_exported_and_revalidated(client, holiday, monkeypatch):
    arrival = next(i for i in holiday["items"] if i["item_id"] == "flight:arrival")
    leg = arrival["details"]
    day = holiday["start_date"]
    rates = {}
    fare = prism_air._option(
        {"Segments": [[_seg(leg["from"]["code"], leg["to"]["code"], f"{day}T04:40:00", f"{day}T13:55:00",
                            "718", airline="AV", Duration="06:45:00", NoOfSeatAvailable=9,
                            AirlineName="AirVeda")]],
         "Fare": {"TotalFare": "40000", "AgentPreferredCurrency": "INR"}, "IsRefundAllowed": True},
        leg["from"]["code"], leg["to"]["code"], date.fromisoformat(day), [2], rates)
    fare = {**fare, "id": "TBO-test1", "checked_at": "2027-04-09T00:00:00+00:00"}
    monkeypatch.setattr(prism_air, "search_air", lambda *args: {
        "source": "live", "reason": None, "message": None, "checked_at": fare["checked_at"],
        "options": [deepcopy(fare)], "rate": None})
    monkeypatch.setattr(prism_air, "find_offer", lambda *args: deepcopy(fare))
    headers = {"X-PRISM-Search": "1"}
    base = holiday["version"]

    listed = client.post(f"/api/packages/{holiday['id']}/flight-options",
                         json={"direction": "arrival", "base_version": base}, headers=headers).json()
    [option] = listed["options"]
    assert option["id"] == "TBO-test1"
    assert option["problem"] is None and "Best pick" in option["tags"]
    command = {**option["command"], "base_version": base}
    assert command == {"kind": "CHANGE_ARRIVAL_FLIGHT", "flight_id": "TBO-test1", "base_version": base}

    preview = client.post(f"/api/packages/{holiday['id']}/preview-change", json=command).json()
    assert preview["valid"], preview
    assert client.post(f"/api/packages/{holiday['id']}/apply-change", json=command).status_code == 409

    saved = client.post(f"/api/packages/{holiday['id']}/apply-change",
                        json={**command, "preview_token": preview["preview_token"]})
    assert saved.status_code == 200, saved.text
    held = next(i for i in saved.json()["package"]["items"] if i["item_id"] == "flight:arrival")
    assert (held["catalog_id"], held["price_inr"]) == ("TBO-test1", 40000)
    assert held["details"]["live_offer"]["id"] == "TBO-test1"

    exported = client.get(f"/api/packages/{holiday['id']}/export").json()
    trip_flight = next(i for i in exported["items"] if i.get("live_offer"))
    assert trip_flight["live_offer"]["id"] == "TBO-test1"
    catalog = load_catalog()
    assert not [v for v in validate_trip(exported, catalog, "EDITED") if v.rule == "R-FLT-LIVE"]

    trip_flight["live_offer"]["party"] = [1]  # a fare held for one traveller on a two-traveller holiday
    assert "R-FLT-LIVE" in [v.rule for v in validate_trip(exported, catalog, "EDITED")]
