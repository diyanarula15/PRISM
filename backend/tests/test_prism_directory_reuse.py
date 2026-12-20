"""Directory reuse stays scoped to the requested city, database and live cache lifetime."""

import pytest

from app.db import connect
from app.services import prism_connectivity as tbo


CONNECTOR = "tbo-staging-api"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "directory.db"))
    monkeypatch.setattr(tbo, "_CONNECTORS", tbo._build_default_connectors())


def store(city, name, *, fixture=False):
    return tbo._put_replay_cache_entry(
        connector_id=CONNECTOR, endpoint_name="hotel_static", search_params={"CityCode": city},
        http_status=200, response_headers={}, latency_ms=1, is_fixture_seed=fixture,
        payload={"Hotels": [{"HotelCode": "17", "HotelName": name, "Phone": ["123"]}]},
    )["cache_key"]


def enrich(city):
    return tbo._enrich_tbo_hotel_results_from_static_cache(
        CONNECTOR, {"HotelResult": [{"HotelCode": "17"}]}, {"CityCode": city},
    ).get("static_hotels_by_code", {}).get("17")


def test_directory_reuse_decodes_once_by_city_and_isolates_results(monkeypatch):
    wanted = store("101", "First")
    for city in range(102, 108):
        store(str(city), "Other")
    assert len(tbo._DIRECTORIES) <= 4
    assert tbo.cached_tbo_hotel_codes(CONNECTOR, "102", cache_key=wanted) == []

    decoded = []
    load = tbo._load_replay_body

    def count(key, **kwargs):
        decoded.append(key)
        return load(key, **kwargs)

    monkeypatch.setattr(tbo, "_load_replay_body", count)
    assert tbo.cached_tbo_hotel_codes(CONNECTOR, "101", cache_key=wanted) == ["17"]
    enrich("101")["Phone"].clear()
    assert enrich("101") == {"HotelCode": "17", "HotelName": "First", "Phone": ["123"]}
    assert decoded == [wanted]
    store("101", "Fresh")
    assert enrich("101")["HotelName"] == "Fresh"
    assert decoded == [wanted]
    tbo.clear_replay_cache(CONNECTOR)
    assert enrich("101") is None


def test_directory_reuse_expired_and_fixture_entries_are_offline_only():
    key = store("101", "Expired")
    store("102", "Fixture", fixture=True)
    with connect(immediate=True) as conn:
        conn.execute("UPDATE prism_connector_replay_cache SET expires_at = ? WHERE cache_key = ?",
                     ("2000-01-01T00:00:00+00:00", key))
    for city in ("101", "102"):
        assert enrich(city) is None
        with pytest.raises(ValueError, match="No hotel list"):
            tbo.normalize_tbo_hotel_search_params(CONNECTOR, {"CityCode": city}, outbound=True)
        replay = tbo.normalize_tbo_hotel_search_params(CONNECTOR, {"CityCode": city}, outbound=False)
        assert replay["HotelCodes"] == "17"


def test_directory_reuse_cache_first_refreshes_fixture_and_respects_live_refresh(monkeypatch):
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("PRISM_TBO_STAGING_USERNAME", "test")
    monkeypatch.setenv("PRISM_TBO_STAGING_PASSWORD", "test")
    store("101", "Fixture", fixture=True)
    calls = []

    def fetch(ep, params):
        calls.append((ep, params))
        return 200, {}, {"Hotels": [{"HotelCode": "17", "HotelName": f"Live {len(calls)}"}]}, 1

    for mode, expected_calls in (("cache_first", 1), ("cache_first", 0), ("live_refresh", 1)):
        res = tbo.sync_connector(CONNECTOR, mode=mode, endpoint="hotel_static",
                                 search_params={"CityCode": "101"}, _http_fetcher=fetch)
        assert res["status"] == "ok"
        assert res["live_api_calls_used"] == expected_calls
        assert enrich("101")["HotelName"] == f"Live {len(calls)}"
    assert len(calls) == 2


def test_directory_reuse_city_choices_use_only_code_and_name(monkeypatch):
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("PRISM_TBO_STAGING_USERNAME", "test")
    monkeypatch.setenv("PRISM_TBO_STAGING_PASSWORD", "test")
    calls = []

    def fetch(ep, params):
        calls.append((ep, params))
        return 200, {}, {"CityList": [
            {"Name": "Dubai", "Code": 115936, "Extra": "internal"},
            {"Name": "Duplicate", "Code": "115936"}, {"Name": "Missing code"},
        ]}, 1

    for mode in ("cache_first", "cache_first", "replay_only"):
        result = tbo.sync_connector(CONNECTOR, mode=mode, endpoint="city_list",
                                    search_params={"CountryCode": "AE"}, _http_fetcher=fetch)
        assert result["cities"] == [{"name": "Dubai", "code": "115936"}]
    assert calls == [("city_list", {"CountryCode": "AE"})]
