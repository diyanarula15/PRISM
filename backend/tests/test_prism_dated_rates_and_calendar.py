"""Date-true supplier rates and the plannable calendar.

- Generated sample prices (April 2027 calendar) are projected, weekday-aligned and labelled, onto any plannable date.
- TBO search rates are priced only for the exact stay they were quoted for (live and replayed, never projected).
- When several searches priced the same hotel for the same stay, only the newest search counts.
- The parser resolves year-less dates to their next occurrence inside the planning window.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from itertools import count
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.nlp.prism_parser import parse_prism_request
from app.prism import planning
from app.prism.generator.pipeline import run_seed_pipeline
from app.repositories import prism_catalogue as repo
from app.services import prism_connectivity as connectivity
from app.services.prism_ingestion import clear_fixture_sync_cache

TBO_HOTEL = "1000777"
LIVE_STAY = ("2027-04-12", "2027-04-14")  # inside the sample calendar, so "never projected" is a real check


def _seed_demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / name))
    repo.clear_snapshot_cache()
    clear_fixture_sync_cache()
    run_seed_pipeline(profile="demo", seed=42, verbose=False)
    repo.clear_snapshot_cache()
    with connectivity._CONNECTOR_LOCK:
        connectivity._CONNECTORS.clear()
        connectivity._CONNECTORS.update(connectivity._build_default_connectors())


def _enable_live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "https://staging.example.invalid/tbo")
    monkeypatch.setenv("PRISM_TBO_STAGING_USERNAME", "test-user")
    monkeypatch.setenv("PRISM_TBO_STAGING_PASSWORD", "test-password")
    clock = count()
    base = datetime(2026, 12, 13, 9, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(connectivity, "_now", lambda: (base + timedelta(minutes=next(clock))).isoformat(timespec="seconds"))


def _tbo_fetcher(booking_code: str, day_rates: list[float], total: float, tax: float):
    def fetch(ep: str, params: dict):
        if ep == "hotel_static":
            return 200, {"content-type": "application/json"}, {
                "Status": {"Code": 200, "Description": "Successful"},
                "Hotels": [{
                    "HotelCode": TBO_HOTEL, "HotelName": "Harbour Lights Dubai Test", "Latitude": "25.2048",
                    "Longitude": "55.2708", "HotelRating": "FourStar", "Address": "1 Test Road, Dubai",
                    "CityName": "Dubai", "CountryCode": "AE",
                }],
            }, 90
        return 200, {"content-type": "application/json"}, {
            "Status": {"Code": 200, "Description": "Successful"},
            "HotelResult": [{
                "HotelCode": TBO_HOTEL,
                "Currency": "USD",
                "Rooms": [{
                    "Name": ["Superior Double Room,1 King Bed"],
                    "BookingCode": booking_code,
                    "MealType": "Room_Only",
                    "DayRates": [[{"BasePrice": r} for r in day_rates]],
                    "TotalFare": total,
                    "TotalTax": tax,
                    "IsRefundable": True,
                }],
            }],
        }, 240
    return fetch


def _search(check_in: str, check_out: str) -> dict:
    return {
        "CheckIn": check_in, "CheckOut": check_out, "HotelCodes": TBO_HOTEL, "GuestNationality": "IN",
        "PaxRooms": [{"Adults": 2, "Children": 0, "ChildrenAges": []}],
    }


def _snapshot_hotels(start: str, days: int) -> dict[str, dict]:
    snap = repo.load_persisted_snapshot(destination="Dubai", start_date=start, days=days, adults=2)
    return {h["id"]: h for h in snap["hotels"]}


def test_dated_snapshot_cache_reuses_only_matching_inventory_and_isolates_mutations(tmp_path, monkeypatch):
    _seed_demo(tmp_path, monkeypatch, "dated_cache.db")
    args = dict(destination="Dubai", start_date="2027-04-12", days=3, adults=2)
    monkeypatch.setattr(repo, "_DATED_SNAPSHOT_CACHE_MAX", 0)
    original = repo.load_persisted_snapshot(**args)
    monkeypatch.setattr(repo, "_DATED_SNAPSHOT_CACHE_MAX", 2)
    overlay = repo._apply_dated_quotes_impl
    calls = []

    def counted(*a, **kw):
        calls.append(kw)
        return overlay(*a, **kw)

    monkeypatch.setattr(repo, "_apply_dated_quotes_impl", counted)
    first = repo.load_persisted_snapshot(**args)
    assert first == original
    first["hotel_groups"][0]["offers"][0]["room"]["occupancy"] = 99
    next(o for o in first["experiences"] if o.get("dated_quotes"))["dated_quotes"].clear()
    repo.clear_snapshot_cache(destinations=["Bali"])
    warm = repo.load_persisted_snapshot(**args)
    assert warm == original and len(calls) == 1
    warm["hotels"][0]["total_price"] = -1
    assert repo.load_persisted_snapshot(**args) == original

    repo.load_persisted_snapshot(**{**args, "adults": 3})
    repo.load_persisted_snapshot(**args, reference_time="2030-01-01T00:00:00Z")
    assert len(calls) == 3 and len(repo._DATED_SNAPSHOT_CACHE) == 2
    repo.load_persisted_snapshot(**args)  # LRU eviction
    with connect(immediate=True) as conn:
        repo._set_meta(conn, "reference_clock", "2027-04-02T00:00:00Z", repo._now())
    assert repo.load_persisted_snapshot(**args)["supported_date_range"]["reference_clock"] == "2027-04-02T00:00:00Z"
    repo.clear_snapshot_cache(destinations=["Dubai"])
    repo.load_persisted_snapshot(**args)
    assert len(calls) == 6


def test_sample_calendar_prices_are_projected_weekday_aligned_and_labelled(tmp_path, monkeypatch):
    _seed_demo(tmp_path, monkeypatch, "projection.db")
    sr = repo.get_supported_date_range()
    assert sr["sample_calendar"] == {"min_date": "2027-04-01", "max_date": "2027-04-30"}
    assert sr["sample_calendar_projection"] is True and sr["supplier_quote_dates"] is None
    assert sr["min_date"] <= "2027-04-01"
    assert sr["max_date"] >= "2028-04-29"

    # 2027-06-24 is 12 weeks after 2027-04-01: same weekday, so every night maps onto the April calendar.
    april = repo.load_persisted_snapshot(destination="Bali", start_date="2027-04-01", days=3, adults=2)
    june = repo.load_persisted_snapshot(destination="Bali", start_date="2027-06-24", days=3, adults=2)
    assert june["date_window_out_of_range"] is False
    assert june["calendar_projection"]["applied"] is True
    assert april["calendar_projection"]["applied"] is False
    april_hotels = {h["id"]: h for h in april["hotels"]}
    dated = [h for h in june["hotels"] if h.get("price_basis") == "sample_calendar_projection"]
    assert dated, "sample hotels with a rate calendar should be projected"
    for h in dated:
        assert h["projected_from"] == {"2027-06-24": "2027-04-01", "2027-06-25": "2027-04-02"}
        assert h["total_price"] == april_hotels[h["id"]]["total_price"]
        assert h["available"] == april_hotels[h["id"]]["available"]
    exp = next(e for e in june["experiences"] if e.get("price_basis") == "sample_calendar_projection")
    assert set(exp["dated_quotes"]) == {"2027-06-24", "2027-06-25", "2027-06-26"}
    assert all(q.get("projected_from") for q in exp["dated_quotes"].values() if q.get("total_price") is not None)

    prefs = dict(destination="Bali", start_date="2027-06-24", days=3, adults=2, budget=250000,
                 pace="balanced", interests=["culture", "nature"])
    result = planning.discover(prefs, june, use_reopt_cache=False)
    assert result["plans"], result["diagnostics"]
    assert any("projected from the sample calendar" in d for d in result["diagnostics"])

    # Before the window works the same way; dates before today and the data are still refused.
    march = repo.load_persisted_snapshot(destination="Bali", start_date="2027-03-04", days=3, adults=2)
    assert march["calendar_projection"]["applied"] is True
    past = repo.load_persisted_snapshot(destination="Bali", start_date="2019-06-10", days=3, adults=2)
    assert past["date_window_out_of_range"] is True


def test_live_tbo_rate_prices_only_its_exact_stay_and_newest_search_wins(tmp_path, monkeypatch):
    _seed_demo(tmp_path, monkeypatch, "live_dated.db")
    _enable_live(monkeypatch)
    fetch_v1 = _tbo_fetcher("1000777!TB!1!TB!search-one!TB!N!TB!AFF!", [80.0, 120.0], 230.0, 30.0)
    assert connectivity.sync_connector(
        "tbo-staging-api", mode="cache_first", endpoint="hotel_static",
        search_params={"CityCode": "115936", "IsDetailedResponse": "true"}, _http_fetcher=fetch_v1,
    )["status"] == "ok"
    first = connectivity.sync_connector(
        "tbo-staging-api", mode="live_refresh", endpoint="hotel_search",
        search_params=_search(*LIVE_STAY), _http_fetcher=fetch_v1,
    )
    assert first["status"] == "ok" and first["ingestion"]["inserted"] == 1

    with connect() as conn:
        quotes = conn.execute(
            """SELECT q.stay_date, q.checkout_date, q.base_amount, q.mandatory_taxes, q.mandatory_fees,
                      q.total_payable_amount, q.source_type, q.quoted_at, q.available_inventory, rp.minimum_stay, rp.maximum_stay
               FROM prism_offers o JOIN prism_hotel_rate_plans rp ON rp.offer_id = o.offer_id
               JOIN prism_hotel_rate_quotes q ON q.rate_plan_id = rp.rate_plan_id
               WHERE o.supplier_entity_id = ? ORDER BY q.stay_date""",
            (TBO_HOTEL,),
        ).fetchall()
    assert [q["stay_date"] for q in quotes] == ["2027-04-12", "2027-04-13"]
    assert {q["checkout_date"] for q in quotes} == {"2027-04-14"}
    assert {q["source_type"] for q in quotes} == {"live"}
    assert {(q["minimum_stay"], q["maximum_stay"]) for q in quotes} == {(2, 2)}
    # Real fetch time from PRISM's clock, not a placeholder date.
    assert quotes[0]["quoted_at"].startswith("2026-12-13T09:")
    # Night 2 carries the higher DayRate; the nights reconcile exactly to the stay total.
    assert quotes[1]["base_amount"] > quotes[0]["base_amount"]
    for q in quotes:
        assert q["base_amount"] + q["mandatory_taxes"] + q["mandatory_fees"] == q["total_payable_amount"]
    stay_total = sum(q["total_payable_amount"] for q in quotes)

    tbo_v1 = next(h for h in _snapshot_hotels("2027-04-12", 3).values() if h.get("supplier_property_id") == TBO_HOTEL)
    assert tbo_v1["available"] is True
    assert tbo_v1["quote_source"] == "live" and tbo_v1["price_basis"] == "dated_quote"
    assert tbo_v1["stay_total_per_room"] == stay_total
    solo = repo.load_persisted_snapshot(destination="Dubai", start_date="2027-04-12", days=3, adults=1)
    assert next(h for h in solo["hotels"] if h["id"] == tbo_v1["id"])["available"] is False
    # A second search with the same stay must not reload rates or spend another supplier call.
    with monkeypatch.context() as local:
        local.setattr(repo, "_load_hotel_quotes", lambda *a: pytest.fail("dated cache miss"))
        assert _snapshot_hotels("2027-04-12", 3)[tbo_v1["id"]] == tbo_v1

    # Any other stay is not priced by this rate: shifted dates, a shorter stay, or a projected date.
    assert _snapshot_hotels("2027-04-13", 3)[tbo_v1["id"]]["available"] is False
    assert _snapshot_hotels("2027-04-12", 2)[tbo_v1["id"]]["available"] is False
    shifted = _snapshot_hotels("2027-05-10", 3)[tbo_v1["id"]]  # 4 weeks later: sample prices project, live never does
    assert shifted["available"] is False and shifted.get("price_basis") != "sample_calendar_projection"

    # A newer search for the same stay replaces the older rate.
    fetch_v2 = _tbo_fetcher("1000777!TB!1!TB!search-two!TB!N!TB!AFF!", [70.0, 70.0], 160.0, 20.0)
    second = connectivity.sync_connector(
        "tbo-staging-api", mode="live_refresh", endpoint="hotel_search",
        search_params=_search(*LIVE_STAY), _http_fetcher=fetch_v2,
    )
    assert second["status"] == "ok" and second["ingestion"]["inserted"] == 1
    hotels = _snapshot_hotels("2027-04-12", 3)
    tbo_now = [h for h in hotels.values() if h.get("supplier_property_id") == TBO_HOTEL]
    assert len(tbo_now) == 2
    newest = max(tbo_now, key=lambda h: h["quoted_at"])
    older = min(tbo_now, key=lambda h: h["quoted_at"])
    assert newest["available"] is True and newest["id"] != tbo_v1["id"]
    assert older["id"] == tbo_v1["id"] and older["available"] is False
    assert older["superseded_by_newer_quote"] is True

    prefs = dict(destination="Dubai", start_date="2027-04-12", days=3, adults=2, budget=400000,
                 pace="balanced", interests=["culture", "adventure"])
    snap = repo.load_persisted_snapshot(destination="Dubai", start_date="2027-04-12", days=3, adults=2)
    result = planning.discover(prefs, snap, use_reopt_cache=False)
    chosen = {p["hotel"]["id"] for p in result["plans"]}
    assert tbo_v1["id"] not in chosen


def test_replayed_tbo_search_is_bound_to_its_cached_stay_offline(tmp_path, monkeypatch):
    """A response cached before PRISM stamped the stay window still replays as a date-bound rate (0 API calls)."""
    _seed_demo(tmp_path, monkeypatch, "replay_dated.db")
    _enable_live(monkeypatch)
    fetch = _tbo_fetcher("1000777!TB!1!TB!cached!TB!N!TB!AFF!", [90.0, 90.0], 200.0, 20.0)
    connectivity.sync_connector(
        "tbo-staging-api", mode="cache_first", endpoint="hotel_static",
        search_params={"CityCode": "115936", "IsDetailedResponse": "true"}, _http_fetcher=fetch,
    )
    params = _search("2027-04-20", "2027-04-22")
    _, _, bare_payload, _ = fetch("hotel_search", params)  # no CheckIn/CheckOut/RecordedAt inside the body
    meta = connectivity._put_replay_cache_entry(
        connector_id="tbo-staging-api", endpoint_name="hotel_search", search_params=params, http_status=200,
        response_headers={}, payload=bare_payload, latency_ms=200, is_fixture_seed=False,
    )
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "false")
    res = connectivity.sync_connector("tbo-staging-api", mode="replay_only", endpoint="hotel_search", search_params=params)
    assert res["status"] == "ok" and res["live_api_calls_used"] == 0
    assert res["ingestion"]["inserted"] == 1

    with connect() as conn:
        rows = conn.execute(
            """SELECT q.stay_date, q.quoted_at, q.source_type FROM prism_offers o
               JOIN prism_hotel_rate_quotes q ON q.rate_plan_id = o.rate_plan_id
               WHERE o.supplier_entity_id = ? ORDER BY q.stay_date""",
            (TBO_HOTEL,),
        ).fetchall()
        recorded_at = conn.execute(
            "SELECT recorded_at FROM prism_connector_replay_cache WHERE cache_key = ?", (meta["cache_key"],)
        ).fetchone()["recorded_at"]
    assert [r["stay_date"] for r in rows] == ["2027-04-20", "2027-04-21"]
    assert {r["quoted_at"] for r in rows} == {recorded_at}
    assert {r["source_type"] for r in rows} == {"live"}
    hotels = _snapshot_hotels("2027-04-20", 3)
    hotel = next(h for h in hotels.values() if h.get("supplier_property_id") == TBO_HOTEL)
    assert hotel["available"] is True
    with TestClient(app) as client:
        result = client.get("/api/prism/catalogue/hotels", params={
            "destination": "Dubai", "q": hotel["name"], "ids_only": True,
        })
        assert result.status_code == 200
        assert {"canonical_id": hotel["canonical_id"]} in result.json()["items"]


def test_parser_resolves_year_less_dates_inside_the_planning_window():
    window = {"min_date": "2026-12-13", "max_date": "2028-04-29"}
    april = parse_prism_request("Bali from 10 April for 4 days", supported_date_range=window)
    assert april["patch"]["start_date"] == "2027-04-10"
    december = parse_prism_request("Bali from 20 December for 4 days", supported_date_range=window)
    assert december["patch"]["start_date"] == "2026-12-20"
    crossing = parse_prism_request("Bali 28 Dec - 3 Jan", supported_date_range=window)
    assert crossing["patch"]["start_date"] == "2026-12-28"
    assert crossing["patch"]["days"] == 7
    assert not any(i["code"] == "OUTSIDE_DATE_WINDOW" for i in april["issues"] + december["issues"])
    # Default April catalogue window keeps today's behaviour.
    assert parse_prism_request("Bali from 10 April for 4 days")["patch"]["start_date"] == "2027-04-10"


def test_projection_template_keeps_weekday():
    sample = {"min_date": "2027-04-01", "max_date": "2027-04-30"}
    for d in ("2026-12-24", "2027-01-12", "2027-08-03", "2028-02-29"):
        t = repo._sample_template_date(d, sample)
        assert sample["min_date"] <= t <= sample["max_date"]
        assert date.fromisoformat(t).weekday() == date.fromisoformat(d).weekday()
    assert repo._sample_template_date("2027-04-17", sample) == "2027-04-17"
