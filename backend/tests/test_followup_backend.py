import copy
import json
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from app.catalog.load import load_catalog
from app.db import connect
from app.engine.build import FOUND, MINIMUM_COST, build_package
from app.engine.constraints import PlanningConstraints, RequiredAttraction
from app.engine.options import BEST_RATED, FASTEST, find_package_options
from app.main import app
from app.routes import package_options, packages
from app.services.itinerary import build_day_timeline
from fixtures import menon_trip
from synth import request, simple_world


TRIP = {
    "departure": "DEL",
    "country": "Japan",
    "start_date": "2027-04-10",
    "nights": 5,
    "adults": 1,
    "child_ages": [],
    "budget": 100_000,
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "app.db"))
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def _count_packages():
    with connect() as conn:
        return conn.execute("SELECT count(*) FROM packages").fetchone()[0]


@pytest.mark.parametrize("endpoint", ["packages", "package-options", "date-prices"])
def test_request_rejects_trip_math_past_largest_calendar_year(client, endpoint):
    response = client.post(f"/api/{endpoint}", json={**TRIP, "start_date": "9999-12-31"})
    assert response.status_code == 422, response.text
    assert "start_date" in response.json()["field_errors"]
    assert _count_packages() == 0


def test_price_range_rejects_a_compact_iso_date(client):
    response = client.post("/api/date-prices", json={**TRIP, "range_start": "20270410", "range_end": "2027-04-10"})
    assert response.status_code == 422, response.text
    assert response.json()["error"] == "INVALID_RANGE"


def test_validate_rejects_a_transfer_with_unrepresentable_arrival(client):
    trip = menon_trip()
    transfer = next(item for item in trip["items"] if item["type"] == "transfer")
    transfer.update(start="9999-12-31T23:59", end=None)
    response = client.post("/api/validate", json=trip)
    assert response.status_code == 200, response.text
    assert not response.json()["valid"]
    assert any(v["item_id"] == transfer["item_id"] for v in response.json()["violations"])


def test_validate_requires_transfer_end_even_when_it_is_null(client):
    trip = menon_trip()
    transfer = next(item for item in trip["items"] if item["type"] == "transfer")
    del transfer["end"]
    response = client.post("/api/validate", json=trip)
    assert response.status_code == 422
    assert any(v["item_id"] == transfer["item_id"] for v in response.json()["violations"])


def test_validate_rejects_nonfinite_price_input(client):
    trip = menon_trip()
    trip["items"][0]["price_inr"] = float("nan")
    response = client.post("/api/validate", content=json.dumps(trip), headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert any(v["item_id"] == trip["items"][0]["item_id"] for v in response.json()["violations"])


@pytest.mark.parametrize(("check_in", "check_out", "expected"), [
    ("0001-01-01", "9999-12-31", "R-PLAN-6"),
    ("9999-12-31", "0001-01-01", "R-PLAN-3"),
])
def test_validate_does_not_check_room_stock_for_invalid_stay_dates(client, monkeypatch, check_in, check_out, expected):
    from app.routes import validate

    class NoAvailabilityChecks(dict):
        def get(self, key, default=None):
            if key[0] == hotel["room_id"]:
                raise AssertionError("invalid stays cannot query room stock")
            return super().get(key, default)

    trip = menon_trip()
    hotel = next(item for item in trip["items"] if item["type"] == "hotel")
    hotel.update(start=check_in, end=check_out)
    catalog = copy.deepcopy(load_catalog())
    catalog.indexes.availability_by_room_date = NoAvailabilityChecks(catalog.indexes.availability_by_room_date)
    monkeypatch.setattr(validate, "load_catalog", lambda: catalog)

    response = client.post("/api/validate", json=trip)
    assert response.status_code == 200
    assert (expected, hotel["item_id"]) in {(v["rule"], v["item_id"]) for v in response.json()["violations"]}


@pytest.mark.parametrize("reference", ["1234567890\n", "١٢٣٤٥٦٧٨٩٠"])
def test_validate_requires_the_same_reservation_reference_as_lookup(client, reference):
    trip = menon_trip()
    for item in trip["items"]:
        item.update(status="BOOKED", booking={"reference": reference})
    response = client.post("/api/validate", json=trip)
    assert response.status_code == 200
    assert {v["rule"] for v in response.json()["violations"]} == {"R-BOOK-1"}


def test_over_budget_option_requires_a_json_boolean_to_accept(client):
    result = client.post("/api/package-options", json=TRIP).json()
    fastest = next(option for option in result["options"] if FASTEST in option["labels"])
    assert fastest["over_budget"]
    response = client.post(f"/api/package-options/{result['search_id']}/select",
                           json={"option_id": fastest["option_id"], "accept_over_budget": "yes"})
    assert response.status_code == 422
    assert _count_packages() == 0


def test_over_budget_fastest_never_becomes_cheapest_on_choose_or_reopen(client):
    result = client.post("/api/package-options", json=TRIP).json()
    fastest = next(option for option in result["options"] if FASTEST in option["labels"])
    assert fastest["over_budget"] and result["options"][0]["total_inr"] < fastest["total_inr"]
    response = client.post(f"/api/package-options/{result['search_id']}/select",
                           json={"option_id": fastest["option_id"], "accept_over_budget": True})
    assert response.status_code == 201
    saved = response.json()
    reopened = client.get(f"/api/packages/{saved['package']['id']}").json()
    for body in (saved, reopened):
        assert body["status"] == "OVER_BUDGET"
        assert body["cheapest_total_inr"] is None
        assert all("cheapest" not in reason.lower() for reason in body["reasons"])


def test_unselected_options_expire_after_catalog_change(client, monkeypatch):
    result = client.post("/api/package-options", json=TRIP).json()
    choose_url = f"/api/package-options/{result['search_id']}/select"
    first, second = result["options"][:2]
    saved = client.post(choose_url, json={"option_id": first["option_id"]})
    assert saved.status_code == 201
    changed = copy.deepcopy(load_catalog())
    changed.catalog.hotels[0]["name"] += " (renamed)"
    monkeypatch.setattr(package_options, "load_catalog", lambda: changed)
    retry = client.post(choose_url, json={"option_id": first["option_id"]})
    assert retry.status_code == 200 and retry.json()["package"]["id"] == saved.json()["package"]["id"]
    refused = client.post(choose_url, json={"option_id": second["option_id"], "accept_over_budget": True})
    assert refused.status_code == 404 and refused.json()["error"] == "SEARCH_EXPIRED"
    assert _count_packages() == 1


def test_apply_a_preview_cannot_change_the_trip_after_catalog_change(client, monkeypatch):
    created = client.post("/api/packages", json=TRIP).json()["package"]
    details = f"/api/packages/{created['id']}"
    visit = next(item for item in created["items"] if item["type"] == "attraction")
    command = {"kind": "REMOVE_ATTRACTION", "item_id": visit["item_id"], "base_version": 1}
    preview = client.post(f"{details}/preview-change", json=command).json()
    assert preview["valid"] and preview["preview_token"]
    changed = copy.deepcopy(load_catalog())
    changed.catalog.hotels[0]["name"] += " (renamed)"
    monkeypatch.setattr(packages, "load_catalog", lambda: changed)
    response = client.post(f"{details}/apply-change", json={**command, "preview_token": preview["preview_token"]})
    assert response.status_code == 409 and response.json()["error"] == "PACKAGE_CATALOG_MISMATCH"
    assert client.get(details).json()["package"]["version"] == 1


def test_bad_stored_json_shape_returns_package_unreadable(client):
    saved = client.post("/api/packages", json=TRIP).json()["package"]
    with connect() as conn:
        conn.execute("UPDATE packages SET package_json = '[]' WHERE id = ?", (saved["id"],))
    response = client.get(f"/api/packages/{saved['id']}")
    assert response.status_code == 500 and response.json()["error"] == "PACKAGE_UNREADABLE"


def test_hotel_price_cannot_carry_into_g4_stars_when_ranking_high_value_offers():
    world = simple_world()
    world.hotels[0]["stars"] = 4
    world.hotel("H-FIVE", "X", stars=5)
    world.room("R-FIVE", "H-FIVE", 2_000_000_000)

    options = find_package_options(request(budget=10_000_000_000), world.loaded())
    winner = next(package for package, labels in zip(options.packages, options.labels, strict=True)
                  if BEST_RATED in labels)
    assert winner.hotels[0].hotel_id == "H-FIVE"


def test_next_day_hotel_checkin_follows_the_arrival_transfer():
    world = simple_world()
    world.flights[0]["arrival_local"] = "2027-04-10T22:30:00"
    world.transfers[0].update(service_from="06:00", service_until="22:00")
    catalog = world.loaded()
    result = build_package(request(), catalog, MINIMUM_COST)
    assert result.status == FOUND
    days = build_day_timeline(result.package, catalog)

    assert result.package.hotels[0].check_in == date(2027, 4, 10)
    assert not any(event["kind"] == "CHECK_IN" for event in days[0]["events"])
    assert [(event["kind"], event["item_id"]) for event in days[1]["events"]][:2] == [
        ("TRANSFER", "leg:arrival"), ("CHECK_IN", result.package.hotels[0].stay_id)
    ]


def test_required_overnight_visit_blocks_the_next_full_day_until_it_ends():
    world = simple_world()
    world.attractions.clear()
    world.attraction("NIGHT", "X", 0, hours=("23:30", "00:30"), minutes=45, open_days=["SAT"])
    world.attraction("EARLY", "X", 5, hours=("00:00", "01:00"), minutes=30, open_days=["SUN"])
    world.attraction("MONDAY", "X", 10, open_days=["MON"])
    locked = RequiredAttraction("NIGHT", date(2027, 4, 10), datetime(2027, 4, 10, 23, 45))
    result = build_package(request(), world.loaded(), MINIMUM_COST,
                           constraints=PlanningConstraints(required_attractions=[locked]))

    assert result.status == FOUND
    assert [(visit.attraction_id, visit.start) for visit in result.package.visits] == [
        ("NIGHT", datetime(2027, 4, 10, 23, 45)),
        ("EARLY", datetime(2027, 4, 11, 0, 30)),
        ("MONDAY", datetime(2027, 4, 12, 10)),
    ]


def test_two_full_day_visits_can_be_sequenced_across_midnight():
    world = simple_world()
    world.attractions.clear()
    world.attraction("NIGHT", "X", 5, hours=("23:45", "00:30"), minutes=45, open_days=["SUN"])
    world.attraction("EARLY", "X", 10, hours=("00:00", "01:00"), minutes=30, open_days=["MON"])
    catalog = world.loaded()

    result = build_package(request(), catalog, MINIMUM_COST)
    assert result.status == FOUND
    night, early = result.package.visits
    assert (night.attraction_id, early.attraction_id) == ("NIGHT", "EARLY")
    assert night.end == early.start == datetime(2027, 4, 12, 0, 30)


def test_relative_trip_date_outside_calendar_is_reported(client):
    response = client.post("/api/parse-trip-request", json={
        "text": "Fly from Delhi to Japan tomorrow for five nights, one adult, budget 100000 INR",
        "reference_date": "9999-12-31",
    })
    assert response.status_code == 200
    assert any(issue["field"] == "start_date" and issue["severity"] == "error" for issue in response.json()["issues"])


def test_confirmation_rolls_back_if_booking_update_is_ignored(client):
    saved = client.post("/api/packages", json=TRIP).json()["package"]
    with connect() as conn:
        conn.execute("""
            CREATE TRIGGER skip_booking BEFORE UPDATE ON packages WHEN NEW.status = 'BOOKED'
            BEGIN SELECT RAISE(IGNORE); END
        """)
    response = client.post(f"/api/packages/{saved['id']}/confirm", json={"base_version": 1})
    assert response.status_code == 503 and response.json()["error"] == "RESERVATION_CREATION_FAILED"
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM reservations").fetchone()[0] == 0
        assert tuple(conn.execute("SELECT version, status FROM packages").fetchone()) == (1, "PLANNED")
