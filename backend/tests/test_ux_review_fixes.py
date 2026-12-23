"""Comprehensive regression tests for all UX think-aloud review fixes."""
from __future__ import annotations

import asyncio
from datetime import date

from fastapi.testclient import TestClient

from app.catalog.load import load_catalog
from app.engine.build import build_package
from app.export.to_trip import to_trip_json
from app.http_guards import DEFAULT_PARSE_RATE_CAPACITY, RateLimitMiddleware, rate_limit_tier
from app.main import app
from app.models import TripRequest
from app.nlp.parser import parse_trip_request
from app.nlp.prism_parser import parse_prism_request
from app.services.itinerary import package_warnings


# ------------------------------------------------------------------ 1. Rate-limit tier isolation

def test_parse_rate_limit_allows_85_rapid_requests_without_429(monkeypatch):
    monkeypatch.delenv('PYTEST_CURRENT_TEST', raising=False)
    monkeypatch.setenv('RATE_LIMIT_ENABLED', '1')
    assert rate_limit_tier("POST", "/api/parse-trip-request") == "parse"
    assert rate_limit_tier("POST", "/api/prism/parse-request") == "parse"
    assert rate_limit_tier("POST", "/api/speech/speak") == "parse"
    assert rate_limit_tier("POST", "/api/packages") == "heavy"
    assert rate_limit_tier("POST", "/api/package-options") == "heavy"
    assert rate_limit_tier("POST", "/api/speech/transcribe") == "heavy"
    assert DEFAULT_PARSE_RATE_CAPACITY >= 100

    async def ok_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def run_burst():
        mw = RateLimitMiddleware(ok_app)
        statuses = []
        for _ in range(85):
            seen = {}
            async def send(msg):
                if msg["type"] == "http.response.start":
                    seen["status"] = msg["status"]
            scope = {"type": "http", "method": "POST", "path": "/api/parse-trip-request", "headers": [], "client": ("127.0.0.1", 12345)}
            await mw(scope, lambda: None, send)
            statuses.append(seen["status"])
        return statuses

    statuses = asyncio.run(run_burst())
    assert all(s == 200 for s in statuses), f"Expected 85x 200, got 429s: {statuses.count(429)}"


# ------------------------------------------------------------------ 2. Legacy NLP parser fixes

def test_legacy_nlp_fixes_for_travelers_budget_duration_and_dates():
    cat = load_catalog()

    # "child 6, 350000" must NOT parse 350000 as a child age
    r1 = parse_trip_request("Japan 5 nights from BLR 10 Apr 2027, 2 adults, child 6, 350000", cat)
    assert r1["fields"]["adults"] == 2
    assert r1["fields"]["child_ages"] == [6]
    assert r1["fields"]["budget"] == 350000
    assert not any(i["code"] == "CHILD_AGE_OUT_OF_RANGE" for i in r1["issues"])

    # Bare self-correction on adults ("wait make it 3")
    r2 = parse_trip_request("Japan 5 nights, 2 adults, wait make it 3", cat)
    assert r2["fields"]["adults"] == 3

    # "3 friends"
    r3 = parse_trip_request("Thailand 4 nights from Mumbai for 3 friends", cat)
    assert r3["fields"]["adults"] == 3

    # "2+2, kids 4 and 7"
    r4 = parse_trip_request("Singapore 4 nights from Chennai, 2+2, kids 4 and 7", cat)
    assert r4["fields"]["adults"] == 2
    assert r4["fields"]["child_ages"] == [4, 7]

    # "for 2"
    r5 = parse_trip_request("Thailand for 2 from Delhi", cat)
    assert r5["fields"]["adults"] == 2

    # Hinglish "hum do, pachas hazaar"
    r6 = parse_trip_request("Thailand 4 nights from Delhi, hum do, pachas hazaar", cat)
    assert r6["fields"]["adults"] == 2
    assert r6["fields"]["budget"] == 50000

    # Dynamic days-vs-nights follow-up (NEVER hardcoded "six days")
    for days in (7, 8, 10):
        rd = parse_trip_request(f"Japan for {days} days from Mumbai", cat)
        issue = next(i for i in rd["issues"] if i["code"] == "DAYS_NOT_NIGHTS")
        assert f"{days} days" in issue["message"]
        assert "six days" not in issue["message"]
        assert f"{days - 1} or {days} nights" in issue["message"]

    # Out-of-window relative date gives friendly copy (not raw validator dump) while keeping R-REQ-4
    rf = parse_trip_request("Thailand next Friday for 4 nights from Mumbai 2 adults 1 lakh", cat, reference_date=date(2026, 12, 13))
    req4 = next(i for i in rf["issues"] if i["code"] == "R-REQ-4")
    assert "start_date must be" not in req4["message"]
    assert "Apr 2027" in req4["message"]

    # Hotel-only handoff
    rh = parse_trip_request("Just a hotel in Bangkok for 3 nights, no flights", cat)
    assert rh["ui_action"] == "SUGGEST_HOTEL_ONLY"
    assert any(i["code"] == "HOTEL_ONLY_REQUESTED" for i in rh["issues"])
    assert any(p.get("action") == "OPEN_HOTEL_ONLY" for p in rh["quick_picks"])

    # Catalog-city rescue ("Yogyakarta temples" resolves to Indonesia, not UNSUPPORTED_INTENT)
    ry = parse_trip_request("Yogyakarta temples", cat)
    assert ry["status"] != "UNSUPPORTED_INTENT"
    assert ry["fields"]["country"] == "Indonesia"

    # Singular child grammar
    rc = parse_trip_request("Japan 5 nights 2 adults 1 child aged 6 from BLR 10 Apr 2027 budget 3 lakh", cat)
    assert "1 children" not in (rc.get("concierge_reply") or "")


# ------------------------------------------------------------------ 3. PRISM NLP parser fixes

def test_prism_nlp_fixes_no_silent_bali_no_hallucinated_interests_and_full_slot_support():
    # Unsupported city never silently keeps Bali and never hallucinates interests
    r1 = parse_prism_request("Paris for 4 days", current_form={"destination": "Bali", "days": 4})
    assert r1["status"] == "NEEDS_CORRECTION"
    assert any(i["code"] == "UNSUPPORTED_LOCATION" for i in r1["issues"])
    assert "destination" not in r1["patch"]
    assert "interests" not in r1["patch"]
    assert "for Bali" not in r1["concierge_reply"]

    # "Dubai 3 nights luxury 5 star" -> min_quality=4.5, zero hallucinated shopping
    r2 = parse_prism_request("Dubai 3 nights luxury 5 star")
    assert r2["patch"]["destination"] == "Dubai"
    assert r2["patch"]["days"] == 4
    assert r2["patch"]["min_quality"] == 4.5
    assert "interests" not in r2["patch"]

    # Wheelchair accessible & pool
    r3 = parse_prism_request("Singapore hotel wheelchair accessible with a pool")
    assert r3["patch"]["destination"] == "Singapore"
    assert r3["patch"]["wheelchair_accessible_only"] is True
    assert "pool" in r3["patch"]["amenities"]
    assert "hotels with pool" in r3["concierge_reply"]

    # Children warning (never silently dropped)
    r4 = parse_prism_request("Bali 4 days for 2 adults and 1 child aged 6")
    assert r4["patch"]["adults"] == 2
    assert any(i["code"] == "CHILDREN_NOT_SUPPORTED" for i in r4["issues"])

    # Grammar fixes: "an active pace" and no "Kyoto for Kyoto"
    r5 = parse_prism_request("Kyoto 5 days active pace")
    assert "an active pace" in r5["concierge_reply"]
    assert "Kyoto for Kyoto" not in r5["concierge_reply"]


# ------------------------------------------------------------------ 4. Overnight wait warning, return transfer direction & thumbnails

def test_overnight_airport_wait_warning_and_return_transfer_direction():
    cat = load_catalog()
    req = TripRequest(
        departure_airport="BOM",
        destination_country="Thailand",
        start_date=date(2027, 4, 4),
        nights=3,
        adults=1,
        child_ages=[],
        budget=40000,
    )
    res = build_package(req, cat)
    assert res.package is not None
    waits = [w for w in package_warnings(res.package, cat) if w["code"] == "OVERNIGHT_AIRPORT_WAIT"]
    assert len(waits) == 1
    assert waits[0]["wait_minutes"] > 0
    assert waits[0]["same_day_extra_inr"] > 0
    assert waits[0]["item_id"] == "leg:arrival"

    # Stored trip export reverses return transfer direction ("from <area>", never "to <area>")
    trip_doc = to_trip_json(res.package, cat)
    transfers = [item for item in trip_doc["items"] if item["type"].lower() == "transfer"]
    assert len(transfers) >= 2
    ret_transfer = transfers[-1]
    assert " from " in ret_transfer["name"].lower()
    assert " to " not in ret_transfer["name"].lower()


def test_hotel_thumbnail_resizing_and_caching():
    cat = load_catalog()
    hotel_id = next(iter(cat.indexes.hotels_by_id.keys()))
    client = TestClient(app)

    full = client.get(f"/api/hotels/{hotel_id}/image")
    thumb = client.get(f"/api/hotels/{hotel_id}/image?w=240")
    assert full.status_code == 200
    assert thumb.status_code == 200
    assert "etag" in thumb.headers
    assert "max-age=" in thumb.headers.get("cache-control", "")
    assert len(thumb.content) < len(full.content)

    not_mod = client.get(
        f"/api/hotels/{hotel_id}/image?w=240",
        headers={"If-None-Match": thumb.headers["etag"]},
    )
    assert not_mod.status_code == 304


# ------------------------------------------------------------------ 5. PRISM ground-only booking & confirmation (V10)

def test_prism_booking_confirmation_lookup_immutability_and_reset_protection():
    client = TestClient(app)
    demo = client.get("/api/prism/demo").json()
    plan = demo["recommended"]
    prefs = demo["preferences"]

    # Save PRISM itinerary
    saved = client.post(
        "/api/prism/itineraries",
        json={"name": "Bali Ground Stay", "preferences": prefs, "selection": plan["selection"], "is_demo": False},
    )
    assert saved.status_code == 201
    itin = saved.json()
    itin_id = itin["itinerary_id"]

    # Confirm & book it
    confirmed = client.post(
        f"/api/prism/itineraries/{itin_id}/confirm",
        json={"expected_revision": itin["revision"], "traveler_name": "Aarav Sharma"},
    )
    assert confirmed.status_code == 201, confirmed.text
    receipt = confirmed.json()
    ref = receipt["reference"]
    assert len(ref) == 10 and ref.isdigit()
    assert receipt["status"] == "BOOKED"
    assert receipt["source"] == "prism"
    assert receipt["traveler_name"] == "Aarav Sharma"
    assert receipt["trip"]["destination"] == prefs["destination"]

    # Lookup via GET /api/prism/reservations/{ref}
    lookup = client.get(f"/api/prism/reservations/{ref}")
    assert lookup.status_code == 200
    assert lookup.json()["reference"] == ref
    assert lookup.json()["status"] == "BOOKED"
    assert lookup.json()["source"] == "prism"

    # Invalid & unknown references return 422 / 404
    assert client.get("/api/prism/reservations/abc").status_code == 422
    assert client.get("/api/prism/reservations/0000000000").status_code == 404

    # Booked PRISM itinerary is immutable (PATCH and /revert return 409)
    patch_resp = client.patch(
        f"/api/prism/itineraries/{itin_id}",
        json={"expected_revision": itin["revision"], "preferences": prefs, "selection": plan["selection"]},
    )
    assert patch_resp.status_code == 409
    assert patch_resp.json()["error"] == "ITINERARY_ALREADY_BOOKED"

    revert_resp = client.post(
        f"/api/prism/itineraries/{itin_id}/revert",
        json={"expected_revision": itin["revision"], "target_revision": 1},
    )
    assert revert_resp.status_code == 409
    assert revert_resp.json()["error"] == "ITINERARY_ALREADY_BOOKED"

    # Repeating confirm is idempotent and returns the same 10-digit booking reference
    again = client.post(
        f"/api/prism/itineraries/{itin_id}/confirm",
        json={"expected_revision": itin["revision"]},
    )
    assert again.status_code == 201
    assert again.json()["reference"] == ref
