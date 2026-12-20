"""Static sightseeing facts: extracted once, refreshed only on change, and used to filter the listing page."""

from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.prism.static_facts import extract_static_facts
from app.repositories import prism_intelligence as intel
from test_prism_planning import activity
from test_prism_reaudit_fixes import isolated  # noqa: F401  (isolated SQLite database fixture)


def test_cancellation_window_is_parsed_and_unknown_stays_unknown():
    base = activity("a")
    day = extract_static_facts({**base, "cancellation": "Free cancellation until 24 hours before the activity"})
    two_days = extract_static_facts({**base, "cancellation": "Free cancellation up to 2 days prior"})
    strict = extract_static_facts({**base, "cancellation": "Non-refundable once issued"})
    silent = extract_static_facts({**base, "cancellation": None, "refundable": None})
    assert (day["free_cancellation"], day["free_cancel_hours"]) == (True, 24)
    assert (two_days["free_cancellation"], two_days["free_cancel_hours"]) == (True, 48)
    assert (strict["free_cancellation"], strict["free_cancel_hours"]) == (False, None)
    assert (silent["free_cancellation"], silent["free_cancel_hours"]) == (None, None)


def test_inclusions_and_languages_come_from_fields_or_text():
    stated = extract_static_facts({**activity("a", transfers=True), "guide": True, "meal": "Dinner",
                                   "guide_languages": ["es", "English", "Klingon"], "duration_minutes": 180})
    assert stated["transfer_included"] is True and stated["guided"] is True
    assert stated["meal_included"] is True and "dinner" in stated["meals"]
    assert stated["languages"] == ["english", "spanish"] and stated["duration_minutes"] == 180
    from_text = extract_static_facts({**activity("b"), "name": "City walk with Spanish and Arabic speaking guide"})
    assert from_text["languages"] == ["arabic", "spanish"]
    assert extract_static_facts({**activity("c"), "meal": None})["meal_included"] is False
    assert extract_static_facts(activity("d"))["meal_included"] is None  # the record has no meal field at all


def test_refresh_extracts_once_then_only_what_changed(isolated):  # noqa: F811
    first = intel.refresh_experience_static_facts()
    assert first["scanned"] > 0 and first["extracted"] == first["scanned"] and first["unchanged"] == 0
    again = intel.refresh_experience_static_facts()
    assert again["extracted"] == 0 and again["unchanged"] == first["scanned"]

    with connect(immediate=True) as conn:
        offer_id = conn.execute("SELECT offer_id FROM prism_offers WHERE kind = 'experience' AND active = 1 LIMIT 1").fetchone()[0]
        conn.execute("UPDATE prism_offers SET payload_hash = payload_hash || '-changed' WHERE offer_id = ?", (offer_id,))
        gone = conn.execute("SELECT offer_id FROM prism_offers WHERE kind = 'experience' AND active = 1 AND offer_id != ? LIMIT 1",
                            (offer_id,)).fetchone()[0]
        conn.execute("UPDATE prism_offers SET active = 0 WHERE offer_id = ?", (gone,))
    changed = intel.refresh_experience_static_facts()
    assert changed["extracted"] == 1 and changed["removed"] == 1
    with connect() as conn:
        assert conn.execute("SELECT 1 FROM prism_experience_static_facts WHERE offer_id = ?", (gone,)).fetchone() is None


def test_listing_filters_and_facets_answer_from_stored_facts(isolated):  # noqa: F811
    client = TestClient(app)
    everything = client.get("/api/prism/catalogue/experiences", params={"destination": "Bali", "limit": 100}).json()
    facets = client.get("/api/prism/catalogue/experiences/facets", params={"destination": "Bali"}).json()
    assert facets["attractions"] == everything["total"] > 0
    assert facets["freshness"]["scanned"] == facets["listings"]

    for name, key in (("free_cancellation", "free_cancellation"), ("transfer", "transfer"), ("guided", "guided"), ("meal", "meal")):
        page = client.get("/api/prism/catalogue/experiences", params={"destination": "Bali", "limit": 100, name: "true"}).json()
        assert page["total"] == facets[key], name
        assert {item["experience_group_id"] for item in page["items"]} <= {item["experience_group_id"] for item in everything["items"]}

    with connect() as conn:
        longest = conn.execute("SELECT MIN(duration_minutes) FROM prism_experience_static_facts WHERE destination = 'Bali'").fetchone()[0]
    short = client.get("/api/prism/catalogue/experiences", params={"destination": "Bali", "max_duration_minutes": longest}).json()
    assert 0 < short["total"] <= everything["total"]
    none = client.get("/api/prism/catalogue/experiences", params={"destination": "Bali", "language": "klingon"}).json()
    assert none["total"] == 0
