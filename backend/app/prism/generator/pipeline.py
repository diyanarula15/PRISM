"""End-to-end 18-stage reproducible synthetic dataset generation pipeline for PRISM.

Profiles:
  - demo   : Preserves original 21-offer Bali regression fixture + curated multi-destination showcase (~220–260 offers)
  - full   : Preserves Bali fixture + full 6-destination realistic scale (150 canonical hotels, 450 rooms,
             ~2,400 rate plans, 180 experiences, ~360 variants, ~72k hotel quotes, ~22.5k experience quotes,
             12k+ operational events, 2,400+ isolated eval examples, 72 Travel DNA profiles)
  - stress : Full catalogue scaled to 1,000,000+ dated quote rows (explicit invocation only!)

Critical invariant: all synthetic supplier feeds flow through the actual 6 heterogeneous SupplierAdapters,
validation/normalization, and blocking-key entity resolution. Ground-truth blueprint labels are written
strictly into isolated evaluation tables after operational matching completes.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from math import ceil
import random
import sqlite3
import time
from typing import Any

from app.db import connect, create_tables
from app.lib.catalog_identity import canonical_hash, canonical_json
from app.prism import inventory as inventory_mod
from app.prism.generator.supplier_feeds import generate_supplier_feeds
from app.prism.generator.world_blueprints import DESTINATION_SPECS, build_canonical_blueprints
from app.prism.normalize import coordinates, haversine_km
from app.repositories import prism_catalogue as repo
from app.repositories.prism_intelligence import compute_supplier_trust
from app.repositories.prism_relational_sync import (
    ensure_destination,
    ensure_exchange_rates,
    ensure_supplier,
)
from app.services.prism_ingestion import ingest_batch, prepare_batch

GENERATOR_VERSION = "prism-gen-2.0.0"
DATASET_VERSION = "2027.04-v2"

PROFILE_CONFIGS: dict[str, dict[str, Any]] = {
    "demo": {
        "hotels_per_dest": 4,
        "bali_extra_hotels": 2,
        "experiences_per_dest": 5,
        "bali_extra_experiences": 2,
        "plans_per_room": 1,
        "date_days": 30,
        "op_events": 1800,
        "traveler_profiles": 24,
        "eval_target": 400,
        "stress_hotel_days": 0,
        "stress_exp_days": 0,
    },
    "full": {
        "hotels_per_dest": 25,
        "bali_extra_hotels": 21,  # 21 synthetic + 4 Bali fixture = 25 Bali -> 150 total canonical hotels
        "experiences_per_dest": 30,
        "bali_extra_experiences": 24,  # 24 synthetic + 6 Bali fixture = 30 Bali -> 180 total canonical experiences
        "plans_per_room": 2,
        "date_days": 30,
        "op_events": 12500,
        "traveler_profiles": 72,
        "eval_target": 2400,
        "stress_hotel_days": 0,
        "stress_exp_days": 0,
    },
    "stress": {
        "hotels_per_dest": 25,
        "bali_extra_hotels": 21,
        "experiences_per_dest": 30,
        "bali_extra_experiences": 24,
        "plans_per_room": 2,
        "date_days": 30,
        "op_events": 15000,
        "traveler_profiles": 72,
        "eval_target": 2400,
        "stress_hotel_days": 365,  # ~2,400 rate plans * 365 = ~876,000 hotel quotes
        "stress_exp_days": 280,    # ~750 exp listings * 280 = ~210,000 exp quotes -> ~1,086,000+ dated quotes!
    },
}

TRAVELER_ARCHETYPES: list[tuple[str, str, int, int, str, float, float, float, float, dict[str, float], dict[str, Any]]] = [
    ("budget_traveler", "Budget Explorer", 18000, 42000, "active", 0.4, 0.3, 0.85, 0.75,
     {"culture": 0.8, "food": 0.9, "nature": 0.7, "shopping": 0.5}, {"max_price_sensitivity": "high"}),
    ("luxury_traveler", "Luxury Connoisseur", 120000, 350000, "relaxed", 0.9, 0.98, 0.4, 0.25,
     {"wellness": 0.95, "relaxation": 0.95, "food": 0.85, "architecture": 0.75}, {"min_quality": 4.5}),
    ("adventure_enthusiast", "Trail & Surf Seeker", 35000, 90000, "active", 0.6, 0.45, 0.95, 0.6,
     {"adventure": 1.0, "nature": 0.95, "culture": 0.45}, {"physical_intensity": "high"}),
    ("cultural_explorer", "Heritage & Arts Curator", 40000, 110000, "balanced", 0.75, 0.65, 0.75, 0.5,
     {"culture": 1.0, "history": 0.95, "architecture": 0.9, "food": 0.65}, {}),
    ("food_oriented", "Culinary Wanderer", 45000, 100000, "balanced", 0.65, 0.65, 0.7, 0.7,
     {"food": 1.0, "culture": 0.8, "shopping": 0.6, "nightlife": 0.6}, {}),
    ("relaxed_traveler", "Slow Wellness Escaper", 55000, 140000, "relaxed", 0.85, 0.85, 0.35, 0.2,
     {"relaxation": 1.0, "wellness": 0.95, "nature": 0.75}, {"max_daily_outings": 1}),
    ("family_traveler", "Family Holiday Planner", 65000, 180000, "balanced", 0.9, 0.8, 0.5, 0.5,
     {"family": 1.0, "nature": 0.8, "culture": 0.7, "food": 0.6}, {"min_room_occupancy": 4}),
    ("short_stay", "Weekend Sprint Traveler", 30000, 85000, "active", 0.5, 0.6, 0.8, 0.7,
     {"architecture": 0.85, "food": 0.85, "nightlife": 0.75, "shopping": 0.65}, {"max_days": 3}),
    ("flexible_traveler", "Spontaneous Nomad", 35000, 95000, "balanced", 0.95, 0.55, 0.8, 0.65,
     {"nature": 0.75, "culture": 0.75, "food": 0.75, "adventure": 0.7}, {"refundable_preferred": True}),
    ("accessibility_required", "Accessible Comfort Traveler", 60000, 160000, "relaxed", 0.9, 0.9, 0.15, 0.3,
     {"culture": 0.85, "food": 0.8, "relaxation": 0.9, "architecture": 0.75},
     {"wheelchair_accessible": True, "step_free_preferred": True}),
    ("refundable_priority", "Zero-Risk Flexible Planner", 50000, 130000, "balanced", 1.0, 0.75, 0.6, 0.5,
     {"culture": 0.8, "nature": 0.8, "relaxation": 0.75}, {"refundable_only": True}),
    ("low_transport_burden", "Walkable Stay-Gravity Fan", 55000, 145000, "balanced", 0.8, 0.8, 0.65, 0.4,
     {"culture": 0.85, "food": 0.85, "architecture": 0.8, "shopping": 0.7}, {"max_daily_travel_minutes": 60}),
]

# Supplier operational behavior distributions for synthetic Trust Radar generation.
SUPPLIER_BEHAVIOR: dict[str, dict[str, Any]] = {
    "Nomad Local Direct": {
        "weight": 0.22,
        "probs": {
            "search_succeeded": 0.34, "quote_returned": 0.36, "booking_confirmation_succeeded": 0.22,
            "price_changed_revalidation": 0.015, "availability_changed": 0.015, "timeout": 0.01,
            "search_failed": 0.01, "malformed_response": 0.005, "booking_confirmation_failed": 0.01,
            "cancellation_policy_discrepancy": 0.015,
        },
        "latency_range": (75, 220),
    },
    "Kaleido Experiences": {
        "weight": 0.19,
        "probs": {
            "search_succeeded": 0.32, "quote_returned": 0.36, "booking_confirmation_succeeded": 0.20,
            "price_changed_revalidation": 0.025, "availability_changed": 0.03, "timeout": 0.02,
            "search_failed": 0.015, "malformed_response": 0.01, "booking_confirmation_failed": 0.01,
            "cancellation_policy_discrepancy": 0.01,
        },
        "latency_range": (95, 310),
    },
    "AtlasBed Wholesale": {
        "weight": 0.21,
        "probs": {
            "search_succeeded": 0.30, "quote_returned": 0.34, "booking_confirmation_succeeded": 0.17,
            "price_changed_revalidation": 0.06, "availability_changed": 0.04, "timeout": 0.03,
            "search_failed": 0.02, "malformed_response": 0.01, "booking_confirmation_failed": 0.015,
            "cancellation_policy_discrepancy": 0.015,
        },
        "latency_range": (140, 480),
    },
    "Horizon GDS Connect": {
        "weight": 0.16,
        "probs": {
            "search_succeeded": 0.27, "quote_returned": 0.31, "booking_confirmation_succeeded": 0.14,
            "price_changed_revalidation": 0.065, "availability_changed": 0.05, "timeout": 0.065,
            "search_failed": 0.035, "malformed_response": 0.025, "booking_confirmation_failed": 0.02,
            "cancellation_policy_discrepancy": 0.02,
        },
        "latency_range": (220, 890),
    },
    "BazaarStays Direct": {
        "weight": 0.17,
        "probs": {
            "search_succeeded": 0.26, "quote_returned": 0.30, "booking_confirmation_succeeded": 0.13,
            "price_changed_revalidation": 0.11, "availability_changed": 0.07, "timeout": 0.03,
            "search_failed": 0.025, "malformed_response": 0.015, "booking_confirmation_failed": 0.02,
            "cancellation_policy_discrepancy": 0.04,
        },
        "latency_range": (130, 450),
    },
    "Meridian Rooms & Tours": {
        "weight": 0.05,  # Intentionally lower volume + policy discrepancies to test Bayesian shrinkage!
        "probs": {
            "search_succeeded": 0.24, "quote_returned": 0.28, "booking_confirmation_succeeded": 0.13,
            "price_changed_revalidation": 0.08, "availability_changed": 0.06, "timeout": 0.04,
            "search_failed": 0.03, "malformed_response": 0.03, "booking_confirmation_failed": 0.03,
            "cancellation_policy_discrepancy": 0.08,
        },
        "latency_range": (180, 620),
    },
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _seed_destinations_and_transport(conn: sqlite3.Connection, now: str) -> dict[str, str]:
    ensure_exchange_rates(conn)
    dest_ids: dict[str, str] = {}
    transport_rates = {
        "bali": (40, 26, 450),
        "bangkok": (50, 22, 380),
        "singapore": (120, 45, 750),
        "dubai": (150, 52, 900),
        "kyoto": (140, 58, 850),
        "jaipur": (30, 18, 320),
    }
    for spec in DESTINATION_SPECS:
        did, _ = ensure_destination(conn, spec["name"], now)
        dest_ids[spec["slug"]] = did
        base_f, per_km, shuttle_f = transport_rates[spec["slug"]]
        for mode, cap, struct, bf, pk, fc in (
            ("car_taxi", 4, "hybrid", base_f, per_km, None),
            ("shuttle", 8, "fixed", 0, 0, shuttle_f),
            ("transit", 50, "fixed", 0, 0, max(40, shuttle_f // 5)),
            ("walking", 10, "free", 0, 0, 0),
        ):
            conn.execute(
                """INSERT OR REPLACE INTO prism_transport_options
                   (option_id, destination_id, mode, capacity, pricing_structure,
                    base_fare_inr, per_km_inr, fixed_cost_inr, service_start_minute, service_end_minute, active)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 360, 1380, 1)""",
                (f"tr-{spec['slug']}-{mode}", did, mode, cap, struct, bf, pk, fc),
            )
    return dest_ids


def _seed_operating_hours_and_routes(conn: sqlite3.Connection, reference_date: str, now: str) -> dict[str, int]:
    """Populate realistic operating hours + cached neighborhood hotel->attraction route estimates."""
    exp_rows = conn.execute(
        "SELECT experience_group_id, destination_id, location_id, experience_category, lat, lng "
        "FROM prism_experience_groups WHERE active_status = 'active'"
    ).fetchall()
    dest_tz = {
        r["destination_id"]: r["timezone"]
        for r in conn.execute("SELECT destination_id, timezone FROM prism_destinations").fetchall()
    }
    op_rows = []
    for idx, er in enumerate(exp_rows):
        tz = dest_tz.get(er["destination_id"], "UTC")
        is_evening = er["experience_category"] == "evening_entertainment"
        mon_closed = er["experience_category"] == "museum_visit" and idx % 2 == 0
        for wd in range(7):
            closed = int(mon_closed and wd == 0)
            op_m = None if closed else (960 if is_evening else 540)
            cl_m = None if closed else (1200 if is_evening else 1080)
            op_rows.append((
                "experience_group", er["experience_group_id"], wd, op_m, cl_m, closed, None, None, tz
            ))
    if op_rows:
        conn.execute("DELETE FROM prism_operating_hours")
        conn.executemany(
            """INSERT INTO prism_operating_hours
               (entity_type, entity_id, weekday, open_minute, close_minute, is_closed, exception_date, seasonal_note, timezone)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            op_rows,
        )

    # Cache representative hotel -> nearby/same-destination attraction route estimates (NOT an N^2 full matrix!)
    hotel_locs = conn.execute(
        "SELECT location_id, destination_id, latitude, longitude FROM prism_locations "
        "WHERE location_type = 'hotel' AND latitude IS NOT NULL AND longitude IS NOT NULL"
    ).fetchall()
    attr_locs = conn.execute(
        "SELECT location_id, destination_id, latitude, longitude FROM prism_locations "
        "WHERE location_type = 'attraction' AND latitude IS NOT NULL AND longitude IS NOT NULL"
    ).fetchall()
    attrs_by_dest: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for a in attr_locs:
        attrs_by_dest[a["destination_id"]].append(a)

    # Each destination's own taxi tariff (flag fall per ride + per km), as stored by _seed_destinations_and_transport.
    taxi_tariffs = {
        r["destination_id"]: (int(r["base_fare_inr"] or 0), int(r["per_km_inr"]))
        for r in conn.execute(
            "SELECT destination_id, base_fare_inr, per_km_inr FROM prism_transport_options "
            "WHERE mode = 'car_taxi' AND active = 1 AND per_km_inr > 0"
        ).fetchall()
    }
    route_rows = []
    expires = f"{(date.fromisoformat(reference_date) + timedelta(days=45)).isoformat()}T00:00:00Z"
    for h in hotel_locs:
        base_fare, per_km = taxi_tariffs.get(h["destination_id"], (0, 26))
        d_attrs = attrs_by_dest.get(h["destination_id"], [])
        # Cache up to 8 closest attractions per hotel so Stay Gravity & KG NEAR edges are grounded without N^2 bloat.
        scored = sorted(
            d_attrs,
            key=lambda a: haversine_km((h["latitude"], h["longitude"]), (a["latitude"], a["longitude"])),
        )[:8]
        for a in scored:
            dist_km = haversine_km((h["latitude"], h["longitude"]), (a["latitude"], a["longitude"]))
            road_km = dist_km * 1.25
            dist_m = int(round(road_km * 1000))
            dur_min = max(3, ceil(60.0 * road_km / 30.0))
            cost_inr = base_fare + int(round(road_km * per_km))
            route_rows.append((
                h["location_id"], a["location_id"], "car_taxi", dist_m, dur_min, cost_inr,
                "INR", "daytime", "haversine_road_uplift", "prism_estimator", 1,
                f"{reference_date}T00:00:00Z", expires,
                canonical_json({"road_uplift": 1.25, "assumed_speed_kmh": 30, "uncertainty_pct": 20,
                                "base_fare_inr": base_fare, "per_km_inr": per_km}),
            ))
    if route_rows:
        conn.executemany(
            """INSERT OR IGNORE INTO prism_route_estimates
               (origin_location_id, destination_location_id, transport_mode, distance_meters,
                estimated_duration_minutes, estimated_cost_inr, currency, applicable_time_window,
                estimation_method, source, is_estimated, observed_at, expires_at, uncertainty_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            route_rows,
        )
    return {"operating_hours": len(op_rows), "route_estimates": len(route_rows)}


def _seed_contextual_observations(conn: sqlite3.Connection, dest_ids: dict[str, str], reference_date: str, now: str) -> int:
    """Generate explicitly synthetic Experience Reality Check observations across all 6 destinations."""
    ref = date.fromisoformat(reference_date)
    w_start = ref.isoformat()
    w_end = (ref + timedelta(days=30)).isoformat()
    templates = [
        ("weather_forecast", "moderate", {"condition": "afternoon_showers", "rain_probability_pct": 45, "temp_c": 31, "advisory": "Schedule outdoor trails before 14:00."}, 0.78),
        ("crowd_estimate", "high", {"peak_window": "10:30-15:00", "crowd_index": 82, "tip": "Arrive before 09:00 or book priority entry."}, 0.84),
        ("seasonal_condition", "info", {"season": "shoulder_spring", "daylight_hours": 12.2, "note": "Pleasant morning temperatures for walking tours."}, 0.90),
        ("opening_hour_change", "moderate", {"note": "Extended Friday sunset hours until 20:00 at major cultural venues."}, 0.88),
        ("accessibility_notice", "info", {"wheelchair_paths": "main_courtyards_only", "stairs_warning": "Upper terraces require steps."}, 0.85),
        ("temporary_closure", "high", {"closed_weekday": "Monday", "note": "Scheduled conservation maintenance on selected indoor galleries."}, 0.92),
        ("transport_disruption", "moderate", {"window": "17:00-19:30", "delay_factor": 1.35, "note": "Evening commuter congestion along central arterial corridors."}, 0.76),
    ]
    rows = []
    for slug, did in dest_ids.items():
        exps = conn.execute(
            "SELECT experience_group_id, location_id FROM prism_experience_groups WHERE destination_id = ? LIMIT 7",
            (did,),
        ).fetchall()
        for idx, (otype, sev, val, conf) in enumerate(templates):
            exp_id = exps[idx]["experience_group_id"] if idx < len(exps) else None
            loc_id = exps[idx]["location_id"] if idx < len(exps) else None
            rows.append((
                did, loc_id, exp_id, otype, w_start, w_end, sev,
                canonical_json({**val, "destination": slug, "simulated": True}),
                "prism_simulated_context_v1", conf, 1, now, f"{w_end}T23:59:59Z",
            ))
    conn.executemany(
        """INSERT INTO prism_contextual_observations
           (destination_id, location_id, experience_group_id, observation_type, valid_from, valid_until,
            severity, value_json, source, confidence, is_synthetic, observed_at, expires_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )
    return len(rows)


def _seed_traveler_profiles(conn: sqlite3.Connection, count: int, seed: int, now: str) -> int:
    rng = random.Random(seed + 505)
    for idx in range(count):
        arch, base_label, bmin, bmax, pace, flex, comf, walk, crowd, weights, hard = TRAVELER_ARCHETYPES[idx % len(TRAVELER_ARCHETYPES)]
        tier = (idx // len(TRAVELER_ARCHETYPES)) + 1
        pid = f"prof-{arch[:12]}-{idx + 1:03d}"
        jitter_min = max(12000, int(round(bmin * rng.uniform(0.9, 1.15) / 1000.0) * 1000))
        jitter_max = max(jitter_min + 10000, int(round(bmax * rng.uniform(0.9, 1.15) / 1000.0) * 1000))
        conn.execute(
            """INSERT OR REPLACE INTO prism_traveler_profiles
               (profile_id, profile_owner_id, profile_name, archetype, preferred_currency,
                budget_min_inr, budget_max_inr, travel_pace, flexibility_preference,
                comfort_preference, walking_tolerance, crowd_tolerance,
                adventure_preference, cultural_interest, relaxation_preference, food_interest,
                accessibility_requirements_json, hard_constraints_json, profile_version,
                learning_consent, consent_updated_at, retention_policy,
                is_synthetic, created_at, updated_at)
               VALUES (?, NULL, ?, ?, 'INR', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, 'profile_retained', 1, ?, ?)""",
            (
                pid,
                f"{base_label} #{tier}",
                arch,
                jitter_min,
                jitter_max,
                pace,
                round(min(1.0, max(0.0, flex + rng.uniform(-0.08, 0.08))), 2),
                round(min(1.0, max(0.0, comf + rng.uniform(-0.08, 0.08))), 2),
                round(min(1.0, max(0.0, walk + rng.uniform(-0.08, 0.08))), 2),
                round(min(1.0, max(0.0, crowd + rng.uniform(-0.08, 0.08))), 2),
                weights.get("adventure", 0.35),
                weights.get("culture", 0.5),
                weights.get("relaxation", 0.5),
                weights.get("food", 0.5),
                canonical_json({"wheelchair_accessible": bool(hard.get("wheelchair_accessible"))}),
                canonical_json(hard),
                now,
                now,
                now,
            ),
        )
        for cat, w in weights.items():
            conn.execute(
                """INSERT OR REPLACE INTO prism_traveler_interest_weights
                   (profile_id, interest_category, weight, explicit_override, updated_at)
                   VALUES (?, ?, ?, 1, ?)""",
                (pid, cat, round(min(1.0, max(0.1, w + rng.uniform(-0.05, 0.05))), 2), now),
            )
        conn.execute(
            """INSERT INTO prism_preference_feedback
               (profile_id, signal_type, target_entity_type, target_entity_id, payload_json, created_at)
               VALUES (?, 'chosen_objective', 'objective', ?, ?, ?)""",
            (
                pid,
                "Budget Optimized" if arch == "budget_traveler" else "Experience First" if arch in ("luxury_traveler", "adventure_enthusiast") else "Balanced",
                canonical_json({"synthetic": True, "archetype": arch}),
                now,
            ),
        )
    return count


def _seed_operational_events(
    conn: sqlite3.Connection,
    dest_ids: dict[str, str],
    total_events: int,
    reference_date: str,
    seed: int,
    now: str,
) -> dict[str, int]:
    """Generate realistic, explicitly synthetic operational & quote revalidation history."""
    rng = random.Random(seed + 707)
    ref_dt = datetime.fromisoformat(f"{reference_date}T00:00:00+00:00")
    sup_rows = conn.execute("SELECT supplier_id, name FROM prism_suppliers WHERE active = 1").fetchall()
    sup_id_by_name = {r["name"]: r["supplier_id"] for r in sup_rows}
    offers_by_sup: dict[str, list[str]] = defaultdict(list)
    for r in conn.execute("SELECT supplier_id, offer_id FROM prism_offers WHERE active = 1 AND supplier_id IS NOT NULL").fetchall():
        offers_by_sup[r["supplier_id"]].append(r["offer_id"])

    dest_list = list(dest_ids.items())
    op_rows = []
    reval_rows = []

    for sname, cfg in SUPPLIER_BEHAVIOR.items():
        sid = sup_id_by_name.get(sname)
        if not sid:
            continue
        n_sup = max(25, int(round(total_events * cfg["weight"])))
        ev_types = list(cfg["probs"].keys())
        ev_weights = list(cfg["probs"].values())
        lat_lo, lat_hi = cfg["latency_range"]
        sup_offers = offers_by_sup.get(sid) or ["sample-offer"]

        for i in range(n_sup):
            # Give Meridian a deliberately low-sample Jaipur slice (only ~12 events) to test small-sample Trust Radar!
            if sname == "Meridian Rooms & Tours" and i < 12:
                d_slug, d_id = "jaipur", dest_ids["jaipur"]
            elif sname == "Meridian Rooms & Tours":
                non_jp = [pair for pair in dest_list if pair[0] != "jaipur"]
                d_slug, d_id = non_jp[i % len(non_jp)]
            else:
                d_slug, d_id = dest_list[i % len(dest_list)]

            etype = rng.choices(ev_types, weights=ev_weights, k=1)[0]
            # Destination-specific reliability skew: AtlasBed performs even stronger in Singapore & Dubai
            if sname == "AtlasBed Wholesale" and d_slug in ("singapore", "dubai") and etype in ("timeout", "price_changed_revalidation") and rng.random() < 0.65:
                etype = "quote_returned"

            occ_ts = (ref_dt - timedelta(days=rng.randint(1, 60), minutes=rng.randint(0, 1439))).isoformat(timespec="seconds")
            oid = sup_offers[i % len(sup_offers)]
            lat_ms = rng.randint(lat_lo, lat_hi) if etype != "timeout" else rng.randint(4500, 10000)
            p_delta = rng.choice([250, 450, 800, -150]) if etype == "price_changed_revalidation" else None
            op_rows.append((
                sid, d_id, etype, oid, lat_ms, p_delta,
                "504" if etype == "timeout" else "500" if etype in ("search_failed", "malformed_response") else "200",
                canonical_json({"synthetic_distribution": sname, "destination": d_slug}),
                1, occ_ts,
            ))

            if etype in ("quote_returned", "price_changed_revalidation", "availability_changed", "cancellation_policy_discrepancy") and i % 6 == 0:
                orig_p = rng.randint(2500, 14000)
                if etype == "price_changed_revalidation":
                    upd_p = max(1000, orig_p + (p_delta or 300))
                    out_cls = "price_increased" if upd_p > orig_p else "price_decreased"
                    avail_r = "available"
                    pol_c = 0
                elif etype == "availability_changed":
                    upd_p = orig_p
                    out_cls = "unavailable"
                    avail_r = "sold_out"
                    pol_c = 0
                elif etype == "cancellation_policy_discrepancy":
                    upd_p = orig_p
                    out_cls = "policy_changed"
                    avail_r = "available"
                    pol_c = 1
                else:
                    upd_p = orig_p
                    out_cls = "confirmed_unchanged"
                    avail_r = "available"
                    pol_c = 0
                reval_rows.append((
                    sid, oid, 1, 2 if out_cls != "confirmed_unchanged" else 1,
                    orig_p, upd_p, avail_r, pol_c, out_cls, 1, occ_ts,
                ))

    conn.executemany(
        """INSERT INTO prism_supplier_operational_events
           (supplier_id, destination_id, event_type, offer_id, latency_ms, price_delta_inr,
            status_code, details_json, is_synthetic, occurred_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        op_rows,
    )
    conn.executemany(
        """INSERT INTO prism_quote_revalidation_events
           (supplier_id, offer_id, original_quote_version, revalidated_quote_version,
            original_price_inr, updated_price_inr, availability_result, policy_changed,
            outcome_class, is_synthetic, revalidated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        reval_rows,
    )
    return {"operational_events": len(op_rows), "revalidation_events": len(reval_rows)}


def _assign_split(entity_key: str, dest_slug: str, suppliers: tuple[str, str]) -> str:
    """Deterministic entity-disjoint split + destination/supplier held-out subsets."""
    if dest_slug == "jaipur":
        return "held_out_destination"
    if "horizon_gds" in suppliers:
        return "held_out_supplier"
    bucket = int(hashlib.sha256(entity_key.encode()).hexdigest()[:8], 16) % 10
    if bucket < 6:
        return "train"
    if bucket < 8:
        return "validation"
    return "test"


def _seed_isolated_eval_dataset(
    conn: sqlite3.Connection,
    ground_truth: dict[str, Any],
    dest_ids: dict[str, str],
    target_count: int,
    seed: int,
    now: str,
) -> dict[str, int]:
    """Write isolated ground-truth match examples & ranking cases strictly AFTER operational matching."""
    rng = random.Random(seed + 909)
    seen_pairs: set[tuple[str, str, str]] = set()
    rows: list[tuple] = []

    def _add(etype: str, lid: str, rid: str, expected: str, diff: str, split: str, dest: str, held_out: str | None, note: str) -> None:
        a, b = sorted((lid, rid))
        if a == b or (etype, a, b) in seen_pairs:
            return
        seen_pairs.add((etype, a, b))
        ex_id = f"ex-{etype[0]}-{len(rows) + 1:05d}"
        rows.append((ex_id, etype, a, b, expected, "synthetic_generator", diff, split, dest, held_out, note, now))

    hotels_by_bp = ground_truth["hotels_by_bp"]
    rooms_by_bp = ground_truth["rooms_by_bp"]
    exps_by_bp = ground_truth["exps_by_bp"]
    variants_by_bp = ground_truth["variants_by_bp"]

    # 1. Hotel positive pairs across suppliers
    reps_by_dest: dict[str, list[dict]] = defaultdict(list)
    twins_by_dest: dict[str, list[dict]] = defaultdict(list)
    for bp_id, recs in sorted(hotels_by_bp.items()):
        if not recs:
            continue
        by_sup: dict[str, dict] = {}
        for r in recs:
            by_sup.setdefault(r["supplier"], r)
        sup_recs = list(by_sup.values())
        reps_by_dest[sup_recs[0]["dest"]].append(sup_recs[0])
        if sup_recs[0].get("is_hard_neg_twin"):
            twins_by_dest[sup_recs[0]["dest"]].append(sup_recs[0])
        for i in range(len(sup_recs)):
            for j in range(i + 1, len(sup_recs)):
                a, b = sup_recs[i], sup_recs[j]
                diff = b["diff"] if b["diff"] != "exact_match" else a["diff"]
                expected = "ambiguous" if diff == "missing_or_rounded_coords" else "merge"
                split = _assign_split(bp_id, a["dest"], (a["supplier"], b["supplier"]))
                _add("hotel", a["offer_id"], b["offer_id"], expected, diff, split, a["dest"],
                     a["dest"] if split == "held_out_destination" else "horizon_gds" if split == "held_out_supplier" else None,
                     f"Same canonical hotel across {a['supplier']} and {b['supplier']} ({diff}).")

    # 2. Hotel hard negative pairs (same destination, distinct properties, including same-prefix twins!)
    for dest, d_reps in sorted(reps_by_dest.items()):
        for idx_a in range(len(d_reps)):
            for step in (1, 2, 5, 12):
                idx_b = (idx_a + step) % len(d_reps)
                if idx_a == idx_b:
                    continue
                a, b = d_reps[idx_a], d_reps[idx_b]
                if a["bp_hotel_id"] == b["bp_hotel_id"]:
                    continue
                is_twin = (a["is_hard_neg_twin"] or b["is_hard_neg_twin"])
                diff = "hard_negative_similar_name" if is_twin else "conflicting_coords"
                split = _assign_split(f"{a['bp_hotel_id']}|{b['bp_hotel_id']}", dest, (a["supplier"], b["supplier"]))
                _add("hotel", a["offer_id"], b["offer_id"], "separate", diff, split, dest,
                     dest if split == "held_out_destination" else None,
                     "Distinct properties in same destination (hard negative)." if is_twin else "Separate properties in same destination.")

    # 3. Room equivalence positive pairs (same canonical room across suppliers) & hard negative room traps (same hotel, different room!)
    rooms_by_hotel_bp: dict[str, list[dict]] = defaultdict(list)
    for bp_rid, recs in sorted(rooms_by_bp.items()):
        if not recs:
            continue
        by_sup = {}
        for r in recs:
            by_sup.setdefault(r["supplier"], r)
        sup_recs = list(by_sup.values())
        rooms_by_hotel_bp[sup_recs[0]["bp_hotel_id"]].append(sup_recs[0])
        for i in range(len(sup_recs)):
            for j in range(i + 1, min(len(sup_recs), i + 3)):
                a, b = sup_recs[i], sup_recs[j]
                split = _assign_split(a["bp_hotel_id"], a["dest"], (a["supplier"], b["supplier"]))
                _add("room", a["offer_id"], b["offer_id"], "equivalent", "exact_match", split, a["dest"], None,
                     "Same canonical room category, bed, and occupancy across suppliers.")

    for bp_hid, rlist in sorted(rooms_by_hotel_bp.items()):
        for i in range(len(rlist)):
            for j in range(i + 1, len(rlist)):
                a, b = rlist[i], rlist[j]
                diff = "room_occupancy_trap" if (i + j) % 2 == 0 else "room_bed_trap"
                split = _assign_split(bp_hid, a["dest"], (a["supplier"], b["supplier"]))
                _add("room", a["offer_id"], b["offer_id"], "different", diff, split, a["dest"], None,
                     "Same hotel property but materially different room bed/occupancy/category.")

    # 4. Experience equivalence (same variant across suppliers), different_inclusions (v0 vs v1 same attraction), and different attractions!
    exps_by_dest: dict[str, list[dict]] = defaultdict(list)
    for bp_vid, recs in sorted(variants_by_bp.items()):
        for i in range(len(recs)):
            for j in range(i + 1, len(recs)):
                a, b = recs[i], recs[j]
                split = _assign_split(a["bp_exp_id"], a["dest"], (a["supplier"], b["supplier"]))
                _add("experience", a["offer_id"], b["offer_id"], "equivalent", "exact_match", split, a["dest"], None,
                     "Same attraction and identical variant inclusions across suppliers.")

    for bp_eid, recs in sorted(exps_by_bp.items()):
        if not recs:
            continue
        v0 = [r for r in recs if r["v_idx"] == 0]
        v1 = [r for r in recs if r["v_idx"] == 1]
        exps_by_dest[recs[0]["dest"]].append(recs[0])
        for a in v0:
            for b in v1:
                split = _assign_split(bp_eid, a["dest"], (a["supplier"], b["supplier"]))
                _add("experience", a["offer_id"], b["offer_id"], "different_inclusions", "experience_bundle", split, a["dest"], None,
                     "Same core attraction but basic admission vs guided/transfer/meal bundle.")

    for dest, elist in sorted(exps_by_dest.items()):
        for i in range(len(elist)):
            for step in (1, 3):
                j = (i + step) % len(elist)
                if i == j:
                    continue
                a, b = elist[i], elist[j]
                split = _assign_split(f"{a['bp_exp_id']}|{b['bp_exp_id']}", dest, (a["supplier"], b["supplier"]))
                _add("experience", a["offer_id"], b["offer_id"], "different", "experience_variant", split, dest, None,
                     "Different attractions in the same destination.")

    # Trim gently if far above target only on demo, keep all >= target_count on full!
    if target_count <= 500 and len(rows) > target_count:
        rng.shuffle(rows)
        rows = rows[:target_count]

    conn.executemany(
        """INSERT OR IGNORE INTO prism_eval_match_examples
           (example_id, entity_type, left_record_id, right_record_id, expected_class,
            ground_truth_source, difficulty_category, dataset_split, destination_slug,
            held_out_group, labeling_notes, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )

    # Ranking evaluation cases: strictly property-disjoint across train / validation / test (FR-18.02, AC-24.01).
    # Zero canonical_id or offer_id overlap across splits; ineligible offers strictly labeled relevance = 0 (AC-24.02).
    sup_trust_by_name: dict[str, float] = {}
    for trow in conn.execute(
        """SELECT s.name,
                  COUNT(*) AS total,
                  SUM(CASE WHEN e.event_type IN ('search_succeeded', 'quote_returned', 'booking_confirmation_succeeded') THEN 1 ELSE 0 END) AS ok_cnt
           FROM prism_suppliers s
           LEFT JOIN prism_supplier_operational_events e ON e.supplier_id = s.supplier_id
           GROUP BY s.supplier_id, s.name"""
    ).fetchall():
        tot = int(trow["total"] or 0)
        ok = int(trow["ok_cnt"] or 0)
        sup_trust_by_name[trow["name"]] = (ok + 0.72 * 50.0) / (tot + 50.0) if tot > 0 else 0.72

    def _is_offer_eligible(off: dict[str, Any], available_col: int) -> bool:
        # Exact parity with _Planner._offer_violations + _room_count (available, INR price, quality>=3, valid coords, room occupancy)
        price = off.get("total_price")
        qual = off.get("quality")
        occ = (off.get("room") or {}).get("occupancy")
        return bool(
            available_col == 1
            and off.get("available") is True
            and off.get("currency", "INR") == "INR"
            and isinstance(price, int)
            and not isinstance(price, bool)
            and price > 0
            and isinstance(qual, (int, float))
            and not isinstance(qual, bool)
            and 3.0 <= float(qual) <= 5.0
            and coordinates(off) is not None
            and isinstance(occ, int)
            and not isinstance(occ, bool)
            and occ > 0
        )

    def _select_diverse_candidates(
        prop_ids: list[str],
        offers_by_prop: dict[str, list[tuple[str, dict[str, Any], bool]]],
        *,
        max_cands: int = 8,
        include_one_ineligible: bool = True,
    ) -> list[tuple[str, dict[str, Any], bool]]:
        selected: list[tuple[str, dict[str, Any], bool]] = []
        seen_ids: set[str] = set()
        ineligible_pool: list[tuple[str, dict[str, Any], bool]] = []
        # Pass 1: pick up to 2 diverse eligible offers per property (preferring contrast on refundable/meal/price)
        for pid in prop_ids:
            elig = [entry for entry in offers_by_prop.get(pid, []) if entry[2]]
            inelig = [entry for entry in offers_by_prop.get(pid, []) if not entry[2]]
            ineligible_pool.extend(inelig)
            if not elig:
                continue
            elig.sort(key=lambda e: (int(e[1]["total_price"]), e[0]))
            cheapest = elig[0]
            selected.append(cheapest)
            seen_ids.add(cheapest[0])
            # Add a contrasting plan from same property (refundable or meal-inclusive or higher tier) if available
            contrast = next(
                (
                    e for e in reversed(elig)
                    if e[0] not in seen_ids
                    and (e[1].get("refundable") != cheapest[1].get("refundable") or e[1].get("meal") != cheapest[1].get("meal"))
                ),
                None,
            )
            if contrast is not None:
                selected.append(contrast)
                seen_ids.add(contrast[0])
        # Pass 2: fill remaining slots if needed from additional offers within the SAME split's properties
        if len(selected) < max_cands:
            for pid in prop_ids:
                for entry in sorted(offers_by_prop.get(pid, []), key=lambda e: (not e[2], int(e[1].get("total_price") or 10**9), e[0])):
                    if entry[2] and entry[0] not in seen_ids:
                        selected.append(entry)
                        seen_ids.add(entry[0])
                        if len(selected) >= max_cands:
                            break
                if len(selected) >= max_cands:
                    break
        # Trim to deterministic price-spread subset of up to max_cands eligible offers
        if len(selected) > max_cands:
            selected.sort(key=lambda e: (int(e[1]["total_price"]), e[0]))
            step = (len(selected) - 1) / float(max_cands - 1)
            picked_idx = [int(round(i * step)) for i in range(max_cands)]
            selected = [selected[i] for i in dict.fromkeys(picked_idx)]
        # Optionally append 1 ineligible offer from the SAME split's properties (strictly labeled relevance=0)
        if include_one_ineligible and ineligible_pool:
            inel = sorted(ineligible_pool, key=lambda e: e[0])[0]
            if inel[0] not in seen_ids:
                if len(selected) >= max_cands:
                    selected = selected[: max_cands - 1]
                selected.append(inel)
        return selected

    def _grade_candidates(
        entries: list[tuple[str, dict[str, Any], bool]],
        objective: str,
        case_rng: random.Random,
    ) -> dict[str, int]:
        obj_weights = {
            "Budget Optimized": (0.38, 0.26, 0.14, 0.12, 0.10),
            "Balanced": (0.30, 0.30, 0.16, 0.14, 0.10),
            "Experience First": (0.20, 0.36, 0.16, 0.14, 0.14),
            "Low Transport": (0.28, 0.30, 0.18, 0.14, 0.10),
        }
        w_price, w_qual, w_ref, w_trust, w_meal = obj_weights.get(objective, (0.22, 0.34, 0.18, 0.14, 0.12))
        elig_prices = [int(off["total_price"]) for _, off, ok in entries if ok]
        best_p = min(elig_prices) if elig_prices else 1

        raw_scores: dict[str, float] = {}
        judgments: dict[str, int] = {}
        for oid, off, ok in entries:
            if not ok:
                # AC-24.02: Ineligible/unverified offers NEVER receive positive relevance!
                judgments[oid] = 0
                continue
            price_parity = min(1.0, best_p / float(off["total_price"]))
            # Stretch effective eligible quality band [3.0..5.0] -> [0.0..1.0] so guest quality carries realistic utility vs price
            q_norm = max(0.0, min(1.0, (float(off["quality"]) - 3.0) / 2.0))
            ref_val = 1.0 if off.get("refundable") is True else (0.0 if off.get("refundable") is False else 0.45)
            trust_val = sup_trust_by_name.get(off.get("supplier") or "", float(off.get("reliability") or 0.72))
            meal_raw = str(off.get("meal") or "").strip().lower()
            meal_val = 1.0 if (meal_raw and meal_raw not in {"none", "room_only", "room only", "no meal", "n/a"}) else 0.0
            jitter = case_rng.uniform(-0.02, 0.02)
            raw_scores[oid] = (
                w_price * price_parity
                + w_qual * q_norm
                + w_ref * ref_val
                + w_trust * trust_val
                + w_meal * meal_val
                + jitter
            )
        if raw_scores:
            lo = min(raw_scores.values())
            hi = max(raw_scores.values())
            span = hi - lo
            for oid, sc in raw_scores.items():
                if span <= 1e-9:
                    judgments[oid] = 3
                else:
                    # Map smoothly into integer relevance grades 1..5
                    judgments[oid] = max(1, min(5, 1 + int(round(4.0 * (sc - lo) / span))))
        return judgments

    rc_rows = []
    for slug, did in sorted(dest_ids.items()):
        offer_rows = conn.execute(
            """SELECT offer_id, canonical_id, available, normalized_json
               FROM prism_offers
               WHERE destination_id = ? AND kind = 'hotel' AND active = 1
               ORDER BY canonical_id, offer_id""",
            (did,),
        ).fetchall()
        offers_by_prop: dict[str, list[tuple[str, dict[str, Any], bool]]] = defaultdict(list)
        for orow in offer_rows:
            off = json.loads(orow["normalized_json"])
            ok = _is_offer_eligible(off, int(orow["available"]))
            offers_by_prop[orow["canonical_id"]].append((orow["offer_id"], off, ok))

        # Partition canonical properties strictly into disjoint (train, validation, test) pools!
        eligible_props = [
            pid for pid, plist in offers_by_prop.items()
            if any(entry[2] for entry in plist)
        ]
        # Deterministically order properties; ensure validation/test receive properties with >=2 eligible offers when scarce
        eligible_props.sort(
            key=lambda pid: (
                0 if sum(1 for e in offers_by_prop[pid] if e[2]) >= 2 else 1,
                hashlib.sha256(f"rank-split:{pid}".encode("utf-8")).hexdigest(),
            )
        )
        n_props = len(eligible_props)
        if n_props < 3:
            continue

        if n_props >= 6:
            n_val = max(2, n_props // 5)
            n_test = max(2, n_props // 5)
            n_train = n_props - n_val - n_test
        else:
            # Small demo profile (3..5 canonical hotels): 1 val, 1 test, remaining train
            n_val = 1
            n_test = 1
            n_train = n_props - 2

        val_props = eligible_props[:n_val]
        test_props = eligible_props[n_val : n_val + n_test]
        train_props = eligible_props[n_val + n_test :]

        # Split train_props into 2 disjoint sub-slices when large enough so even train cases are diverse
        if len(train_props) >= 4:
            mid = len(train_props) // 2
            split_specs = [
                (0, "Budget Optimized", "train", train_props[:mid]),
                (1, "Balanced", "train", train_props[mid:]),
                (2, "Experience First", "validation", val_props),
                (3, "Low Transport", "test", test_props),
            ]
        else:
            split_specs = [
                (0, "Budget Optimized", "train", train_props),
                (1, "Balanced", "train", list(reversed(train_props))),
                (2, "Experience First", "validation", val_props),
                (3, "Low Transport", "test", test_props),
            ]

        for o_idx, obj, split_name, pool_props in split_specs:
            chosen = _select_diverse_candidates(pool_props, offers_by_prop, max_cands=8, include_one_ineligible=True)
            elig_count = sum(1 for _, _, ok in chosen if ok)
            if elig_count < 2:
                continue
            case_rng = random.Random(seed + int(hashlib.sha256(f"{slug}:{o_idx}".encode("utf-8")).hexdigest()[:8], 16) % 100_000)
            judgments = _grade_candidates(chosen, obj, case_rng)
            cids = [oid for oid, _, _ in chosen]
            rc_rows.append((
                f"rc-{slug}-{o_idx}",
                did,
                canonical_json({"destination": slug, "days": 4, "adults": 2, "budget": 65000, "objective": obj}),
                canonical_json(cids),
                canonical_json(judgments),
                obj,
                split_name,
                now,
            ))
    if rc_rows:
        conn.executemany(
            """INSERT OR REPLACE INTO prism_eval_ranking_cases
               (case_id, destination_id, search_context_json, candidate_ids_json,
                relevance_judgments_json, objective, dataset_split, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            rc_rows,
        )
    return {"eval_match_examples": len(rows), "eval_ranking_cases": len(rc_rows)}


def _expand_stress_quotes(
    conn: sqlite3.Connection,
    *,
    reference_date: str,
    base_days: int,
    hotel_total_days: int,
    exp_total_days: int,
    seed: int,
) -> dict[str, int]:
    """Scale dated hotel and experience quotes to 1,000,000+ rows in fast transactional batches."""
    rng = random.Random(seed + 4242)
    ref_start = date.fromisoformat(reference_date)
    valid_exp = f"{(ref_start + timedelta(days=hotel_total_days + 15)).isoformat()}T23:59:59Z"

    # Fetch template day-0 quote per rate plan to extend cleanly across days [base_days .. hotel_total_days).
    rp_templates = conn.execute(
        """SELECT rate_plan_id, guest_occupancy, pricing_unit, base_amount, mandatory_taxes,
                  mandatory_fees, discount_amount, total_payable_amount, currency, restrictions_json
           FROM prism_hotel_rate_quotes
           WHERE stay_date = ? AND quote_version = 1""",
        (reference_date,),
    ).fetchall()

    hotel_inserted = 0
    batch: list[tuple] = []
    batch_size = 25_000
    for day_off in range(base_days, hotel_total_days):
        dt = ref_start + timedelta(days=day_off)
        dt_iso = dt.isoformat()
        w_mult = 1.14 if dt.weekday() in (4, 5) else (1.06 if (day_off % 30) in range(12, 19) else 1.0)
        q_ts = f"{reference_date}T00:00:00Z"
        for idx, tmpl in enumerate(rp_templates):
            b = int(round((tmpl["base_amount"] or 4000) * w_mult))
            t = int(round((tmpl["mandatory_taxes"] or 480) * w_mult))
            f = tmpl["mandatory_fees"] or 0
            d = tmpl["discount_amount"] or 0
            tot = b + t + f - d
            sold = ((idx + day_off) % 23 == 0)
            lim = (not sold) and ((idx + day_off) % 13 == 0)
            inv = 0 if sold else (1 if lim else 4 + ((idx + day_off) % 5))
            st = "sold_out" if sold else ("limited" if lim else "available")
            batch.append((
                tmpl["rate_plan_id"], dt_iso, None, tmpl["guest_occupancy"], tmpl["pricing_unit"],
                b, t, f, d, tot, tmpl["currency"], inv, st, tmpl["restrictions_json"],
                q_ts, valid_exp, "synthetic", 1,
            ))
            if len(batch) >= batch_size:
                conn.executemany(
                    """INSERT OR IGNORE INTO prism_hotel_rate_quotes
                       (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
                        base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                        currency, available_inventory, availability_status, restrictions_json,
                        quoted_at, expires_at, source_type, quote_version)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    batch,
                )
                conn.executemany(
                    """INSERT OR IGNORE INTO prism_hotel_rate_quotes_current
                       (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
                        base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                        currency, available_inventory, availability_status, restrictions_json,
                        quoted_at, expires_at, source_type, quote_version)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    batch,
                )
                hotel_inserted += len(batch)
                batch.clear()
    if batch:
        conn.executemany(
            """INSERT OR IGNORE INTO prism_hotel_rate_quotes
               (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
                base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                currency, available_inventory, availability_status, restrictions_json,
                quoted_at, expires_at, source_type, quote_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            batch,
        )
        conn.executemany(
            """INSERT OR IGNORE INTO prism_hotel_rate_quotes_current
               (rate_plan_id, stay_date, checkout_date, guest_occupancy, pricing_unit,
                base_amount, mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                currency, available_inventory, availability_status, restrictions_json,
                quoted_at, expires_at, source_type, quote_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            batch,
        )
        hotel_inserted += len(batch)
        batch.clear()
    max_qid = conn.execute("SELECT COALESCE(MAX(id), 0) FROM prism_hotel_rate_quotes").fetchone()[0]
    conn.execute(
        """INSERT INTO prism_catalogue_meta (key, value, updated_at)
           VALUES ('hot_quotes_synced_max_id', ?, ?)
           ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
        (str(max_qid), _now()),
    )

    # Extend experience quotes across [base_days .. exp_total_days)
    exp_templates = conn.execute(
        """SELECT supplier_experience_mapping_id, pricing_unit, base_amount, child_amount,
                  mandatory_taxes, mandatory_fees, discount_amount, total_payable_amount,
                  group_pricing_json, currency, cancellation_policy_id, payment_policy_id
           FROM prism_experience_quotes
           WHERE applicable_date = ? AND quote_version = 1""",
        (reference_date,),
    ).fetchall()
    exp_inserted = 0
    for day_off in range(base_days, exp_total_days):
        dt = ref_start + timedelta(days=day_off)
        dt_iso = dt.isoformat()
        w_mult = 1.07 if dt.weekday() in (5, 6) else 1.0
        q_ts = f"{reference_date}T00:00:00Z"
        for idx, tmpl in enumerate(exp_templates):
            b = int(round((tmpl["base_amount"] or 1000) * w_mult))
            c = int(round(tmpl["child_amount"] * w_mult)) if tmpl["child_amount"] is not None else None
            t = int(round((tmpl["mandatory_taxes"] or 100) * w_mult))
            f = tmpl["mandatory_fees"] or 0
            d = tmpl["discount_amount"] or 0
            tot = b + t + f - d
            sold = ((idx + day_off) % 27 == 0)
            spots = 0 if sold else 6 + ((idx + day_off) % 10)
            st = "sold_out" if sold else "available"
            batch.append((
                tmpl["supplier_experience_mapping_id"], None, dt_iso, tmpl["pricing_unit"],
                b, c, t, f, d, tot, tmpl["group_pricing_json"], tmpl["currency"],
                tmpl["cancellation_policy_id"], tmpl["payment_policy_id"], spots, st,
                q_ts, valid_exp, "synthetic", 1,
            ))
            if len(batch) >= batch_size:
                conn.executemany(
                    """INSERT OR IGNORE INTO prism_experience_quotes
                       (supplier_experience_mapping_id, departure_id, applicable_date, pricing_unit,
                        base_amount, child_amount, mandatory_taxes, mandatory_fees, discount_amount,
                        total_payable_amount, group_pricing_json, currency, cancellation_policy_id,
                        payment_policy_id, available_spots, availability_status, quoted_at, expires_at,
                        source_type, quote_version)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    batch,
                )
                exp_inserted += len(batch)
                batch.clear()
    if batch:
        conn.executemany(
            """INSERT OR IGNORE INTO prism_experience_quotes
               (supplier_experience_mapping_id, departure_id, applicable_date, pricing_unit,
                base_amount, child_amount, mandatory_taxes, mandatory_fees, discount_amount,
                total_payable_amount, group_pricing_json, currency, cancellation_policy_id,
                payment_policy_id, available_spots, availability_status, quoted_at, expires_at,
                source_type, quote_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            batch,
        )
        exp_inserted += len(batch)
        batch.clear()

    return {"stress_hotel_quotes_added": hotel_inserted, "stress_exp_quotes_added": exp_inserted}


def run_seed_pipeline(
    *,
    profile: str = "demo",
    seed: int = 42,
    reference_date: str = "2027-04-01",
    clean_prism_first: bool = True,
    verbose: bool = False,
) -> dict[str, Any]:
    """Execute the complete modular dataset generation and operational ingestion pipeline."""
    if profile not in PROFILE_CONFIGS:
        raise ValueError(f"Unknown dataset profile '{profile}'. Choose from: {', '.join(PROFILE_CONFIGS)}.")

    cfg = PROFILE_CONFIGS[profile]
    t0 = time.perf_counter()
    now = _now()
    create_tables()

    if clean_prism_first:
        # Clears ONLY PRISM demo/catalogue tables — NEVER legacy packages/reservations/saved_trips or non-demo saved itineraries!
        repo.reset_demo_state(allow_full_reset=True)

    # Stage 1: Seed 6 destinations, FX rates, and transport options.
    with connect(immediate=True) as conn:
        dest_ids = _seed_destinations_and_transport(conn, now)
        repo._set_meta(conn, "reference_clock", f"{reference_date}T00:00:00Z", now)
        repo._set_meta(conn, "active_profile", profile, now)

    # Stage 2: Preserve the original Bali ideation fixture verbatim as regression anchor!
    raw_fixture, fixture_path, fixture_sha = inventory_mod.read_raw_fixture()
    prep_fix, quar_fix, conf_fix, total_fix = prepare_batch(
        raw_fixture, adapter_name="canonical", policy="fixture_compat"
    )
    repo.persist_ingestion_batch(
        source_name="bali_sample_fixture",
        adapter_name="canonical",
        data_mode="sample_fixture",
        policy="fixture_compat",
        source_fingerprint=fixture_sha,
        total_records=total_fix,
        prepared=prep_fix,
        quarantined=quar_fix,
        conflict_count=conf_fix,
        fixture_meta=(fixture_path, fixture_sha),
        dataset_profile=profile,
    )

    # Stage 3–10: Build canonical blueprints & generate 6 heterogeneous raw supplier feeds.
    t_gen_start = time.perf_counter()
    blueprints = build_canonical_blueprints(
        hotels_per_dest=cfg["hotels_per_dest"],
        experiences_per_dest=cfg["experiences_per_dest"],
        seed=seed,
    )
    # Trim Bali synthetic count so Bali fixture + Bali synthetic matches exact per-destination canonical counts!
    bali_hotels = [h for h in blueprints["hotels"] if h["destination_slug"] == "bali"][: cfg["bali_extra_hotels"]]
    other_hotels = [h for h in blueprints["hotels"] if h["destination_slug"] != "bali"]
    bali_exps = [e for e in blueprints["experiences"] if e["destination_slug"] == "bali"][: cfg["bali_extra_experiences"]]
    other_exps = [e for e in blueprints["experiences"] if e["destination_slug"] != "bali"]
    blueprints["hotels"] = bali_hotels + other_hotels
    blueprints["experiences"] = bali_exps + other_exps

    feeds, ground_truth = generate_supplier_feeds(
        blueprints,
        reference_date=reference_date,
        date_days=cfg["date_days"],
        seed=seed,
        plans_per_room_target=cfg["plans_per_room"],
    )
    gen_ms = round((time.perf_counter() - t_gen_start) * 1000.0, 2)

    # Stage 11–14: Ingest EVERY supplier feed through real heterogeneous adapters + normalization + real entity resolution!
    t_ingest_start = time.perf_counter()
    total_ingested_records = total_fix
    total_inserted = len(prep_fix)
    total_quarantined = sum(1 for q in quar_fix if q.disposition == "quarantined")
    for feed in feeds:
        report = ingest_batch(
            feed["payload"],
            source_name=feed["source_name"],
            adapter_name=feed["adapter"],
            data_mode="synthetic",
            policy="strict",
            dataset_profile=profile,
        )
        total_ingested_records += report["counts"]["total"]
        total_inserted += report["counts"]["inserted"]
        total_quarantined += report["counts"]["quarantined"]
        if verbose:
            print(
                f"  ingested {feed['source_name']:<32} adapter={feed['adapter']:<14} "
                f"inserted={report['counts']['inserted']:<4} quarantined={report['counts']['quarantined']}"
            )
    ingest_ms = round((time.perf_counter() - t_ingest_start) * 1000.0, 2)

    # Optional STRESS quote scaling (>1M dated quote rows!)
    stress_info = {"stress_hotel_quotes_added": 0, "stress_exp_quotes_added": 0}
    t_stress_start = time.perf_counter()
    if cfg["stress_hotel_days"] > cfg["date_days"]:
        with connect(immediate=True) as conn:
            stress_info = _expand_stress_quotes(
                conn,
                reference_date=reference_date,
                base_days=cfg["date_days"],
                hotel_total_days=cfg["stress_hotel_days"],
                exp_total_days=cfg["stress_exp_days"],
                seed=seed,
            )
    stress_ms = round((time.perf_counter() - t_stress_start) * 1000.0, 2)

    # Stage 15–17: Logistics, contextual observations, operational events, Trust Radar snapshots,
    # Travel DNA profiles, and isolated ground-truth evaluation dataset!
    with connect(immediate=True) as conn:
        logistics_counts = _seed_operating_hours_and_routes(conn, reference_date, now)
        context_count = _seed_contextual_observations(conn, dest_ids, reference_date, now)
        profile_count = _seed_traveler_profiles(conn, cfg["traveler_profiles"], seed, now)
        op_counts = _seed_operational_events(conn, dest_ids, cfg["op_events"], reference_date, seed, now)
        eval_counts = _seed_isolated_eval_dataset(conn, ground_truth, dest_ids, cfg["eval_target"], seed, now)
        # Wave 3 O6 + O7: Materialize indexed KG edges & sync hot quotes max_id cleanly on seed
        from app.services.prism_knowledge_graph import rebuild_kg_edges
        rebuild_kg_edges(conn, now)
        max_qid = conn.execute("SELECT COALESCE(MAX(id), 0) FROM prism_hotel_rate_quotes").fetchone()[0]
        conn.execute(
            """INSERT INTO prism_catalogue_meta (key, value, updated_at)
               VALUES ('hot_quotes_synced_max_id', ?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
            (str(max_qid), now),
        )

    # Compute and persist Trust Radar snapshots from the recorded operational events.
    compute_supplier_trust(persist_snapshots=True)
    for spec in DESTINATION_SPECS:
        compute_supplier_trust(destination=spec["name"], persist_snapshots=True)

    # Collect exact resulting database counts & store dataset manifest!
    with connect(immediate=True) as conn:
        counts = {
            "destinations": conn.execute("SELECT COUNT(*) FROM prism_destinations WHERE active = 1").fetchone()[0],
            "locations": conn.execute("SELECT COUNT(*) FROM prism_locations").fetchone()[0],
            "suppliers": conn.execute("SELECT COUNT(*) FROM prism_suppliers WHERE active = 1").fetchone()[0],
            "canonical_hotels": conn.execute("SELECT COUNT(*) FROM prism_canonical_properties WHERE active_status = 'active'").fetchone()[0],
            "canonical_room_types": conn.execute("SELECT COUNT(*) FROM prism_room_groups WHERE active_status = 'active'").fetchone()[0],
            "supplier_hotel_listings": conn.execute("SELECT COUNT(*) FROM prism_supplier_hotel_mappings").fetchone()[0],
            "supplier_room_mappings": conn.execute("SELECT COUNT(*) FROM prism_supplier_room_mappings").fetchone()[0],
            "hotel_rate_plans": conn.execute("SELECT COUNT(*) FROM prism_hotel_rate_plans WHERE active_status = 'active'").fetchone()[0],
            "canonical_experiences": conn.execute("SELECT COUNT(*) FROM prism_experience_groups WHERE active_status = 'active'").fetchone()[0],
            "experience_variants": conn.execute("SELECT COUNT(*) FROM prism_experience_variants WHERE active_status = 'active'").fetchone()[0],
            "supplier_experience_listings": conn.execute("SELECT COUNT(*) FROM prism_supplier_experience_mappings").fetchone()[0],
            "active_offers_total": conn.execute("SELECT COUNT(*) FROM prism_offers WHERE active = 1").fetchone()[0],
            "hotel_nightly_quotes": conn.execute("SELECT COUNT(*) FROM prism_hotel_rate_quotes").fetchone()[0],
            "experience_departure_quotes": conn.execute("SELECT COUNT(*) FROM prism_experience_quotes").fetchone()[0],
            "total_dated_quotes": (
                conn.execute("SELECT COUNT(*) FROM prism_hotel_rate_quotes").fetchone()[0]
                + conn.execute("SELECT COUNT(*) FROM prism_experience_quotes").fetchone()[0]
            ),
            "price_components": conn.execute("SELECT COUNT(*) FROM prism_price_components").fetchone()[0],
            "cancellation_policies": conn.execute("SELECT COUNT(*) FROM prism_cancellation_policies").fetchone()[0],
            "payment_policies": conn.execute("SELECT COUNT(*) FROM prism_payment_policies").fetchone()[0],
            "match_candidates": conn.execute("SELECT COUNT(*) FROM prism_match_candidates").fetchone()[0],
            "match_review_pending": conn.execute("SELECT COUNT(*) FROM prism_match_review_queue WHERE status = 'pending'").fetchone()[0],
            "operational_events": op_counts["operational_events"],
            "revalidation_events": op_counts["revalidation_events"],
            "traveler_profiles": profile_count,
            "route_estimates": logistics_counts["route_estimates"],
            "operating_hours": logistics_counts["operating_hours"],
            "contextual_observations": context_count,
            "eval_match_examples": eval_counts["eval_match_examples"],
            "eval_ranking_cases": eval_counts["eval_ranking_cases"],
            "knowledge_graph_edges": conn.execute("SELECT COUNT(*) FROM prism_knowledge_graph_edges").fetchone()[0],
        }
        conn.execute(
            """INSERT OR REPLACE INTO prism_dataset_manifests
               (profile, dataset_version, seed_value, generator_version, reference_date, counts_json, generated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (profile, DATASET_VERSION, seed, GENERATOR_VERSION, reference_date, canonical_json(counts), now),
        )

    repo.clear_snapshot_cache()
    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "profile": profile,
        "dataset_version": DATASET_VERSION,
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "reference_date": reference_date,
        "timings_ms": {
            "feed_generation_ms": gen_ms,
            "adapter_ingestion_and_matching_ms": ingest_ms,
            "stress_quote_expansion_ms": stress_ms,
            "total_ms": total_ms,
        },
        "ingested_records": total_ingested_records,
        "inserted_offers": total_inserted,
        "quarantined_records": total_quarantined,
        "stress_info": stress_info,
        "counts": counts,
    }
