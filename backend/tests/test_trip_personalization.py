"""Explicit style, city-count, attraction, and stay preferences for package options."""

import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import app

TRIP = {
    "departure": "BLR",
    "country": "Japan",
    "start_date": "2027-04-10",
    "nights": 6,
    "adults": 2,
    "child_ages": [],
    "budget": 350_000,
}
PREFERENCES = {
    "style": "BACKPACKING",
    "city_count": 2,
    "must_visit_id": "ATT-KYO-001",
    "stay": "VALUE",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "personalized.db"))
    with TestClient(app) as c:
        yield c


def _search(client, preferences=None, **trip):
    body = {**TRIP, **trip}
    if preferences is not None:
        body["preferences"] = preferences
    return client.post("/api/package-options", json=body)


def test_personalized_options_include_required_attraction_and_save_selected(client):
    response = _search(client, PREFERENCES)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "OPTIONS"
    settings = body["personalization"]
    assert settings["applied"] == PREFERENCES
    assert settings["max_cities"] == 3
    assert {a["city"] for a in settings["attractions"]} == {"Tokyo", "Kyoto", "Osaka"}
    assert not settings["hostel_cities"]
    assert body["options"]
    for option in body["options"]:
        assert len(option["cities"]) == 2
        assert "Kyoto" in option["cities"]
        assert option["total_inr"] <= TRIP["budget"]
        event_ids = {
            event["catalog_id"]
            for day in option["preview"]["days"]
            for event in day.get("events", [])
        }
        assert "ATT-KYO-001" in event_ids

    chosen = body["options"][0]
    saved = client.post(
        f"/api/package-options/{body['search_id']}/select",
        json={"option_id": chosen["option_id"]},
    )
    assert saved.status_code == 201
    package = saved.json()["package"]
    assert package["status"] == "PLANNED"
    assert package["total_inr"] == chosen["total_inr"]
    assert package["days"] == chosen["preview"]["days"]


@pytest.mark.parametrize(
    "preferences",
    [
        {**PREFERENCES, "must_visit_id": "ATT-BKK-001"},
        {"city_count": 4},
        {"city_count": True},
        {"stay": "HOSTEL"},
    ],
)
def test_invalid_or_excessive_preference_is_422(client, preferences):
    response = _search(client, preferences)
    assert response.status_code == 422
    assert response.json()["error"] == "INVALID_PREFERENCES"


def test_infeasible_preferences_return_422_without_silent_fallback(client):
    response = _search(client, PREFERENCES, budget=1000)
    assert response.status_code == 422
    assert response.json()["error"] == "NO_PREFERENCE_MATCH"
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM packages").fetchone()[0] == 0


def test_preferences_are_isolated_between_searches(client):
    plain = _search(client).json()
    assert plain["personalization"]["applied"] is None
    assert any("Cheapest" in o["labels"] for o in plain["options"])
    for n in (1, 2):
        result = _search(client, {"city_count": n, "stay": "COMFORT"}).json()
        assert result["options"]
        for option in result["options"]:
            assert len(option["cities"]) == n
            assert all(h["stars"] >= 4 for h in option["hotels"])
    assert _search(client, {}).json()["options"] == plain["options"]


def test_pace_changes_first_route_without_an_explicit_city_count(client):
    backpack = _search(client, {"style": "BACKPACKING"}).json()["options"][0]
    relaxed = _search(client, {"style": "RELAXED"}).json()["options"][0]
    assert len(backpack["cities"]) == 3
    assert len(relaxed["cities"]) == 1
    assert all(sum(e["kind"] == "ATTRACTION" for e in d["events"]) <= 1
               for d in relaxed["preview"]["days"])


def test_hostel_only_uses_named_properties(client):
    prefs = {"stay": "HOSTEL", "city_count": 1}
    # No Bangkok hostel room is available for the entire April 10–14 stay.
    sold_out = _search(client, prefs, country="Thailand", nights=4, adults=1)
    assert sold_out.status_code == 422
    assert sold_out.json()["error"] == "NO_PREFERENCE_MATCH"

    available = _search(client, prefs, country="Thailand", nights=4, adults=1, start_date="2027-04-08")
    assert available.status_code == 200, available.text
    body = available.json()
    assert "Bangkok" in body["personalization"]["hostel_cities"]
    assert body["options"]
    assert all("Hostel" in h["name"] for option in body["options"] for h in option["hotels"])
