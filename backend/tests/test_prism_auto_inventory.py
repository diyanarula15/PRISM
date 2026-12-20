"""PRISM automatic search uses fake transports and an isolated SQLite catalogue."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from runpy import run_path
from threading import Event

from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.prism.schemas import Preferences
from app.repositories import packages
from app.services import prism_air, prism_auto_inventory as auto, prism_connectivity as tbo

SEARCH = {"X-PRISM-Search": "1"}
START = (datetime.now(timezone.utc).date() + timedelta(days=30)).isoformat()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "search.db"))
    for name in ("PRISM_OPERATOR_TOKEN", "PRISM_HOST", "HOST", "UVICORN_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PRISM_OPERATOR_MODE", "demo_local")
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("PRISM_TBO_STAGING_API_KEY", "test")
    monkeypatch.setattr(tbo, "_CONNECTORS", tbo._build_default_connectors())
    with TestClient(app) as http:
        yield http


def test_backend_loader_only_reads_supplier_settings(tmp_path, monkeypatch):
    load = run_path(str(Path(__file__).resolve().parents[2] / "scripts/start_backend.py"))["load_settings"]
    for name in ("TBO_AIR_PASSWORD", "PRISM_TBO_STAGING_BASE_URL", "UNTRUSTED_SETTING"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "false")
    settings = tmp_path / ".env.tbo.local"
    load(settings)
    settings.write_text("UNTRUSTED_SETTING=yes\nPRISM_ENABLE_LIVE_CONNECTORS=true\n"
                        "PRISM_TBO_STAGING_BASE_URL=http://example.invalid\nTBO_AIR_PASSWORD='a${HOME}b'\n")
    load(settings)
    import os
    assert "UNTRUSTED_SETTING" not in os.environ
    assert os.environ["PRISM_ENABLE_LIVE_CONNECTORS"] == "false"
    assert os.environ["TBO_AIR_PASSWORD"] == "a${HOME}b"
    assert tbo._hotel_base_url() == "https://example.invalid"
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "http://example.invalid")
    assert not tbo.tbo_staging_ready()


def test_submit_uses_exact_stay_cache_and_falls_back(client, monkeypatch):
    calls = []

    def fetch(cfg, *, endpoint, search_params, automatic):
        calls.append((endpoint, search_params, automatic))
        if endpoint == "city_list":
            payload = {"CityList": [{"Name": "Dubai Marina", "Code": 1}, {"Name": "Dubai", "Code": 2}]}
        elif endpoint == "hotel_static":
            payload = {"Hotels": [
                {"HotelCode": str(i), "HotelName": "Test Plaza", "CityName": "Dubai", "CountryCode": "AE",
                 "Address": "Plaza Road, Dubai", "Latitude": "25.2082", "Longitude": "55.2719", "HotelRating": "FiveStar"}
                for i in range(10, 22)
            ]}
        elif len(calls) == 3:
            payload = {"HotelResult": [{"HotelCode": "10", "Currency": "INR", "Rooms": [{
                "Name": ["Double King Room"], "BookingCode": "test-room", "MealType": "Room_Only",
                "TotalFare": 9000, "TotalTax": 900, "IsRefundable": True,
            }]}]}
        else:
            raise TimeoutError("supplier unreachable")
        return 200, {}, payload, 3

    monkeypatch.setattr(tbo, "_execute_tbo_http_request", fetch)
    path = "/api/prism/discover?compact=true"
    prefs = {"destination": "Dubai", "start_date": START, "days": 4, "adults": 2}
    for headers in ({}, {**SEARCH, "X-Forwarded-For": "127.0.0.1"}):
        assert client.post(path, headers=headers, json=prefs).headers["X-PRISM-Stay-Source"] == "local"
    assert calls == []
    live = client.post(path, headers=SEARCH, json=prefs)
    assert live.status_code == 200
    assert live.headers["X-PRISM-Stay-Source"] == "live"
    assert calls[0] == ("city_list", {"CountryCode": "AE"}, True)
    assert calls[1][1]["CityCode"] == "2"
    params = calls[2][1]
    assert params["HotelCodes"] == ",".join(str(i) for i in range(10, 20))
    assert params["PaxRooms"] == [{"Adults": 2, "Children": 0, "ChildrenAges": []}]
    assert params["CheckIn"] == START
    assert params["CheckOut"] == (datetime.fromisoformat(START).date() + timedelta(days=3)).isoformat()
    assert not {"CityCode", "budget", "interests", "travel_dna"} & params.keys()
    again = client.post(path, headers=SEARCH, json=prefs)
    assert again.headers["X-PRISM-Stay-Source"] == "cached"
    assert again.headers["X-PRISM-Stay-Checked-At"] == live.headers["X-PRISM-Stay-Checked-At"]
    assert len(calls) == 3
    for _ in range(2):
        fallback = client.post(path, headers=SEARCH, json={**prefs, "adults": 3})
        assert fallback.status_code == 200 and fallback.json()["preferences"]["adults"] == 3
        assert fallback.headers["X-PRISM-Stay-Source"] == "local"
        assert "X-PRISM-Stay-Checked-At" not in fallback.headers
    assert len(calls) == 4


def test_stalled_supplier_does_not_build_queue(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "stalled.db"))
    monkeypatch.setattr(tbo, "tbo_staging_ready", lambda: True)
    monkeypatch.setattr(auto, "_WAIT_SECONDS", 0.01)
    release = Event()
    monkeypatch.setattr(auto, "_check", lambda *args: release.wait(2) and ("live", START))
    try:
        assert auto.check_stays(Preferences(start_date=START)) == ("local", None)
        task = auto._pending[1]
        assert auto.check_stays(Preferences(start_date=START)) == ("local", None)
        assert auto.check_stays(Preferences(start_date=START, adults=3)) == ("local", None)
        assert auto._pending[1] is task
    finally:
        release.set()
        auto._pending[1].result(timeout=3)


def test_air_only_reads_the_saved_version_and_leg(client, monkeypatch):
    trip = {"departure": "BLR", "country": "Japan", "start_date": "2027-04-10", "nights": 6,
            "adults": 2, "child_ages": [6], "budget": 350000}
    package = client.post("/api/packages", json=trip).json()["package"]
    saved = packages.get_package(package["id"])
    url = f"/api/packages/{package['id']}/flight-options"
    query = {"base_version": saved.version, "direction": "return"}
    calls = []

    def search(*args):
        calls.append(args)
        return {"source": "live", "checked_at": START, "options": []}

    monkeypatch.setattr(prism_air, "search_air", search)
    assert client.post(url, json=query).json()["source"] == "offline"
    assert client.post(url, json={**query, "base_version": 99}, headers=SEARCH).status_code == 409
    assert client.post(url, json={**query, "origin": "DEL"}, headers=SEARCH).status_code == 422
    assert calls == []
    leg = saved.package.return_flight
    assert client.post(url, json=query, headers=SEARCH).json()["source"] == "live"
    assert calls == [(leg.from_airport, leg.to_airport, leg.departure.date(), 2, (6,))]
    assert packages.get_package(package["id"]).package == saved.package
