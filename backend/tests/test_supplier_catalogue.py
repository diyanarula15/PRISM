"""Synthetic supplier snapshots exercise the import and public API without the private event file."""
import io
import json
import tarfile

from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.prism.supplier_tours import CITIES, SUPPLIERS, DATES
from app.repositories import supplier_tours
from test_prism_reaudit_fixes import isolated  # noqa: F401


def _archive(path, broken=False):
    with tarfile.open(path, "w:gz") as archive:
        for city in CITIES:
            for supplier in SUPPLIERS:
                for index, day in enumerate(DATES):
                    a = supplier == "SupplierA"
                    row = {
                        "CityName": city, "Date": day, "SightseeingCode": "42", "SightseeingName": "Evening walk",
                        "Currency": "USD" if a else "EUR", "LowestPrice": "12.50" if a else "9.125",
                        "IsRefundable": a, "Inclusions": "Dinner" if a else "Lunch",
                        "DurationDescription": [{"TotalDuration": "60 minute" if a else "1 Hour"}],
                        "TourSummary": "A city walk", "SightseeingTypes": ["Guided tours"],
                    }
                    rows = [] if index == 1 and a else [row]
                    if index == 0 and a:
                        rows.append({**row, "SightseeingName": "Different tour", "IsRefundable": None})
                    files = {
                        "meta": {"status": "ok", "product_count": len(rows) + int(broken),
                                 "city": city, "supplier": supplier, "date": day},
                        "response": {"SightseeingSearchResults": rows},
                    }
                    for name, payload in files.items():
                        data = json.dumps(payload).encode()
                        info = tarfile.TarInfo(f"hackathon_data/{city}/{supplier}/{day}/{name}.json")
                        info.size = len(data)
                        archive.addfile(info, io.BytesIO(data))
    return path


def test_atomic_reimport_and_code_collision(isolated, tmp_path):
    path = _archive(tmp_path / "snapshot.tar.gz")
    assert supplier_tours.install(path)
    original = supplier_tours.city("Dubai")
    assert len(original.products) == 3
    assert not supplier_tours.install(path)
    with pytest.raises(ValueError, match="metadata"):
        supplier_tours.install(_archive(path, broken=True))
    assert original is supplier_tours.city("dubai")
    assert len(original.matches(refundable=False)) == 1
    assert len(original.matches(refundable=True)) == 1
    assert supplier_tours.details(next(iter(original.products)))["summary"] == "A city walk"


def test_api_comparison_preserves_source_precision_dates_and_original_destinations(isolated, tmp_path):
    supplier_tours.install(_archive(tmp_path / "snapshot.tar.gz"))
    client = TestClient(app)

    def get(route="sightseeing", **params):
        response = client.get("/api/prism/" + route, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    destinations = get("destinations")
    assert [d["name"] for d in destinations["sightseeing_destinations"]][:3] == list(CITIES)
    assert "Paris" not in {d["name"] for d in destinations["destinations"]}
    assert "snapshots" not in get(destination="Bali")
    for city in CITIES:
        facets = get("catalogue/experiences/facets", destination=city)
        assert (facets["listings"], facets["recordings"]) == (3, 8)
        assert facets["snapshot_dates"] == list(DATES)
        assert [s["listings"] for s in get(destination=city)["snapshots"]] == [3, 1, 2, 2]
    group, = get(q="walk")["items"]
    assert group["comparison"]["same_duration"]
    assert {o["observed"] for o in group["comparison"]["offers"]} == {DATES[0]}
    b, a = group["listings"]
    assert (b["source_price"], b["currency"], b["price_inr"]) == ("9.125", "EUR", 834)
    assert a["price_inr"] == 1056
    prices = get("sightseeing/listings/" + a["id"])["prices"]
    assert [p["date"] for p in prices] == [DATES[0], *DATES[2:]]
    assert client.get("/api/prism/sightseeing/listings/missing").status_code == 404
    assert not get(supplier="SupplierA", date=DATES[1])["items"]
    assert get(q="walk", max_price_inr=900)["matching_offers"] == 1
    assert get(q="walk", max_price_inr=900)["snapshots"][0]["listings"] == 1
    ordered = [item["min_price_inr"] for item in get(sort="price")["items"]]
    assert ordered == sorted(ordered)
    assert not get(supplier="SupplierB", meal_type="dinner")["items"]
    assert not get(free_cancellation=True)["items"]
    assert get(refundable=True, meal_type="dinner")["matching_offers"] == 1
    dinner = get(q="walk", meal=True, meal_type="dinner", free_cancellation=True)
    assert dinner["total"] == dinner["matching_offers"] == 0 and not dinner["items"]
    assert all(day["listings"] == 0 for day in dinner["snapshots"])
    best = dinner["alternatives"][0]
    assert best["item"]["listings"] == [a]
    assert set(best["kept"]) == {"Dinner included", "Refundable"}
    assert best["changes"] == ["Free cancellation unconfirmed"]
    assert best["filters"] == {"q": "walk", "meal": True, "meal_type": "dinner", "refundable": True}
    assert get(**best["filters"])["matching_offers"] == 1
    same_day, = get(q="walk", date=DATES[1], meal_type="dinner")["alternatives"]
    assert same_day["filters"] == {"q": "walk", "date": DATES[1]}
    assert same_day["item"]["listings"][0]["supplier"] == "SupplierB"
    assert "Dinner unconfirmed" in same_day["changes"]
    assert not get(q="unrelated", meal=True)["alternatives"]
    assert not get(q="walk", meal_type="dinner", offset=1)["alternatives"]
    nearby = get(q="walk", date="2026-10-31", meal_type="dinner")["alternatives"][0]
    assert nearby["filters"]["date"] == DATES[0] and DATES[0] in nearby["changes"][0]
    assert get(date="2026-10-31")["total"] == 0
    days = get("sightseeing/calendar", start=DATES[0], days=2)["days"]
    assert days[0]["listings"] == 3
    assert days[1]["status"] == "unknown" and days[1]["min_price_inr"] is None
    parsed = client.post("/api/prism/sightseeing/parse-request", json={
        "text": "Hey Clara, show me an evening walk in Paris with dinner",
        "destinations": list(CITIES), "destination": "Dubai", "snapshot_dates": DATES,
    }).json()
    assert parsed["destination"] == "Paris"
    assert parsed["filters"]["meal_type"] == "dinner"
    assert get(destination=parsed["destination"], **parsed["filters"])["matching_offers"] == 1
