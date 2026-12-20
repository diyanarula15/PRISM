import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import date

import httpx
import pytest

from app.services import prism_air

_DAY = date(2030, 4, 10)


@pytest.fixture
def air(monkeypatch):
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("TBO_AIR_AUTH_URL", prism_air._AUTH_URL.lower())
    monkeypatch.setenv("TBO_AIR_USERNAME", "test-user")
    monkeypatch.setenv("TBO_AIR_PASSWORD", "test-password")
    monkeypatch.setattr(prism_air, "_credentials", None)
    monkeypatch.setattr(prism_air, "_token", None)
    prism_air._calls.clear()
    prism_air._cache.clear()
    yield prism_air
    prism_air._calls.clear()
    prism_air._cache.clear()


def test_air_filters_nondirect_results_and_reuses_snapshot(air, monkeypatch):
    segment = {
        "Origin": {"AirportCode": "DEL"},
        "Destination": {"AirportCode": "BOM"},
        "DepartureTime": "2030-04-10T23:00:00",
        "ArrivalTime": "2030-04-11T01:00:00",
        "Airline": "6E", "FlightNumber": "123", "Stops": 0, "StopOver": False,
    }
    result = {"Segments": [[segment]], "Fare": {"TotalFare": "102.330", "AgentPreferredCurrency": "USD"}}
    connection = {"Segments": [[segment, segment]]}
    stopover = {"Segments": [[dict(segment, StopOver=True)]]}
    wrong_date = {"Segments": [[dict(segment, DepartureTime="2030-04-09T23:00:00")]]}
    wrong_airport = {"Segments": [[dict(segment, Destination={"AirportCode": "PNQ"})]]}
    calls = []
    def respond(request):
        payload = json.loads(request.content)
        calls.append(str(request.url))
        if str(request.url) == air._AUTH_URL:
            assert request.extensions["timeout"]["read"] == 60
            assert payload["BookingMode"] == "API"
            return httpx.Response(200, json={"IsSuccess": True, "TokenId": "test-token"})
        assert payload["TokenId"] == "test-token"
        assert (payload["PointOfSale"], payload["RequestOrigin"]) == ("IN", "India")
        assert (payload["AdultCount"], payload["ChildCount"], payload["InfantCount"]) == (2, 1, 1)
        assert payload["Segment"][0]["PreferredDepartureTime"] == "2030-04-10T00:00:00"
        return httpx.Response(200, json={
            "IsSuccess": True,
            "Results": [[connection, stopover, wrong_date, wrong_airport, result, deepcopy(result)]],
        })

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(air.httpx, "Client", lambda **kwargs: client)
    live = air.search_air("DEL", "BOM", _DAY, 2, (7, 1))
    assert live["source"] == "live"
    assert live["options"] == [{
        "airline": "6E", "flight_number": "123", "origin": "DEL", "destination": "BOM",
        "depart": "2030-04-10T23:00:00", "arrive": "2030-04-11T01:00:00",
        "fare": "102.330", "currency": "USD",
    }]
    live["options"].clear()
    cached = air.search_air("DEL", "BOM", _DAY, 2, (1, 7))
    assert cached["source"] == "cached"
    assert cached["checked_at"] == live["checked_at"]
    assert len(cached["options"]) == 1
    assert calls == [air._AUTH_URL, air._SEARCH_URL]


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
    assert air.search_air("DEL", "BOM", _DAY, 1, ()) == {
        "source": "offline", "checked_at": None, "options": [],
    }


def test_failed_auth_is_counted_and_supplier_error_is_omitted(air, monkeypatch):
    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        @contextmanager
        def stream(self, method, url, json, timeout):
            response = httpx.Response(
                200, json={"IsSuccess": False, "Errors": [{"UserMessage": "sensitive upstream details"}]},
                request=httpx.Request(method, url),
            )
            yield response

    monkeypatch.setattr(air.httpx, "Client", lambda **kwargs: Client())
    for day in range(1, 13):
        assert air.search_air("DEL", "BOM", _DAY.replace(day=day), 1, ()) == {
            "source": "offline", "checked_at": None, "options": [],
        }
    assert len(air._calls) == air._CALL_LIMIT
