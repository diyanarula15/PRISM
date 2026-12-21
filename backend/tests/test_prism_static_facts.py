"""Static sightseeing facts: extracted once, refreshed only on change, and used to filter the listing page."""

import json

from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.prism.generator.supplier_feeds import generate_supplier_feeds
from app.prism.generator.world_blueprints import build_canonical_blueprints
from app.prism.static_facts import extract_static_facts
from app.repositories import prism_intelligence as intel
from app.services.prism_ingestion import ingest_batch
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
    for wording in ("No free cancellation", "Free cancellation is not available"):
        assert extract_static_facts({"cancellation": wording})["free_cancellation"] is False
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


def test_guide_language_requires_evidence():
    for title in ("Arabic coffee and Spanish tapas", "Thai temple with local guide",
                  "No Spanish-speaking guide", "Arabic guide unavailable"):
        assert extract_static_facts({"name": title})["languages"] == []
    assert extract_static_facts({"guide": False, "languages": ["es"]})["languages"] == []
    assert extract_static_facts({"guide_languages": "es, en"})["languages"] == ["english", "spanish"]
    assert extract_static_facts({"description": "Guide speaks Arabic and Spanish"})["languages"] == ["arabic", "spanish"]


def test_legacy_demo_languages_are_scoped_to_exact_synthetic_products():
    offer = {
        "id": "no-dub-e109-v1", "supplier": "Nomad Local Direct", "supplier_product_id": "NMX-DUB-109-V1",
        "destination": "Dubai", "attraction": "Red Dunes Conservation Desert Safari", "guide": True,
    }
    demo = {"data_mode": "synthetic", "dataset_profile": "full"}
    assert extract_static_facts(offer, **demo)["languages"] == ["english", "spanish"]
    assert extract_static_facts(offer, data_mode="live", dataset_profile="full")["languages"] == []
    assert extract_static_facts(offer, data_mode="synthetic", dataset_profile="fixture")["languages"] == []
    for field in ("id", "supplier", "supplier_product_id", "destination", "attraction"):
        assert extract_static_facts({**offer, field: "other"}, **demo)["languages"] == []
    assert extract_static_facts({**offer, "guide_languages": ["fr"]}, **demo)["languages"] == ["french"]
    assert extract_static_facts({**offer, "guide_languages": []}, **demo)["languages"] == []


def test_generated_languages_reach_the_per_offer_index(isolated):  # noqa: F811
    blueprints = build_canonical_blueprints(hotels_per_dest=0)
    blueprints["experiences"] = [
        exp for exp in blueprints["experiences"]
        if exp["attraction"] in ("Burj Khalifa At The Top Observatory", "Red Dunes Conservation Desert Safari")
    ]
    feeds, _ = generate_supplier_feeds(blueprints, date_days=2)
    for feed in feeds:
        result = ingest_batch(feed["payload"], source_name=feed["source_name"], adapter_name=feed["adapter"])
        assert result["counts"]["quarantined"] == 0
    facets = intel.experience_filter_facets("Dubai")
    assert facets["attractions"] == 2
    assert "adventure" in facets["categories"]
    assert {lang["language"]: lang["attractions"] for lang in facets["languages"]} == {
        "arabic": 2, "english": 2, "spanish": 2,
    }
    assert intel.query_paginated_experiences(destination="Dubai", language="spanish", guided=False)["total"] == 0
    with connect() as conn:
        rows = conn.execute(
            """SELECT o.supplier, json_extract(o.normalized_json, '$.guide_languages'), f.languages_json
               FROM prism_offers o JOIN prism_experience_static_facts f USING (offer_id)
               WHERE o.destination = 'Dubai' AND f.guided = 1"""
        ).fetchall()
    assert {supplier: (json.loads(codes), json.loads(languages)) for supplier, codes, languages in rows} == {
        "Kaleido Experiences": (["en", "ar"], ["arabic", "english"]),
        "Nomad Local Direct": (["en", "es"], ["english", "spanish"]),
        "Meridian Rooms & Tours": (["en", "ar", "es"], ["arabic", "english", "spanish"]),
    }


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
