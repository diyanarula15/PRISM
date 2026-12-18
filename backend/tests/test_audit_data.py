"""Database lifecycle, sample feed and PRISM HTTP regressions against disposable data."""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.prism import inventory


ROOT = Path(__file__).resolve().parents[2]
REAL_SAMPLE = inventory._INVENTORY_PATH


def test_create_apply_and_save_survive_independent_app_processes(tmp_path):
    database = tmp_path / "app.db"
    env = {**os.environ, "HOLIDAY_DB_PATH": str(database), "PYTHONPATH": str(ROOT / "backend")}

    def app_process(code, data=None):
        process = subprocess.run(
            [sys.executable, "-c", code], input=data, text=True, capture_output=True,
            cwd=ROOT, env=env, timeout=60, check=False,
        )
        assert process.returncode == 0, process.stderr
        return process.stdout

    saved = app_process('''
import json
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    created = client.post("/api/packages", json={
        "departure": "BLR", "country": "Japan", "start_date": "2027-04-10",
        "nights": 6, "adults": 2, "child_ages": [6], "budget": 350000,
    })
    assert created.status_code == 201, created.text
    original = created.json()["package"]
    package_id = original["id"]
    package_url = f"/api/packages/{package_id}"
    assert client.get(package_url).json()["package"] == original
    options = client.get(f"{package_url}/options", params={
        "kind": "hotel", "stay_id": original["city_plan"][0]["stay_id"],
    }).json()["alternatives"]
    option = next(o for o in options if o["valid"] and o["package_price_difference_inr"])
    command = {**option["command"], "base_version": original["version"]}
    preview = client.post(f"{package_url}/preview-change", json=command)
    assert preview.status_code == 200 and preview.json()["valid"], preview.text
    assert client.get(package_url).json()["package"] == original
    applied = client.post(f"{package_url}/apply-change", json={
        **command, "preview_token": preview.json()["preview_token"],
    })
    assert applied.status_code == 200, applied.text
    updated = applied.json()["package"]
    assert updated["version"] == 2 and updated["validation_mode"] == "EDITED"
    assert updated["total_inr"] == original["total_inr"] + option["package_price_difference_inr"]
    assert updated["city_plan"][0]["room_id"] == option["room_id"]
    bookmarked = client.post(f"{package_url}/save", json={"name": "Before rename"})
    assert bookmarked.status_code == 201, bookmarked.text
    renamed = client.patch(f"/api/saved-trips/{package_id}", json={"name": "Persistent trip"})
    assert renamed.status_code == 200, renamed.text
    print(json.dumps({"package": updated, "saved_trip": renamed.json()}))
''')
    app_process('''
import json
import sys
from fastapi.testclient import TestClient
from app.main import app
saved = json.load(sys.stdin)
package_id = saved["package"]["id"]
with TestClient(app) as client:
    assert client.get(f"/api/packages/{package_id}").json()["package"] == saved["package"]
    assert client.get("/api/saved-trips").json()["trips"] == [saved["saved_trip"]]
    exported = client.get(f"/api/packages/{package_id}/export")
    assert exported.status_code == 200 and exported.headers["X-Trip-Valid"] == "true"
    assert exported.json()["total_inr"] == saved["package"]["total_inr"]
''', saved)

    package = json.loads(saved)["package"]
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute(
            "SELECT total_inr, version, status FROM packages WHERE id = ?", (package["id"],),
        ).fetchone() == (package["total_inr"], 2, "PLANNED")
        assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone() == (0,)
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_database_constraints_and_failed_second_write_roll_back(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "constraints.db"))
    db.create_tables()
    with db.connect(immediate=True) as connection:
        connection.execute(
            "INSERT INTO packages (id, request_json, package_json, total_inr, status, created_at, updated_at)"
            " VALUES ('package-1', '{}', '{}', 1, 'PLANNED', 'now', 'now')"
        )
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        with db.connect(immediate=True) as connection:
            connection.execute("INSERT INTO saved_trips VALUES ('unknown', 'Test', 'now', 'now')")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        with db.connect(immediate=True) as connection:
            connection.execute("UPDATE packages SET version = 2 WHERE id = 'package-1'")
            connection.execute("INSERT INTO saved_trips VALUES ('package-1', 'Test', 'now', 'now')")
            connection.execute("INSERT INTO saved_trips VALUES ('package-1', 'Duplicate', 'now', 'now')")
    with db.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM saved_trips").fetchone()[0] == 0
        assert connection.execute("SELECT version FROM packages").fetchone()[0] == 1


def test_schema_initialization_is_atomic_on_ddl_failure(tmp_path, monkeypatch):
    database = tmp_path / "migration.db"
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(database))
    open_sqlite = sqlite3.connect

    def deny_trigger(*args, **kwargs):
        connection = open_sqlite(*args, **kwargs)
        connection.set_authorizer(lambda action, *_: (
            sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_CREATE_TRIGGER else sqlite3.SQLITE_OK
        ))
        return connection

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", deny_trigger)
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            db.create_tables()
    with closing(open_sqlite(database)) as connection:
        assert connection.execute("SELECT name FROM sqlite_master").fetchall() == []

    db.create_tables()
    db.create_tables()
    with db.connect() as connection:
        assert len(connection.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall()) == 4


@pytest.fixture
def sample(tmp_path, monkeypatch):
    path = tmp_path / "sample.json"
    raw = json.loads(REAL_SAMPLE.read_text(encoding="utf-8"))
    monkeypatch.setattr(inventory, "_INVENTORY_PATH", path)
    return raw, path


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "prism.db"))
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_normalized_sample_prices_identity_and_terms_remain_truthful(sample, client):
    raw, path = sample
    hotel, unsafe, foreign, room_missing, fee_offer = raw["hotels"][:5]
    hotel.pop("address", None)
    hotel["amenities"].append("Underwater reading room")
    hotel["provider_extension"] = {"missing_number": float("nan"), "usable": "retained"}
    unsafe["base_price"] = "1,200"
    foreign["currency"] = "USD"
    room_missing["room"] = "not a room object"
    fee_offer["total_price"] = 1
    raw["hotels"].append({"name": "No usable identity"})
    path.write_text(json.dumps(raw), encoding="utf-8")

    response = client.get("/api/prism/demo")
    assert response.status_code == 200, response.text
    offers = {offer["id"]: offer for group in response.json()["hotel_groups"] for offer in group["offers"]}
    assert len(offers) == len(raw["hotels"]) - 1
    imported = offers[hotel["id"]]
    assert imported.get("address") is None
    assert imported["amenities"][-1] == "Underwater reading room"
    assert imported["provider_extension"] == {"missing_number": None, "usable": "retained"}
    assert imported["supplier_property_id"] == hotel["supplier_property_id"]
    assert imported["cancellation"] == hotel["cancellation"] and imported["payment"] == hotel["payment"]
    assert offers[unsafe["id"]]["base_price"] is None and offers[unsafe["id"]]["total_price"] is None
    assert offers[foreign["id"]]["currency"] == "USD"
    assert all(offers[foreign["id"]][field] is None for field in (
        "base_price", "taxes", "mandatory_fees", "total_price",
    ))
    assert offers[room_missing["id"]]["room"] is None
    assert offers[fee_offer["id"]]["total_price"] == sum(
        fee_offer[field] for field in ("base_price", "taxes", "mandatory_fees")
    )


def test_repeat_ingestion_is_idempotent_and_conflicting_ids_are_excluded(sample, caplog):
    raw, path = sample
    original_id = raw["hotels"][0]["id"]
    conflicting_id = raw["hotels"][1]["id"]
    raw["hotels"] += [raw["hotels"][0], {**raw["hotels"][1], "cancellation": "A conflicting policy"}]
    raw["experiences"].append({**raw["experiences"][0], "id": raw["hotels"][2]["id"]})
    path.write_text(json.dumps(raw), encoding="utf-8")
    first = inventory.load_inventory()
    assert first == inventory.load_inventory()
    assert [offer["id"] for offer in first["hotels"]].count(original_id) == 1
    ids = [offer["id"] for kind in first for offer in first[kind]]
    assert conflicting_id not in ids and raw["hotels"][2]["id"] not in ids
    assert len(ids) == len(set(ids))
    assert "Skipping conflicting PRISM offer" in caplog.text


@pytest.mark.parametrize("body", [
    b'{', b'\xff', b'null', b'[]', b'{"start_date":"2027-02-29"}', b'{"start_date":"20270410"}',
    b'{"start_date":"2027-W14-6"}', b'{"start_date":"2101-01-01"}', b'{"adults":true}',
    b'{"budget":"65000"}', b'{"min_quality":NaN}', b'{"min_quality":1e999}', b'{"unused":"private-value"}',
])
def test_prism_invalid_payloads_use_message_contract(client, body):
    response = client.post("/api/prism/discover", content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 422, response.text
    assert set(response.json()) == {"message"} and response.json()["message"]
    assert "private-value" not in response.text


def test_prism_inventory_unavailable_and_empty_results(client, sample):
    _, path = sample
    response = client.get("/api/prism/demo")
    assert response.status_code == 503
    assert set(response.json()) == {"message"} and str(path) not in response.text
    path.write_text('{"hotels": [], "experiences": 1}', encoding="utf-8")
    response = client.post("/api/prism/discover", json={})
    assert response.status_code == 503
    path.write_text('{', encoding="utf-8")
    response = client.post("/api/prism/ripple", json={
        "preferences": {}, "selection": {"hotel_offer_id": "hotel", "experience_offer_ids": ["activity"]},
        "change_kind": "hotel", "offer_id": "new-hotel",
    })
    assert response.status_code == 503
    path.write_text('{"hotels": [], "experiences": []}', encoding="utf-8")
    response = client.get("/api/prism/demo")
    assert response.status_code == 200, response.text
    assert response.json()["recommended"] is None and response.json()["plans"] == []


def test_prism_endpoints_use_persisted_catalogue_and_unknown_ids_return_422(client, monkeypatch):
    from app.prism import matching as matching_mod

    # Warm the persisted SQLite catalogue snapshot; subsequent hot reads must not re-run matching.
    result = client.get("/api/prism/demo")
    assert result.status_code == 200, result.text
    baseline = result.json()

    def fail_if_rematched(*args, **kwargs):
        pytest.fail("PRISM hot read re-ran supplier matching instead of using persisted snapshot")

    monkeypatch.setattr(matching_mod, "compare_hotels", fail_if_rematched)
    monkeypatch.setattr(matching_mod, "classify_experiences", fail_if_rematched)

    selection = baseline["recommended"]["selection"]
    response = client.post("/api/prism/discover", json=baseline["preferences"])
    assert response.status_code == 200 and response.json() == baseline
    body = {"preferences": baseline["preferences"], "selection": selection, "change_kind": "hotel"}
    response = client.post("/api/prism/ripple", json={**body, "offer_id": selection["hotel_offer_id"]})
    assert response.status_code == 200, response.text
    assert response.json()["delta"]["total"] == 0
    for patch in (
        {"offer_id": "unknown"},
        {"selection": {**selection, "experience_offer_ids": ["unknown"]}},
        {"selection": {**selection, "locked_offer_ids": [""]}},
    ):
        response = client.post("/api/prism/ripple", json={**body, "offer_id": selection["hotel_offer_id"], **patch})
        assert response.status_code == 422, response.text
        assert set(response.json()) == {"message"}
