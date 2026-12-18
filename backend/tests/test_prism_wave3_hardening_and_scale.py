"""Wave 3 (P2) regression & architecture verification tests: B4, B5, B6, O6, O7."""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app import db
from app.main import app
from app.prism import telemetry as prism_telemetry
from app.prism.generator.pipeline import run_seed_pipeline
from app.prism.reoptimization import REOPT_CACHE
from app.prism.validator import validate_database
from app.repositories import prism_catalogue as repo
from app.repositories import prism_intelligence as intel
from app.services import prism_connectivity as connectivity
from app.services import prism_ingestion as ingestion
from app.services import prism_knowledge_graph as kg_service
from app.services import prism_operator as operator


OPERATOR_HEADERS = {
    "X-PRISM-Operator-Role": "inventory_operator",
    "X-PRISM-Operator-Actor": "wave3-test-op",
}


def _seed_isolated_demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "wave3.db") -> Path:
    db_file = tmp_path / name
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    monkeypatch.setenv("PRISM_OPERATOR_MODE", "demo_local")
    monkeypatch.delenv("PRISM_OPERATOR_TOKEN", raising=False)
    monkeypatch.delenv("HOST", raising=False)
    monkeypatch.delenv("PRISM_HOST", raising=False)
    monkeypatch.delenv("UVICORN_HOST", raising=False)
    repo.clear_snapshot_cache()
    run_seed_pipeline(profile="demo", seed=42, verbose=False)
    repo.clear_snapshot_cache()
    return db_file


# ------------------------------------------------------------------ B4: Live telemetry & honest solve_mode

def test_b4_live_discover_and_what_if_persist_telemetry_with_honest_solve_mode(tmp_path, monkeypatch):
    _seed_isolated_demo(tmp_path, monkeypatch, "b4.db")
    client = TestClient(app)

    # 1. Cold GET /demo -> full solve + persisted search & optimization run
    r_demo = client.get("/api/prism/demo")
    assert r_demo.status_code == 200
    assert r_demo.headers.get("X-PRISM-Cache") == "MISS"
    baseline = r_demo.json()
    assert baseline["solver_stats"]["solve_mode"] == "full"

    # 2. Exact replay POST /discover -> HTTP HIT, identical deterministic response, DB records solve_mode='incremental'
    r_hit = client.post("/api/prism/discover", json=baseline["preferences"])
    assert r_hit.status_code == 200
    assert r_hit.headers.get("X-PRISM-Cache") == "HIT"
    assert r_hit.json() == baseline

    # 3. Slight budget change -> misses HTTP/discovery cache but reuses cross-request route/schedule caches -> incremental!
    shifted_prefs = {**baseline["preferences"], "budget": baseline["preferences"]["budget"] + 2500}
    r_shift = client.post("/api/prism/discover", json=shifted_prefs)
    assert r_shift.status_code == 200
    assert r_shift.headers.get("X-PRISM-Cache") == "MISS"
    assert r_shift.json()["solver_stats"]["solve_mode"] == "incremental"

    # 4. What-If simulation -> persists telemetry too
    r_wi = client.post(
        "/api/prism/what-if",
        json={
            "baseline_preferences": baseline["preferences"],
            "baseline_selection": baseline["recommended"]["selection"],
            "overrides": {"days": 5},
        },
    )
    assert r_wi.status_code == 200
    assert r_wi.json()["reoptimization"]["solve_mode"] == "fallback_full"

    with db.connect() as conn:
        srch_count = conn.execute("SELECT COUNT(*) FROM prism_search_requests").fetchone()[0]
        runs = conn.execute(
            "SELECT solve_mode, completion_status, input_fingerprint, runtime_ms FROM prism_optimization_runs ORDER BY rowid ASC"
        ).fetchall()

    assert srch_count >= 4
    modes = [r["solve_mode"] for r in runs]
    assert modes[:4] == ["full", "incremental", "incremental", "fallback_full"]
    assert all(r["input_fingerprint"] for r in runs)
    assert all(r["runtime_ms"] >= 0 for r in runs)


# ------------------------------------------------------------------ B5: Operator auth hardening

def test_b5_operator_auth_never_leaks_headers_and_fails_closed_off_loopback(tmp_path, monkeypatch):
    _seed_isolated_demo(tmp_path, monkeypatch, "b5.db")
    client = TestClient(app)

    # 1. Status documentation never leaks literal header names or role tokens
    status = operator.operator_auth_status()
    assert "X-PRISM-Operator-Role" not in status["documentation"]
    assert "inventory_operator" not in status["documentation"]

    # 2. Missing header -> 403 without leaking header or role string
    r_unauth = client.post("/api/prism/ingest", json={"source_name": "unauth", "hotels": [], "experiences": []})
    assert r_unauth.status_code == 403
    msg = r_unauth.json()["message"]
    assert "X-PRISM-Operator-Role" not in msg
    assert "inventory_operator" not in msg

    # 3. Non-loopback client_host fails closed to token mode even in demo_local
    with pytest.raises(operator.OperatorUnauthorized) as exc_info:
        operator.authorize_operator(role_header="inventory_operator", client_host="203.0.113.42")
    assert "X-PRISM-Operator-Token" not in str(exc_info.value)

    # 4. Non-loopback HOST=0.0.0.0 auto-switches to token mode
    monkeypatch.setenv("HOST", "0.0.0.0")
    st_non_local = operator.operator_auth_status()
    assert st_non_local["mode"] == "token"
    assert st_non_local["token_required"] is True
    assert st_non_local["non_loopback_fail_closed"] is True

    r_fail_closed = client.post(
        "/api/prism/ingest",
        headers=OPERATOR_HEADERS,
        json={"source_name": "remote", "hotels": [], "experiences": []},
    )
    assert r_fail_closed.status_code == 401

    # 5. Valid token succeeds under non-loopback HOST with constant-time compare
    monkeypatch.setenv("PRISM_OPERATOR_TOKEN", "wave3-super-secret-token")
    r_wrong = client.post(
        "/api/prism/ingest",
        headers={**OPERATOR_HEADERS, "X-PRISM-Operator-Token": "wrong-token"},
        json={"source_name": "remote", "hotels": [], "experiences": []},
    )
    assert r_wrong.status_code == 403

    r_ok = client.post(
        "/api/prism/ingest",
        headers={**OPERATOR_HEADERS, "X-PRISM-Operator-Token": "wave3-super-secret-token"},
        json={"source_name": "remote", "hotels": [], "experiences": []},
    )
    assert r_ok.status_code == 200


# ------------------------------------------------------------------ B6: Consent & feedback hygiene + Check #25

def test_b6_opted_out_profile_lifecycle_writes_zero_feedback_and_validator_check_25_passes(tmp_path, monkeypatch):
    db_file = _seed_isolated_demo(tmp_path, monkeypatch, "b6.db")
    client = TestClient(app)

    # Seeded demo DB itself passes all 25 checks including Check #25 (opted_out_profiles_have_no_feedback)
    val = validate_database(db_file)
    assert val["passed"], val
    check_names = {c["name"] for c in val["checks"]}
    assert "opted_out_profiles_have_no_feedback" in check_names
    assert val["total_checks"] >= 25

    # Create, update, and reset an opted-out profile -> 0 rows in prism_preference_feedback!
    r_create = client.post(
        "/api/prism/traveler-profiles",
        json={"profile_name": "Privacy First", "learning_consent": False, "retention_policy": "session_only"},
    )
    assert r_create.status_code == 201
    pid = r_create.json()["profile_id"]

    assert client.patch(f"/api/prism/traveler-profiles/{pid}", json={"walking_tolerance": 0.8}).status_code == 200
    assert client.post(f"/api/prism/traveler-profiles/{pid}/reset", json={}).status_code == 200

    with db.connect() as conn:
        fb_count = conn.execute(
            "SELECT COUNT(*) FROM prism_preference_feedback WHERE profile_id = ?", (pid,)
        ).fetchone()[0]
        audit_count = conn.execute(
            "SELECT COUNT(*) FROM prism_audit_log WHERE entity_type = 'traveler_profile' AND entity_id = ?", (pid,)
        ).fetchone()[0]
    assert fb_count == 0
    assert audit_count >= 3

    # Opt in -> record feedback -> opt out -> ALL feedback rows purged
    assert client.post(
        f"/api/prism/traveler-profiles/{pid}/consent",
        json={"learning_consent": True, "retention_policy": "profile_retained"},
    ).status_code == 200
    assert client.post(
        f"/api/prism/traveler-profiles/{pid}/feedback",
        json={"signal_type": "chosen_objective", "target_entity_type": "objective", "target_entity_id": "Balanced", "payload": {}},
    ).status_code == 200
    r_opt_out = client.post(
        f"/api/prism/traveler-profiles/{pid}/consent",
        json={"learning_consent": False, "retention_policy": "session_only", "purge_learned_on_opt_out": True},
    )
    assert r_opt_out.status_code == 200
    assert r_opt_out.json()["purged_signals"] == 1

    with db.connect() as conn:
        remaining = conn.execute(
            "SELECT COUNT(*) FROM prism_preference_feedback WHERE profile_id = ?", (pid,)
        ).fetchone()[0]
    assert remaining == 0
    assert validate_database(db_file)["passed"]


# ------------------------------------------------------------------ O6: Materialized KG + zero full table scans

def test_o6_materialized_kg_edges_and_paths_use_indexed_seeks_zero_scans(tmp_path, monkeypatch):
    _seed_isolated_demo(tmp_path, monkeypatch, "o6.db")

    # Ensure materialized table is populated and matches query_edges
    with db.connect() as conn:
        prop = conn.execute("SELECT canonical_id, destination_id FROM prism_canonical_properties LIMIT 1").fetchone()
    assert prop is not None
    cid = prop["canonical_id"]
    did = prop["destination_id"]

    res = kg_service.query_edges(entity_type="hotel", entity_id=cid, limit=50)
    assert res["count"] > 0
    assert "prism_kg_edges" in res["derived_from"]

    with db.connect() as conn:
        # 1. EXPLAIN QUERY PLAN for entity_id UNION ALL lookup -> pure index SEARCH, zero SCAN!
        eqp_edges = [
            r["detail"]
            for r in conn.execute(
                """EXPLAIN QUERY PLAN
                   SELECT source_entity_type, source_entity_id, relationship_type,
                          target_entity_type, target_entity_id, provenance, confidence
                   FROM (
                       SELECT source_entity_type, source_entity_id, relationship_type,
                              target_entity_type, target_entity_id, provenance, confidence
                       FROM prism_kg_edges WHERE source_entity_id = ? AND source_entity_type = 'hotel'
                       UNION ALL
                       SELECT source_entity_type, source_entity_id, relationship_type,
                              target_entity_type, target_entity_id, provenance, confidence
                       FROM prism_kg_edges WHERE target_entity_id = ? AND target_entity_type = 'hotel'
                   ) LIMIT 50""",
                (cid, cid),
            ).fetchall()
        ]
        assert any("idx_prism_kg_edges_src" in d for d in eqp_edges), eqp_edges
        assert any("idx_prism_kg_edges_dst" in d for d in eqp_edges), eqp_edges
        assert not any(d.startswith("SCAN ") for d in eqp_edges), eqp_edges

        # 2. EXPLAIN QUERY PLAN for destination_id property & experience queries -> indexed SEARCH, zero SCAN!
        eqp_hotels = [
            r["detail"]
            for r in conn.execute(
                """EXPLAIN QUERY PLAN
                   SELECT canonical_id, canonical_name, location_id, lat, lng, property_type, quality_rating, confidence
                   FROM prism_canonical_properties
                   WHERE active_status = 'active' AND destination_id = ?
                   ORDER BY COALESCE(quality_rating, 0) DESC, canonical_name ASC""",
                (did,),
            ).fetchall()
        ]
        assert any("idx_prism_props_dest_id" in d for d in eqp_hotels), eqp_hotels
        assert not any(d.startswith("SCAN ") for d in eqp_hotels), eqp_hotels

        eqp_exps = [
            r["detail"]
            for r in conn.execute(
                """EXPLAIN QUERY PLAN
                   SELECT experience_group_id, canonical_name, location_id, lat, lng, interest_tags_json, experience_category
                   FROM prism_experience_groups
                   WHERE active_status = 'active' AND destination_id = ?""",
                (did,),
            ).fetchall()
        ]
        assert any("idx_prism_exp_dest_id" in d for d in eqp_exps), eqp_exps
        assert not any(d.startswith("SCAN ") for d in eqp_exps), eqp_exps

    # 3. Path query succeeds end-to-end
    paths = kg_service.query_hotels_near_preferred_attractions(destination="Bali", interests=["culture"], max_minutes=60, min_attractions=1)
    assert paths["total_matches"] >= 1


# ------------------------------------------------------------------ O7: Per-destination revisions, hot quotes, cross-worker connectors & OTel spans

def test_o7_per_destination_revision_isolation_keeps_other_destinations_hot(tmp_path, monkeypatch):
    _seed_isolated_demo(tmp_path, monkeypatch, "o7_dest.db")
    client = TestClient(app)

    # Warm BOTH Bali and Bangkok snapshots + HTTP discovery cache
    bali_prefs = {"destination": "Bali", "start_date": "2027-04-10", "days": 3, "adults": 2, "budget": 42000}
    bkk_prefs = {"destination": "Bangkok", "start_date": "2027-04-10", "days": 3, "adults": 2, "budget": 45000}

    assert client.post("/api/prism/discover?compact=true", json=bali_prefs).headers["X-PRISM-Cache"] == "MISS"
    assert client.post("/api/prism/discover?compact=true", json=bkk_prefs).headers["X-PRISM-Cache"] == "MISS"
    assert client.post("/api/prism/discover?compact=true", json=bkk_prefs).headers["X-PRISM-Cache"] == "HIT"

    bali_rev_before = repo.destination_revision_token("Bali")
    bkk_rev_before = repo.destination_revision_token("Bangkok")

    # Mutate ONLY one Bali offer price via ingest_batch
    with db.connect() as conn:
        bali_offer_row = conn.execute(
            "SELECT normalized_json FROM prism_offers WHERE kind = 'hotel' AND active = 1 AND lower(destination) = 'bali' LIMIT 1"
        ).fetchone()
    assert bali_offer_row is not None
    updated_hotel = json.loads(bali_offer_row["normalized_json"])
    updated_hotel["base_price"] = int(updated_hotel["base_price"]) + 250
    updated_hotel["total_price"] = int(updated_hotel["total_price"]) + 250

    ingestion.ingest_batch(
        {"hotels": [updated_hotel], "experiences": []},
        source_name="wave3_bali_price_tick",
        adapter_name="canonical",
        data_mode="sample_feed",
        policy="strict",
    )

    bali_rev_after = repo.destination_revision_token("Bali")
    bkk_rev_after = repo.destination_revision_token("Bangkok")
    assert bali_rev_after != bali_rev_before
    assert bkk_rev_after == bkk_rev_before

    # Bangkok stays 100% HOT in HTTP discovery cache; Bali cleanly misses & recomputes!
    assert client.post("/api/prism/discover?compact=true", json=bkk_prefs).headers["X-PRISM-Cache"] == "HIT"
    assert client.post("/api/prism/discover?compact=true", json=bali_prefs).headers["X-PRISM-Cache"] == "MISS"


def test_o7_hot_current_quotes_eliminates_temp_btree_and_auto_syncs_new_versions(tmp_path, monkeypatch):
    _seed_isolated_demo(tmp_path, monkeypatch, "o7_quotes.db")

    with db.connect() as conn:
        rp = conn.execute("SELECT rate_plan_id FROM prism_hotel_rate_plans LIMIT 1").fetchone()["rate_plan_id"]
        # EXPLAIN QUERY PLAN on hot current quotes query has ZERO USE TEMP B-TREE!
        eqp = [
            r["detail"]
            for r in conn.execute(
                """EXPLAIN QUERY PLAN
                   SELECT rate_plan_id, stay_date, total_payable_amount
                   FROM prism_hotel_rate_quotes_current
                   WHERE rate_plan_id IN (SELECT value FROM json_each(?))
                     AND stay_date IN (SELECT value FROM json_each(?))""",
                (json.dumps([rp]), json.dumps(["2027-04-10", "2027-04-11"])),
            ).fetchall()
        ]
        assert not any("TEMP B-TREE" in d for d in eqp), eqp

        # Direct raw SQL v2 insert into prism_hotel_rate_quotes is auto-synced by O(1) MAX(id) check!
        row = conn.execute(
            "SELECT * FROM prism_hotel_rate_quotes WHERE rate_plan_id = ? AND stay_date = '2027-04-10' ORDER BY quote_version DESC LIMIT 1",
            (rp,),
        ).fetchone()
        new_base = (row["base_amount"] or 4000) + 1111
        new_tot = (row["total_payable_amount"] or 4500) + 1111

    with db.connect(immediate=True) as conn:
        conn.execute(
            """INSERT INTO prism_hotel_rate_quotes
               (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
                base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                currency, available_inventory, availability_status, restrictions_json,
                quoted_at, expires_at, source_type, quote_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                row["rate_plan_id"], row["stay_date"], row["checkout_date"], row["guest_occupancy"],
                row["pricing_unit"], new_base, row["mandatory_taxes"], row["mandatory_fees"],
                row["discount_amount"], new_tot, row["currency"], row["available_inventory"],
                row["availability_status"], row["restrictions_json"], row["quoted_at"],
                row["expires_at"], row["source_type"], row["quote_version"] + 1,
            ),
        )

    # Trigger _apply_dated_quotes -> delta-syncs v2 into prism_hotel_rate_quotes_current automatically!
    repo.load_persisted_snapshot(destination="Bali", start_date="2027-04-10", days=3, adults=2)
    with db.connect() as conn:
        cur_row = conn.execute(
            "SELECT total_payable_amount, quote_version FROM prism_hotel_rate_quotes_current WHERE rate_plan_id = ? AND stay_date = '2027-04-10'",
            (rp,),
        ).fetchone()
    assert cur_row["total_payable_amount"] == new_tot
    assert cur_row["quote_version"] == row["quote_version"] + 1


def test_o7_connector_circuit_breaker_persists_across_worker_restarts(tmp_path, monkeypatch):
    _seed_isolated_demo(tmp_path, monkeypatch, "o7_conn.db")

    # Trip circuit breaker (failure_threshold=2)
    r1 = connectivity.sync_connector("sandbox-hotel-partner", simulate_fault="timeout", actor="worker-1")
    r2 = connectivity.sync_connector("sandbox-hotel-partner", simulate_fault="timeout", actor="worker-1")
    assert r1["status"] == "outage_timeout"
    assert r2["circuit_state"] == "open"

    # Simulate brand-new uvicorn worker process with completely fresh in-memory _CONNECTORS dict!
    with connectivity._CONNECTOR_LOCK:
        connectivity._CONNECTORS.clear()
        connectivity._CONNECTORS.update(connectivity._build_default_connectors())

    # Worker 2 reads shared SQLite circuit state -> immediately sees circuit OPEN!
    listed = connectivity.list_connectors()
    sbx = next(c for c in listed["connectors"] if c["connector_id"] == "sandbox-hotel-partner")
    assert sbx["circuit_breaker"]["state"] == "open"

    blocked = connectivity.sync_connector("sandbox-hotel-partner", actor="worker-2")
    assert blocked["status"] == "circuit_open"

    # Reset clears shared SQLite state cleanly
    connectivity.reset_connector_controls("sandbox-hotel-partner", actor="worker-2")
    with connectivity._CONNECTOR_LOCK:
        connectivity._CONNECTORS.clear()
        connectivity._CONNECTORS.update(connectivity._build_default_connectors())
    listed_after = connectivity.list_connectors()
    sbx_after = next(c for c in listed_after["connectors"] if c["connector_id"] == "sandbox-hotel-partner")
    assert sbx_after["circuit_breaker"]["state"] == "closed"


def test_o7_opentelemetry_spans_recorded_across_hot_paths(tmp_path, monkeypatch):
    _seed_isolated_demo(tmp_path, monkeypatch, "o7_otel.db")

    recorded_spans: list[tuple[str, dict[str, Any]]] = []

    class _RecordingSpan:
        def __init__(self, name: str):
            self.name = name
            self.attrs: dict[str, Any] = {}

        def set_attribute(self, k: str, v: Any) -> None:
            self.attrs[k] = v

    class _RecordingTracer:
        @contextmanager
        def start_as_current_span(self, name: str):
            s = _RecordingSpan(name)
            try:
                yield s
            finally:
                recorded_spans.append((s.name, s.attrs))

    class _FakeTraceMod:
        def get_tracer(self, _name: str):
            return _RecordingTracer()

    monkeypatch.setattr(prism_telemetry, "_otel_trace", _FakeTraceMod())

    client = TestClient(app)
    r = client.post(
        "/api/prism/discover?compact=true",
        json={"destination": "Bali", "start_date": "2027-04-10", "days": 3, "adults": 2, "budget": 42000},
    )
    assert r.status_code == 200

    span_names = {name for name, _ in recorded_spans}
    expected = {
        "prism.http.discover",
        "prism.reopt.cache_get",
        "prism.snapshot.load",
        "prism.quotes.overlay",
        "prism.planner.search",
        "prism.planner.dp",
    }
    assert expected <= span_names, f"Missing spans: {expected - span_names}"
