"""End-to-end sightseeing from the stored supplier facts through the public response."""

from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.repositories import prism_intelligence as intel
from test_prism_reaudit_fixes import isolated  # noqa: F401


def _browse(**params):
    response = TestClient(app).get("/api/prism/sightseeing", params={"destination": "Bali", **params})
    assert response.status_code == 200, response.text
    return response.json()


def _calendar(**params):
    response = TestClient(app).get(
        "/api/prism/sightseeing/calendar", params={"destination": "Bali", "start": "2027-04-01", **params},
    )
    assert response.status_code == 200, response.text
    return response.json()["days"]


def test_same_admission_keeps_two_supplier_terms_and_separates_guided_pickup(isolated):
    result = _browse(q="monkey forest")
    assert (result["total"], result["matching_offers"]) == (1, 3)
    assert result["date_range"] == {"start": None, "end": None}
    group, = result["items"]
    assert group["supplier_count"] == 3 and group["variant_count"] == 2
    entry, walk = group["variants"]
    assert entry["guided"] is False and entry["transfer"] is False
    assert walk["guided"] is True and walk["transfer"] is True
    assert [o["free_cancellation"] for o in entry["offers"]] == [True, False]
    assert group["fee_basis"] is None  # This fixture does not publish a unit.
    assert [o["price_inr"] for o in entry["offers"]] == [690, 750]
    assert [o["id"] for o in walk["offers"]] == ["monkey-forest-private"]


def test_filters_and_prices_apply_to_the_same_listing_before_pagination(isolated, monkeypatch):
    group, = _browse(q="monkey forest", guided=True, free_cancellation=True)["items"]
    assert (group["min_price_inr"], group["offer_count"], group["variant_count"]) == (1840, 1, 1)

    def no_rescan():
        raise AssertionError("Changing filters on the same catalogue must reuse stored facts")

    monkeypatch.setattr(intel, "refresh_experience_static_facts", no_rescan)
    assert not _browse(group_id=group["id"], transfer=True, free_cancellation=False)["items"]
    assert not _browse(q="monkey", guided=True, max_duration_minutes=100)["items"]
    assert not _browse(q="monkey", language="spanish")["items"]
    first, second = _browse(limit=1), _browse(limit=1, offset=1)
    assert first["items"][0]["id"] != second["items"][0]["id"]
    past = _browse(offset=first["total"])
    assert past["total"] == first["total"] and past["items"] == []
    assert past["matching_offers"] == second["matching_offers"] == first["matching_offers"]
    assert not _browse(destination="unknown")["items"]


def test_date_requires_newest_unexpired_available_quote_without_calendar_projection(isolated):
    with connect(immediate=True) as conn:
        mapping = conn.execute(
            "SELECT mapping_id FROM prism_supplier_experience_mappings WHERE offer_id = 'monkey-forest-gate'"
        ).fetchone()[0]
        conn.executemany(
            """INSERT INTO prism_experience_quotes
                (supplier_experience_mapping_id, applicable_date, quote_version, availability_status,
                 available_spots, total_payable_amount, quoted_at, expires_at, pricing_unit)
               VALUES (?, ?, ?, ?, ?, ?, '2027-04-01T00:00:00Z', ?, 'per_group')""",
            [(mapping, "2027-04-02", 1, "available", 5, 2000, None),
             (mapping, "2027-04-02", 2, "closed", 0, 2000, None),
             (mapping, "2027-04-03", 1, "available", 1, 999, "2020-01-01T00:00:00Z"),
             (mapping, "2027-04-04", 1, "limited", 2, 1750, None)],
        )
    assert not _browse(date="2027-04-02")["items"]
    assert not _browse(date="2027-04-03")["items"]
    assert not _browse(date="2027-04-11")["items"]
    result = _browse(q="monkey forest", date="2027-04-04", free_cancellation=True)
    assert result["date_range"] == {"start": "2027-04-02", "end": "2027-04-04"}
    group, = result["items"]
    assert group["offer_count"] == 1 and group["min_price_inr"] == 1750
    offer, = group["variants"][0]["offers"]
    assert offer["fee_basis"] == "per_group" and offer["available_spots"] == 2


def test_dubai_showcase_respects_search_and_refreshes_after_ingestion(isolated):
    from app.services.prism_ingestion import ingest_batch
    from test_prism_planning import activity

    assert not _browse(destination="Dubai")["items"]
    names = ("Burj Khalifa", "Red Dunes Desert Safari", "Abra Ride")
    records = [
        {**activity(f"tour-{i}", core=name, included=[name], lng=55.23 + i / 10),
         "name": name, "destination": "Dubai", "lat": 25.2, "guide": True,
         "guide_languages": ["spanish"] if i == 1 else ["arabic"]}
        for i, name in enumerate(names)
    ]
    ingest_batch({"experiences": records}, source_name="Dubai showcase")
    result = _browse(destination="Dubai")
    assert [item["name"] for item in result["items"]] == list(names)
    for query in ("safari", "desert safari"):
        safari, = _browse(destination="Dubai", q=query, language="spanish")["items"]
        assert safari["name"] == names[1]
    burj, = _browse(destination="Dubai", q="Burj Khalifa")["items"]
    assert burj["variants"][0]["languages"] == ["arabic"]


def test_price_order_and_limit_apply_before_pagination_and_to_the_calendar(isolated):
    cheapest_first = _browse(sort="price", limit=100)["items"]
    prices = [item["min_price_inr"] for item in cheapest_first]
    assert prices == sorted(prices) and len(set(prices)) > 1
    assert _browse(sort="price", limit=1)["items"][0]["id"] == cheapest_first[0]["id"]
    under = _browse(max_price_inr=700, limit=100)
    assert under["items"] and all(offer["price_inr"] <= 700 for item in under["items"]
                                  for variant in item["variants"] for offer in variant["offers"])
    assert not _browse(max_price_inr=1)["items"]
    assert all(day["listings"] == 0 for day in _calendar(max_price_inr=1, sort="price"))


def test_clara_checks_words_against_listed_names_and_points_to_the_right_city(isolated):
    def ask(text, destination="Bali"):
        return TestClient(app).post("/api/prism/sightseeing/parse-request", json={
            "text": text, "destination": destination, "destinations": ["Bali", "Dubai"]}).json()

    from app.services.prism_ingestion import ingest_batch
    from test_prism_planning import activity

    assert ask("romantic monkey forest on our honeymoon")["filters"] == {"q": "monkey forest"}
    ingest_batch({"experiences": [{**activity("burj", core="Burj Khalifa", included=["Burj Khalifa"], lng=55.27),
                                   "name": "Burj Khalifa", "destination": "Dubai", "lat": 25.2}]}, source_name="Dubai showcase")
    away = ask("Burj Khalifa tickets")
    assert (away["status"], away["filters"], away["found_in"]) == ("NO_MATCH", {}, "Dubai")
    assert away["concierge_reply"] == "No tour in Bali mentions “burj khalifa”. Dubai has it."


def test_calendar_matches_dated_pages_and_picks_up_new_blackouts(isolated, monkeypatch):
    group, = _browse(q="monkey forest")["items"]
    filters = dict(q="monkey", group_id=group["id"], category=group["category"], guided=True,
                   transfer=True, free_cancellation=True)
    with connect(immediate=True) as conn:
        mapping = conn.execute(
            "SELECT mapping_id FROM prism_supplier_experience_mappings WHERE offer_id = 'monkey-forest-private'"
        ).fetchone()[0]
        insert = """INSERT INTO prism_experience_quotes
                    (supplier_experience_mapping_id, applicable_date, quote_version, availability_status,
                     available_spots, total_payable_amount, quoted_at, expires_at, pricing_unit)
                    VALUES (?, ?, ?, ?, ?, ?, '2027-04-01T00:00:00Z', ?, 'per_group')"""
        conn.executemany(insert, [
            (mapping, "2027-04-02", 1, "limited", 2, 1750, None),
            (mapping, "2027-04-03", 1, "sold_out", 0, None, None),
            (mapping, "2027-04-04", 1, "available", 2, 999, "2020-01-01T00:00:00Z"),
            (mapping, "2027-04-05", 1, "available", 2, None, None),
            (mapping, "2027-04-06", 1, "closed", 0, None, "2020-01-01T00:00:00Z"),
            (mapping, "2027-04-07", 1, "available", 0, 2000, None),
        ])

    def no_rescan():
        raise AssertionError("Quote changes must not re-extract static facts")

    monkeypatch.setattr(intel, "refresh_experience_static_facts", no_rescan)
    calendar = _calendar(**filters)
    assert [day["status"] for day in calendar] == [
        "unknown", "available", "unavailable", "unknown", "unknown", "unknown", "unknown",
    ]
    assert calendar[1] == {"date": "2027-04-02", "status": "available", "listings": 1,
                           "attractions": 1, "min_price_inr": 1750, "fee_basis": "per_group"}
    for day in calendar:
        dated = _browse(**filters, date=day["date"])
        assert (day["attractions"], day["listings"]) == (dated["total"], dated["matching_offers"])
        if not dated["items"]:
            assert day["min_price_inr"] is None and day["fee_basis"] is None
    # Other suppliers have no quote. A single sold-out listing cannot close the entire attraction.
    assert _calendar(group_id=group["id"])[2]["status"] == "unknown"
    assert _calendar(**filters, language="spanish")[1]["status"] == "unknown"
    assert _calendar(**filters, max_duration_minutes=100)[1]["status"] == "unknown"
    with connect(immediate=True) as conn:
        conn.execute(insert, (mapping, "2027-04-02", 2, "closed", 0, None, None))
    assert _calendar(**filters)[1]["status"] == "unavailable"
    assert not _browse(**filters, date="2027-04-02")["items"]


def test_calendar_omits_mixed_unit_minimum_and_counts_attractions_once(isolated):
    with connect(immediate=True) as conn:
        conn.execute(
            """INSERT INTO prism_experience_quotes
               (supplier_experience_mapping_id, applicable_date, available_spots, total_payable_amount,
                quoted_at, pricing_unit)
               SELECT mapping_id, '2027-04-01', 5, 1700, '2027-04-01T00:00:00Z',
                      CASE WHEN offer_id = 'monkey-forest-gate' THEN 'per_person' ELSE 'per_group' END
               FROM prism_supplier_experience_mappings
               WHERE offer_id IN ('monkey-forest-private', 'monkey-forest-gate')"""
        )
    day, = _calendar(q="monkey", days=1)
    assert day == {"date": "2027-04-01", "status": "available", "listings": 2,
                   "attractions": 1, "min_price_inr": None, "fee_basis": None}


def test_calendar_bounds_and_missing_data(isolated):
    client = TestClient(app)
    for params in ({}, {"start": "0"}, {"start": "2027-02-29"}, {"start": "9999-12-31", "days": 2},
                   {"start": "2027-01-01", "days": 0}, {"start": "2027-01-01", "days": 32}):
        assert client.get("/api/prism/sightseeing/calendar", params=params).status_code == 422
    calendar = _calendar(destination="unknown", start="2028-02-29", days=31)
    assert len(calendar) == 31 and calendar[-1]["date"] == "2028-03-30"
    assert all(day["status"] == "unknown" for day in calendar)


def test_alternative_keeps_the_attraction_and_names_unmet_dinner_filter(isolated):
    result = _browse(q="monkey", meal=True, meal_type="dinner", free_cancellation=True)
    assert result["total"] == 0 and result["items"] == []
    closest = result["alternatives"][0]
    assert "Free cancellation" in closest["kept"]
    assert closest["filters"]["q"] == "monkey" and "meal_type" not in closest["filters"]
    assert closest["item"]["offer_count"] == 1 and closest["changes"]
    assert _browse(**closest["filters"])["total"] == 1


def test_sightseeing_catalogue_attractions_serve_local_photos_with_etag_and_reject_traversal(isolated):
    client = TestClient(app)
    result = _browse(limit=50)
    assert result["items"]
    for item in result["items"]:
        assert item["image"] and item["image"].startswith("/api/prism/sightseeing/photos/"), item["name"]
        assert item["image_credit"], item["name"]
    sample_url = result["items"][0]["image"]
    res = client.get(sample_url)
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/jpeg"
    assert res.content[:2] == b"\xff\xd8"
    assert res.headers.get("etag")
    assert client.get(sample_url, headers={"If-None-Match": res.headers["etag"]}).status_code == 304
    for bad in ("unknown-attraction", "..%2F..%2Fetc%2Fpasswd", "foo/bar"):
        assert client.get(f"/api/prism/sightseeing/photos/{bad}").status_code == 404
