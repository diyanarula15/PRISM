"""Comprehensive tests for Feature #01 (Supplier Ingestion & Normalization) and
Feature #10 (Inventory Persistence & Catalogue Integrity)."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.prism import inventory, matching
from app.repositories import prism_catalogue as repo
from app.services import prism_ingestion as ingestion

_OP_READ = {"X-PRISM-Operator-Role": "inventory_operator", "X-PRISM-Operator-Actor": "test-operator"}

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def isolated_client(tmp_path, monkeypatch):
    db_file = tmp_path / "prism_test.db"
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(db_file))
    repo.clear_snapshot_cache()
    with TestClient(
        app,
        raise_server_exceptions=False,
        headers={"X-PRISM-Operator-Role": "inventory_operator", "X-PRISM-Operator-Actor": "test-op"},
    ) as client:
        yield client, db_file
    repo.clear_snapshot_cache()


def _sample_hotel(offer_id: str = "ingest-ubud-direct-1", **overrides) -> dict:
    base = {
        "id": offer_id,
        "supplier": "Zenith Sample",
        "supplier_property_id": "ZN-TEAK-01",
        "name": "Ubud Teak Boutique Hotel",
        "aliases": ["Teak Boutique Ubud"],
        "address": "Jl. Raya Pengosekan 24, Ubud, Bali",
        "lat": -8.52212,
        "lng": 115.26205,
        "quality": 4.2,
        "amenities": ["Free WiFi", "Swimming Pool", "Garden"],
        "room": {
            "name": "Deluxe Garden King",
            "category": "Deluxe Garden",
            "occupancy": 2,
            "bed": "1 king bed",
            "size_sqm": 32,
            "amenities": ["Garden view"],
        },
        "base_price": 3700,
        "taxes": 555,
        "mandatory_fees": 0,
        "currency": "INR",
        "meal": None,
        "cancellation": "Free cancellation until 48 hours before arrival",
        "refundable": True,
        "payment": "Pay at property",
        "available": True,
        "verified_at": "2026-11-15T10:00:00Z",
        "reliability": 0.96,
    }
    base.update(overrides)
    return base


# ------------------------------------------------------------------ AC-01.01: Idempotent re-ingestion

def test_ac01_01_reingesting_identical_payload_creates_no_duplicates(isolated_client):
    client, db_file = isolated_client
    payload = {
        "source_name": "zenith_feed",
        "adapter": "canonical",
        "hotels": [_sample_hotel("zenith-idempotent-1")],
    }
    first = client.post("/api/prism/ingest", json=payload)
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["counts"]["inserted"] == 1
    assert first_body["counts"]["updated"] == 0
    assert first_body["counts"]["unchanged"] == 0
    rev_after_first = first_body["catalogue_revision"]

    second = client.post("/api/prism/ingest", json=payload)
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["counts"]["inserted"] == 0
    assert second_body["counts"]["updated"] == 0
    assert second_body["counts"]["unchanged"] == 1
    assert second_body["catalogue_revision"] == rev_after_first

    with closing(sqlite3.connect(db_file)) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM prism_offers WHERE offer_id = 'zenith-idempotent-1'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM prism_offer_versions WHERE offer_id = 'zenith-idempotent-1'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM prism_raw_records WHERE external_id = 'zenith-idempotent-1'"
        ).fetchone()[0] == 1


# ------------------------------------------------------------------ AC-01.02: Quote version history & O(1) Tier 1 path

def test_ac01_02_price_update_creates_traceable_version_without_losing_identity(isolated_client, monkeypatch):
    client, _ = isolated_client
    offer_id = "teak-ubud-direct-flex"
    before = client.get(f"/api/prism/offers/{offer_id}/versions", headers=_OP_READ)
    assert before.status_code == 200, before.text
    before_body = before.json()
    original_canonical = before_body["canonical_id"]
    original_room_group = before_body["room_group_id"]
    assert before_body["current_version"] == 1
    assert before_body["versions"][0]["total_price"] == 4140

    # Tier 1 fast path: price-only update must NOT trigger property re-clustering.
    def fail_if_reclustered(*args, **kwargs):
        pytest.fail("Commercial-only update should skip canonical property re-clustering")

    monkeypatch.setattr(repo, "_recluster_hotels", fail_if_reclustered)

    raw_fixture = json.loads(inventory._INVENTORY_PATH.read_text(encoding="utf-8"))
    updated_offer = dict(next(h for h in raw_fixture["hotels"] if h["id"] == offer_id))
    updated_offer["base_price"] = 3900
    updated_offer["taxes"] = 585
    updated_offer["mandatory_fees"] = 0

    res = client.post("/api/prism/ingest", json={
        "source_name": "hotel_direct_price_refresh",
        "adapter": "canonical",
        "hotels": [updated_offer],
    })
    assert res.status_code == 200, res.text
    assert res.json()["counts"]["updated"] == 1
    assert res.json()["counts"]["inserted"] == 0

    after = client.get(f"/api/prism/offers/{offer_id}/versions", headers=_OP_READ).json()
    assert after["canonical_id"] == original_canonical
    assert after["room_group_id"] == original_room_group
    assert after["current_version"] == 2
    assert [v["total_price"] for v in after["versions"]] == [4140, 4485]
    assert "price_changed: 4140 -> 4485" in after["versions"][1]["change_summary"]
    assert len(after["raw_records"]) == 2


# ------------------------------------------------------------------ AC-01.03: Strict quarantine & unknown != false/0

def test_ac01_03_malformed_records_quarantine_individually_and_unknown_stays_none(isolated_client):
    client, _ = isolated_client
    valid_unknown_meal = _sample_hotel("strict-valid-unknown-meal", meal=None, cancellation=None)
    tax_inclusive_offer = _sample_hotel(
        "strict-tax-inclusive",
        base_price=4000,
        taxes=600,
        mandatory_fees=200,
        tax_inclusive=True,
    )
    bad_currency = _sample_hotel("bad-currency", currency="$$$")
    neg_price = _sample_hotel("bad-negative-price", base_price=-100)
    bad_price_type = _sample_hotel("bad-price-type", taxes=True)
    bad_dates = _sample_hotel("bad-dates", valid_from="2027-05-10", valid_until="2027-05-01")
    bad_geo = _sample_hotel("bad-geo", lat=95.0, lng=115.2)
    missing_identity = {"name": "Nameless Record"}
    conflict_a = _sample_hotel("conflict-id", base_price=3000)
    conflict_b = _sample_hotel("conflict-id", base_price=3500)

    res = client.post("/api/prism/ingest", json={
        "source_name": "mixed_quality_feed",
        "adapter": "canonical",
        "policy": "strict",
        "hotels": [
            valid_unknown_meal,
            tax_inclusive_offer,
            bad_currency,
            neg_price,
            bad_price_type,
            bad_dates,
            bad_geo,
            missing_identity,
            conflict_a,
            conflict_b,
        ],
    })
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["counts"]["inserted"] == 2
    assert report["counts"]["quarantined"] == 8  # 6 malformed + 2 conflicting records
    assert report["counts"]["conflicts"] == 1
    for code in (
        "MALFORMED_CURRENCY",
        "NEGATIVE_PRICE",
        "INVALID_PRICE_TYPE",
        "INVALID_DATE_RANGE",
        "INVALID_COORDINATES",
        "MISSING_IDENTITY",
        "CONFLICTING_DUPLICATE_ID",
    ):
        assert report["reason_counts"].get(code, 0) >= 1, f"Missing expected reason code {code}"

    # Verify unknown meal stayed None (not False or 0) and tax_inclusive did not double count taxes.
    snapshot = repo.load_persisted_snapshot()
    by_id = {h["id"]: h for h in snapshot["hotels"]}
    assert "strict-valid-unknown-meal" in by_id
    assert by_id["strict-valid-unknown-meal"]["meal"] is None
    assert by_id["strict-valid-unknown-meal"]["cancellation"] is None
    assert by_id["strict-tax-inclusive"]["total_price"] == 4200  # 4000 + 200, taxes not double counted
    for rejected in ("bad-currency", "bad-negative-price", "bad-price-type", "bad-dates", "bad-geo", "conflict-id"):
        assert rejected not in by_id

    # Quarantine rows are queryable via the ingestion-runs endpoint.
    runs = client.get("/api/prism/catalogue/ingestion-runs", params={"run_id": report["run_id"]})
    assert runs.status_code == 200
    assert len(runs.json()["quarantine"]) == 8


# ------------------------------------------------------------------ Heterogeneous supplier adapter & incremental match

def test_heterogeneous_adapter_normalizes_and_clusters_into_existing_property(isolated_client):
    client, _ = isolated_client
    raw_vendor_hotel = {
        "offer_id": "vendor-x-ubud-twin",
        "provider": "VendorX Wholesale",
        "property_id": "VX-991",
        "property_name": "Teak Boutique Ubud",
        "alt_names": ["Ubud Teak Boutique Hotel"],
        "street_address": "Jl. Raya Pengosekan 24, Ubud, Bali",
        "coords": {"latitude": -8.52211, "longitude": 115.26209},
        "quality": 4.2,
        "amenities": ["Free Wi-Fi", "Swimming Pool"],
        "room_type": {
            "room_name": "Deluxe Garden Twin",
            "room_category": "Deluxe Garden",
            "bed_config": "2 singles",
            "max_occupancy": 2,
            "area_sqm": 32,
        },
        "pricing": {
            "room_rate": 3800,
            "vat": 570,
            "resort_fee": 150,
            "service_fee": 50,
            "currency": "INR",
            "fee_basis": "per_room_night",
        },
        "meal_plan": None,
        "cancellation_policy": "Free cancellation until 24h prior",
        "free_cancellation": True,
        "payment_terms": "Prepay",
        "available": True,
        "reliability": 0.94,
    }

    res = client.post("/api/prism/ingest", json={
        "source_name": "vendor_x_feed",
        "adapter": "heterogeneous",
        "hotels": [raw_vendor_hotel],
    })
    assert res.status_code == 200, res.text
    assert res.json()["counts"]["inserted"] == 1

    history = client.get("/api/prism/offers/vendor-x-ubud-twin/versions", headers=_OP_READ).json()
    # Must match into the existing Ubud Teak Boutique Hotel canonical property and twin room group!
    assert history["canonical_id"] == "hotel-teak-ubud-direct-flex"
    assert history["room_group_id"] == "room-teak-ubud-maple-twin"
    assert history["versions"][0]["total_price"] == 4570  # 3800 + 570 + (150 + 50)
    assert history["normalized_index"]["normalized_bed"] == "two twin"
    assert "wi-fi" in history["normalized_index"]["normalized_amenities"]
    assert "pool" in history["normalized_index"]["normalized_amenities"]
    # Verbatim raw supplier payload is preserved without losing vendor keys.
    assert history["raw_records"][0]["raw"]["property_name"] == "Teak Boutique Ubud"
    assert history["raw_records"][0]["raw"]["pricing"]["resort_fee"] == 150

    # Incremental persistence clustering must agree with full matching on the active snapshot.
    snap = repo.load_persisted_snapshot()
    full_groups = matching.hotel_groups({"hotels": snap["hotels"]})
    assert [
        (g["id"], [o["id"] for o in g["offers"]]) for g in snap["hotel_groups"]
    ] == [
        (g["id"], [o["id"] for o in g["offers"]]) for g in full_groups
    ]


# ------------------------------------------------------------------ AC-10.01: Restart durability & DB constraints

def test_ac10_01_restart_durability_and_sqlite_constraints(tmp_path, monkeypatch):
    database = tmp_path / "restart.db"
    env = {**os.environ, "HOLIDAY_DB_PATH": str(database), "PYTHONPATH": str(ROOT / "backend")}

    def run_proc(code: str, stdin_data: str | None = None) -> str:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            input=stdin_data,
            text=True,
            capture_output=True,
            cwd=ROOT,
            env=env,
            timeout=60,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        return proc.stdout

    saved_json = run_proc('''
import json
from fastapi.testclient import TestClient
from app.main import app

with TestClient(app, headers={"X-PRISM-Operator-Role": "inventory_operator"}) as client:
    demo = client.get("/api/prism/demo").json()
    rec = demo["recommended"]
    saved = client.post("/api/prism/itineraries", json={
        "name": "Restart Bali Plan",
        "preferences": demo["preferences"],
        "selection": rec["selection"],
        "is_demo": False,
    })
    assert saved.status_code == 201, saved.text
    ingested = client.post("/api/prism/ingest", json={
        "source_name": "restart_feed",
        "hotels": [{
            "id": "restart-offer-1",
            "supplier": "Zenith Sample",
            "supplier_property_id": "ZN-R1",
            "name": "Canggu Bamboo Retreat",
            "address": "Jalan Pantai Batu Bolong No. 12, Canggu, Bali",
            "lat": -8.6591,
            "lng": 115.1301,
            "quality": 4.5,
            "room": {"name": "Bamboo Villa", "category": "Villa", "occupancy": 2, "bed": "1 king bed", "size_sqm": 45},
            "base_price": 4500, "taxes": 450, "mandatory_fees": 0, "currency": "INR",
            "available": True, "refundable": True, "reliability": 0.95,
        }],
    })
    assert ingested.status_code == 200 and ingested.json()["counts"]["inserted"] == 1
    status = client.get("/api/prism/catalogue/status").json()
    print(json.dumps({"itinerary": saved.json(), "status": status}))
''')

    run_proc('''
import json, sys
from fastapi.testclient import TestClient
from app.main import app


payload = json.load(sys.stdin)
itin = payload["itinerary"]
with TestClient(app, headers={"X-PRISM-Operator-Role": "inventory_operator"}) as client:
    reloaded = client.get(f"/api/prism/itineraries/{itin['itinerary_id']}")
    assert reloaded.status_code == 200, reloaded.text
    assert reloaded.json()["total_inr"] == itin["total_inr"]
    assert reloaded.json()["revision"] == 1
    versions = client.get("/api/prism/offers/restart-offer-1/versions")
    assert versions.status_code == 200
    assert versions.json()["versions"][0]["total_price"] == 4950
    status = client.get("/api/prism/catalogue/status").json()
    assert status["counts"]["active_hotel_offers"] == payload["status"]["counts"]["active_hotel_offers"]
''', saved_json)

    # Verify DB integrity & foreign keys directly on SQLite.
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(database))
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        # Invalid FK into prism_room_groups must be rejected.
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            conn.execute(
                "INSERT INTO prism_room_groups (room_group_id, canonical_property_id, version, created_at, updated_at) "
                "VALUES ('bad-rg', 'nonexistent-prop', 1, 'now', 'now')"
            )
        # Negative price must be rejected by CHECK constraint.
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            conn.execute(
                "INSERT INTO prism_offers (offer_id, kind, supplier, supplier_entity_id, canonical_id, "
                "current_version, payload_hash, identity_hash, commercial_hash, normalized_json, "
                "normalized_index_json, total_price, data_mode, source_run_id, active, created_at, updated_at) "
                "VALUES ('bad-neg', 'hotel', 'S', 'E', 'C', 1, 'h', 'i', 'c', '{}', '{}', -10, 'sample_feed', 'missing', 1, 'now', 'now')"
            )


# ------------------------------------------------------------------ AC-10.02: Rollback & historical snapshot preservation

def test_ac10_02_failed_ingestion_rolls_back_atomically(isolated_client, monkeypatch):
    client, db_file = isolated_client
    before_status = client.get("/api/prism/catalogue/status").json()

    def boom(*args, **kwargs):
        raise RuntimeError("Simulated crash mid-transaction")

    monkeypatch.setattr(repo, "_recluster_hotels", boom)

    with pytest.raises(RuntimeError, match="Simulated crash"):
        ingestion.ingest_batch(
            {"hotels": [_sample_hotel("rollback-offer-1")], "experiences": []},
            source_name="failing_feed",
        )

    after_status = client.get("/api/prism/catalogue/status").json()
    assert after_status["counts"] == before_status["counts"]
    assert after_status["catalogue_revision"] == before_status["catalogue_revision"]
    with closing(sqlite3.connect(db_file)) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM prism_offers WHERE offer_id = 'rollback-offer-1'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM prism_ingestion_runs WHERE source_name = 'failing_feed'"
        ).fetchone()[0] == 0


def test_ac10_02_historical_itinerary_keeps_quoted_price_and_optimistic_revisions(isolated_client):
    client, _ = isolated_client
    demo = client.get("/api/prism/demo").json()
    rec = demo["recommended"]
    saved = client.post("/api/prism/itineraries", json={
        "name": "Historical Quote Test",
        "preferences": demo["preferences"],
        "selection": rec["selection"],
        "is_demo": False,
    }).json()
    original_total = saved["total_inr"]
    hotel_id = rec["selection"]["hotel_offer_id"]

    # Update that hotel's supplier price by +1000 INR/night.
    raw_fixture = json.loads(inventory._INVENTORY_PATH.read_text(encoding="utf-8"))
    hotel_offer = dict(next(h for h in raw_fixture["hotels"] if h["id"] == hotel_id))
    old_unit = hotel_offer["total_price"]
    hotel_offer["base_price"] += 1000
    res = client.post("/api/prism/ingest", json={"source_name": "price_hike", "hotels": [hotel_offer]})
    assert res.status_code == 200 and res.json()["counts"]["updated"] == 1

    # Re-reading the saved itinerary must preserve its historical quoted total and flag staleness.
    fetched = client.get(f"/api/prism/itineraries/{saved['itinerary_id']}").json()
    assert fetched["total_inr"] == original_total
    assert fetched["plan"]["metrics"]["total"] == original_total
    assert len(fetched["stale_offers"]) == 1
    assert fetched["stale_offers"][0]["offer_id"] == hotel_id
    assert fetched["stale_offers"][0]["quoted_unit_price"] == old_unit
    assert fetched["stale_offers"][0]["current_unit_price"] == old_unit + 1000

    # Optimistic revision update succeeds on rev 1 -> rev 2, and rejects stale rev 1 with 409.
    updated = client.patch(f"/api/prism/itineraries/{saved['itinerary_id']}", json={
        "expected_revision": 1,
        "selection": rec["selection"],
        "change_reason": "accept_updated_price",
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision"] == 2
    assert updated.json()["total_inr"] == original_total + 3000  # 3 nights * 1000
    assert updated.json()["stale_offers"] == []

    stale = client.patch(f"/api/prism/itineraries/{saved['itinerary_id']}", json={
        "expected_revision": 1,
        "selection": rec["selection"],
    })
    assert stale.status_code == 409
    assert stale.json()["current_revision"] == 2


# ------------------------------------------------------------------ AC-10.03: Isolated demo reset & guard

def test_ac10_03_demo_reset_isolates_fixture_state_and_protects_legacy_and_saved_data(isolated_client, monkeypatch):
    client, _ = isolated_client

    # 1. Create a legacy Build My Holiday package + saved-trip bookmark.
    legacy = client.post("/api/packages", json={
        "departure": "BLR", "country": "Japan", "start_date": "2027-04-10",
        "nights": 6, "adults": 2, "child_ages": [6], "budget": 350000,
    })
    assert legacy.status_code == 201, legacy.text
    legacy_id = legacy.json()["package"]["id"]
    assert client.post(f"/api/packages/{legacy_id}/save", json={"name": "Legacy Japan"}).status_code == 201

    # 2. Save both a non-demo PRISM itinerary and a demo PRISM itinerary, plus an extra feed offer.
    demo = client.get("/api/prism/demo").json()
    sel = demo["recommended"]["selection"]
    keep_itin = client.post("/api/prism/itineraries", json={
        "name": "User Saved Bali", "preferences": demo["preferences"], "selection": sel, "is_demo": False,
    }).json()
    demo_itin = client.post("/api/prism/itineraries", json={
        "name": "Scratch Demo Bali", "preferences": demo["preferences"], "selection": sel, "is_demo": True,
    }).json()
    assert client.post("/api/prism/ingest", json={
        "source_name": "temp_demo_feed", "hotels": [_sample_hotel("temp-demo-offer")],
    }).status_code == 200

    # 3. Reset must be refused outside demo environment.
    monkeypatch.setenv("PRISM_ALLOW_DEMO_RESET", "false")
    refused = client.post("/api/prism/demo/reset")
    assert refused.status_code == 403

    # 4. Allowed reset restores clean Bali baseline while preserving legacy + non-demo itineraries.
    monkeypatch.setenv("PRISM_ALLOW_DEMO_RESET", "true")
    reset = client.post("/api/prism/demo/reset")
    assert reset.status_code == 200, reset.text
    body = reset.json()
    assert body["reset"] is True
    assert body["demo_itineraries_removed"] == 1
    assert body["ingestion"]["canonical_counts"]["properties"] == 4
    assert body["ingestion"]["canonical_counts"]["active_offers"] == 21
    assert client.get("/api/prism/offers/temp-demo-offer/versions", headers=_OP_READ).status_code == 404

    # Demo itinerary removed; non-demo PRISM itinerary + legacy Wanderline data intact!
    assert client.get(f"/api/prism/itineraries/{demo_itin['itinerary_id']}").status_code == 404
    assert client.get(f"/api/prism/itineraries/{keep_itin['itinerary_id']}").status_code == 200
    assert client.get(f"/api/packages/{legacy_id}").status_code == 200
    assert len(client.get("/api/saved-trips").json()["trips"]) == 1


def test_operator_locked_link_survives_reingestion_and_experience_heterogeneous_adapter(isolated_client):
    client, db_file = isolated_client
    client.get("/api/prism/demo")

    # Lock an existing hotel offer link as operator-verified (future Feature #16 contract).
    with closing(sqlite3.connect(db_file)) as conn:
        conn.execute(
            "UPDATE prism_supplier_links SET match_status = 'operator_override', locked_by_operator = 1 "
            "WHERE offer_id = 'teak-ubud-direct-flex'"
        )
        conn.commit()

    # Ingest a new compatible hotel offer and a heterogeneous experience feed simultaneously.
    res = client.post("/api/prism/ingest", json={
        "source_name": "combined_vendor_feed",
        "adapter": "heterogeneous",
        "records": [
            {
                "type": "hotel",
                "offer_id": "locked-peer-hotel",
                "provider": "Peer Sample",
                "property_id": "PS-TEAK",
                "property_name": "Ubud Teak Boutique Hotel",
                "street_address": "Jl. Raya Pengosekan 24, Ubud, Bali",
                "coords": {"latitude": -8.52212, "longitude": 115.26203},
                "quality": 4.2,
                "room_type": {"room_name": "Deluxe Garden King", "room_category": "Deluxe Garden", "bed_config": "King", "max_occupancy": 2, "area_sqm": 32},
                "pricing": {"base": 3850, "tax": 575, "currency": "INR"},
                "available": True,
                "free_cancellation": True,
                "reliability": 0.95,
            },
            {
                "type": "experience",
                "offer_id": "vendor-monkey-forest-vip",
                "provider": "Peer Experiences",
                "product_id": "PE-MF-VIP",
                "title": "Sacred Monkey Forest Private Morning Entry",
                "core_attraction": "Sacred Monkey Forest Sanctuary",
                "included_attractions": ["Sacred Monkey Forest Sanctuary"],
                "coords": {"latitude": -8.51895, "longitude": 115.25878},
                "duration_minutes": 120,
                "start_minute": 540,
                "end_minute": 900,
                "inclusions": {"pickup": True, "guided": True, "entry": "VIP admission", "gear": ["Poncho"]},
                "interests": ["nature", "culture"],
                "quality": 4.6,
                "pricing": {"base": 1500, "tax": 225, "service_fee": 75, "currency": "INR"},
                "free_cancellation": True,
                "available": True,
                "reliability": 0.96,
            },
        ],
    })
    assert res.status_code == 200, res.text
    assert res.json()["counts"]["inserted"] == 2

    # Operator-locked link stayed intact AND peer joined the same canonical property!
    locked_history = client.get("/api/prism/offers/teak-ubud-direct-flex/versions", headers=_OP_READ).json()
    assert locked_history["link"]["locked_by_operator"] is True
    assert locked_history["link"]["match_status"] == "operator_override"
    peer_history = client.get("/api/prism/offers/locked-peer-hotel/versions", headers=_OP_READ).json()
    assert peer_history["canonical_id"] == locked_history["canonical_id"]

    # Experience grouped into Sacred Monkey Forest Sanctuary and computed exact total (1500+225+75=1800).
    exp_history = client.get("/api/prism/offers/vendor-monkey-forest-vip/versions", headers=_OP_READ).json()
    assert exp_history["canonical_id"] == "experience-monkey-forest-gate"
    assert exp_history["versions"][0]["total_price"] == 1800
    assert exp_history["normalized_index"]["guide"] is True
    assert exp_history["normalized_index"]["transfers"] is True

