"""Commercial-only sightseeing updates use the linked supplier's dated inventory."""

import pytest

from app.db import connect
from app.repositories import prism_catalogue as repo
from app.services.prism_ingestion import ingest_batch

FIRST, SECOND, THIRD = "2027-04-06", "2027-04-07", "2027-04-08"


def _quote(day):
    return {
        "applicable_date": day, "available_spots": 8, "availability_status": "available",
        "base_amount": 7000, "mandatory_taxes": 400, "mandatory_fees": 25,
        "total_payable_amount": 7425, "quoted_at": "2027-04-01T00:00:00Z",
    }


def _ingest(*quotes, defer=False, supplier="Kaleido", **overrides):
    return ingest_batch({"experiences": [{
        "id": f"safari-{supplier}", "name": "Desert safari", "attraction": "Desert",
        "destination": "Dubai", "supplier": supplier, "supplier_product_id": "safari",
        "currency": "INR", "base_price": 7000, "taxes": 400, "mandatory_fees": 25,
        "start_minute": 720, "end_minute": 960, "duration_minutes": 120,
        "dated_quotes": list(quotes), **overrides,
    }]}, source_name="safari-test", defer_tier2_jobs=defer)


def _history():
    with connect() as conn:
        return [dict(row) for row in conn.execute(
            """SELECT q.* FROM prism_experience_quotes q
               JOIN prism_supplier_experience_mappings m ON m.mapping_id = q.supplier_experience_mapping_id
               WHERE m.offer_id = 'safari-Kaleido' ORDER BY q.id"""
        )]


def _snapshot():
    snapshot = repo.load_persisted_snapshot(destination="Dubai", start_date=FIRST, days=3, adults=2)
    return next(o["dated_quotes"] for o in snapshot["experiences"] if o["id"] == "safari-Kaleido")


@pytest.fixture
def calendar(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "dates.db"))
    assert _ingest(_quote(FIRST), _quote(SECOND))["counts"]["inserted"] == 1
    return _history()


def test_single_date_blackout_preserves_history_and_reopens_without_matching(calendar):
    before = _snapshot()
    assert before[SECOND]["available"]
    structure, price = repo.get_destination_revision("Dubai")
    closure = {"applicable_date": SECOND, "availability_status": "closed"}
    result = _ingest(closure, defer=True)
    assert result["counts"]["updated"] == 1 and not result["queued_jobs"]
    assert repo.get_destination_revision("Dubai") == (structure, price + 1)
    history = _history()
    assert history[:-1] == calendar
    closed = history[-1]
    assert closed["supplier_experience_mapping_id"] == calendar[-1]["supplier_experience_mapping_id"]
    assert (closed["quote_version"], closed["availability_status"], closed["available_spots"]) == (2, "closed", 0)
    assert closed["total_payable_amount"] == 7425
    after = _snapshot()
    assert after[FIRST] == before[FIRST] and not after[SECOND]["available"]
    replay = _ingest(closure)
    assert replay["counts"]["unchanged"] == 1 and replay["catalogue_revision"] == result["catalogue_revision"]
    assert _history() == history
    _ingest(_quote(SECOND))
    assert _history()[-1]["quote_version"] == 3
    assert _snapshot()[SECOND]["available"]


def test_partial_price_update_and_new_date_skip_unchanged_quotes(calendar):
    _ingest(
        {**_quote(FIRST), "quoted_at": "2027-04-02T00:00:00Z"},
        {"applicable_date": SECOND, "base_amount": 6500},
        _quote(THIRD),
    )
    history = _history()
    assert history[:2] == calendar
    assert [(r["applicable_date"], r["quote_version"]) for r in history[2:]] == [(SECOND, 2), (THIRD, 1)]
    assert _snapshot()[SECOND]["total_price"] == 6925
    assert _snapshot()[THIRD]["available"]


def test_explicit_zero_capacity_and_cutoff_are_supplier_specific(calendar):
    _ingest(_quote(FIRST), supplier="Nomad")
    _ingest({
        "applicable_date": FIRST, "capacity": 0, "booking_cutoff_minutes": 0,
        "local_start_minute": 0, "local_end_minute": 120,
    })
    with connect() as conn:
        rows = conn.execute(
            """SELECT m.offer_id, d.capacity, d.remaining_capacity, d.local_start_minute,
                      d.booking_cutoff_minutes, d.operating_status
               FROM prism_supplier_experience_mappings m
               JOIN prism_experience_quotes q ON q.supplier_experience_mapping_id = m.mapping_id
               JOIN prism_experience_departures d ON d.departure_id = q.departure_id
               WHERE q.applicable_date = ? AND q.quote_version = (
                   SELECT MAX(quote_version) FROM prism_experience_quotes
                   WHERE supplier_experience_mapping_id = m.mapping_id AND applicable_date = ?)
               ORDER BY m.offer_id""", (FIRST, FIRST)
        ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("safari-Kaleido", 0, 0, 0, 0, "sold_out"),
        ("safari-Nomad", 20, 8, 720, 120, "open"),
    ]
    assert not _snapshot()[FIRST]["available"]


def test_resync_existing_mapping_does_not_rewrite_previous_versions(calendar):
    _ingest({"applicable_date": SECOND, "availability_status": "sold_out"})
    history = _history()
    structure, _ = repo.get_destination_revision("Dubai")
    # Interests are part of identity. A new cluster pass must keep prior quote versions.
    _ingest(_quote(FIRST), {**_quote(SECOND), "availability_status": "sold_out"}, interests=["nature"])
    assert repo.get_destination_revision("Dubai")[0] > structure
    assert _history() == history


def test_calendar_and_search_follow_one_supplier_blackout_and_reopening(calendar):
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    params = {"destination": "Dubai", "q": "safari"}

    def availability():
        week = client.get("/api/prism/sightseeing/calendar", params={**params, "start": FIRST, "days": 2})
        page = client.get("/api/prism/sightseeing", params={**params, "date": SECOND})
        assert week.status_code == page.status_code == 200
        previous, selected = week.json()["days"]
        assert previous["status"] == "available" and previous["min_price_inr"] == 7425
        assert selected["listings"] == page.json()["matching_offers"]
        return selected["status"], selected["listings"], selected["min_price_inr"]

    assert availability() == ("available", 1, 7425)
    _ingest({"applicable_date": SECOND, "availability_status": "closed"})
    assert availability() == ("unavailable", 0, None)
    _ingest({**_quote(SECOND), "base_amount": 6500, "total_payable_amount": 6925})
    assert availability() == ("available", 1, 6925)


def test_older_quote_in_same_delivery_cannot_override_blackout(calendar):
    _ingest({**_quote(SECOND), "availability_status": "sold_out", "quote_version": 2},
            {**_quote(SECOND), "quote_version": 1})
    assert not _snapshot()[SECOND]["available"]
    assert _history()[-1]["availability_status"] == "sold_out"
    _ingest({"applicable_date": SECOND, "availability_status": None, "available_spots": None})
    assert _history()[-1]["availability_status"] == "unknown"
    assert not _snapshot()[SECOND]["available"]
