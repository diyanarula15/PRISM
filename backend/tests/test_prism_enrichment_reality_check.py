"""Comprehensive tests for Feature #07 (Content Enrichment), Feature #27 (Experience Reality Check),
and Scalability Playbook optimizations (§6 GZip + ETag 304, §13 PRAGMAs, §21 BK-tree pHash, §27 memoization).

Covers AC-07.01, AC-07.02, AC-07.03, AC-27.01, AC-27.02, AC-27.03.
"""

from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.prism.enrichment import (
    AmenityClaim,
    BKTree,
    deduplicate_media_gallery,
    hamming_distance_64,
    resolve_amenity_claims,
)
from app.prism.reality_check import evaluate_plan_reality_check
from app.prism.schemas import Preferences
from app.repositories import prism_catalogue as repo


DEMO_OP_HEADERS = {
    "X-PRISM-Operator-Role": "inventory_operator",
    "X-PRISM-Operator-Actor": "content-curator",
}


# ------------------------------------------------------------------ Feature #07: Content Enrichment

def test_ac_07_01_conflicting_amenities_remain_unresolved_until_evidence_or_operator_resolves():
    """AC-07.01 & FR-07.03/04: Conflicting comparable supplier claims stay 'conflicting', are excluded from verified filter,
    and can be resolved authoritatively by an authorized operator."""
    # Pure domain conflict check (comparable suppliers disagree -> never majority-voted blindly!)
    conflict = resolve_amenity_claims([
        AmenityClaim("pool", "available", "Orbit Sample"),
        AmenityClaim("pool", "available", "Maple Sample"),
        AmenityClaim("pool", "unavailable", "Atlas Travel Bedbank"),
    ])
    assert conflict["status"] == "conflicting"
    assert conflict["authoritative_source"] is None
    assert len(conflict["claims"]) == 3

    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        cid = demo["hotel_groups"][0]["id"]

        # Inject conflicting supplier claims for 'sauna' into prism_hotel_amenities
        with connect(immediate=True) as conn:
            conn.execute(
                """INSERT INTO prism_hotel_amenities
                   (canonical_property_id, amenity_code, status, evidence_source, updated_at)
                   VALUES (?, 'sauna', 'unknown', 'conflict:Orbit Sample=available|Maple Sample=unavailable', '2027-04-01T00:00:00+00:00')
                   ON CONFLICT(canonical_property_id, amenity_code) DO UPDATE SET
                       status = excluded.status, evidence_source = excluded.evidence_source""",
                (cid,),
            )
            conn.execute(
                "UPDATE prism_catalogue_meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'catalogue_revision'"
            )
        repo.clear_snapshot_cache()

        # Lazy detail endpoint exposes conflict transparently with ETag + 304 support (Playbook §6)
        resp = client.get(f"/api/prism/content/hotels/{cid}")
        assert resp.status_code == 200, resp.text
        etag = resp.headers.get("etag")
        assert etag
        data = resp.json()
        assert any(a["amenity_code"] == "sauna" and a["status"] == "conflicting" for a in data["property_amenities"]["conflicting"])
        assert not any(a["amenity_code"] == "sauna" for a in data["property_amenities"]["verified_available"])

        # Conditional GET returns 304 Not Modified when ETag matches
        cached = client.get(f"/api/prism/content/hotels/{cid}", headers={"If-None-Match": etag})
        assert cached.status_code == 304

        # Verified amenity filter MUST NOT return hotel with conflicting 'sauna' claim (FR-07.04)
        filtered_before = client.get("/api/prism/catalogue/hotels", params={"amenity": "sauna"}).json()
        assert all(item["canonical_id"] != cid for item in filtered_before["items"])

        # Operator resolves conflict authoritatively -> updates status, bumps ETag, unlocks verified filter
        resolved = client.post(
            "/api/prism/operator/content/resolve",
            headers=DEMO_OP_HEADERS,
            json={
                "action": "resolve_amenity",
                "canonical_property_id": cid,
                "amenity_code": "sauna",
                "amenity_status": "available",
                "reason": "Verified directly with hotel operations sheet.",
            },
        )
        assert resolved.status_code == 200, resolved.text
        res_body = resolved.json()
        assert res_body["resolved"] is True
        assert res_body["etag"] != etag
        sauna_item = next(
            a for a in res_body["content"]["property_amenities"]["verified_available"]
            if a["amenity_code"] == "sauna"
        )
        assert sauna_item["operator_verified"] is True

        filtered_after = client.get("/api/prism/catalogue/hotels", params={"amenity": "sauna"}).json()
        assert any(item["canonical_id"] == cid for item in filtered_after["items"])


def test_ac_07_02_bktree_media_deduplication_licensed_serving_and_placeholder():
    """AC-07.02 & Playbook §21: Exact SHA-256 + 64-bit perceptual BK-tree suppress duplicates; missing media uses placeholder."""
    # 1. Verify BK-tree Hamming metric directly
    tree = BKTree()
    base_h = 0x123456789ABCDEF0
    near_variant = base_h ^ 0b101  # Hamming distance 2 (<= 3 exact variant)
    near_crop = base_h ^ 0b111111  # Hamming distance 6 (<= 7 crop)
    distinct = base_h ^ 0xFFFF000000000000  # Hamming distance 16 (> 7 distinct)
    assert hamming_distance_64(base_h, near_variant) == 2
    assert hamming_distance_64(base_h, near_crop) == 6
    assert hamming_distance_64(base_h, distinct) == 16
    tree.insert(base_h, "m1")
    assert tree.search(near_variant, 3) == [(2, "m1")]
    assert tree.search(near_crop, 7) == [(6, "m1")]
    assert tree.search(distinct, 7) == []

    # 2. Verify deduplicate_media_gallery suppresses exact hash, perceptual near-dup, and unlicensed items
    gallery = deduplicate_media_gallery([
        {
            "media_id": "m-primary",
            "media_url": "images/hotels/HOTEL-LUXURY-1.jpg",
            "license_info": "project_demo_attribution",
            "verification_status": "verified",
            "perceptual_hash": f"{base_h:016x}",
            "display_order": 0,
        },
        {
            "media_id": "m-exact-dup",
            "media_url": "images/hotels/HOTEL-LUXURY-1.jpg",
            "license_info": "project_demo_attribution",
            "verification_status": "verified",
            "display_order": 1,
        },
        {
            "media_id": "m-near-dup",
            "media_url": "https://cdn.example.test/resized.jpg",
            "license_info": "supplier_licensed",
            "verification_status": "verified",
            "perceptual_hash": f"{near_variant:016x}",
            "display_order": 2,
        },
        {
            "media_id": "m-unlicensed",
            "media_url": "https://scraped.example.test/bad.jpg",
            "license_info": "unlicensed",
            "verification_status": "unverified",
            "display_order": 3,
        },
        {
            "media_id": "m-distinct",
            "media_url": "https://cdn.example.test/lobby.jpg",
            "license_info": "supplier_licensed",
            "verification_status": "verified",
            "perceptual_hash": f"{distinct:016x}",
            "display_order": 4,
        },
    ])
    assert gallery["has_verified_media"] is True
    assert [img["media_id"] for img in gallery["images"]] == ["m-primary", "m-distinct"]
    assert gallery["duplicates_suppressed_count"] == 2
    assert gallery["excluded_unlicensed_count"] == 1

    # 3. HTTP test: missing licensed media returns explicit placeholder; local verified media serves JPEG + ETag
    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        cid = demo["hotel_groups"][0]["id"]
        empty_res = client.get(f"/api/prism/content/hotels/{cid}").json()
        assert empty_res["media_gallery"]["has_verified_media"] is False
        assert empty_res["media_gallery"]["placeholder"]["active"] is True

        # Insert two duplicate verified local media rows for this property
        with connect(immediate=True) as conn:
            for idx in (0, 1):
                conn.execute(
                    """INSERT INTO prism_hotel_media
                       (media_id, canonical_property_id, media_url, media_type, original_source,
                        license_info, attribution, verification_status, display_order, created_at)
                       VALUES (?, ?, 'images/hotels/HOTEL-LUXURY-1.jpg', 'photo', 'local_catalog_asset',
                               'project_demo_attribution', 'See images/ATTRIBUTIONS.md', 'verified', ?, '2027-04-01T00:00:00+00:00')""",
                    (f"media-dup-test-{idx}", cid, idx),
                )
        dedup_res = client.get(f"/api/prism/content/hotels/{cid}").json()
        assert dedup_res["media_gallery"]["has_verified_media"] is True
        assert len(dedup_res["media_gallery"]["images"]) == 1
        assert dedup_res["media_gallery"]["duplicates_suppressed_count"] == 1

        serve_url = dedup_res["media_gallery"]["primary_image"]["serve_url"]
        img_resp = client.get(serve_url)
        assert img_resp.status_code == 200
        assert img_resp.headers["content-type"].startswith("image/")
        assert len(img_resp.content) > 500
        assert client.get(serve_url, headers={"If-None-Match": img_resp.headers["etag"]}).status_code == 304


def test_ac_07_03_property_vs_room_separation_alias_search_and_experience_content():
    """AC-07.03 & FR-07.01: Property amenities stay separate from room inclusions; aliases are searchable; experience content loads lazily."""
    with TestClient(app) as client:
        demo = client.get("/api/prism/demo").json()
        cid = demo["hotel_groups"][0]["id"]
        egid = demo["experience_groups"][0]["id"]

        hotel_content = client.get(f"/api/prism/content/hotels/{cid}").json()
        assert hotel_content["property_amenities"]["scope"] == "property_level"
        assert "not guaranteed" in hotel_content["property_amenities"]["room_guarantee_disclaimer"].lower()
        assert hotel_content["room_specific_content"]
        for room in hotel_content["room_specific_content"]:
            assert room["scope"] == "room_specific"
        assert hotel_content["grounded_summary"]["grounded_in_verified_facts_only"] is True

        # Search by alternative alias stored in prism_hotel_aliases (FR-07.01)
        aliases = hotel_content["aliases"]
        assert aliases
        alias_query = aliases[0]["alternate_name"]
        found = client.get("/api/prism/catalogue/hotels", params={"q": alias_query}).json()
        assert any(item["canonical_id"] == cid for item in found["items"])

        # Lazy experience enrichment + ETag 304
        exp_resp = client.get(f"/api/prism/content/experiences/{egid}")
        assert exp_resp.status_code == 200, exp_resp.text
        exp_data = exp_resp.json()
        assert exp_data["entity_type"] == "experience"
        assert exp_data["experience_group_id"] == egid
        assert exp_data["grounded_summary"]["grounded_in_verified_facts_only"] is True
        assert client.get(f"/api/prism/content/experiences/{egid}", headers={"If-None-Match": exp_resp.headers["etag"]}).status_code == 304


# ------------------------------------------------------------------ Feature #27: Experience Reality Check

def test_ac_27_01_and_27_02_hard_vs_soft_and_zero_fabricated_weather():
    """AC-27.01 & AC-27.02: Hard conflicts stay non-overridable; soft comfort warnings are overridable; missing weather never fabricates forecasts."""
    prefs_relaxed = Preferences(
        pace="relaxed",
        travel_dna={"walking_tolerance": 0.2, "crowd_tolerance": 0.25},
    )

    # 1. Plan with high travel + steep walking + NO weather observations -> soft comfort warnings only, zero weather warnings!
    heavy_plan = {
        "id": "plan-heavy",
        "label": "Heavy Day",
        "feasible": True,
        "violations": [],
        "metrics": {"total": 22000, "travel_minutes": 140, "fit_score": 82.0},
        "experiences": [
            {
                "id": "exp-hike",
                "canonical_id": "eg-hike",
                "activity_requirements": {
                    "physical_intensity": "high",
                    "walking_distance_m": 4200,
                    "stair_requirement": "steep",
                    "wheelchair_accessible": False,
                    "outdoor_exposure": "full_outdoor",
                },
            }
        ],
        "schedule": [{
            "day": 1,
            "date": "2027-04-10",
            "events": [{
                "offer_id": "exp-hike",
                "name": "Volcano Ridge Trek",
                "start_minute": 540,
                "end_minute": 780,
                "travel_minutes": 140,
                "transport_cost": 900,
            }],
        }],
    }
    rc_no_weather = evaluate_plan_reality_check(heavy_plan, prefs_relaxed, contextual_observations=[])
    assert rc_no_weather["hard_violation_count"] == 0
    assert rc_no_weather["soft_warning_count"] >= 2
    codes = {w["reason_code"] for w in rc_no_weather["warnings"]}
    assert "EXCESSIVE_DAILY_TRANSIT" in codes
    assert "HIGH_DAILY_WALKING_LOAD" in codes
    assert "OUTDOOR_WEATHER_SENSITIVITY" not in codes  # AC-27.02: zero fabricated forecast!
    assert rc_no_weather["data_coverage"]["weather"] == "unavailable"
    assert "no forecast has been fabricated" in rc_no_weather["data_coverage"]["weather_note"].lower()
    assert all(w["overridable"] is True and w["severity"] == "soft_warning" for w in rc_no_weather["warnings"])

    # 2. Same plan WITH real/simulated weather & crowd observations -> emits provenance-tagged estimates
    rc_with_obs = evaluate_plan_reality_check(
        heavy_plan,
        prefs_relaxed,
        contextual_observations=[
            {
                "experience_group_id": "eg-hike",
                "observation_type": "weather_forecast",
                "valid_from": "2027-04-09",
                "valid_until": "2027-04-12",
                "severity": "high",
                "advisory": "Afternoon tropical showers expected on ridge trails.",
                "source": "prism_simulated_context_v1",
                "confidence": 0.78,
                "is_synthetic": True,
            },
            {
                "experience_group_id": "eg-hike",
                "observation_type": "crowd_estimate",
                "valid_from": "2027-04-01",
                "valid_until": "2027-04-30",
                "severity": "high",
                "advisory": "Peak trail queues 09:00-12:00.",
                "source": "prism_simulated_context_v1",
                "confidence": 0.85,
                "is_synthetic": True,
            },
        ],
    )
    w_warn = next(w for w in rc_with_obs["warnings"] if w["reason_code"] == "OUTDOOR_WEATHER_SENSITIVITY")
    assert w_warn["provenance"]["source"] == "prism_simulated_context_v1"
    assert w_warn["provenance"]["confidence"] == 0.78
    assert "not guarantees" in w_warn["uncertainty_note"].lower()
    assert any(w["reason_code"] == "CROWD_CONGESTION_ADVISORY" for w in rc_with_obs["warnings"])

    # 3. Hard violation plan -> strictly separated as non-overridable hard_violation (AC-27.01)
    broken_plan = {
        **heavy_plan,
        "id": "plan-broken",
        "feasible": False,
        "violations": ["Volcano Ridge Trek cannot fit within its opening window and daily active minutes."],
    }
    rc_hard = evaluate_plan_reality_check(broken_plan, prefs_relaxed, contextual_observations=[])
    assert rc_hard["status"] == "blocked_hard_conflict"
    assert rc_hard["hard_violation_count"] == 1
    hard_item = next(w for w in rc_hard["warnings"] if w["severity"] == "hard_violation")
    assert hard_item["overridable"] is False
    assert hard_item["reason_code"] == "HARD_SCHEDULE_CONFLICT"


def test_ac_27_03_warnings_update_on_schedule_change_and_alternatives_are_feasible():
    """AC-27.03: Reality Check is attached lazily to returned plans, updates on schedule change, and links feasible alternatives."""
    with TestClient(app) as client:
        # Discover with relaxed pace + convenience priority so higher-travel options trigger transit warnings
        resp = client.post("/api/prism/discover", json={
            "destination": "Bali",
            "start_date": "2027-04-10",
            "days": 4,
            "adults": 2,
            "budget": 65000,
            "pace": "relaxed",
            "travel_dna": {"convenience_priority": 0.85},
        })
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["plans"]
        plan_by_id = {p["id"]: p for p in data["plans"]}
        for plan in data["plans"]:
            rc = plan["reality_check"]
            assert rc["algorithm_version"] == "reality-check-v1"
            assert rc["data_coverage"]["weather"] == "unavailable"
            assert rc["hard_violation_count"] == 0
            # Every suggested alternative on any soft warning MUST point to a verified feasible plan!
            for w in rc["warnings"]:
                alt = w.get("suggested_alternative")
                if alt is not None:
                    assert alt["plan_id"] in plan_by_id
                    assert plan_by_id[alt["plan_id"]]["feasible"] is True

        # Switch hotel via /api/prism/ripple -> schedule_fingerprint recomputes dynamically
        selected = data["recommended"]
        other_hotel = next(
            o for g in data["hotel_groups"] for o in g["offers"]
            if o["available"] and o["total_price"] is not None
            and (o["lat"], o["lng"]) != (selected["hotel"]["lat"], selected["hotel"]["lng"])
        )
        rip = client.post("/api/prism/ripple", json={
            "preferences": data["preferences"],
            "selection": selected["selection"],
            "change_kind": "hotel",
            "offer_id": other_hotel["id"],
        })
        assert rip.status_code == 200, rip.text
        rip_data = rip.json()
        assert "reality_check" in rip_data["before"]
        assert "reality_check" in rip_data["after"]
        assert rip_data["before"]["reality_check"]["schedule_fingerprint"] != rip_data["after"]["reality_check"]["schedule_fingerprint"]


# ------------------------------------------------------------------ Scalability Playbook Checks (§6, §13)

def test_scalability_gzip_compression_and_sqlite_pragmas():
    """Verify Playbook §6 GZipMiddleware shrinks /discover over the wire and §13 SQLite PRAGMAs are active."""
    with connect() as conn:
        cache_size = conn.execute("PRAGMA cache_size").fetchone()[0]
        temp_store = conn.execute("PRAGMA temp_store").fetchone()[0]
        assert cache_size == -65536
        assert temp_store == 2  # MEMORY

    with TestClient(app) as client:
        compressed = client.get("/api/prism/demo", headers={"Accept-Encoding": "gzip"})
        assert compressed.status_code == 200
        assert compressed.headers.get("content-encoding") == "gzip"
        assert compressed.json()["demo"] is True


def test_b2_missing_local_media_placeholder_and_star_category_preservation(tmp_path, monkeypatch):
    """Audit B2: Broken local media paths fall back to AC-07.02 placeholder, all blueprint images exist, and star_category/property_type are never clobbered by review quality."""
    from app.prism.enrichment import resolve_local_media_path
    from app.prism.generator.world_blueprints import HOTEL_MEDIA_BY_TYPE, HOTEL_MEDIA_POOL
    from app.services.prism_ingestion import ingest_batch

    # 1. Every media path in world_blueprints MUST exist on disk
    for url in HOTEL_MEDIA_POOL:
        assert resolve_local_media_path(url) is not None, f"Missing blueprint asset: {url}"
    for ptype, urls in HOTEL_MEDIA_BY_TYPE.items():
        for url in urls:
            assert resolve_local_media_path(url) is not None, f"Missing blueprint asset for {ptype}: {url}"

    # 2. Missing local files marked 'verified' MUST be excluded and trigger neutral placeholder (AC-07.02)
    broken_gallery = deduplicate_media_gallery([
        {
            "media_id": "m-broken-suite",
            "media_url": "images/hotels/HOTEL-SUITE-1.jpg",
            "license_info": "project_demo_attribution",
            "verification_status": "verified",
            "display_order": 0,
        },
        {
            "media_id": "m-broken-double",
            "media_url": "images/hotels/HOTEL-DOUBLE-1.jpg",
            "license_info": "project_demo_attribution",
            "verification_status": "verified",
            "display_order": 1,
        },
    ])
    assert broken_gallery["has_verified_media"] is False
    assert broken_gallery["images"] == []
    assert broken_gallery["excluded_missing_local_count"] == 2
    assert broken_gallery["placeholder"] is not None
    assert broken_gallery["placeholder"]["active"] is True

    # 3. Ingesting a 2-star budget hotel (quality=3.9) followed by a second supplier offer without hotel_meta
    # MUST preserve star_category=2 & property_type='budget' and MUST NOT insert missing local media!
    monkeypatch.setenv("HOLIDAY_DB_PATH", str(tmp_path / "b2_stars.db"))
    repo.clear_snapshot_cache()
    batch1 = {
        "hotels": [{
            "id": "b2-h-sup1",
            "supplier": "AtlasBed Wholesale",
            "supplier_property_id": "AT-B2-1",
            "destination": "Bangkok",
            "name": "Sukhothai Ari Inn",
            "address": "Phahonyothin Soi 7 No. 42, Ari, Bangkok",
            "lat": 13.7795,
            "lng": 100.5445,
            "quality": 3.9,
            "room": {"name": "Superior Queen", "category": "Superior", "bed": "1 queen bed", "occupancy": 2},
            "base_price": 1800,
            "taxes": 200,
            "mandatory_fees": 0,
            "currency": "INR",
            "meal": "Room only",
            "cancellation": "Free cancellation until 48 hours before arrival",
            "refundable": True,
            "available": True,
            "hotel_meta": {
                "property_type": "budget",
                "star_category": 2,
                "description": "2-star budget stay in Ari, Bangkok.",
                "media_url": "images/hotels/HOTEL-SUITE-1.jpg",
            },
        }]
    }
    ingest_batch(batch1, source_name="b2_batch1", adapter_name="canonical", data_mode="synthetic", policy="strict")

    # Second supplier merges into same property WITHOUT hotel_meta (and higher guest review score 4.4!)
    batch2 = {
        "hotels": [{
            "id": "b2-h-sup2",
            "supplier": "BazaarStays Direct",
            "supplier_property_id": "BZ-B2-1",
            "destination": "Bangkok",
            "name": "Sukhothai Ari Inn",
            "address": "Phahonyothin Soi 7 No. 42, Ari, Bangkok",
            "lat": 13.77951,
            "lng": 100.54451,
            "quality": 4.4,
            "room": {"name": "Superior Queen", "category": "Superior", "bed": "1 queen bed", "occupancy": 2},
            "base_price": 1900,
            "taxes": 200,
            "mandatory_fees": 0,
            "currency": "INR",
            "meal": "Room only",
            "cancellation": "Free cancellation until 48 hours before arrival",
            "refundable": True,
            "available": True,
        }]
    }
    ingest_batch(batch2, source_name="b2_batch2", adapter_name="canonical", data_mode="synthetic", policy="strict")

    with connect() as conn:
        prop = conn.execute(
            "SELECT canonical_id, property_type, star_category, quality_rating, description FROM prism_canonical_properties LIMIT 1"
        ).fetchone()
        assert prop["star_category"] == 2, dict(prop)
        assert prop["property_type"] == "budget", dict(prop)
        assert prop["description"] == "2-star budget stay in Ari, Bangkok."
        media_cnt = conn.execute("SELECT COUNT(*) FROM prism_hotel_media WHERE canonical_property_id = ?", (prop["canonical_id"],)).fetchone()[0]
        assert media_cnt == 0
