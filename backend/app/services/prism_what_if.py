"""Feature #23 — What-If Simulator Service: non-destructive multi-axis scenario simulation and validated apply.

Integrates directly with PRISM's `_Planner`, `discover`, `evaluate`, `build_structured_deltas`,
`load_synced_snapshot`, and atomic `update_itinerary` revision checks. Zero database mutations occur
during simulation (`simulate_what_if`); changes commit only via `apply_what_if` after fresh quote
and optimistic revision validation.
"""

from __future__ import annotations

from hashlib import sha256
from math import ceil
from typing import Any

from app.lib.catalog_identity import canonical_json
from app.lib.money import rupees
from app.prism.planning import (
    _Planner,
    _deltas,
    _search_top_options_lazy,
    build_structured_deltas,
    calendar_projection_notes,
    discover,
    evaluate,
)
from app.prism.reality_check import attach_reality_checks
from app.prism.ml_ranking import get_active_ml_ranking
from app.prism.reoptimization import classify_reoptimization_change, compute_input_fingerprint
from app.prism.schemas import (
    HardConstraintsInput,
    Preferences,
    Selection,
    TravelDnaInput,
    WhatIfApplyRequest,
    WhatIfOverrides,
    WhatIfRequest,
)
from app.prism.travel_dna import build_discovery_dna_summary, has_active_hard_constraints
from app.repositories import prism_catalogue as repo
from app.services.prism_ingestion import load_synced_snapshot


class WhatIfApplyBlocked(ValueError):
    """Raised when applying a What-If scenario is blocked by infeasibility, unavailable quotes, or missing revision."""

    def __init__(self, message: str, violations: list[str] | None = None):
        super().__init__(message)
        self.violations = violations or []


def _prefs_dump(prefs: Preferences) -> dict[str, Any]:
    return prefs.model_dump(exclude={"travel_dna"}) if prefs.travel_dna is None else prefs.model_dump()


def _rooms_for(hotel: dict[str, Any] | None, adults: int) -> int | None:
    if not hotel:
        return None
    occ = (hotel.get("room") or {}).get("occupancy")
    if isinstance(occ, int) and not isinstance(occ, bool) and occ > 0:
        return ceil(adults / occ)
    return None


def _merge_travel_dna(
    base_dna: TravelDnaInput | None,
    override_dna: TravelDnaInput | None,
    clear_dna: bool,
) -> tuple[TravelDnaInput | None, list[str]]:
    if clear_dna:
        return None, (["travel_dna"] if base_dna is not None else [])
    if override_dna is None:
        return base_dna, []

    base_dict = base_dna.model_dump() if base_dna is not None else TravelDnaInput().model_dump()
    changed: list[str] = []
    merged = dict(base_dict)
    explicit_fields = override_dna.model_fields_set

    for key in (
        "profile_id",
        "profile_version",
        "walking_tolerance",
        "crowd_tolerance",
        "convenience_priority",
        "budget_flexibility",
        "comfort_preference",
        "cancellation_importance",
        "session_only",
    ):
        if key in explicit_fields:
            new_val = getattr(override_dna, key)
            if merged.get(key) != new_val:
                merged[key] = new_val
                changed.append(f"travel_dna.{key}")

    if "interest_weights" in explicit_fields:
        new_iw = dict(override_dna.interest_weights)
        if merged.get("interest_weights") != new_iw:
            merged["interest_weights"] = new_iw
            changed.append("travel_dna.interest_weights")

    if "provenance" in explicit_fields:
        merged["provenance"] = {**(merged.get("provenance") or {}), **dict(override_dna.provenance)}

    if "hard_constraints" in explicit_fields:
        base_hc = dict(merged.get("hard_constraints") or HardConstraintsInput().model_dump())
        ov_hc = override_dna.hard_constraints
        for hkey in ("require_refundable", "wheelchair_accessible_only", "max_walking_distance_m", "max_daily_travel_minutes"):
            if hkey in ov_hc.model_fields_set:
                new_hval = getattr(ov_hc, hkey)
                if base_hc.get(hkey) != new_hval:
                    base_hc[hkey] = new_hval
                    changed.append(f"hard_constraints.{hkey}")
        merged["hard_constraints"] = base_hc

    return TravelDnaInput.model_validate(merged), changed


def _merge_scenario_preferences(
    baseline: Preferences,
    overrides: WhatIfOverrides,
) -> tuple[Preferences, list[str], bool]:
    """Merge hypothetical overrides onto immutable baseline Preferences without mutating baseline."""
    changed: list[str] = []
    merged = baseline.model_dump()
    for field in (
        "destination",
        "start_date",
        "days",
        "adults",
        "budget",
        "interests",
        "pace",
        "flexible_cancellation",
        "min_quality",
    ):
        val = getattr(overrides, field)
        if val is not None and merged.get(field) != val:
            merged[field] = val
            changed.append(field)

    next_dna, dna_changed = _merge_travel_dna(baseline.travel_dna, overrides.travel_dna, overrides.clear_travel_dna)
    merged["travel_dna"] = next_dna.model_dump() if next_dna is not None else None
    changed.extend(dna_changed)

    scenario = Preferences.model_validate(merged)
    quote_context_invalidated = any(
        getattr(scenario, key) != getattr(baseline, key)
        for key in ("destination", "start_date", "days", "adults")
    )
    return scenario, changed, quote_context_invalidated


def _cheapest_feasible(planner: _Planner, *, locks) -> list[dict[str, Any]]:
    """Audit P1-6: the probes only need the cheapest feasible plan at the largest feasible outing count.

    `search_ranked_alternatives(objective="min_total", k=1)` returns exactly `min(planner.search(...), key=total)`
    (same candidate set, pruning and cap) but builds schedules best-first by an admissible total lower bound
    instead of for every combination.
    """
    return planner.search_ranked_alternatives(planner.target, list(locks), objective="min_total", k=1)


def _compute_relaxations(
    scenario_prefs: Preferences,
    scenario_snapshot: dict[str, Any],
    active_locks: list[str],
) -> list[dict[str, Any]]:
    """Suggest actionable constraint relaxations when a scenario is infeasible without mutating user constraints (FR-23.04)."""
    suggestions: list[dict[str, Any]] = []

    if scenario_snapshot.get("date_window_out_of_range") and scenario_snapshot.get("supported_date_range"):
        sr = scenario_snapshot["supported_date_range"]
        suggestions.append({
            "id": "relax-date-window",
            "dimension": "start_date",
            "label": f"Move start date inside {sr['min_date']} – {sr['max_date']}",
            "explanation": (
                f"No dated quotes exist for {scenario_prefs.start_date}. "
                f"Shifting dates into the plannable window ({sr['min_date']} to {sr['max_date']}) restores inventory."
            ),
            "suggested_override": {"start_date": sr["min_date"]},
        })
        return suggestions

    base_dict = _prefs_dump(scenario_prefs)

    # 1. Check whether releasing active locks restores feasibility.
    if active_locks:
        probe = _Planner(base_dict, scenario_snapshot)
        unlocked = _cheapest_feasible(probe, locks=())
        if unlocked:
            cheapest = min(unlocked, key=lambda p: p["metrics"]["total"])
            suggestions.append({
                "id": "relax-locks",
                "dimension": "locks",
                "label": f"Release {len(active_locks)} locked {'offer' if len(active_locks) == 1 else 'offers'}",
                "explanation": (
                    f"Releasing locked offers under this scenario unlocks feasible itineraries starting at "
                    f"{rupees(cheapest['metrics']['total'])}."
                ),
                "suggested_override": {"keep_locks": False},
            })

    # 2. Probe minimum feasible budget under current constraints & locks.
    probe_ceiling = min(10_000_000, max(scenario_prefs.budget * 3, 250_000))
    if probe_ceiling > scenario_prefs.budget:
        budget_probe_prefs = {**base_dict, "budget": probe_ceiling}
        b_planner = _Planner(budget_probe_prefs, scenario_snapshot)
        b_candidates = _cheapest_feasible(b_planner, locks=active_locks)
        if b_candidates:
            min_total = min(p["metrics"]["total"] for p in b_candidates if p["metrics"].get("total") is not None)
            if min_total > scenario_prefs.budget:
                delta = min_total - scenario_prefs.budget
                suggestions.append({
                    "id": "relax-budget",
                    "dimension": "budget",
                    "label": f"Raise budget to {rupees(min_total)}",
                    "explanation": (
                        f"Increasing the budget cap by {rupees(delta)} (to {rupees(min_total)}) makes "
                        f"this {scenario_prefs.adults}-adult {scenario_prefs.days}-day scenario feasible."
                    ),
                    "suggested_override": {"budget": min_total},
                })

    # 3. Probe relaxing individual active Travel DNA hard constraints.
    dna = scenario_prefs.travel_dna
    if dna is not None and has_active_hard_constraints(dna.hard_constraints):
        hc = dna.hard_constraints
        hard_probes = [
            ("require_refundable", False, "Allow non-refundable offers", "Softening the hard refundable-only filter"),
            ("wheelchair_accessible_only", False, "Relax wheelchair-only filter", "Relaxing the hard wheelchair-accessible filter"),
            ("max_walking_distance_m", None, "Remove hard walking-distance cap", "Removing the hard walking-distance limit"),
            ("max_daily_travel_minutes", None, "Remove hard daily transit cap", "Removing the hard daily transit cap"),
        ]
        for hfield, relaxed_val, label, desc in hard_probes:
            curr_val = getattr(hc, hfield)
            if not curr_val:
                continue
            next_hc = {**hc.model_dump(), hfield: relaxed_val}
            next_dna = {**dna.model_dump(), "hard_constraints": next_hc}
            p_planner = _Planner({**base_dict, "travel_dna": next_dna}, scenario_snapshot)
            cands = _cheapest_feasible(p_planner, locks=active_locks)
            if cands:
                cheapest = min(cands, key=lambda p: p["metrics"]["total"])
                suggestions.append({
                    "id": f"relax-{hfield}",
                    "dimension": f"hard_constraints.{hfield}",
                    "label": label,
                    "explanation": f"{desc} unlocks feasible itineraries starting at {rupees(cheapest['metrics']['total'])}.",
                    "suggested_override": {"travel_dna": {"hard_constraints": {hfield: relaxed_val}}},
                })

    # 4. Probe lowering min_quality or relaxing pace if still no suggestion unlocked.
    if not suggestions and scenario_prefs.min_quality > 3.0:
        next_q = max(3.0, round(scenario_prefs.min_quality - 0.5, 1))
        q_planner = _Planner({**base_dict, "min_quality": next_q}, scenario_snapshot)
        cands = _cheapest_feasible(q_planner, locks=active_locks)
        if cands:
            cheapest = min(cands, key=lambda p: p["metrics"]["total"])
            suggestions.append({
                "id": "relax-quality",
                "dimension": "min_quality",
                "label": f"Lower minimum quality to {next_q:g}/5",
                "explanation": f"Allowing quality from {next_q:g}/5 unlocks options starting at {rupees(cheapest['metrics']['total'])}.",
                "suggested_override": {"min_quality": next_q},
            })

    if not suggestions and scenario_prefs.pace != "relaxed":
        p_planner = _Planner({**base_dict, "pace": "relaxed"}, scenario_snapshot)
        cands = _cheapest_feasible(p_planner, locks=active_locks)
        if cands:
            cheapest = min(cands, key=lambda p: p["metrics"]["total"])
            suggestions.append({
                "id": "relax-pace",
                "dimension": "pace",
                "label": "Switch pace to Relaxed",
                "explanation": f"Fewer daily outings unlock feasible trips starting at {rupees(cheapest['metrics']['total'])}.",
                "suggested_override": {"pace": "relaxed"},
            })

    return suggestions


def _build_comparison(
    baseline_prefs: Preferences,
    baseline_plan: dict[str, Any],
    scenario_prefs: Preferences,
    target_plan: dict[str, Any] | None,
    *,
    active_locks: list[str],
    released_locks: list[str],
    locks_blocking: bool,
) -> dict[str, Any]:
    b_rooms = _rooms_for(baseline_plan.get("hotel"), baseline_prefs.adults)
    b_total = baseline_plan["metrics"].get("total")
    b_rem = (baseline_prefs.budget - b_total) if b_total is not None else None
    b_per_adult = round(b_total / baseline_prefs.adults) if b_total is not None else None

    if target_plan is None:
        return {
            "has_target": False,
            "metric_deltas": None,
            "budget_remaining": {"before": b_rem, "after": None, "delta": None},
            "per_adult_total": {"before": b_per_adult, "after": None, "delta": None},
            "occupancy": {
                "adults_before": baseline_prefs.adults,
                "adults_after": scenario_prefs.adults,
                "nights_before": baseline_prefs.days - 1,
                "nights_after": scenario_prefs.days - 1,
                "rooms_before": b_rooms,
                "rooms_after": None,
            },
            "affected_decisions": {
                "hotel_changed": False,
                "supplier_changed": False,
                "activities_added": [],
                "activities_removed": [],
                "policy_changes": [],
                "locks_kept": active_locks,
                "locks_released": released_locks,
                "locks_blocking": locks_blocking,
            },
            "impact_deltas": [],
        }

    metric_deltas = _deltas(baseline_plan, target_plan)
    a_total = target_plan["metrics"].get("total")
    a_rem = (scenario_prefs.budget - a_total) if a_total is not None else None
    rem_delta = (a_rem - b_rem) if (a_rem is not None and b_rem is not None) else None
    a_per_adult = round(a_total / scenario_prefs.adults) if a_total is not None else None
    per_adult_delta = (a_per_adult - b_per_adult) if (a_per_adult is not None and b_per_adult is not None) else None
    a_rooms = _rooms_for(target_plan.get("hotel"), scenario_prefs.adults)

    bh, ah = baseline_plan["hotel"], target_plan["hotel"]
    same_hotel_prop = bool(
        (bh.get("canonical_id") and bh.get("canonical_id") == ah.get("canonical_id"))
        or bh.get("name") == ah.get("name")
    )
    hotel_changed = bh["id"] != ah["id"] and not same_hotel_prop
    supplier_changed = bh["id"] != ah["id"] and same_hotel_prop and bh.get("supplier") != ah.get("supplier")

    b_exps = {e["id"]: e for e in baseline_plan.get("experiences") or []}
    a_exps = {e["id"]: e for e in target_plan.get("experiences") or []}
    added = [
        {"offer_id": eid, "name": a_exps[eid].get("display_name") or a_exps[eid]["name"]}
        for eid in a_exps if eid not in b_exps
    ]
    removed = [
        {"offer_id": eid, "name": b_exps[eid].get("display_name") or b_exps[eid]["name"]}
        for eid in b_exps if eid not in a_exps
    ]

    policy_changes: list[dict[str, Any]] = []
    if bh.get("refundable") != ah.get("refundable") or bh.get("cancellation") != ah.get("cancellation"):
        policy_changes.append({
            "entity": "hotel",
            "name": ah.get("canonical_name") or ah["name"],
            "before_refundable": bh.get("refundable"),
            "after_refundable": ah.get("refundable"),
            "before_policy": bh.get("cancellation"),
            "after_policy": ah.get("cancellation"),
        })

    impact_deltas = build_structured_deltas(baseline_plan, target_plan, metric_deltas, scenario_prefs)
    return {
        "has_target": True,
        "metric_deltas": metric_deltas,
        "budget_remaining": {"before": b_rem, "after": a_rem, "delta": rem_delta},
        "per_adult_total": {"before": b_per_adult, "after": a_per_adult, "delta": per_adult_delta},
        "occupancy": {
            "adults_before": baseline_prefs.adults,
            "adults_after": scenario_prefs.adults,
            "nights_before": baseline_prefs.days - 1,
            "nights_after": scenario_prefs.days - 1,
            "rooms_before": b_rooms,
            "rooms_after": a_rooms,
        },
        "affected_decisions": {
            "hotel_changed": hotel_changed,
            "supplier_changed": supplier_changed,
            "activities_added": added,
            "activities_removed": removed,
            "policy_changes": policy_changes,
            "locks_kept": active_locks,
            "locks_released": released_locks,
            "locks_blocking": locks_blocking,
        },
        "impact_deltas": impact_deltas,
    }


def simulate_what_if(request: WhatIfRequest) -> dict[str, Any]:
    """Run a non-destructive multi-axis What-If simulation against the immutable baseline (Feature #23).

    Guarantees zero writes to saved itineraries or catalogue tables.
    """
    baseline_prefs = request.baseline_preferences
    baseline_sel = request.baseline_selection
    scenario_prefs, changed_dimensions, quote_context_invalidated = _merge_scenario_preferences(
        baseline_prefs, request.overrides,
    )

    # Check saved itinerary revision status read-only when baseline references a saved trip (AC-23.03).
    current_saved_revision: int | None = None
    baseline_stale = False
    if request.baseline_itinerary_id:
        saved = repo.get_itinerary(request.baseline_itinerary_id)
        current_saved_revision = saved["revision"]
        if request.baseline_revision is not None and saved["revision"] != request.baseline_revision:
            baseline_stale = True

    baseline_snapshot = load_synced_snapshot(
        destination=baseline_prefs.destination,
        start_date=baseline_prefs.start_date,
        days=baseline_prefs.days,
        adults=baseline_prefs.adults,
    )
    baseline_plan = evaluate(_prefs_dump(baseline_prefs), baseline_sel.model_dump(), baseline_snapshot)

    # Reuse snapshot cache ONLY when quote context (destination, dates, days, adults) is unchanged (FR-23.02).
    if quote_context_invalidated:
        scenario_snapshot = load_synced_snapshot(
            destination=scenario_prefs.destination,
            start_date=scenario_prefs.start_date,
            days=scenario_prefs.days,
            adults=scenario_prefs.adults,
        )
    else:
        scenario_snapshot = baseline_snapshot

    base_locks = list(baseline_sel.locked_offer_ids)
    if not request.overrides.keep_locks or scenario_prefs.destination != baseline_prefs.destination:
        active_locks: list[str] = []
        released_locks = base_locks
    else:
        release_set = set(request.overrides.release_lock_ids)
        active_locks = [oid for oid in base_locks if oid not in release_set]
        released_locks = [oid for oid in base_locks if oid in release_set]

    if released_locks and "locks" not in changed_dimensions:
        changed_dimensions.append("locks")

    sc_prefs_dict = _prefs_dump(scenario_prefs)

    # Evaluate carried-over baseline selection under the new scenario context (shows why current plan breaks or adapts).
    baseline_carried_over: dict[str, Any] | None = None
    if scenario_prefs.destination == baseline_prefs.destination:
        sc_hotel_ids = {h["id"] for h in scenario_snapshot["hotels"]}
        sc_exp_ids = {e["id"] for e in scenario_snapshot["experiences"]}
        if baseline_sel.hotel_offer_id in sc_hotel_ids and set(baseline_sel.experience_offer_ids) <= sc_exp_ids:
            carried_sel = {
                "hotel_offer_id": baseline_sel.hotel_offer_id,
                "experience_offer_ids": list(baseline_sel.experience_offer_ids),
                "locked_offer_ids": list(active_locks),
            }
            baseline_carried_over = evaluate(sc_prefs_dict, carried_sel, scenario_snapshot)

    # Run multi-objective optimization in the scenario context.
    sc_planner = _Planner(sc_prefs_dict, scenario_snapshot)
    properties = {offer["id"]: group["id"] for group in sc_planner.properties for offer in group["offers"]}
    # Best-first lazy search: same three plans as `_top_options(sc_planner.search(...))`, far fewer schedule DPs.
    raw_plans, raw_recommended = _search_top_options_lazy(
        sc_planner, sc_planner.target, properties, sc_planner.core, locks=tuple(active_locks)
    )
    plans = sc_planner.finalize_plans(raw_plans) if raw_plans else []
    rec_id = raw_recommended["id"] if raw_recommended else None
    recommended = next((p for p in plans if p["id"] == rec_id), plans[0] if plans else None)

    status = "SEARCH_INCOMPLETE" if sc_planner.truncated else "FOUND" if plans else "INFEASIBLE"
    diagnostics: list[str] = []
    if quote_context_invalidated:
        diagnostics.append(
            "Dates, duration, destination, or group size changed — prior quotes were invalidated and "
            "re-evaluated live for occupancy, inventory, and dated rates."
        )
    if released_locks:
        diagnostics.append(
            f"{len(released_locks)} baseline {'lock was' if len(released_locks) == 1 else 'locks were'} "
            "released in this hypothetical scenario."
        )
    if not plans and sc_planner.date_window_out_of_range and sc_planner.supported_date_range:
        sr = sc_planner.supported_date_range
        diagnostics.append(
            f"No dated supplier quotes exist for {scenario_prefs.start_date}. "
            f"Plannable date window is {sr['min_date']} to {sr['max_date']}."
        )
    elif not plans:
        diagnostics.append(
            "No feasible itinerary met all hypothetical constraints, locks, and budget without relaxation."
        )
    diagnostics.extend(calendar_projection_notes(sc_planner.calendar_projection))

    relaxations = _compute_relaxations(scenario_prefs, scenario_snapshot, active_locks) if not plans else []
    locks_blocking = any(r.get("dimension") == "locks" for r in relaxations)

    target_plan = recommended or baseline_carried_over
    comparison = _build_comparison(
        baseline_prefs,
        baseline_plan,
        scenario_prefs,
        target_plan,
        active_locks=active_locks,
        released_locks=released_locks,
        locks_blocking=locks_blocking,
    )

    cat_status = repo.get_catalogue_status()
    catalogue_revision = cat_status["catalogue_revision"]
    fingerprint_seed = {
        "baseline_itinerary_id": request.baseline_itinerary_id,
        "baseline_revision": request.baseline_revision,
        "catalogue_revision": catalogue_revision,
        "scenario_preferences": sc_prefs_dict,
        "recommended_selection": recommended["selection"] if recommended else None,
    }
    scenario_fingerprint = "whatif-" + sha256(canonical_json(fingerprint_seed).encode("utf-8")).hexdigest()[:16]

    can_apply = bool(recommended and recommended.get("feasible") and not baseline_stale)
    apply_blocked_reason: str | None = None
    if baseline_stale:
        apply_blocked_reason = (
            f"Saved itinerary was updated to revision #{current_saved_revision} "
            f"(simulated from revision #{request.baseline_revision}). Refresh your baseline before applying."
        )
    elif not recommended or not recommended.get("feasible"):
        apply_blocked_reason = "No feasible itinerary exists under these hypothetical constraints."

    reopt_plan = classify_reoptimization_change(
        _prefs_dump(baseline_prefs),
        sc_prefs_dict,
        locks_changed=bool(released_locks),
    )
    active_ml_mode, active_ml_model = get_active_ml_ranking()
    active_ml_fp = (
        active_ml_model.artifact_fingerprint
        if (active_ml_mode != "deterministic" and active_ml_model is not None)
        else None
    )
    input_fp = compute_input_fingerprint(
        db_key="what_if",
        catalogue_revision=catalogue_revision,
        preferences=sc_prefs_dict,
        ranking_mode=active_ml_mode,
        ml_artifact_fingerprint=active_ml_fp,
        locks=tuple(active_locks),
    )

    return {
        "mode": "hypothetical",
        "mutated_baseline": False,
        "scenario_fingerprint": scenario_fingerprint,
        "catalogue_revision": catalogue_revision,
        "status": status,
        "optimality_scope": sc_planner.optimality_scope,
        "changed_dimensions": changed_dimensions,
        "quote_context_invalidated": quote_context_invalidated,
        "requires_quote_revalidation_on_apply": True,
        "reoptimization": {
            **reopt_plan,
            "input_fingerprint": input_fp,
            "schedule_calls": sc_planner.schedule_calls,
            "schedule_cache_hits": sc_planner.schedule_cache_hits,
            "cross_request_schedule_hits": sc_planner.cross_request_schedule_hits,
            "cross_request_route_hits": sc_planner.cross_request_route_hits,
        },
        "baseline_itinerary_id": request.baseline_itinerary_id,
        "baseline_revision": request.baseline_revision,
        "current_saved_revision": current_saved_revision,
        "baseline_stale": baseline_stale,
        "can_apply": can_apply,
        "apply_blocked_reason": apply_blocked_reason,
        "baseline": {
            "label": "Current baseline (unchanged)",
            "preferences": _prefs_dump(baseline_prefs),
            "plan": baseline_plan,
        },
        "baseline_carried_over": baseline_carried_over,
        "scenario": {
            "label": "Hypothetical scenario",
            "preferences": sc_prefs_dict,
            "travel_dna_summary": build_discovery_dna_summary(sc_planner.dna),
            "plans": plans,
            "recommended": recommended,
            "supported_date_range": scenario_snapshot.get("supported_date_range"),
        },
        "comparison": comparison,
        "relaxations": relaxations,
        "diagnostics": diagnostics,
    }


def apply_what_if(request: WhatIfApplyRequest) -> dict[str, Any]:
    """Explicit validated commit of a What-If scenario with fresh live quote & revision checks (AC-23.03)."""
    sc_prefs = request.scenario_preferences
    sc_prefs_dict = _prefs_dump(sc_prefs)

    # Always reload live snapshot for the target scenario context to verify live quotes & occupancy.
    fresh_snapshot = load_synced_snapshot(
        destination=sc_prefs.destination,
        start_date=sc_prefs.start_date,
        days=sc_prefs.days,
        adults=sc_prefs.adults,
    )
    try:
        evaluated = evaluate(sc_prefs_dict, request.scenario_selection.model_dump(), fresh_snapshot)
    except ValueError as err:
        raise WhatIfApplyBlocked(str(err), [str(err)]) from err

    if not evaluated["feasible"]:
        violations = list(evaluated.get("violations") or [])
        msg = "Cannot apply scenario: " + (" ".join(violations) or "selected offers are unavailable or infeasible.")
        raise WhatIfApplyBlocked(msg, violations)

    saved_itinerary: dict[str, Any] | None = None
    if request.baseline_itinerary_id:
        if request.expected_revision is None:
            raise WhatIfApplyBlocked(
                "expected_revision is required when applying a scenario onto a saved itinerary.",
                ["Missing expected_revision."],
            )
        # Atomic optimistic concurrency check (raises ItineraryRevisionConflict -> HTTP 409 if stale!).
        saved_itinerary = repo.update_itinerary(
            request.baseline_itinerary_id,
            request.expected_revision,
            preferences=sc_prefs_dict,
            selection=evaluated["selection"],
            plan_snapshot=evaluated,
            change_reason=request.change_reason,
        )

    fresh_discovery = discover(sc_prefs_dict, fresh_snapshot)
    return {
        "applied": True,
        "quote_revalidated": True,
        "scenario_fingerprint": request.scenario_fingerprint,
        "preferences": sc_prefs_dict,
        "plan": evaluated,
        "discovery": fresh_discovery,
        "saved_itinerary": saved_itinerary,
    }
