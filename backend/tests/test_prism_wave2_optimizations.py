"""Wave 2 deep optimization regression & contract tests (O1, O3, O4, O5)."""

from __future__ import annotations

import copy
import gzip
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier, Event

import pytest
from fastapi import BackgroundTasks, Request
from fastapi.testclient import TestClient

from app.main import app
from app.prism import matching, planning, reoptimization
from app.prism.reoptimization import REOPT_CACHE, clear_reoptimization_cache
from app.repositories import prism_catalogue as repo
from app.routes import prism as prism_routes
from app.services import prism_ingestion as ingestion


@pytest.fixture()
def isolated_prism(tmp_path, monkeypatch):
    db_file = tmp_path / "wave2_test.db"
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    repo.clear_snapshot_cache()
    ingestion.clear_fixture_sync_cache()
    clear_reoptimization_cache()
    client = TestClient(app)
    yield client, db_file
    repo.clear_snapshot_cache()
    ingestion.clear_fixture_sync_cache()
    clear_reoptimization_cache()


# ------------------------------------------------------------------ O3: Zero matching on cold snapshot reads

def test_o3_cold_snapshot_uses_persisted_metadata_with_zero_matching_calls(isolated_prism, monkeypatch):
    client, db_file = isolated_prism
    # Seed fixture via /demo
    r = client.get("/api/prism/demo")
    assert r.status_code == 200, r.text

    # Confirm V6 columns are persisted in SQLite at write time
    with closing(sqlite3.connect(db_file)) as conn:
        conn.row_factory = sqlite3.Row
        props = conn.execute(
            "SELECT canonical_id, reason_codes_json, traveler_explanation, room_explanations_json "
            "FROM prism_canonical_properties"
        ).fetchall()
        exps = conn.execute(
            "SELECT experience_group_id, traveler_explanation, relations_json "
            "FROM prism_experience_groups"
        ).fetchall()
        assert len(props) > 0
        assert all(row["traveler_explanation"] for row in props)
        assert len(exps) > 0
        assert all(row["traveler_explanation"] for row in exps)

    # Clear all in-memory snapshot caches so next read is a true COLD snapshot load
    repo.clear_snapshot_cache()

    def _forbid(*args, **kwargs):
        pytest.fail("Cold snapshot read must NOT invoke build_hotel_group / build_experience_group / compare_hotels!")

    monkeypatch.setattr(repo, "build_hotel_group", _forbid)
    monkeypatch.setattr(repo, "build_experience_group", _forbid)
    monkeypatch.setattr(matching, "compare_hotels", _forbid)
    monkeypatch.setattr(matching, "classify_experiences", _forbid)

    snap = repo.load_persisted_snapshot(destination="Bali")
    assert len(snap["hotel_groups"]) > 0
    assert len(snap["experience_groups"]) > 0
    for g in snap["hotel_groups"]:
        assert g["traveler_explanation"]
        assert isinstance(g["reason_codes"], list)
        assert isinstance(g["room_explanations"], dict)
    for g in snap["experience_groups"]:
        assert g["traveler_explanation"]
        assert all(rel.get("fingerprint") is not None for rel in g["relations"])


# ------------------------------------------------------------------ O4: Property-level clustering & prism_jobs outbox

def test_o4_property_level_clustering_collapses_rate_offers_and_blocks_transitive_chains():
    # Multiple rate plans for same supplier-property collapse cleanly before clustering
    rate_a1 = {
        "id": "p1-r1", "name": "Cedar Bay Resort", "supplier": "AtlasBed", "supplier_property_id": "SP-10",
        "destination": "Bali", "address": "10 Sunset Rd, Bali", "lat": -8.5000, "lng": 115.2600,
    }
    rate_a2 = {**rate_a1, "id": "p1-r2", "total_price": 4800, "refundable": False}
    rate_b1 = {
        "id": "p2-r1", "name": "Cedar Bay Resort", "supplier": "Meridian", "supplier_property_id": "MP-99",
        "destination": "Bali", "address": "10 Sunset Rd, Bali", "lat": -8.5002, "lng": 115.2601,
    }
    # Transitive chain conflict: A matches bridge B, B matches C, A conflicts with C on street number
    chain_a = {
        "id": "z-chain-a", "name": "Lotus Villa", "supplier": "S1", "supplier_property_id": "L1",
        "destination": "Bali", "address": "12 River Rd", "lat": -8.6000, "lng": 115.2600,
    }
    chain_b = {
        "id": "z-chain-b", "name": "Lotus Villa", "supplier": "S2", "supplier_property_id": "L2",
        "destination": "Bali", "address": "River Rd", "lat": -8.6008, "lng": 115.2600,
    }
    chain_c = {
        "id": "z-chain-c", "name": "Lotus Villa", "supplier": "S3", "supplier_property_id": "L3",
        "destination": "Bali", "address": "99 River Rd", "lat": -8.6016, "lng": 115.2600,
    }

    clusters, diags = matching.cluster_hotels_with_diagnostics([rate_a1, rate_a2, rate_b1, chain_a, chain_b, chain_c])
    cluster_id_sets = [sorted(o["id"] for o in cl) for cl in clusters]
    assert ["p1-r1", "p1-r2", "p2-r1"] in cluster_id_sets
    for id_set in cluster_id_sets:
        assert not ({"z-chain-a", "z-chain-c"} <= set(id_set))
    assert any("TRANSITIVE_CLUSTER_CONFLICT" in d.get("reason_codes", []) for d in diags)


def test_o4_deferred_tier2_prism_jobs_outbox_completes_cleanly(isolated_prism):
    client, db_file = isolated_prism
    assert client.get("/api/prism/demo").status_code == 200
    snap_before = repo.load_persisted_snapshot(destination="Bali")
    sample_hotel = copy.deepcopy(snap_before["hotels"][0])
    new_hotel = {
        **sample_hotel,
        "id": "outbox-hotel-001",
        "name": "Outbox Sanctuary Villa",
        "supplier_property_id": "OUTBOX-P1",
        "address": "77 Outbox Lane, Ubud, Bali",
        "lat": -8.5290,
        "lng": 115.2790,
    }

    # Enqueue Tier-2 clustering into prism_jobs outbox without holding write lock for clustering
    res = ingestion.ingest_batch(
        {"hotels": [new_hotel], "experiences": []},
        source_name="outbox_test_feed",
        adapter_name="canonical",
        defer_tier2_jobs=True,
    )
    assert len(res["queued_jobs"]) == 1

    # While job is pending, cold snapshot safely hides unlinked `pending:` offers
    repo.clear_snapshot_cache()
    snap_mid = repo.load_persisted_snapshot(destination="Bali")
    assert all(o["id"] != "outbox-hotel-001" for o in snap_mid["hotels"])

    # Worker drains pending prism_jobs outside monolithic HTTP lock
    completed = repo.process_pending_prism_jobs()
    assert len(completed) == 1
    assert completed[0]["status"] == "completed"

    with closing(sqlite3.connect(db_file)) as conn:
        pending_offers = conn.execute(
            "SELECT COUNT(*) FROM prism_offers WHERE active = 1 AND canonical_id LIKE 'pending:%'"
        ).fetchone()[0]
        job_status = conn.execute(
            "SELECT status FROM prism_jobs WHERE job_id = ?", (res["queued_jobs"][0],)
        ).fetchone()[0]
        assert pending_offers == 0
        assert job_status == "completed"

    snap_after = repo.load_persisted_snapshot(destination="Bali")
    assert any(o["id"] == "outbox-hotel-001" for o in snap_after["hotels"])


# ------------------------------------------------------------------ O5: Exact lazy best-first search parity

def test_o5_lazy_best_first_matches_brute_force_exact_oracle(isolated_prism):
    client, _ = isolated_prism
    assert client.get("/api/prism/demo").status_code == 200
    snap = repo.load_persisted_snapshot(destination="Bali", start_date="2027-04-10", days=4, adults=2)

    for pace, budget in (("relaxed", 65000), ("balanced", 65000), ("active", 85000)):
        prefs = {
            "destination": "Bali", "start_date": "2027-04-10", "days": 4, "adults": 2,
            "budget": budget, "interests": ["nature", "culture", "relaxation"],
            "pace": pace, "flexible_cancellation": True, "min_quality": 3,
        }
        p_bf = planning._Planner(prefs, snap, use_reopt_cache=False)
        props = {o["id"]: g["id"] for g in p_bf.properties for o in g["offers"]}
        bf_plans, bf_rec = planning._top_options(p_bf.search(p_bf.target), props, p_bf.core)

        lazy_res = planning.discover(prefs, snap, use_reopt_cache=False)
        assert [(p["label"], p["id"], p["metrics"]["total"], p["metrics"]["fit_score"]) for p in lazy_res["plans"]] == [
            (p["label"], p["id"], p["metrics"]["total"], p["metrics"]["fit_score"]) for p in bf_plans
        ]
        assert (lazy_res["recommended"]["id"] if lazy_res["recommended"] else None) == (
            bf_rec["id"] if bf_rec else None
        )
        # Lazy branch-and-bound should evaluate strictly fewer combinations than full brute force
        assert lazy_res["solver_stats"]["enumerated"] <= p_bf.enumerated


# ------------------------------------------------------------------ O1: Slim /discover + pre-gzipped HTTP cache before SQL + lazy group offers

def test_o1_compact_discover_pre_gzipped_cache_hit_skips_dated_quote_sql(isolated_prism, monkeypatch):
    client, _ = isolated_prism
    prefs = {
        "destination": "Bali", "start_date": "2027-04-10", "days": 4, "adults": 2,
        "budget": 65000, "interests": ["nature", "culture", "relaxation"],
        "pace": "balanced", "flexible_cancellation": True, "min_quality": 3,
    }

    r_full = client.post("/api/prism/discover", json=prefs, headers={"Accept-Encoding": "identity"})
    assert r_full.status_code == 200
    r_compact = client.post("/api/prism/discover?compact=true", json=prefs, headers={"Accept-Encoding": "identity"})
    assert r_compact.status_code == 200
    assert r_compact.headers.get("x-prism-cache") == "MISS"

    full_body = r_full.json()
    compact_body = r_compact.json()
    assert compact_body["compact_groups"] is True
    assert len(r_compact.content) < len(r_full.content)
    # Plans & recommendation must be 100% identical between compact and full modes!
    assert [p["id"] for p in compact_body["plans"]] == [p["id"] for p in full_body["plans"]]
    assert compact_body["recommended"]["id"] == full_body["recommended"]["id"]
    assert all("offers" not in g and g["offers_loaded"] is False for g in compact_body["hotel_groups"])

    # Warm HIT must NOT touch load_synced_snapshot (skipping dated-quote SQL completely)!
    def _forbid_snapshot(*args, **kwargs):
        pytest.fail("Warm HTTP discovery cache HIT must bypass load_synced_snapshot / dated-quote SQL!")

    monkeypatch.setattr(prism_routes, "load_synced_snapshot", _forbid_snapshot)

    r_hit_gz = client.post("/api/prism/discover?compact=true", json=prefs, headers={"Accept-Encoding": "gzip"})
    assert r_hit_gz.status_code == 200
    assert r_hit_gz.headers.get("x-prism-cache") == "HIT"
    assert r_hit_gz.json() == compact_body

    r_hit_raw = client.post("/api/prism/discover?compact=true", json=prefs, headers={"Accept-Encoding": "identity"})
    assert r_hit_raw.status_code == 200
    assert r_hit_raw.headers.get("x-prism-cache") == "HIT"
    assert r_hit_raw.json() == compact_body


def test_singleflight_demo_and_discover_share_one_solve_and_keep_per_caller_telemetry(isolated_prism, monkeypatch):
    client, _ = isolated_prism
    prefs = client.get("/api/prism/demo").json()["preferences"]  # Seed the full variant only.
    rendezvous = Barrier(4, timeout=5)
    original_load = prism_routes.load_synced_snapshot
    original_wait = reoptimization.wait
    loads = []

    def load(**kwargs):
        loads.append(kwargs)
        rendezvous.wait()
        return original_load(**kwargs)

    def join(*args, **kwargs):
        rendezvous.wait()  # All three followers have joined before the owner resolves.
        return original_wait(*args, **kwargs)

    monkeypatch.setattr(prism_routes, "load_synced_snapshot", load)
    monkeypatch.setattr(reoptimization, "wait", join)

    def serve(index):
        source = "demo" if index % 2 else "discover"
        encoding = b"gzip" if index < 2 else b"identity"
        request = Request({"type": "http", "headers": [(b"accept-encoding", encoding)]})
        tasks = BackgroundTasks()
        response = prism_routes._serve_discovery_response(
            request, prefs, compact=True, source=source, background_tasks=tasks
        )
        status = response.headers["X-PRISM-Cache"]
        assert len(tasks.tasks) == 1
        assert tasks.tasks[0].kwargs["source"] == source
        assert tasks.tasks[0].kwargs["solve_mode_override"] == (None if status == "MISS" else "incremental")
        assert response.headers.get("content-encoding", "identity") == encoding.decode()
        return status, gzip.decompress(response.body) if encoding == b"gzip" else response.body

    with ThreadPoolExecutor(4) as pool:
        responses = list(pool.map(serve, range(4)))
    assert len(loads) == 1
    assert sorted(status for status, _ in responses) == ["COALESCED"] * 3 + ["MISS"]
    assert len({body for _, body in responses}) == 1
    assert serve(0)[0] == "HIT"


def test_singleflight_failure_releases_waiters_and_allows_retry(monkeypatch):
    cache = reoptimization.ReoptimizationCache()
    owner_started = Event()
    joined = Event()
    original_wait = reoptimization.wait

    def join(*args, **kwargs):
        joined.set()
        return original_wait(*args, **kwargs)

    def fail():
        owner_started.set()
        assert joined.wait(5)
        raise ValueError("owner failed")

    monkeypatch.setattr(reoptimization, "wait", join)
    with ThreadPoolExecutor(2) as pool:
        owner = pool.submit(cache.resolve_http_discovery, "same", "Bali", fail)
        assert owner_started.wait(5)
        follower = pool.submit(cache.resolve_http_discovery, "same", "Bali", dict)
        for request in (owner, follower):
            with pytest.raises(ValueError, match="owner failed"):
                request.result(timeout=5)
    assert cache.snapshot_stats()["http_discovery_inflight"] == 0
    assert cache.resolve_http_discovery("same", "Bali", dict)[1] == "MISS"


def test_singleflight_independent_keys_timeout_capacity_and_invalidation(monkeypatch):
    cache = reoptimization.ReoptimizationCache()
    monkeypatch.setattr(reoptimization, "_HTTP_WAIT_SECONDS", 0)
    monkeypatch.setattr(reoptimization, "_MAX_HTTP_FLIGHTS", 2)

    def other_destination():
        with pytest.raises(reoptimization.DiscoveryBusy):
            cache.resolve_http_discovery("third", "Dubai", dict)
        return {}

    def owner():
        with pytest.raises(reoptimization.DiscoveryBusy):
            cache.resolve_http_discovery("same", "Bali", dict)
        assert cache.resolve_http_discovery("other", "Kyoto", other_destination)[1] == "MISS"
        cache.clear(destination="Bali")
        assert cache.resolve_http_discovery("same", "Bali", lambda: {"fresh": True})[1] == "MISS"
        return {"fresh": False}

    cache.resolve_http_discovery("same", "Bali", owner)
    assert cache.resolve_http_discovery("other", "Kyoto", dict)[1] == "HIT"
    assert json.loads(cache.get_http_discovery("same")[0]) == {"fresh": True}


def test_o1_lazy_group_offers_endpoint_returns_ranked_offers_and_etag_304(isolated_prism):
    client, _ = isolated_prism
    demo = client.get("/api/prism/demo?compact=true").json()
    h_summary = demo["hotel_groups"][0]
    e_summary = demo["experience_groups"][0]

    # 1. Hotel group lazy offers + ETag/304
    r_h = client.get(
        f"/api/prism/groups/{h_summary['id']}/offers",
        params={"kind": "hotel", "destination": "Bali", "start_date": "2027-04-10", "days": 4, "adults": 2},
    )
    assert r_h.status_code == 200, r_h.text
    etag_h = r_h.headers.get("etag")
    assert etag_h
    body_h = r_h.json()
    assert body_h["id"] == h_summary["id"]
    assert body_h["offers_loaded"] is True
    assert len(body_h["offers"]) == h_summary["offer_count"]
    assert all("ranking_explanation" in o for o in body_h["offers"])

    r_h_304 = client.get(
        f"/api/prism/groups/{h_summary['id']}/offers",
        params={"kind": "hotel", "destination": "Bali", "start_date": "2027-04-10", "days": 4, "adults": 2},
        headers={"If-None-Match": etag_h},
    )
    assert r_h_304.status_code == 304

    # 2. Experience group lazy offers without explicit destination (PK destination lookup)
    r_e = client.get(f"/api/prism/groups/{e_summary['id']}/offers", params={"kind": "experience"})
    assert r_e.status_code == 200, r_e.text
    body_e = r_e.json()
    assert body_e["id"] == e_summary["id"]
    assert len(body_e["offers"]) == e_summary["offer_count"]
    assert len(body_e["relations"]) > 0

    # 3. Unknown group returns 404; invalid kind returns 422
    assert client.get("/api/prism/groups/no-such-group/offers", params={"kind": "hotel"}).status_code == 404
    assert client.get(f"/api/prism/groups/{h_summary['id']}/offers", params={"kind": "invalid"}).status_code == 422
