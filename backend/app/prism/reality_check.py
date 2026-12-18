"""Feature #27 — Experience Reality Check (O(events) rule engine with schedule-fingerprint memoization).

Follows the Scalability Solutions Playbook (§27, §8, §23):
- Runs lazily ONLY on returned plans (never across all 700 internal search candidates).
- Pure O(events) evaluation memoized by `(schedule_fingerprint, dna_fingerprint, obs_fingerprint)` so warnings
  recompute strictly when the underlying itinerary, Travel DNA, or observations change (AC-27.03).
- Strictly separates non-concealable `hard_violation` entries (`overridable=False`) from softer comfort
  `soft_warning` advisories (`overridable=True`) (AC-27.01, FR-27.04).
- Never fabricates weather or crowd forecasts when authorized/seeded observations are absent (AC-27.02).
- Attaches grounded, verified feasible alternatives from the candidate pool whenever a warning can be alleviated.
"""

from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
import json
from typing import Any

from app.prism.normalize import is_whole
from app.prism.schemas import Preferences
from app.prism.travel_dna import ResolvedTravelDna, resolve_travel_dna

ALGORITHM_VERSION = "reality-check-v1"

# Inspectable, configurable thresholds returned alongside every evaluation (FR-27 tech req).
REALITY_CHECK_THRESHOLDS: dict[str, Any] = {
    "daily_travel_soft_min": {"relaxed": 90, "balanced": 135, "active": 180},
    "single_outing_travel_soft_min": 100,  # >= 50 min each way
    "tight_chain_gap_min": 20,
    "late_return_relaxed_min": 18 * 60 + 30,  # 18:30
    "daily_walking_soft_m": {"low": 1800, "moderate": 3500, "high": 6500},
    "crowd_tolerance_warn_max": 0.55,
    "active_load_soft_ratio": 0.88,
}

_PACE_MAX_MINUTES = {"relaxed": 360, "balanced": 480, "active": 600}


def _classify_hard_violation(text: str) -> str:
    low = text.lower()
    if "budget" in low or "exceeds" in low:
        return "HARD_BUDGET_EXCEEDED"
    if "hard " in low or "refundable" in low or "wheelchair" in low or "walking limit" in low:
        return "HARD_DNA_CONSTRAINT"
    if "cannot fit" in low or "opening window" in low or "active minutes" in low or "daily transit cap" in low:
        return "HARD_SCHEDULE_CONFLICT"
    if "same attraction" in low or "admission" in low:
        return "HARD_DUPLICATE_COVERAGE"
    if "unavailable" in low or "occupancy" in low:
        return "HARD_OFFER_UNAVAILABLE"
    return "HARD_CONSTRAINT_VIOLATION"


def _walking_cap_for_dna(dna: ResolvedTravelDna) -> tuple[int, str]:
    walk_dim = dna.dimensions["walking_tolerance"]
    tol = walk_dim.effective_value
    if tol <= 0.35:
        return REALITY_CHECK_THRESHOLDS["daily_walking_soft_m"]["low"], "low"
    if tol <= 0.70:
        return REALITY_CHECK_THRESHOLDS["daily_walking_soft_m"]["moderate"], "moderate"
    return REALITY_CHECK_THRESHOLDS["daily_walking_soft_m"]["high"], "high"


def _daily_travel_cap_for_dna(pace: str, dna: ResolvedTravelDna) -> int:
    base = REALITY_CHECK_THRESHOLDS["daily_travel_soft_min"].get(pace, 135)
    conv_dim = dna.dimensions["convenience_priority"]
    if not conv_dim.is_neutral_default and conv_dim.effective_value >= 0.75:
        return max(60, round(base * 0.8))
    return base


def _stable_warning_id(code: str, day: int | None, affected_ids: list[str]) -> str:
    seed = f"{code}:{day}:{','.join(sorted(affected_ids))}"
    return "rc-" + sha256(seed.encode("utf-8")).hexdigest()[:12]


@lru_cache(maxsize=2048)
def _evaluate_reality_check_cached(payload_json: str) -> dict[str, Any]:
    """Memoized pure O(events) evaluation keyed by canonical schedule + DNA + observation fingerprint (§27)."""
    ctx = json.loads(payload_json)
    schedule = ctx["schedule"]
    exps_by_id = ctx["experiences"]
    violations = ctx["violations"]
    pace = ctx["pace"]
    daily_travel_cap = ctx["daily_travel_cap"]
    walk_cap_m = ctx["walk_cap_m"]
    walk_tier = ctx["walk_tier"]
    walk_tol = ctx["walk_tol"]
    crowd_tol = ctx["crowd_tol"]
    observations = ctx["observations"]
    max_active_min = _PACE_MAX_MINUTES.get(pace, 480)

    items: list[dict[str, Any]] = []

    # 1. Hard constraint / schedule violations (NEVER concealable or overridable — AC-27.01, FR-27.04).
    for v_text in violations:
        code = _classify_hard_violation(v_text)
        items.append({
            "id": _stable_warning_id(code, None, [v_text[:48]]),
            "reason_code": code,
            "severity": "hard_violation",
            "category": "hard_infeasibility",
            "overridable": False,
            "day": None,
            "date": None,
            "affected_offer_ids": [],
            "title": "Hard constraint violation",
            "message": v_text,
            "provenance": {"source": "deterministic_schedule_validator", "is_estimated": False, "is_synthetic": False},
            "suggested_alternative": None,
        })

    # Inspect actual weather & crowd observation coverage (AC-27.02: never fabricate missing forecasts!).
    weather_obs = [o for o in observations if o.get("observation_type") in ("weather_forecast", "seasonal_condition")]
    crowd_obs = [o for o in observations if o.get("observation_type") == "crowd_estimate"]
    hours_obs = [o for o in observations if o.get("observation_type") in ("opening_hour_change", "accessibility_notice", "temporary_closure")]

    def _coverage_state(obs_list: list[dict[str, Any]]) -> str:
        if not obs_list:
            return "unavailable"
        if any(not o.get("is_synthetic") for o in obs_list):
            return "available_authorized"
        return "available_simulated"

    weather_coverage = _coverage_state(weather_obs)
    crowd_coverage = _coverage_state(crowd_obs)

    # Index observations by experience_group_id (None = destination-wide).
    def _matching_obs(obs_list: list[dict[str, Any]], exp_gid: str | None, date_str: str) -> list[dict[str, Any]]:
        matched = []
        for ob in obs_list:
            vf, vu = ob.get("valid_from") or "", ob.get("valid_until") or ""
            if vf and vu and not (vf <= date_str <= vu):
                continue
            ogid = ob.get("experience_group_id")
            if ogid is None or (exp_gid and ogid == exp_gid):
                matched.append(ob)
        return matched

    req_covered = 0
    for e in exps_by_id.values():
        if e.get("activity_requirements"):
            req_covered += 1

    # 2. Per-day & per-event O(events) comfort & practicality checks.
    for day_obj in schedule:
        day_num = day_obj["day"]
        date_str = day_obj["date"]
        events = day_obj.get("events") or []
        if not events:
            continue

        day_travel = sum(int(ev.get("travel_minutes") or 0) for ev in events)
        day_active = sum(
            max(0, int(ev.get("end_minute") or 0) - int(ev.get("start_minute") or 0)) + int(ev.get("travel_minutes") or 0)
            for ev in events
        )
        day_offer_ids = [ev["offer_id"] for ev in events]

        # 2a. Excessive daily transit burden
        if day_travel > daily_travel_cap:
            items.append({
                "id": _stable_warning_id("EXCESSIVE_DAILY_TRANSIT", day_num, day_offer_ids),
                "reason_code": "EXCESSIVE_DAILY_TRANSIT",
                "severity": "soft_warning",
                "category": "comfort_advisory",
                "overridable": True,
                "day": day_num,
                "date": date_str,
                "affected_offer_ids": day_offer_ids,
                "title": f"Day {day_num}: High daily travel time ({day_travel} min)",
                "message": (
                    f"Day {day_num} involves ~{day_travel} min of estimated local transit, above your "
                    f"{pace}-pace comfort threshold of {daily_travel_cap} min."
                ),
                "metric_value": day_travel,
                "threshold_value": daily_travel_cap,
                "provenance": {"source": "route_estimates_and_stay_gravity", "is_estimated": True, "is_synthetic": False},
                "suggested_alternative": None,
            })

        # 2b. Single distant outing transfer
        single_cap = REALITY_CHECK_THRESHOLDS["single_outing_travel_soft_min"]
        for ev in events:
            ev_t = int(ev.get("travel_minutes") or 0)
            if ev_t >= single_cap:
                items.append({
                    "id": _stable_warning_id("LONG_SINGLE_TRANSFER", day_num, [ev["offer_id"]]),
                    "reason_code": "LONG_SINGLE_TRANSFER",
                    "severity": "soft_warning",
                    "category": "comfort_advisory",
                    "overridable": True,
                    "day": day_num,
                    "date": date_str,
                    "affected_offer_ids": [ev["offer_id"]],
                    "title": f"Day {day_num}: Long transfer for {ev['name']}",
                    "message": (
                        f"{ev['name']} adds ~{ev_t} min of estimated road transfer from your stay "
                        f"(threshold: {single_cap} min)."
                    ),
                    "metric_value": ev_t,
                    "threshold_value": single_cap,
                    "provenance": {"source": "route_estimates_and_stay_gravity", "is_estimated": True, "is_synthetic": False},
                    "suggested_alternative": None,
                })

        # 2c. Tight back-to-back transition buffer between consecutive same-day stops
        tight_gap = REALITY_CHECK_THRESHOLDS["tight_chain_gap_min"]
        for prev_ev, next_ev in zip(events, events[1:]):
            gap = int(next_ev.get("start_minute") or 0) - int(prev_ev.get("end_minute") or 0)
            if 0 <= gap < tight_gap:
                pair_ids = [prev_ev["offer_id"], next_ev["offer_id"]]
                items.append({
                    "id": _stable_warning_id("TIGHT_ACTIVITY_BUFFER", day_num, pair_ids),
                    "reason_code": "TIGHT_ACTIVITY_BUFFER",
                    "severity": "soft_warning",
                    "category": "comfort_advisory",
                    "overridable": True,
                    "day": day_num,
                    "date": date_str,
                    "affected_offer_ids": pair_ids,
                    "title": f"Day {day_num}: Tight transition ({gap} min gap)",
                    "message": (
                        f"Only {gap} min separates {prev_ev['name']} and {next_ev['name']}; "
                        "allow buffer time for local traffic or regrouping."
                    ),
                    "metric_value": gap,
                    "threshold_value": tight_gap,
                    "provenance": {"source": "schedule_validator", "is_estimated": True, "is_synthetic": False},
                    "suggested_alternative": None,
                })

        # 2d. Heavy active load or late return for relaxed travelers
        if day_active >= round(max_active_min * REALITY_CHECK_THRESHOLDS["active_load_soft_ratio"]):
            items.append({
                "id": _stable_warning_id("HEAVY_DAILY_PACE_LOAD", day_num, day_offer_ids),
                "reason_code": "HEAVY_DAILY_PACE_LOAD",
                "severity": "soft_warning",
                "category": "comfort_advisory",
                "overridable": True,
                "day": day_num,
                "date": date_str,
                "affected_offer_ids": day_offer_ids,
                "title": f"Day {day_num}: Full-capacity schedule ({day_active}/{max_active_min} min)",
                "message": (
                    f"Day {day_num} uses {day_active} of your {max_active_min} daily active minutes at {pace} pace, "
                    "leaving limited unstructured rest time."
                ),
                "metric_value": day_active,
                "threshold_value": max_active_min,
                "provenance": {"source": "schedule_validator", "is_estimated": True, "is_synthetic": False},
                "suggested_alternative": None,
            })
        elif pace == "relaxed" and max(int(ev.get("end_minute") or 0) for ev in events) > REALITY_CHECK_THRESHOLDS["late_return_relaxed_min"]:
            last_ev = events[-1]
            end_m = int(last_ev["end_minute"])
            items.append({
                "id": _stable_warning_id("LATE_RELAXED_FINISH", day_num, [last_ev["offer_id"]]),
                "reason_code": "LATE_RELAXED_FINISH",
                "severity": "soft_warning",
                "category": "comfort_advisory",
                "overridable": True,
                "day": day_num,
                "date": date_str,
                "affected_offer_ids": [last_ev["offer_id"]],
                "title": f"Day {day_num}: Evening finish ({end_m // 60:02d}:{end_m % 60:02d})",
                "message": (
                    f"{last_ev['name']} wraps up at {end_m // 60:02d}:{end_m % 60:02d}, later than the typical "
                    "18:30 relaxed-pace preference."
                ),
                "provenance": {"source": "schedule_validator", "is_estimated": False, "is_synthetic": False},
                "suggested_alternative": None,
            })

        # 2e. Structured walking & physical demand check (factual, zero unsupported medical claims)
        day_walk_m = 0
        steep_ids: list[str] = []
        walk_ids: list[str] = []
        for ev in events:
            exp = exps_by_id.get(ev["offer_id"]) or {}
            req = exp.get("activity_requirements") or {}
            wm = req.get("walking_distance_m")
            if is_whole(wm):
                day_walk_m += wm
                walk_ids.append(ev["offer_id"])
            if str(req.get("stair_requirement") or "").lower() in ("steep", "high") or str(req.get("physical_intensity") or "").lower() == "high":
                steep_ids.append(ev["offer_id"])

        if day_walk_m > walk_cap_m:
            items.append({
                "id": _stable_warning_id("HIGH_DAILY_WALKING_LOAD", day_num, walk_ids or day_offer_ids),
                "reason_code": "HIGH_DAILY_WALKING_LOAD",
                "severity": "soft_warning",
                "category": "comfort_advisory",
                "overridable": True,
                "day": day_num,
                "date": date_str,
                "affected_offer_ids": walk_ids or day_offer_ids,
                "title": f"Day {day_num}: High walking demand (~{day_walk_m:,} m)",
                "message": (
                    f"Planned visits on Day {day_num} involve roughly {day_walk_m:,}m of walking, above your "
                    f"{walk_tier} walking-tolerance guideline ({walk_cap_m:,}m)."
                ),
                "metric_value": day_walk_m,
                "threshold_value": walk_cap_m,
                "provenance": {"source": "prism_activity_requirements", "is_estimated": True, "is_synthetic": False},
                "suggested_alternative": None,
            })
        elif steep_ids and walk_tol <= 0.4:
            items.append({
                "id": _stable_warning_id("HIGH_INTENSITY_OR_STAIRS", day_num, steep_ids),
                "reason_code": "HIGH_INTENSITY_OR_STAIRS",
                "severity": "soft_warning",
                "category": "comfort_advisory",
                "overridable": True,
                "day": day_num,
                "date": date_str,
                "affected_offer_ids": steep_ids,
                "title": f"Day {day_num}: Steep stairs or high physical intensity",
                "message": (
                    "One or more activities on this day list steep stairs or high physical intensity relative "
                    "to your lower walking-tolerance setting."
                ),
                "provenance": {"source": "prism_activity_requirements", "is_estimated": False, "is_synthetic": False},
                "suggested_alternative": None,
            })

        # 2f. Weather sensitivity — STRICTLY gated on real/seeded observations (AC-27.02: never fabricate!)
        for ev in events:
            exp = exps_by_id.get(ev["offer_id"]) or {}
            exp_gid = exp.get("canonical_id")
            req = exp.get("activity_requirements") or {}
            outdoor = str(req.get("outdoor_exposure") or "").lower()

            w_matches = _matching_obs(weather_obs, exp_gid, date_str)
            for ob in w_matches:
                sev = str(ob.get("severity") or "info").lower()
                if sev in ("moderate", "high", "critical") and outdoor in ("full_outdoor", "partial_outdoor", ""):
                    items.append({
                        "id": _stable_warning_id("OUTDOOR_WEATHER_SENSITIVITY", day_num, [ev["offer_id"]]),
                        "reason_code": "OUTDOOR_WEATHER_SENSITIVITY",
                        "severity": "soft_warning",
                        "category": "context_advisory",
                        "overridable": True,
                        "day": day_num,
                        "date": date_str,
                        "affected_offer_ids": [ev["offer_id"]],
                        "title": f"Day {day_num}: Weather-sensitive outdoor visit ({ev['name']})",
                        "message": ob.get("advisory") or ob.get("condition") or "Outdoor conditions may affect comfort.",
                        "uncertainty_note": "Weather indicators are time-bounded estimates, not guarantees.",
                        "provenance": {
                            "source": ob.get("source") or "contextual_observation",
                            "valid_from": ob.get("valid_from"),
                            "valid_until": ob.get("valid_until"),
                            "confidence": ob.get("confidence"),
                            "is_synthetic": bool(ob.get("is_synthetic", True)),
                            "is_estimated": True,
                        },
                        "suggested_alternative": None,
                    })
                    break

            # 2g. Crowd observation — STRICTLY gated on actual crowd observations
            c_matches = _matching_obs(crowd_obs, exp_gid, date_str)
            for ob in c_matches:
                sev = str(ob.get("severity") or "info").lower()
                if sev in ("high", "critical") or (sev == "moderate" and crowd_tol <= REALITY_CHECK_THRESHOLDS["crowd_tolerance_warn_max"]):
                    items.append({
                        "id": _stable_warning_id("CROWD_CONGESTION_ADVISORY", day_num, [ev["offer_id"]]),
                        "reason_code": "CROWD_CONGESTION_ADVISORY",
                        "severity": "soft_warning",
                        "category": "context_advisory",
                        "overridable": True,
                        "day": day_num,
                        "date": date_str,
                        "affected_offer_ids": [ev["offer_id"]],
                        "title": f"Day {day_num}: Peak crowd advisory ({ev['name']})",
                        "message": ob.get("advisory") or "Peak visitor crowding expected during standard hours.",
                        "uncertainty_note": "Crowd estimates reflect typical demand windows and are not guarantees.",
                        "provenance": {
                            "source": ob.get("source") or "contextual_observation",
                            "valid_from": ob.get("valid_from"),
                            "valid_until": ob.get("valid_until"),
                            "confidence": ob.get("confidence"),
                            "is_synthetic": bool(ob.get("is_synthetic", True)),
                            "is_estimated": True,
                        },
                        "suggested_alternative": None,
                    })
                    break

            # 2h. Accessibility / operating hour notice for this specific experience
            for ob in _matching_obs(hours_obs, exp_gid, date_str):
                if ob.get("experience_group_id") != exp_gid:
                    continue
                items.append({
                    "id": _stable_warning_id("VENUE_OPERATIONAL_NOTICE", day_num, [ev["offer_id"], str(ob.get("observation_type"))]),
                    "reason_code": "VENUE_OPERATIONAL_NOTICE",
                    "severity": "soft_warning",
                    "category": "context_advisory",
                    "overridable": True,
                    "day": day_num,
                    "date": date_str,
                    "affected_offer_ids": [ev["offer_id"]],
                    "title": f"Day {day_num}: Venue notice ({ev['name']})",
                    "message": ob.get("advisory") or "Check local venue access notes before arrival.",
                    "provenance": {
                        "source": ob.get("source") or "contextual_observation",
                        "valid_from": ob.get("valid_from"),
                        "valid_until": ob.get("valid_until"),
                        "confidence": ob.get("confidence"),
                        "is_synthetic": bool(ob.get("is_synthetic", True)),
                        "is_estimated": False,
                    },
                    "suggested_alternative": None,
                })

    # Deduplicate identical warning IDs while preserving deterministic order
    seen_ids: set[str] = set()
    dedup_items: list[dict[str, Any]] = []
    for item in items:
        if item["id"] not in seen_ids:
            seen_ids.add(item["id"])
            dedup_items.append(item)

    hard_count = sum(1 for i in dedup_items if i["severity"] == "hard_violation")
    soft_count = sum(1 for i in dedup_items if i["severity"] != "hard_violation")
    status = "blocked_hard_conflict" if hard_count > 0 else ("advisories_present" if soft_count > 0 else "clear")

    return {
        "algorithm_version": ALGORITHM_VERSION,
        "schedule_fingerprint": ctx["schedule_fingerprint"],
        "status": status,
        "hard_violation_count": hard_count,
        "soft_warning_count": soft_count,
        "warnings": dedup_items,
        "thresholds": {
            "daily_travel_soft_min": daily_travel_cap,
            "single_outing_travel_soft_min": REALITY_CHECK_THRESHOLDS["single_outing_travel_soft_min"],
            "tight_chain_gap_min": REALITY_CHECK_THRESHOLDS["tight_chain_gap_min"],
            "daily_walking_soft_m": walk_cap_m,
            "max_active_minutes": max_active_min,
        },
        "data_coverage": {
            "weather": weather_coverage,
            "weather_note": (
                "No weather forecast data is available for these dates; no forecast has been fabricated."
                if weather_coverage == "unavailable"
                else "Simulated seasonal/weather advisories are time-bounded estimates, not guarantees."
                if weather_coverage == "available_simulated"
                else "Authorized forecast observations are time-bounded estimates, not guarantees."
            ),
            "crowd": crowd_coverage,
            "activity_requirements": {
                "covered_experiences": req_covered,
                "total_experiences": len(exps_by_id),
            },
        },
    }


def evaluate_plan_reality_check(
    plan: dict[str, Any],
    prefs: Preferences,
    *,
    dna: ResolvedTravelDna | None = None,
    contextual_observations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute (or hit memo cache for) Experience Reality Check on a single plan."""
    resolved_dna = dna or resolve_travel_dna(prefs)
    walk_cap_m, walk_tier = _walking_cap_for_dna(resolved_dna)
    daily_travel_cap = _daily_travel_cap_for_dna(prefs.pace, resolved_dna)

    compact_schedule = [
        {
            "day": d["day"],
            "date": d["date"],
            "events": [
                {
                    "offer_id": ev["offer_id"],
                    "name": ev.get("name"),
                    "start_minute": ev.get("start_minute"),
                    "end_minute": ev.get("end_minute"),
                    "travel_minutes": ev.get("travel_minutes"),
                }
                for ev in d.get("events") or []
            ],
        }
        for d in plan.get("schedule") or []
    ]
    compact_exps = {
        e["id"]: {
            "canonical_id": e.get("canonical_id"),
            "activity_requirements": e.get("activity_requirements"),
        }
        for e in plan.get("experiences") or []
    }
    obs_list = contextual_observations if contextual_observations is not None else (plan.get("contextual_observations") or [])
    compact_obs = [
        {
            "experience_group_id": o.get("experience_group_id"),
            "observation_type": o.get("observation_type"),
            "valid_from": o.get("valid_from"),
            "valid_until": o.get("valid_until"),
            "severity": o.get("severity"),
            "advisory": o.get("advisory"),
            "condition": o.get("condition"),
            "source": o.get("source"),
            "confidence": o.get("confidence"),
            "is_synthetic": bool(o.get("is_synthetic", True)),
        }
        for o in obs_list
    ]
    sched_fp = sha256(
        json.dumps(
            {
                "schedule": compact_schedule,
                "violations": list(plan.get("violations") or []),
                "pace": prefs.pace,
                "daily_travel_cap": daily_travel_cap,
                "walk_cap_m": walk_cap_m,
                "crowd_tol": resolved_dna.dimensions["crowd_tolerance"].effective_value,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]

    cache_input = json.dumps(
        {
            "schedule_fingerprint": sched_fp,
            "schedule": compact_schedule,
            "experiences": compact_exps,
            "violations": list(plan.get("violations") or []),
            "pace": prefs.pace,
            "daily_travel_cap": daily_travel_cap,
            "walk_cap_m": walk_cap_m,
            "walk_tier": walk_tier,
            "walk_tol": resolved_dna.dimensions["walking_tolerance"].effective_value,
            "crowd_tol": resolved_dna.dimensions["crowd_tolerance"].effective_value,
            "observations": compact_obs,
        },
        sort_keys=True,
    )
    # Return a fresh shallow copy of warnings so grounded alternatives can be attached per response without mutating cache.
    cached = _evaluate_reality_check_cached(cache_input)
    return {
        **cached,
        "warnings": [dict(w) for w in cached["warnings"]],
    }


def _find_grounded_alternative(
    plan: dict[str, Any],
    warning: dict[str, Any],
    feasible_peers: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Pick a verified feasible peer plan that genuinely alleviates this warning (FR-27.03 / AC-27.03)."""
    if not feasible_peers:
        return None
    code = warning["reason_code"]
    cur_travel = plan["metrics"].get("travel_minutes")
    cur_soft = plan.get("reality_check", {}).get("soft_warning_count", 0)
    affected = set(warning.get("affected_offer_ids") or [])

    best_peer = None
    best_reason = None
    for peer in feasible_peers:
        if peer["id"] == plan["id"] or not peer.get("feasible"):
            continue
        p_travel = peer["metrics"].get("travel_minutes")
        p_rc = peer.get("reality_check") or {}
        p_soft = p_rc.get("soft_warning_count", 0)
        p_codes = {w["reason_code"] for w in p_rc.get("warnings") or []}
        p_exp_ids = {e["id"] for e in peer.get("experiences") or []}

        if code in ("EXCESSIVE_DAILY_TRANSIT", "LONG_SINGLE_TRANSFER") and cur_travel is not None and p_travel is not None and p_travel < cur_travel:
            diff = cur_travel - p_travel
            best_peer = peer
            best_reason = f"Switch to {peer['label']} to reduce total estimated transit by {diff} min (to {p_travel} min)."
            break
        if code not in p_codes and p_soft < cur_soft:
            best_peer = peer
            best_reason = f"Switch to {peer['label']} ({p_soft} comfort {'warning' if p_soft == 1 else 'warnings'}) to clear this advisory."
            break
        if affected and not (affected <= p_exp_ids) and p_soft <= cur_soft:
            best_peer = peer
            best_reason = f"Switch to {peer['label']} for a feasible alternative itinerary without this activity slot."
            break

    if best_peer is None:
        return None
    return {
        "plan_id": best_peer["id"],
        "label": best_peer["label"],
        "total": best_peer["metrics"].get("total"),
        "travel_minutes": best_peer["metrics"].get("travel_minutes"),
        "fit_score": best_peer["metrics"].get("fit_score"),
        "reason": best_reason,
    }


def attach_reality_checks(
    plans: list[dict[str, Any]],
    prefs: Preferences,
    *,
    dna: ResolvedTravelDna | None = None,
    contextual_observations: list[dict[str, Any]] | None = None,
    alternative_pool: list[dict[str, Any]] | None = None,
) -> None:
    """Attach memoized Reality Checks lazily ONLY to returned plans, linking grounded feasible alternatives."""
    if not plans:
        return
    resolved_dna = dna or resolve_travel_dna(prefs)
    pool = list(plans)
    if alternative_pool:
        seen = {p["id"] for p in pool}
        for alt in alternative_pool:
            if alt["id"] not in seen:
                pool.append(alt)
                seen.add(alt["id"])

    # Pass 1: evaluate every returned plan + alternative peer (all O(events) + memoized)
    for p in pool:
        if "reality_check" not in p:
            p["reality_check"] = evaluate_plan_reality_check(
                p, prefs, dna=resolved_dna, contextual_observations=contextual_observations,
            )

    # Pass 2: link grounded feasible alternatives onto each soft warning
    feasible_peers = [p for p in pool if p.get("feasible")]
    for p in plans:
        rc = p.get("reality_check")
        if not rc:
            continue
        for w in rc.get("warnings") or []:
            if w.get("overridable"):
                w["suggested_alternative"] = _find_grounded_alternative(p, w, feasible_peers)
