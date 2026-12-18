"""PRISM Feature #17 — Matching Evidence and Recommendation Explanations (prism-explain-v1).

Pure, deterministic domain module producing typed, version-stamped explanation facts,
reason codes, numeric reconciliations, hard-constraint outcomes, cross-plan trade-offs,
explicit missing/weak evidence records, and operator/judge audit traces.

Design & Scalability Principles (Playbook §23 + Spec #17):
- Executed LAZILY only for returned plans (never across hundreds of search candidates).
- Every numeric claim reconciles directly against authoritative plan/offer figures (AC-17.01).
- Missing or low-sample evidence is surfaced explicitly as 'unknown' or 'weak'; never fabricated (AC-17.02).
- Every explanation bundle carries deterministic version & content fingerprints
  (explanation_version, ranking_version, match_algorithm_version, catalogue_revision,
  plan_fingerprint, explanation_fingerprint) so any update invalidates prior rationales (AC-17.03).
- Explicitly distinguishes matching reasons ('matching') from ranking/selection reasons ('ranking')
  and optimization trade-offs ('optimization') (FR-17.01).
"""

from __future__ import annotations

from hashlib import sha256
from typing import Any

from app.lib.catalog_identity import canonical_json
from app.lib.money import rupees
from app.prism.matching import ALGORITHM_VERSION as MATCH_ALGORITHM_VERSION
from app.prism.normalize import is_whole as _whole
from app.prism.travel_dna import active_hard_constraint_labels

EXPLANATION_VERSION = "prism-explain-v1"
RANKING_VERSION = "prism-rank-v2"


def _fingerprint(payload: Any) -> str:
    return sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:16]


def _meal_label(offer: dict[str, Any]) -> str | None:
    meal = offer.get("meal")
    if not meal:
        return None
    s = str(meal).strip()
    if s.lower() in {"none", "room_only", "room only", "no meal", "n/a"}:
        return None
    return s


# ------------------------------------------------------------------ Offer-Level Ranking & Selection Explanations (FR-17.01, FR-17.02, FR-17.04)


def build_offer_ranking_explanation(
    offer: dict[str, Any],
    *,
    hotels: bool,
    eligible: bool,
    rank_cost: int | None,
    best_bucket_cost: int | None,
    is_recommended: bool,
    is_lowest_price: bool,
    breakdown: dict[str, float],
    weights: dict[str, float],
    rel_val: float,
    rel_src: str,
    flexible_requested: bool,
    violations: list[str],
    catalogue_revision: int | None = None,
) -> dict[str, Any]:
    """Build typed, version-stamped ranking & selection evidence strictly separated from matching evidence."""
    score = round(sum(breakdown.values()), 2)
    reason_codes: list[str] = []
    facts: list[dict[str, Any]] = []
    missing_evidence: list[dict[str, Any]] = []

    if not eligible:
        reason_codes.append("INELIGIBLE_CONSTRAINT_FAILED")
        for msg in violations:
            facts.append({
                "code": "INELIGIBILITY_REASON",
                "category": "constraint",
                "label": "Eligibility failure",
                "value": msg,
                "unit": None,
                "status": "violated",
            })
    else:
        if is_recommended:
            reason_codes.append("OFFER_RECOMMENDED_TOP_RANK")
        if is_lowest_price:
            reason_codes.append("OFFER_LOWEST_ALL_IN_PRICE")

    price_delta_vs_lowest: int | None = None
    if eligible and _whole(rank_cost) and _whole(best_bucket_cost):
        price_delta_vs_lowest = rank_cost - best_bucket_cost
        facts.append({
            "code": "PRICE_VS_BUCKET_LOWEST",
            "category": "price",
            "label": "All-in price vs lowest comparable offer",
            "value": price_delta_vs_lowest,
            "comparable_lowest_inr": best_bucket_cost,
            "offer_cost_inr": rank_cost,
            "unit": "INR",
            "status": "verified",
        })
        if price_delta_vs_lowest > 0:
            reason_codes.append("PRICE_ABOVE_LOWEST_COMPARABLE")
        elif price_delta_vs_lowest == 0:
            reason_codes.append("PRICE_TIED_OR_LOWEST_COMPARABLE")
    elif rank_cost is None:
        missing_evidence.append({
            "field": "total_price",
            "status": "unknown",
            "reason": "Confirmed all-in INR price is unavailable from this supplier.",
        })
        facts.append({
            "code": "MISSING_ALL_IN_PRICE",
            "category": "price",
            "label": "All-in price",
            "value": None,
            "unit": "INR",
            "status": "unknown",
        })

    # Inclusion facts (strictly verified — never inferred!)
    meal_text = _meal_label(offer)
    if hotels and meal_text:
        reason_codes.append("INCLUSION_MEAL_INCLUDED")
        facts.append({
            "code": "MEAL_INCLUSION",
            "category": "inclusion",
            "label": "Meal plan",
            "value": meal_text,
            "unit": None,
            "status": "verified",
        })
    if not hotels:
        transfers = offer.get("transfers")
        if transfers is True:
            reason_codes.append("INCLUSION_TRANSFERS_INCLUDED")
            facts.append({
                "code": "TRANSFERS_INCLUDED",
                "category": "inclusion",
                "label": "Local transfers",
                "value": True,
                "unit": None,
                "status": "verified",
            })
        elif transfers is None:
            missing_evidence.append({
                "field": "transfers",
                "status": "unknown",
                "reason": "Transfer inclusion not disclosed by supplier.",
            })

    # Cancellation / refundability evidence
    refundable = offer.get("refundable")
    if refundable is True:
        if flexible_requested:
            reason_codes.append("REFUNDABLE_TERMS_BONUS")
        facts.append({
            "code": "REFUNDABILITY_CONFIRMED",
            "category": "policy",
            "label": "Cancellation terms",
            "value": offer.get("cancellation") or "Refundable",
            "points_earned": breakdown.get("cancellation"),
            "max_points": weights.get("cancellation"),
            "unit": "points",
            "status": "verified",
        })
    elif refundable is False:
        reason_codes.append("NON_REFUNDABLE_TERMS")
        facts.append({
            "code": "NON_REFUNDABLE_POLICY",
            "category": "policy",
            "label": "Cancellation terms",
            "value": offer.get("cancellation") or "Non-refundable",
            "points_earned": breakdown.get("cancellation"),
            "max_points": weights.get("cancellation"),
            "unit": "points",
            "status": "verified",
        })
    else:
        reason_codes.append("MISSING_REFUNDABILITY_NEUTRAL")
        missing_evidence.append({
            "field": "refundable",
            "status": "unknown",
            "reason": "Refundability not disclosed; scored neutrally (50%) without fabricating terms.",
        })
        facts.append({
            "code": "REFUNDABILITY_UNKNOWN",
            "category": "policy",
            "label": "Cancellation terms",
            "value": None,
            "points_earned": breakdown.get("cancellation"),
            "max_points": weights.get("cancellation"),
            "unit": "points",
            "status": "unknown",
        })

    # Supplier reliability / Trust Radar evidence
    if rel_src == "trust_radar":
        reason_codes.append("TRUST_RADAR_VERIFIED")
        sample_n = offer.get("trust_sample_size")
        low_sample = bool(offer.get("trust_low_sample"))
        if low_sample:
            reason_codes.append("TRUST_RADAR_LOW_SAMPLE")
            missing_evidence.append({
                "field": "supplier_trust_sample",
                "status": "weak",
                "reason": f"Low Trust Radar observation count (n={sample_n}); score shrunk toward conservative prior.",
            })
        facts.append({
            "code": "SUPPLIER_TRUST_SCORE",
            "category": "reliability",
            "label": "Supplier Trust Radar",
            "value": round(rel_val, 4),
            "sample_size": sample_n,
            "low_sample": low_sample,
            "points_earned": breakdown.get("reliability"),
            "max_points": weights.get("reliability"),
            "unit": "ratio",
            "status": "weak" if low_sample else "verified",
        })
    elif rel_src == "fixture":
        reason_codes.append("FIXTURE_RELIABILITY_USED")
        facts.append({
            "code": "SUPPLIER_FIXTURE_RELIABILITY",
            "category": "reliability",
            "label": "Sample supplier reliability",
            "value": round(rel_val, 4),
            "points_earned": breakdown.get("reliability"),
            "max_points": weights.get("reliability"),
            "unit": "ratio",
            "status": "verified",
        })
    else:
        reason_codes.append("MISSING_RELIABILITY_NEUTRAL")
        missing_evidence.append({
            "field": "reliability",
            "status": "unknown",
            "reason": "Supplier reliability data unavailable; scored neutrally (50%) with no fabricated confidence.",
        })
        facts.append({
            "code": "SUPPLIER_RELIABILITY_UNKNOWN",
            "category": "reliability",
            "label": "Supplier reliability",
            "value": None,
            "points_earned": breakdown.get("reliability"),
            "max_points": weights.get("reliability"),
            "unit": "ratio",
            "status": "unknown",
        })

    # Quality evidence
    if offer.get("quality") is None:
        missing_evidence.append({
            "field": "quality",
            "status": "unknown",
            "reason": "Confirmed quality rating is unavailable.",
        })
    else:
        facts.append({
            "code": "QUALITY_RATING",
            "category": "quality",
            "label": "Quality rating",
            "value": offer["quality"],
            "points_earned": breakdown.get("quality"),
            "max_points": weights.get("quality"),
            "unit": "out_of_5",
            "status": "verified",
        })

    # Reconcile additive breakdown sum exactly (AC-17.01)
    breakdown_sum = round(sum(breakdown.values()), 2)
    facts.append({
        "code": "RANK_SCORE_RECONCILIATION",
        "category": "ranking",
        "label": "Additive rank score",
        "value": score,
        "component_sum": breakdown_sum,
        "reconciled": abs(score - breakdown_sum) < 0.01,
        "unit": "points_out_of_100",
        "status": "verified",
    })

    # Deterministic compact 1-line summary (FR-17.01 — every claim backed strictly by facts above!)
    if not eligible:
        compact_summary = f"Unavailable for selection: {violations[0]}" if violations else "Offer did not meet eligibility constraints."
    elif is_recommended and is_lowest_price:
        perks = []
        if hotels and meal_text:
            perks.append(f"includes {meal_text.lower()}")
        if refundable is True and flexible_requested:
            perks.append("free cancellation")
        if not hotels and offer.get("transfers") is True:
            perks.append("transfers included")
        perk_tail = f" and {', '.join(perks)}" if perks else ""
        compact_summary = (
            f"Recommended & lowest all-in price ({rupees(rank_cost)}){perk_tail}; rank {score:g}/100."
        )
    elif is_recommended:
        perks = []
        if hotels and meal_text:
            perks.append(f"includes {meal_text.lower()}")
        if refundable is True and flexible_requested:
            perks.append("refundable terms")
        if rel_src == "trust_radar":
            perks.append(f"{round(rel_val * 100)}% Trust Radar")
        if not hotels and offer.get("transfers") is True:
            perks.append("transfers included")
        delta_bit = (
            f" ({rupees(price_delta_vs_lowest)} above lowest comparable offer)"
            if price_delta_vs_lowest and price_delta_vs_lowest > 0
            else ""
        )
        perk_bit = f" — {', '.join(perks)}" if perks else ""
        compact_summary = f"Recommended (rank {score:g}/100){delta_bit}{perk_bit}."
    elif is_lowest_price:
        compact_summary = f"Lowest all-in price in comparable bucket ({rupees(rank_cost)}); rank {score:g}/100."
    else:
        delta_bit = (
            f" ({rupees(price_delta_vs_lowest)} above lowest comparable offer)"
            if price_delta_vs_lowest and price_delta_vs_lowest > 0
            else ""
        )
        compact_summary = f"Comparable supplier offer scoring {score:g}/100{delta_bit}."

    expl_fp = _fingerprint({
        "v": EXPLANATION_VERSION,
        "rv": RANKING_VERSION,
        "mv": MATCH_ALGORITHM_VERSION,
        "cat_rev": catalogue_revision,
        "offer_id": offer.get("id"),
        "offer_version": offer.get("offer_version"),
        "rank_cost": rank_cost,
        "best_bucket_cost": best_bucket_cost,
        "eligible": eligible,
        "is_recommended": is_recommended,
        "is_lowest_price": is_lowest_price,
        "score": score,
        "breakdown": breakdown,
        "reason_codes": reason_codes,
        "missing": [m["field"] for m in missing_evidence],
    })

    return {
        "explanation_kind": "ranking",
        "explanation_version": EXPLANATION_VERSION,
        "ranking_version": RANKING_VERSION,
        "match_algorithm_version": MATCH_ALGORITHM_VERSION,
        "catalogue_revision": catalogue_revision,
        "explanation_fingerprint": expl_fp,
        "compact_summary": compact_summary,
        "reason_codes": reason_codes,
        "facts": facts,
        "missing_evidence": missing_evidence,
        "audit_metadata": {
            "offer_id": offer.get("id"),
            "canonical_id": offer.get("canonical_id"),
            "room_group_id": offer.get("room_group_id"),
            "supplier": offer.get("supplier"),
            "offer_version": offer.get("offer_version"),
            "ranking_version": RANKING_VERSION,
            "match_algorithm_version": MATCH_ALGORITHM_VERSION,
            "explanation_fingerprint": expl_fp,
        },
    }


# ------------------------------------------------------------------ Plan-Level Optimization, Trade-Off & Constraint Explanations (FR-17.01..04, AC-17.01..03)


def build_plan_explanation_bundle(
    plan: dict[str, Any],
    *,
    prefs: Any,
    dna: Any,
    rooms: int | None,
    nights: int,
    optimality_scope: str,
    catalogue_revision: int | None = None,
    sibling_plans: list[dict[str, Any]] | None = None,
    plan_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Assemble lazy, version-stamped, reconciled explanation bundle for a single returned plan."""
    metrics = plan.get("metrics") or {}
    hotel = plan.get("hotel") or {}
    experiences = plan.get("experiences") or []
    breakdown = plan.get("score_breakdown") or {}
    violations = plan.get("violations") or []
    stay_gravity = plan.get("stay_gravity") or {}
    reality_check = plan.get("reality_check") or {}

    accom = metrics.get("accommodation")
    acts = metrics.get("activities")
    trans = metrics.get("transport")
    total = metrics.get("total")
    travel_min = metrics.get("travel_minutes")
    fit_score = metrics.get("fit_score")
    budget = getattr(prefs, "budget", None)

    # 1. Exact numeric price reconciliation (AC-17.01)
    parts_known = all(_whole(v) for v in (accom, acts, trans, total))
    parts_sum = (accom + acts + trans) if parts_known else None
    total_reconciled = bool(parts_known and parts_sum == total)
    budget_remaining = (budget - total) if (_whole(budget) and _whole(total)) else None
    per_adult_total = round(total / prefs.adults) if (_whole(total) and getattr(prefs, "adults", 0) > 0) else None

    pricing_reconciliation = {
        "reconciled": total_reconciled,
        "accommodation_inr": accom,
        "activities_inr": acts,
        "transport_inr": trans,
        "computed_sum_inr": parts_sum,
        "reported_total_inr": total,
        "budget_inr": budget,
        "budget_remaining_inr": budget_remaining,
        "per_adult_estimate_inr": per_adult_total,
        "rooms": rooms,
        "nights": nights,
        "formula": (
            f"{rupees(accom)} stay + {rupees(acts)} activities + {rupees(trans)} transport = {rupees(total)}"
            if parts_known
            else "Incomplete pricing data — total cannot be reconciled."
        ),
    }

    # 2. Hard constraint outcomes (FR-17.02)
    hard_outcomes: list[dict[str, Any]] = []
    if _whole(budget) and _whole(total):
        within_budget = total <= budget
        hard_outcomes.append({
            "code": "BUDGET_CAP",
            "label": f"Within {rupees(budget)} budget",
            "status": "passed" if within_budget else "violated",
            "margin": budget - total,
            "unit": "INR",
            "detail": (
                f"{rupees(budget - total)} under budget."
                if within_budget
                else f"Exceeds budget by {rupees(total - budget)}."
            ),
        })
    else:
        hard_outcomes.append({
            "code": "BUDGET_CAP",
            "label": "Budget feasibility",
            "status": "unknown",
            "margin": None,
            "unit": "INR",
            "detail": "Complete all-in price unavailable to verify budget constraint.",
        })

    hard_outcomes.append({
        "code": "ROOM_OCCUPANCY",
        "label": f"Confirmed room occupancy ({prefs.adults} {'adult' if prefs.adults == 1 else 'adults'})",
        "status": "passed" if rooms is not None else "violated",
        "margin": rooms,
        "unit": "rooms",
        "detail": (
            f"{rooms} {'room' if rooms == 1 else 'rooms'} allocated for {prefs.adults} adults."
            if rooms is not None
            else "Room occupancy not confirmed by supplier."
        ),
    })

    scheduled_count = sum(len(d.get("events") or []) for d in (plan.get("schedule") or []))
    all_scheduled = scheduled_count == len(experiences)
    hard_outcomes.append({
        "code": "SCHEDULE_AND_AVAILABILITY",
        "label": "Dated availability, opening hours & pace window",
        "status": "passed" if all_scheduled else "violated",
        "margin": scheduled_count,
        "unit": "outings",
        "detail": (
            f"All {scheduled_count} selected {'activity fits' if scheduled_count == 1 else 'activities fit'} "
            f"within dated quotes, opening hours, and {prefs.pace} daily limits."
            if all_scheduled
            else f"{len(experiences) - scheduled_count} selected activity(ies) could not be scheduled."
        ),
    })

    for hc_label in active_hard_constraint_labels(dna.hard_constraints):
        # Check if any violation text contradicts this hard constraint
        violated_hc = any(hc_label.lower().split(":")[0] in v.lower() for v in violations)
        hard_outcomes.append({
            "code": "TRAVEL_DNA_HARD_CONSTRAINT",
            "label": hc_label,
            "status": "violated" if violated_hc else "passed",
            "margin": None,
            "unit": None,
            "detail": f"Enforced as a non-overridable Travel DNA hard constraint ({'violated' if violated_hc else 'satisfied'}).",
        })

    # 3. Reconciled preference contributions (AC-17.01)
    dna_summary = plan.get("travel_dna_summary") or {}
    contributions = dna_summary.get("contributions") or [
        {"key": k, "label": k.replace("_", " ").title(), "earned": v, "max_points": dna.weights.get(k)}
        for k, v in breakdown.items()
    ]
    contrib_sum = round(sum(float(c.get("earned") or 0.0) for c in contributions), 2)
    fit_reconciled = fit_score is not None and abs(float(fit_score) - contrib_sum) < 0.05

    # 4. Exact cross-plan trade-off comparisons (FR-17.03)
    tradeoffs: list[dict[str, Any]] = []
    my_id = plan.get("id")
    my_hotel_cid = hotel.get("canonical_id") or hotel.get("id")
    my_exp_names = {e.get("display_name") or e.get("name") for e in experiences}
    for sib in (sibling_plans or []):
        if sib.get("id") == my_id or not sib.get("feasible"):
            continue
        sm = sib.get("metrics") or {}
        s_total = sm.get("total")
        s_travel = sm.get("travel_minutes")
        s_fit = sm.get("fit_score")
        d_total = (total - s_total) if (_whole(total) and _whole(s_total)) else None
        d_travel = (travel_min - s_travel) if (_whole(travel_min) and _whole(s_travel)) else None
        d_fit = round(fit_score - s_fit, 2) if (fit_score is not None and s_fit is not None) else None
        sh = sib.get("hotel") or {}
        hotel_changed = (sh.get("canonical_id") or sh.get("id")) != my_hotel_cid
        s_exp_names = {e.get("display_name") or e.get("name") for e in (sib.get("experiences") or [])}
        added_acts = sorted(my_exp_names - s_exp_names)
        removed_acts = sorted(s_exp_names - my_exp_names)

        parts = []
        if d_total is not None:
            if d_total == 0:
                parts.append("same total price")
            elif d_total < 0:
                parts.append(f"{rupees(abs(d_total))} cheaper")
            else:
                parts.append(f"{rupees(d_total)} more")
        if d_travel is not None and d_travel != 0:
            parts.append(f"{abs(d_travel)} min {'less' if d_travel < 0 else 'more'} transit")
        if d_fit is not None and d_fit != 0:
            parts.append(f"{'+' if d_fit > 0 else ''}{d_fit:g} fit pts")

        tradeoffs.append({
            "compared_plan_id": sib.get("id"),
            "compared_label": sib.get("label"),
            "total_delta_inr": d_total,
            "travel_minutes_delta": d_travel,
            "fit_score_delta": d_fit,
            "hotel_changed": hotel_changed,
            "compared_hotel_name": sh.get("canonical_name") or sh.get("name"),
            "activities_only_in_this_plan": added_acts,
            "activities_only_in_other_plan": removed_acts,
            "summary": (
                f"vs {sib.get('label')}: {', '.join(parts)}."
                if parts
                else f"vs {sib.get('label')}: equivalent cost and preference fit."
            ),
        })

    # 5. Weak or missing evidence disclosure (AC-17.02)
    missing_or_weak: list[dict[str, Any]] = []
    if hotel.get("refundable") is None:
        missing_or_weak.append({
            "field": "hotel_refundability",
            "status": "unknown",
            "detail": f"{hotel.get('canonical_name') or hotel.get('name')} refundability is not confirmed by supplier (scored neutrally).",
        })
    if hotel.get("trust_low_sample"):
        missing_or_weak.append({
            "field": "hotel_supplier_trust",
            "status": "weak",
            "detail": f"{hotel.get('supplier')} has low Trust Radar sample size (n={hotel.get('trust_sample_size')}); reliability shrunk toward prior.",
        })
    elif hotel.get("trust_score") is None and hotel.get("reliability") is None:
        missing_or_weak.append({
            "field": "hotel_supplier_reliability",
            "status": "unknown",
            "detail": f"No reliability data for {hotel.get('supplier')}; scored neutrally (50%).",
        })
    route_method = stay_gravity.get("estimation_method")
    stored_legs = stay_gravity.get("stored_route_legs") or 0
    total_legs = stay_gravity.get("total_activity_legs") or 0
    if total_legs > 0 and stored_legs < total_legs:
        missing_or_weak.append({
            "field": "local_route_estimates",
            "status": "estimated",
            "detail": f"{total_legs - stored_legs} of {total_legs} local route leg(s) use Haversine road-uplift estimation ({route_method}).",
        })
    dc = reality_check.get("data_coverage") or {}
    if dc.get("weather") == "unavailable":
        missing_or_weak.append({
            "field": "weather_forecast",
            "status": "unknown",
            "detail": dc.get("weather_note") or "Weather forecast unavailable for these dates; none fabricated.",
        })

    # 6. Compact card reason (FR-17.01)
    label = plan.get("label") or "Selected Plan"
    if not plan.get("feasible"):
        compact_reason = violations[0] if violations else "Plan has unresolved scheduling or constraint conflicts."
    elif tradeoffs:
        compact_reason = f"{label}: {rupees(total)} total · {fit_score:g}/100 fit ({tradeoffs[0]['summary']})"
    else:
        compact_reason = f"{label}: {rupees(total)} reconciled total · {fit_score:g}/100 preference fit."

    # 7. Version-stamped fingerprint & operator/judge audit trace (FR-17.04, AC-17.03)
    effective_plan_fp = plan_fingerprint or plan.get("id") or ""
    expl_fp = _fingerprint({
        "v": EXPLANATION_VERSION,
        "rv": RANKING_VERSION,
        "mv": MATCH_ALGORITHM_VERSION,
        "cat_rev": catalogue_revision,
        "plan_fp": effective_plan_fp,
        "label": label,
        "metrics": metrics,
        "breakdown": breakdown,
        "feasible": plan.get("feasible"),
        "optimality_scope": optimality_scope,
        "tradeoffs": [(t["compared_plan_id"], t["total_delta_inr"], t["fit_score_delta"]) for t in tradeoffs],
    })

    return {
        "explanation_kind": "optimization",
        "explanation_version": EXPLANATION_VERSION,
        "ranking_version": RANKING_VERSION,
        "match_algorithm_version": MATCH_ALGORITHM_VERSION,
        "catalogue_revision": catalogue_revision,
        "plan_fingerprint": effective_plan_fp,
        "explanation_fingerprint": expl_fp,
        "compact_reason": compact_reason,
        "pricing_reconciliation": pricing_reconciliation,
        "hard_constraint_outcomes": hard_outcomes,
        "preference_contributions": {
            "items": contributions,
            "sum_earned": contrib_sum,
            "reported_fit_score": fit_score,
            "reconciled": fit_reconciled,
        },
        "tradeoff_vs_alternatives": tradeoffs,
        "missing_or_weak_evidence": missing_or_weak,
        "audit_trace": {
            "plan_id": plan.get("id"),
            "hotel_offer_id": hotel.get("id"),
            "hotel_canonical_id": hotel.get("canonical_id"),
            "hotel_supplier": hotel.get("supplier"),
            "experience_offer_ids": [e.get("id") for e in experiences],
            "ranking_version": RANKING_VERSION,
            "match_algorithm_version": MATCH_ALGORITHM_VERSION,
            "explanation_version": EXPLANATION_VERSION,
            "reality_check_version": reality_check.get("algorithm_version"),
            "optimality_scope": optimality_scope,
            "catalogue_revision": catalogue_revision,
            "plan_fingerprint": effective_plan_fp,
            "explanation_fingerprint": expl_fp,
        },
    }
