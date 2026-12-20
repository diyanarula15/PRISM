"""Re-audit fixes: replay re-ingest bookkeeping (P0-4), FX writes (P0-5) and the TBO Search contract (P0-6)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.prism import fx
from app.repositories import prism_catalogue as cat_repo
from app.services import prism_connectivity as connectivity
from app.services.prism_ingestion import clear_fixture_sync_cache, ensure_demo_catalogue_synced


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "reaudit.db"))
    cat_repo.clear_snapshot_cache()
    clear_fixture_sync_cache()
    fx.clear_fx_cache()
    with connectivity._CONNECTOR_LOCK:
        connectivity._CONNECTORS.clear()
        connectivity._CONNECTORS.update(connectivity._build_default_connectors())
    ensure_demo_catalogue_synced()
    yield
    fx.clear_fx_cache()


def _quarantine_rows() -> int:
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM prism_quarantine").fetchone()[0]


# ------------------------------------------------------------------ P0-4 replay bookkeeping

def test_first_replay_after_shadow_seed_is_a_no_op_and_never_duplicates_quarantine(isolated):
    seeded = connectivity.sync_connector("tbo-staging-api", mode="shadow_fixture", endpoint="hotel_search")
    quarantined = seeded["ingestion"]["quarantined"]
    assert quarantined > 0 and _quarantine_rows() == quarantined

    first = connectivity.sync_connector("tbo-staging-api", mode="replay_only", endpoint="hotel_search")
    assert first["ingestion"]["reingest_skipped"] is True
    assert _quarantine_rows() == quarantined

    # A forced re-ingest still parses everything, but open quarantine rows from any mode of this connector
    # (shadow seed, replay, live) are not written twice.
    forced = connectivity.sync_connector(
        "tbo-staging-api", mode="replay_only", endpoint="hotel_search", force_reingest=True
    )
    assert forced["ingestion"]["reingest_skipped"] is False
    assert _quarantine_rows() == quarantined


def test_quarantine_source_family_groups_connector_modes_and_file_chunks():
    family = cat_repo._quarantine_source_family
    assert family("connector:tbo-staging-api:shadow_fixture") == "connector:tbo-staging-api"
    assert family("connector:tbo-staging-api:replay") == "connector:tbo-staging-api"
    assert family("hotels.csv#chunk-3") == "hotels.csv"
    assert family("sample_feed") == "sample_feed"


# ------------------------------------------------------------------ P0-6 TBO Search contract

def _cache_city_hotel_list(city_code: str, codes: list[str]) -> None:
    connectivity._put_replay_cache_entry(
        connector_id="tbo-staging-api",
        endpoint_name="hotel_static",
        search_params={"CityCode": city_code, "IsDetailedResponse": "true"},
        http_status=200,
        response_headers={},
        payload={"Status": {"Code": 200}, "Hotels": [{"HotelCode": c, "HotelName": f"Hotel {c}"} for c in codes]},
        latency_ms=1,
        is_fixture_seed=False,
    )


def test_city_code_search_resolves_to_cached_hotel_codes_with_tbo_defaults(isolated):
    _cache_city_hotel_list("115936", [str(1000000 + i) for i in range(130)])
    body = connectivity.normalize_tbo_hotel_search_params(
        "tbo-staging-api",
        {
            "CityCode": "115936",
            "CheckIn": "2027-01-12",
            "CheckOut": "2027-01-14",
            "GuestNationality": "IN",
            "PaxRooms": [{"Adults": 2, "Children": 0, "ChildAges": []}],
        },
        outbound=True,
    )
    assert "CityCode" not in body
    assert body["HotelCodes"].split(",") == [str(1000000 + i) for i in range(100)]
    assert body["PaxRooms"] == [{"Adults": 2, "Children": 0, "ChildrenAges": []}]
    assert body["ResponseTime"] == 23.0 and body["IsDetailedResponse"] is True
    assert body["Filters"] == {"Refundable": False, "NoOfRooms": 0, "MealType": "All"}

    # Values the caller set are kept; the body is stable, so it is a stable replay cache key.
    explicit = {**body, "ResponseTime": 10, "HotelCodes": "1000001"}
    again = connectivity.normalize_tbo_hotel_search_params("tbo-staging-api", explicit, outbound=True)
    assert again["ResponseTime"] == 10 and again["HotelCodes"] == "1000001"
    assert connectivity.normalize_tbo_hotel_search_params("tbo-staging-api", again, outbound=True) == again


def test_outbound_search_without_resolvable_hotel_codes_is_refused_before_any_call(isolated, monkeypatch):
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "https://staging.example.invalid/tbo")
    calls = []

    def fetch(ep, params):
        calls.append(params)
        return 200, {}, {"Status": {"Code": 200}, "HotelResult": []}, 5

    with pytest.raises(ValueError, match="No hotel list is cached for CityCode 999"):
        connectivity.sync_connector(
            "tbo-staging-api", mode="live_refresh", endpoint="hotel_search",
            search_params={"CityCode": "999", "CheckIn": "2027-01-12", "CheckOut": "2027-01-14"},
            _http_fetcher=fetch,
        )
    assert calls == []

    # Replays never call out, so an unresolved City code just looks the request up as given.
    miss = connectivity.sync_connector(
        "tbo-staging-api", mode="replay_only", endpoint="hotel_search", search_params={"CityCode": "999"}
    )
    assert miss["status"] == "replay_cache_miss"


def test_live_search_sends_the_normalized_body(isolated, monkeypatch):
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "https://staging.example.invalid/tbo")
    monkeypatch.setenv("PRISM_TBO_STAGING_USERNAME", "test-user")
    monkeypatch.setenv("PRISM_TBO_STAGING_PASSWORD", "test-password")
    _cache_city_hotel_list("115936", ["1000777", "1000778"])
    sent = []

    def fetch(ep, params):
        sent.append(params)
        return 200, {}, {"Status": {"Code": 200}, "HotelResult": []}, 5

    connectivity.sync_connector(
        "tbo-staging-api", mode="live_refresh", endpoint="hotel_search",
        search_params={"CityCode": "115936", "CheckIn": "2027-01-12", "CheckOut": "2027-01-14",
                       "GuestNationality": "IN", "PaxRooms": [{"Adults": 2}]},
        _http_fetcher=fetch,
    )
    assert len(sent) == 1
    assert sent[0]["HotelCodes"] == "1000777,1000778" and "CityCode" not in sent[0]
    assert sent[0]["PaxRooms"] == [{"Adults": 2, "Children": 0, "ChildrenAges": []}]
    assert sent[0]["IsDetailedResponse"] is True


# ------------------------------------------------------------------ P0-5 FX writes

def test_rate_parsing_is_exact_and_rejects_nonsense():
    assert fx.rate_to_micros("84.50") == 84_500_000
    assert fx.rate_to_micros(84) == 84_000_000
    assert fx.rate_to_micros("0.5600005") == 560_001  # half-up at the 6th decimal
    for bad in ("0", "-1", "abc", True, "nan", "inf"):
        with pytest.raises(ValueError):
            fx.rate_to_micros(bad)


def test_feed_documents_with_any_base_become_inr_rates():
    inr_base = {"base": "INR", "date": "2026-12-11", "rates": {"USD": 0.0125, "AED": 0.04, "INR": 1}}
    micros, eff = fx.rates_from_feed(inr_base)
    assert micros == {"USD": 80_000_000, "AED": 25_000_000}
    assert eff == "2026-12-11T00:00:00Z"

    usd_base = {"base_code": "USD", "time_last_update_utc": "Fri, 11 Dec 2026 00:00:01 +0000",
                "conversion_rates": {"USD": 1, "INR": 84.5, "AED": 3.6725}}
    micros, eff = fx.rates_from_feed(usd_base)
    assert micros["USD"] == 84_500_000
    assert micros["AED"] == fx.rate_to_micros(__import__("decimal").Decimal("84.5") / __import__("decimal").Decimal("3.6725"))
    assert eff == "2026-12-11T00:00:01Z"

    with pytest.raises(ValueError, match="no INR rate"):
        fx.rates_from_feed({"base": "USD", "date": "2026-12-11", "rates": {"EUR": 0.9}})
    with pytest.raises(ValueError, match="invented time"):
        fx.rates_from_feed({"base": "INR", "rates": {"USD": 0.0125}})


def test_feed_refresh_writes_live_rows_that_conversion_uses(isolated, monkeypatch):
    monkeypatch.delenv("PRISM_FX_FEED_URL", raising=False)
    with pytest.raises(ValueError, match="No FX feed configured"):
        fx.refresh_rates_from_feed()

    doc = {"base": "INR", "date": "2026-12-12", "rates": {"USD": 0.0125, "XYZ": 2}}
    res = fx.refresh_rates_from_feed("https://fx.example.invalid/latest?base=INR", fetcher=lambda url: doc)
    assert res["written"] == 1 and res["currencies"] == ["USD"]  # XYZ is not a currency PRISM uses
    rate, prov = fx.get_rate_micros("USD")
    assert rate == 80_000_000
    assert prov["origin"] == "db" and prov["data_origin"] == "live" and prov["source"] == "feed:fx.example.invalid"


def test_fx_routes_are_operator_gated_and_all_or_nothing(isolated, monkeypatch):
    monkeypatch.setenv("PRISM_OPERATOR_MODE", "token")
    monkeypatch.setenv("PRISM_OPERATOR_TOKEN", "t0ken")
    client = TestClient(app)
    hdrs = {"X-PRISM-Operator-Role": "admin", "X-PRISM-Operator-Token": "t0ken"}

    assert client.get("/api/prism/fx/rates").status_code in (401, 403)
    assert client.post("/api/prism/fx/rates", json={"rates": {"USD": "90"}, "source": "x"}).status_code in (401, 403)

    bad = client.post("/api/prism/fx/rates", headers=hdrs,
                      json={"rates": {"USD": "90", "AED": "-1"}, "source": "desk"})
    assert bad.status_code == 422
    assert fx.get_rate_micros("USD")[0] != 90_000_000

    ok = client.post("/api/prism/fx/rates", headers=hdrs,
                     json={"rates": {"USD": "90.25"}, "source": "desk", "effective_at": "2026-12-12T10:00:00Z"})
    assert ok.status_code == 200 and ok.json()["written"] == 1
    listed = {r["currency"]: r for r in client.get("/api/prism/fx/rates", headers=hdrs).json()["rates"]}
    assert listed["USD"]["rate_micros"] == 90_250_000 and listed["USD"]["origin"] == "db"
    assert json.loads(json.dumps(listed["USD"]))["inr_per_unit"] == "90.25"

    monkeypatch.delenv("PRISM_FX_FEED_URL", raising=False)
    assert client.post("/api/prism/fx/refresh", headers=hdrs).status_code == 422


# ------------------------------------------------------------------ P1-4 / what-if latency: exact lazy search with locks

def _plan_keys(plans):
    return [(p["label"], p["id"], p["metrics"]["total"], p["metrics"]["fit_score"]) for p in plans]


@pytest.mark.parametrize("days,budget,pace", [(4, 65000, "balanced"), (5, 90000, "active"), (3, 40000, "relaxed")])
def test_lazy_search_with_locks_equals_brute_force(isolated, days, budget, pace):
    from app.prism import planning

    destination = "Bali"
    prefs = {"destination": destination, "start_date": "2027-04-10", "days": days, "adults": 2, "budget": budget,
             "pace": pace}
    snap = cat_repo.load_persisted_snapshot(destination=destination, start_date="2027-04-10", days=days, adults=2)
    seed = planning._Planner(prefs, snap, use_reopt_cache=False)
    props = {o["id"]: g["id"] for g in seed.properties for o in g["offers"]}
    base, _ = planning._top_options(seed.search(seed.target), props, seed.core)
    assert base, destination
    lock_sets = [(), (base[0]["selection"]["hotel_offer_id"],)]
    if base[0]["selection"]["experience_offer_ids"]:
        first_exp = base[0]["selection"]["experience_offer_ids"][0]
        lock_sets += [(first_exp,), (base[0]["selection"]["hotel_offer_id"], first_exp)]
    for locks in lock_sets:
        brute = planning._Planner(prefs, snap, use_reopt_cache=False)
        bf_plans, bf_rec = planning._top_options(brute.search(brute.target, locks), props, brute.core)
        lazy = planning._Planner(prefs, snap, use_reopt_cache=False)
        lz_plans, lz_rec = planning._search_top_options_lazy(lazy, lazy.target, props, lazy.core, locks=locks)
        assert _plan_keys(lz_plans) == _plan_keys(bf_plans), (destination, locks)
        assert (lz_rec or {}).get("id") == (bf_rec or {}).get("id")
        assert lazy.enumerated <= brute.enumerated
        for plan in lz_plans:
            sel = plan["selection"]
            assert set(locks) <= {sel["hotel_offer_id"], *sel["experience_offer_ids"]}


# ------------------------------------------------------------------ P3-1: internal data needs operator access

def test_internal_data_endpoints_need_operator_access_and_status_is_redacted(isolated):
    client = TestClient(app)
    op = {"X-PRISM-Operator-Role": "inventory_operator", "X-PRISM-Operator-Actor": "test"}
    for path in ("/api/prism/offers/x/versions", "/api/prism/suppliers/trust", "/api/prism/suppliers/trust/x/events",
                 "/api/prism/lab/overview", "/api/prism/lab/runs", "/api/prism/lab/ml-ranking"):
        assert client.get(path).status_code in (401, 403), path
        assert client.get(path, headers=op).status_code in (200, 404), path

    public = client.get("/api/prism/catalogue/status").json()
    assert set(public) <= {"storage", "catalogue_revision", "data_modes", "counts", "supported_date_range"}
    assert "counts" in public and "latest_run" not in public
    full = client.get("/api/prism/catalogue/status", headers=op).json()
    assert "latest_run" in full and full["counts"] == public["counts"]
    # A bad operator credential is refused rather than silently downgraded to the public view.
    assert client.get("/api/prism/catalogue/status", headers={"X-PRISM-Operator-Role": "nobody"}).status_code == 403


# ------------------------------------------------------------------ P3-2: rate limiter coverage and proxy-aware keys

def test_rate_limit_tiers_cover_heavy_and_write_routes():
    from app.http_guards import rate_limit_tier

    assert rate_limit_tier("POST", "/api/prism/discover") == "heavy"
    assert rate_limit_tier("GET", "/api/prism/demo") == "heavy"
    assert rate_limit_tier("POST", "/api/prism/connectors/tbo-staging-api/sync") == "heavy"
    assert rate_limit_tier("POST", "/api/packages/abc/apply-change") == "heavy"
    assert rate_limit_tier("POST", "/api/speech/transcribe") == "heavy"
    assert rate_limit_tier("PATCH", "/api/prism/itineraries/x") == "write"
    assert rate_limit_tier("DELETE", "/api/saved-trips/x") == "write"
    assert rate_limit_tier("POST", "/api/prism/fx/rates") == "write"
    assert rate_limit_tier("GET", "/api/prism/destinations") is None
    assert rate_limit_tier("GET", "/api/health") is None


def test_client_address_trusts_forwarded_for_only_from_configured_proxies():
    from app.http_guards import _parse_networks, client_address

    def scope(peer, xff=None):
        headers = [(b"x-forwarded-for", xff.encode())] if xff else []
        return {"type": "http", "client": (peer, 1234), "headers": headers}

    proxies = _parse_networks("10.0.0.0/8, 127.0.0.1")
    # Direct client: the header is ignored, so it cannot choose its own bucket.
    assert client_address(scope("203.0.113.9", "1.2.3.4"), proxies) == "203.0.113.9"
    # Behind the trusted proxy chain: the right-most hop that is not a proxy.
    assert client_address(scope("10.1.2.3", "1.2.3.4, 198.51.100.7, 10.9.9.9"), proxies) == "198.51.100.7"
    # Proxy with no usable header falls back to the peer.
    assert client_address(scope("127.0.0.1"), proxies) == "127.0.0.1"
    assert client_address(scope("10.1.2.3", "1.2.3.4"), ()) == "10.1.2.3"


def test_rate_limiter_returns_429_per_tier(monkeypatch):
    import asyncio

    from app.http_guards import RateLimitMiddleware

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "1")
    calls = []

    async def inner(scope, receive, send):
        calls.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    mw = RateLimitMiddleware(inner, capacity=1, refill_per_sec=0, write_capacity=2, write_refill_per_sec=0,
                             trusted_proxies="")

    def hit(method, path):
        statuses = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            if message["type"] == "http.response.start":
                statuses.append(message["status"])

        asyncio.run(mw({"type": "http", "method": method, "path": path, "client": ("198.51.100.1", 1), "headers": []},
                       receive, send))
        return statuses[0]

    assert hit("POST", "/api/prism/discover") == 200
    assert hit("POST", "/api/prism/discover") == 429
    assert hit("PATCH", "/api/prism/itineraries/a") == 200  # separate bucket
    assert hit("PATCH", "/api/prism/itineraries/a") == 200
    assert hit("PATCH", "/api/prism/itineraries/a") == 429
    assert hit("GET", "/api/prism/destinations") == 200  # cheap reads are not limited


# ------------------------------------------------------------------ P3-6: per-destination fallback taxi fares

def test_transport_profile_uses_the_destinations_stored_taxi_rate(monkeypatch):
    from app.prism import planning

    planning._configured_transport_profiles.cache_clear()
    monkeypatch.delenv("PRISM_TRANSPORT_PROFILES", raising=False)
    dubai = [{"mode": "shuttle", "per_km_inr": 0}, {"mode": "car_taxi", "per_km_inr": 52, "base_fare_inr": 150}]
    assert planning.transport_profile("Dubai", dubai).inr_per_km == 52
    assert planning.transport_profile("Dubai", dubai).base_fare_inr == 150
    assert planning.transport_profile("Dubai", dubai).road_kmh == planning.ROAD_KMH  # no invented speed
    assert planning.transport_profile("Nowhere", []) == planning.DEFAULT_TRANSPORT_PROFILE
    assert planning.transport_profile("Nowhere", [{"mode": "car_taxi", "per_km_inr": None}]) == planning.DEFAULT_TRANSPORT_PROFILE

    monkeypatch.setenv("PRISM_TRANSPORT_PROFILES", '{"dubai": {"road_kmh": 34, "inr_per_km": 30}}')
    planning._configured_transport_profiles.cache_clear()
    assert planning.transport_profile("Dubai", dubai).inr_per_km == 30  # a measured profile wins
    assert planning.transport_profile("Dubai", dubai).base_fare_inr == 0
    planning._configured_transport_profiles.cache_clear()


def test_taxi_legs_pay_the_base_fare_once_per_ride():
    from app.prism import planning

    dubai = planning.TransportProfile(planning.ROAD_UPLIFT, planning.ROAD_KMH, 52, 150)
    hotel, attraction = (25.20, 55.27), (25.20, 55.37)  # ~10 km apart
    road_km = planning._distance_km(hotel, attraction) * planning.ROAD_UPLIFT
    assert dubai.ride_fare(road_km) == 150 + round(road_km * 52)
    _, round_trip = planning._leg(hotel, attraction, False, dubai)
    assert round_trip == 2 * 150 + round(2 * road_km * 52)  # out and back: two rides, two flag falls
    assert planning._leg(hotel, attraction, True, dubai)[1] == 0  # transfer included in the offer
    assert planning._leg(hotel, attraction, None, dubai)[1] is None  # unknown stays unknown


def test_stored_tariff_estimates_use_the_city_taxi_fare_but_observed_fares_are_kept(tmp_path, monkeypatch):
    from app.prism import planning
    from app.prism.generator.pipeline import run_seed_pipeline

    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "seeded.db"))
    monkeypatch.delenv("PRISM_TRANSPORT_PROFILES", raising=False)
    planning._configured_transport_profiles.cache_clear()
    cat_repo.clear_snapshot_cache()
    clear_fixture_sync_cache()
    run_seed_pipeline(profile="demo", seed=42, verbose=False)
    cat_repo.clear_snapshot_cache()

    # The generator prices each stored estimate with its own city's tariff, not one flat rate.
    with connect() as conn:
        rows = conn.execute(
            """SELECT d.name, t.base_fare_inr, t.per_km_inr, r.distance_meters, r.estimated_cost_inr
               FROM prism_route_estimates r
               JOIN prism_locations l ON l.location_id = r.origin_location_id
               JOIN prism_destinations d ON d.destination_id = l.destination_id
               JOIN prism_transport_options t ON t.destination_id = d.destination_id AND t.mode = 'car_taxi'"""
        ).fetchall()
    assert len({r["name"] for r in rows}) >= 2
    for r in rows:
        expected = r["base_fare_inr"] + r["distance_meters"] / 1000 * r["per_km_inr"]  # distance stored to the metre
        assert abs(r["estimated_cost_inr"] - expected) <= 1

    prefs = {"destination": "Bali", "start_date": "2027-04-10", "days": 4, "adults": 2, "budget": 65000}
    snap = cat_repo.load_persisted_snapshot(destination="Bali", start_date="2027-04-10", days=4, adults=2)
    planner = planning._Planner(prefs, snap, use_reopt_cache=False)
    taxi = next(o for o in snap["transport_options"] if o["mode"] == "car_taxi")
    assert (planner.transport.inr_per_km, planner.transport.base_fare_inr) == (taxi["per_km_inr"], taxi["base_fare_inr"])
    assert planner.transport.base_fare_inr > 0

    hotels = {h["canonical_id"]: h for h in planner.hotels.values() if h.get("canonical_id")}
    exps = {e["canonical_id"]: e for e in planner.experiences.values() if e.get("canonical_id")}
    (cid, gid), stored = next(
        (k, v) for k, v in planner.route_estimates.items() if k[0] in hotels and k[1] in exps
    )
    hotel, exp = hotels[cid], dict(exps[gid], transfers=False)
    assert stored["method"] in planning.TARIFF_ESTIMATE_METHODS
    assert planner._route_uncached(hotel, exp) == (stored["minutes"], 2 * planner.transport.ride_fare(stored["distance_km"]))

    planner.route_estimates[(cid, gid)] = dict(stored, method="observed_fare", is_estimated=False, one_way_cost_inr=777)
    assert planner._route_uncached(hotel, exp) == (stored["minutes"], 2 * 777)


def test_cached_repeat_of_a_live_search_does_not_reingest(isolated, monkeypatch):
    monkeypatch.setenv("PRISM_ENABLE_LIVE_CONNECTORS", "true")
    monkeypatch.setenv("PRISM_TBO_STAGING_BASE_URL", "https://staging.example.invalid/tbo")
    monkeypatch.setenv("PRISM_TBO_STAGING_USERNAME", "test-user")
    monkeypatch.setenv("PRISM_TBO_STAGING_PASSWORD", "test-password")
    params = {"CheckIn": "2027-04-10", "CheckOut": "2027-04-12", "HotelCodes": "1000777", "GuestNationality": "IN",
              "PaxRooms": [{"Adults": 2}]}

    def fetch(ep, p):
        return 200, {}, {"Status": {"Code": 200}, "HotelResult": [{
            "HotelCode": "1000777", "HotelName": "Live Test Hotel", "Currency": "INR",
            "Latitude": "25.2", "Longitude": "55.3",
            "Rooms": [{"BookingCode": "1000777!TB!1!TB!abc!TB!N!", "Name": ["Deluxe King"], "TotalFare": 9000,
                       "TotalTax": 900, "DayRates": [[{"BasePrice": 4000}, {"BasePrice": 4100}]], "IsRefundable": True,
                       "MealType": "Room_Only"}],
        }]}, 7

    live = connectivity.sync_connector("tbo-staging-api", mode="live_refresh", endpoint="hotel_search",
                                       search_params=params, _http_fetcher=fetch)
    assert live["status"] == "ok"
    again = connectivity.sync_connector("tbo-staging-api", mode="cache_first", endpoint="hotel_search",
                                        search_params=params, _http_fetcher=fetch)
    assert again["live_api_calls_used"] == 0
    assert again["ingestion"]["reingest_skipped"] is True


def test_search_eligibility_amenities_through_booking_and_operator_changes(isolated):
    """A saved room cannot retain eligibility after its canonical property loses verification."""
    with TestClient(app) as client:
        baseline = client.get("/api/prism/demo").json()
        selection = baseline["recommended"]["selection"]
        cid = baseline["recommended"]["hotel"]["canonical_id"]
        prefs = {"required_amenities": ["Sauna", "swimming pool", "pool"]}
        url = "/api/prism/discover?compact=true"

        def resolve(code, status):
            response = client.post("/api/prism/operator/content/resolve", headers={
                "X-PRISM-Operator-Role": "inventory_operator", "X-PRISM-Operator-Actor": "curator",
            }, json={
                "canonical_property_id": cid, "action": "resolve_amenity", "amenity_code": code,
                "amenity_status": status, "reason": "Test verification change",
            })
            assert response.status_code == 200, response.text

        resolve("pool", "available")
        assert client.post(url, json=prefs).json()["plans"] == []
        resolve("sauna", "available")
        data = client.post(url, json=prefs).json()
        assert data["preferences"]["required_amenities"] == ["pool", "sauna"]
        assert data["plans"] and all(p["hotel"]["canonical_id"] == cid for p in data["plans"])
        assert client.post(url, json={"required_amenities": ["pool", "sauna"]}).headers["x-prism-cache"] == "HIT"
        excluded = next(g for g in data["hotel_groups"] if g["id"] != cid)
        assert excluded["from_price"] is None and excluded["unavailable_reason"]
        group = client.get(f"/api/prism/groups/{excluded['id']}/offers",
                           params={"required_amenities": "pool,sauna"}).json()
        assert group["from_price"] is None and all(not o["eligible"] for o in group["offers"])
        rejected = client.post("/api/prism/itineraries", json={
            "preferences": prefs, "selection": {**selection, "hotel_offer_id": group["offers"][0]["id"]},
        })
        assert rejected.status_code == 422 and "sauna" in rejected.json()["message"]
        saved = client.post("/api/prism/itineraries", json={"preferences": prefs, "selection": selection})
        assert saved.status_code == 201, saved.text
        itinerary = saved.json()
        path = f"/api/prism/itineraries/{itinerary['itinerary_id']}"

        resolve("sauna", "unknown")
        unavailable = client.post(url, json=prefs).json()
        assert not unavailable["plans"] and "sauna" in " ".join(unavailable["diagnostics"])
        report = client.post(f"{path}/revalidate").json()
        assert report["has_unavailable_or_expired"] and report["revalidated_total_inr"] is None
        stay = next(o for o in report["offers"] if o["kind"] == "hotel")
        assert stay["unverified_required_amenities"] == ["sauna"]
        blocked = client.post(f"{path}/confirm", json={"expected_revision": itinerary["revision"]})
        assert blocked.status_code == 409 and "sauna" in blocked.json()["detail"]


def test_search_eligibility_compact_prices_and_empty_interest_xray(isolated):
    # The Bali fixture otherwise gives every activity at least one default interest.
    with connect(immediate=True) as conn:
        conn.execute("""UPDATE prism_offers SET normalized_json =
                        json_set(normalized_json, '$.interests', json_array('food'))
                        WHERE kind = 'experience'""")
    cat_repo.clear_snapshot_cache()
    with TestClient(app) as client:
        prefs = {"interests": [], "min_quality": 4.2}
        full = client.post("/api/prism/discover", json=prefs).json()
        compact = client.post("/api/prism/discover?compact=true", json=prefs).json()
        summaries = {g["id"]: g for g in compact["hotel_groups"]}
        for group in full["hotel_groups"]:
            prices = [o["total_price"] for o in group["offers"] if o["eligible"]]
            assert summaries[group["id"]]["from_price"] == group["from_price"] == min(prices, default=None)
        assert any(g["from_price"] is None for g in summaries.values())
        group = full["experience_groups"][0]
        path = f"/api/prism/groups/{group['id']}/offers"
        params = {"kind": "experience", "min_quality": 4.2}
        default = client.get(path, params=params)
        cleared = client.get(path, params={**params, "interests": "[]"})
        assert cleared.headers["etag"] != default.headers["etag"]
        assert cleared.json()["offers"][0]["score"] != default.json()["offers"][0]["score"]
        assert [(o["id"], o["score"], o["eligible"]) for o in cleared.json()["offers"]] == [
            (o["id"], o["score"], o["eligible"]) for o in group["offers"]
        ]


def test_dated_snapshot_cache_clock_invalidates_http_and_planner(isolated):
    with TestClient(app) as client:
        url = "/api/prism/discover?compact=true"
        first = client.post(url, json={})
        assert client.post(url, json={}).headers["x-prism-cache"] == "HIT"
        with connect(immediate=True) as conn:
            cat_repo._set_meta(conn, "reference_clock", "2027-04-07T12:00:00Z", cat_repo._now())
        changed = client.post(url, json={})
        assert changed.headers["x-prism-cache"] == "MISS"
        assert changed.json()["solver_stats"]["input_fingerprint"] != first.json()["solver_stats"]["input_fingerprint"]


def test_indexed_directory_relevance_filters_and_structural_invalidation(isolated, monkeypatch):
    from app.repositories import prism_intelligence as intel

    with TestClient(app) as client:
        def page(q, kind="hotels", **kwargs):
            response = client.get(f"/api/prism/catalogue/{kind}", params={"destination": "Bali", "q": q, **kwargs})
            assert response.status_code == 200, response.text
            return response.json()

        hotel = page("téak ubdu")["items"][0]  # accent, out-of-order terms and a transposition
        cid = hotel["canonical_id"]
        assert "teak" in hotel["canonical_name"].lower()
        assert page("teak", destination="Dubai")["total"] == 0
        with monkeypatch.context() as warm:
            warm.setattr(intel, "_search_fields", lambda *args: pytest.fail("rebuilt warm hotel index"))
            assert page("Orbit Sample", amenity="pool", ids_only=True)["items"].count({"canonical_id": cid}) == 1
            assert page("Pengosekan 24", ids_only=True)["items"][0] == {"canonical_id": cid}
            assert page("teak 124", ids_only=True)["total"] == 0
            ordered = page("sample", ids_only=True)
            assert ordered["total"] >= 2
            assert page("sample", limit=1, offset=1, ids_only=True)["items"] == ordered["items"][1:2]

        with connect(immediate=True) as conn:
            now = cat_repo._now()
            conn.executemany(
                """INSERT INTO prism_hotel_aliases
                   (canonical_property_id, alternate_name, normalized_alternate_name, review_status, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                [(cid, "Cloudwater", "cloudwater", "approved", now), (cid, "Mistflower", "mistflower", "rejected", now)],
            )
            cat_repo._bump_destination_revisions(conn, ["Bali"], now, structural=True, price=False)
        assert page("cloudwater", ids_only=True)["items"] == [{"canonical_id": cid}]
        assert page("mistflower")["total"] == 0
        forest = page("monky forest", "experiences")["items"][0]
        assert "monkey" in forest["canonical_name"].lower()
        assert {"experience_group_id": forest["experience_group_id"]} in page(
            "monkey orbit", "experiences", ids_only=True,
        )["items"]
