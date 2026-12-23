"""Supplier tours inside a holiday, and the same tours booked on their own."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.engine.schedule import make_room, refit
from app.lib.time import at
from app.main import app
from test_prism_reaudit_fixes import isolated  # noqa: F401

DAY = "2027-04-12"


@pytest.fixture
def client(isolated):  # noqa: F811
    with connect(immediate=True) as conn:
        conn.execute(
            """INSERT INTO prism_experience_quotes
               (supplier_experience_mapping_id, applicable_date, quote_version, pricing_unit, base_amount,
                total_payable_amount, availability_status, available_spots, quoted_at)
               SELECT mapping_id, ?, 1, 'per_person', 1000, 1000, 'available', 5, '2027-04-01T00:00:00Z'
               FROM prism_supplier_experience_mappings""", (DAY,))
    return TestClient(app)


@pytest.fixture
def holiday(client):
    body = dict(departure="BLR", country="Indonesia", start_date="2027-04-10", nights=4, adults=2,
                child_ages=[], budget=400000)
    return client.post("/api/packages", json=body).json()["package"]


def _tickets(client, holiday):
    options = client.get(f"/api/packages/{holiday['id']}/options", params={"kind": "attraction", "date": DAY}).json()
    return {(o["name"], t["offer_id"]): (o, t) for o in options["alternatives"]
            for t in o["details"].get("supplier_offers", []) if not t["unavailable_reason"]}


def _add(client, holiday, attraction_id, offer_id):
    command = {"kind": "ADD_ATTRACTIONS", "base_version": holiday["version"],
               "additions": [{"attraction_id": attraction_id, "date": DAY, "offer_id": offer_id}]}
    preview = client.post(f"/api/packages/{holiday['id']}/preview-change", json=command).json()
    assert preview["valid"], preview
    saved = client.post(f"/api/packages/{holiday['id']}/apply-change",
                        json={**command, "preview_token": preview["preview_token"]})
    assert saved.status_code == 200, saved.text
    return preview, saved.json()["package"]


def _visits(package):
    return {i["catalog_id"]: i for i in package["items"] if i["type"] == "attraction"}


def test_supplier_tour_joins_the_holiday_total_for_the_whole_party(client, holiday):
    option, ticket = next(v for (name, _), v in _tickets(client, holiday).items() if name == "Sanur Boardwalk")
    preview, saved = _add(client, holiday, option["catalog_id"], ticket["offer_id"])
    assert preview["price_difference_inr"] == 2000
    assert saved["total_inr"] == holiday["total_inr"] + 2000
    assert _visits(saved)[option["catalog_id"]]["details"]["supplier_offer"]["offer_id"] == ticket["offer_id"]


def test_supplier_ticket_replaces_the_visit_to_the_same_sight(client, holiday):
    planned = next(v for v in _visits(holiday).values() if v["name"] == "Tegallalang Rice Terrace")
    _, saved = _add(client, holiday, planned["catalog_id"], "rice-terrace-walk")
    visit = _visits(saved)[planned["catalog_id"]]
    assert len(_visits(saved)) == len(_visits(holiday))
    assert (visit["details"]["supplier_offer"]["offer_id"], visit["price_inr"]) == ("rice-terrace-walk", 2000)
    assert saved["total_inr"] == holiday["total_inr"] - planned["price_inr"] + 2000

    # The booked ticket is no longer offered, and a plain add still refuses a repeat visit.
    assert "rice-terrace-walk" not in {offer for _, offer in _tickets(client, saved)}
    repeat = {"kind": "ADD_ATTRACTION", "base_version": saved["version"],
              "attraction_id": planned["catalog_id"], "date": DAY}
    assert not client.post(f"/api/packages/{saved['id']}/preview-change", json=repeat).json()["valid"]


def test_a_visit_can_switch_supplier_on_the_same_day(client, holiday):
    monkeys = [v for (name, _), v in _tickets(client, holiday).items() if name == "Sacred Monkey Forest Sanctuary"]
    assert len(monkeys) > 1
    for option, ticket in monkeys[:2]:
        _, holiday = _add(client, holiday, option["catalog_id"], ticket["offer_id"])
        visit = _visits(holiday)[option["catalog_id"]]
        assert visit["details"]["supplier_offer"]["supplier"] == ticket["supplier"]


def test_tour_only_booking_charges_every_traveller_and_checks_places(client):
    body = {"source": "catalogue", "destination": "Bali", "offer_id": "monkey-forest-gate", "date": DAY,
            "travelers": 2, "expected_price_inr": 2000, "request_id": "party-of-two"}
    booked = client.post("/api/prism/sightseeing/bookings", json=body)
    assert booked.status_code == 200, booked.text
    assert (booked.json()["price_inr"], booked.json()["travelers"]) == (2000, 2)
    assert client.post("/api/prism/sightseeing/bookings", json=body).json() == booked.json()

    one_price = {**body, "expected_price_inr": 1000, "request_id": "wrong-total"}
    crowd = {**body, "travelers": 6, "expected_price_inr": 6000, "request_id": "too-many"}
    assert [client.post("/api/prism/sightseeing/bookings", json=b).status_code for b in (one_price, crowd)] == [409, 409]


def test_every_offered_day_works_and_no_other_ticket_is_offered(client, holiday):
    """The Add button must never lead to "not available on that date"."""
    answer = client.get(f"/api/packages/{holiday['id']}/tour-days").json()
    assert answer["version"] == holiday["version"]
    assert set(answer["days"]) == {offer for _, offer in _tickets(client, holiday)}
    assert {day for days in answer["days"].values() for day in days} == {DAY}  # the only day with quotes
    ids = {offer: option["catalog_id"] for (_, offer), (option, _) in _tickets(client, holiday).items()}
    for offer, attraction in ids.items():
        command = {"kind": "ADD_ATTRACTIONS", "base_version": holiday["version"],
                   "additions": [{"attraction_id": attraction, "date": DAY, "offer_id": offer}]}
        assert client.post(f"/api/packages/{holiday['id']}/preview-change", json=command).json()["valid"], offer
    assert client.get("/api/packages/none/tour-days").status_code == 404


def _sight(aid, minutes, opens="09:00", closes="18:00"):
    return {"attraction_id": aid, "visit_minutes": minutes, "open_from": opens, "open_until": closes,
            "open_days": ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]}


def test_a_full_day_makes_room_by_moving_visits_but_never_drops_one():
    day = date(2027, 4, 12)
    ten, two = at(day, "10:00"), at(day, "14:00")
    planned = [(_sight("A", 180), ten), (_sight("B", 180), two)]
    morning_tour = _sight("T", 60, "10:00", "12:00")
    start = make_room(morning_tour, day, [], planned)
    assert start is not None and at(day, "10:00") <= start <= at(day, "11:00")
    moved = refit(planned[0][0], day, ten, [(start, start + timedelta(minutes=60))])
    assert moved is not None and moved != ten
    assert make_room(_sight("T", 360, "09:00", "15:00"), day, [], planned) is None  # both visits cannot stay
    assert make_room(morning_tour, day, [(at(day, "00:00"), at(day, "12:00"))], planned) is None  # still travelling


def test_a_supplier_room_is_chosen_priced_by_night_and_compared(client, holiday):
    with connect(immediate=True) as conn:
        conn.execute("UPDATE prism_hotel_rate_plans SET minimum_stay=1, maximum_stay=30")
        plans = conn.execute(
            """SELECT r.rate_plan_id, o.supplier FROM prism_hotel_rate_plans r JOIN prism_offers o ON o.offer_id=r.offer_id
               WHERE o.destination='Bali' AND o.active=1 ORDER BY o.offer_id""").fetchall()
        for n, plan in enumerate(plans):
            for night in range(4):
                conn.execute(
                    """INSERT INTO prism_hotel_rate_quotes (rate_plan_id, stay_date, quote_version, currency, base_amount,
                           total_payable_amount, pricing_unit, availability_status, available_inventory, quoted_at, source_type)
                       VALUES (?, ?, 9, 'INR', ?, ?, 'per_room_night', 'available', 5, '2027-04-01T00:00:00Z', 'synthetic')""",
                    (plan["rate_plan_id"], f"2027-04-{10 + night}", 3000 + 10 * n + night, 3000 + 10 * n + night))
    stay = next(i for i in holiday["items"] if i["type"] == "hotel")
    options = client.get(f"/api/packages/{holiday['id']}/options", params={"kind": "hotel", "stay_id": stay["item_id"]}).json()
    option = next(o for o in options["alternatives"] if o["valid"] and o["details"].get("supplier_offers"))
    rate = next(r for r in option["details"]["supplier_offers"] if not r["unavailable_reason"])
    command = {**option["command"], "room_id": rate["offer_id"], "base_version": holiday["version"]}
    preview = client.post(f"/api/packages/{holiday['id']}/preview-change", json=command).json()
    assert preview["valid"], preview
    saved = client.post(f"/api/packages/{holiday['id']}/apply-change",
                        json={**command, "preview_token": preview["preview_token"]}).json()["package"]
    room = next(i for i in saved["items"] if i["type"] == "hotel")
    assert room["price_inr"] == rate["price_inr"]
    assert client.get(f"/api/packages/{holiday['id']}").json()["package"]["total_inr"] == saved["total_inr"]
    compared = client.get(f"/api/packages/{holiday['id']}/suppliers").json()
    assert compared["version"] == saved["version"]
