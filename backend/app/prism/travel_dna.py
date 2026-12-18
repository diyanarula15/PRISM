"""Feature #12 — Travel DNA: versioned preference vector, provenance, hard vs soft separation, and explainable scoring.

Pure domain module with zero I/O. Reuses existing PRISM snapshot signals (`activity_requirements`,
`contextual_observations`, `refundable`, `interests`, `quality`, `travel_minutes`) so Travel DNA integrates
directly into `_Planner` without duplicating scoring or data loaders.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .normalize import is_whole
from .schemas import HardConstraintsInput, Preferences, TravelDnaInput

ALGORITHM_VERSION = "travel-dna-v1"
NEUTRAL_DEFAULT = 0.5
SCORE_MEANING = (
    "Weighted preference-alignment index out of 100 computed from your explicit preferences, "
    "active presets, and transparent neutral defaults (not a satisfaction probability)."
)

# Standard 6-factor baseline weights when no soft Travel DNA customization is supplied.
DEFAULT_PLAN_WEIGHTS: dict[str, float] = {
    "interests": 30.0,
    "quality": 20.0,
    "budget": 15.0,
    "pace": 15.0,
    "cancellation": 10.0,
    "reliability": 10.0,
}

SOFT_DIMENSION_META: tuple[tuple[str, str], ...] = (
    ("walking_tolerance", "Walking & physical tolerance"),
    ("crowd_tolerance", "Crowd tolerance"),
    ("convenience_priority", "Convenience & short transit priority"),
    ("budget_flexibility", "Budget flexibility"),
    ("comfort_preference", "Stay & experience comfort"),
    ("cancellation_importance", "Cancellation flexibility priority"),
)

_INTENSITY_LOAD = {"low": 0.15, "moderate": 0.55, "high": 0.95}
_STAIR_LOAD = {"none": 0.0, "low": 0.2, "moderate": 0.55, "steep": 0.95, "high": 0.95}
_CROWD_SEVERITY_LOAD = {"info": 0.25, "low": 0.25, "moderate": 0.6, "high": 0.95, "critical": 1.0}
_HIGH_CROWD_INTERESTS = frozenset({"nightlife", "shopping"})
_QUIET_INTERESTS = frozenset({"wellness", "relaxation", "nature"})


@dataclass(frozen=True)
class SoftDimension:
    key: str
    label: str
    raw_value: float | None
    effective_value: float
    is_neutral_default: bool
    provenance: str


@dataclass(frozen=True)
class ResolvedTravelDna:
    active: bool
    soft_active: bool
    profile_id: str | None
    profile_version: int
    session_only: bool
    dimensions: dict[str, SoftDimension]
    interest_weights: dict[str, float]
    interest_provenance: dict[str, str]
    hard_constraints: HardConstraintsInput
    weights: dict[str, float]
    use_mobility_crowd: bool
    effective_flexible_cancellation: bool


def _normalize_weights_to_100(raw_weights: dict[str, float]) -> dict[str, float]:
    """Normalize positive weights so they sum strictly to 100.00 (FR-12.04)."""
    positive = {k: float(v) for k, v in raw_weights.items() if v > 0}
    total = sum(positive.values())
    if total <= 0:
        return dict(DEFAULT_PLAN_WEIGHTS)
    scaled = {k: round((v / total) * 100.0, 2) for k, v in positive.items()}
    diff = round(100.0 - sum(scaled.values()), 2)
    if diff != 0:
        anchor = max(scaled, key=lambda k: (scaled[k], k))
        scaled[anchor] = round(scaled[anchor] + diff, 2)
    return scaled


def has_active_hard_constraints(hc: HardConstraintsInput) -> bool:
    return bool(
        hc.require_refundable
        or hc.wheelchair_accessible_only
        or hc.max_walking_distance_m is not None
        or hc.max_daily_travel_minutes is not None
    )


def resolve_travel_dna(prefs: Preferences) -> ResolvedTravelDna:
    """Resolve optional TravelDnaInput on Preferences into a bounded, provenance-tagged vector."""
    raw: TravelDnaInput | None = prefs.travel_dna
    prov_in = dict(raw.provenance) if raw else {}
    hc = raw.hard_constraints if raw else HardConstraintsInput()

    dimensions: dict[str, SoftDimension] = {}
    any_soft_set = False
    for key, label in SOFT_DIMENSION_META:
        val = getattr(raw, key, None) if raw is not None else None
        if val is None:
            dimensions[key] = SoftDimension(
                key=key,
                label=label,
                raw_value=None,
                effective_value=NEUTRAL_DEFAULT,
                is_neutral_default=True,
                provenance="neutral_default",
            )
        else:
            any_soft_set = True
            src = prov_in.get(key)
            if src not in ("explicit", "preset", "inferred"):
                src = "preset" if (raw and raw.profile_id) else "explicit"
            dimensions[key] = SoftDimension(
                key=key,
                label=label,
                raw_value=round(float(val), 4),
                effective_value=round(float(val), 4),
                is_neutral_default=False,
                provenance=src,
            )

    raw_iw = dict(raw.interest_weights) if (raw and raw.interest_weights) else {}
    interest_weights: dict[str, float] = {}
    interest_provenance: dict[str, str] = {}
    for tag in prefs.interests:
        if tag in raw_iw:
            interest_weights[tag] = round(float(raw_iw[tag]), 4)
            src = prov_in.get(f"interest:{tag}") or prov_in.get("interests")
            interest_provenance[tag] = src if src in ("explicit", "preset", "inferred") else "explicit"
        else:
            interest_weights[tag] = 1.0
            interest_provenance[tag] = "explicit"
    # Keep explicitly weighted interests outside checkboxes visible in provenance if > 0, without inventing checkboxes.
    has_custom_interest_weights = bool(raw_iw)

    hard_active = has_active_hard_constraints(hc)
    soft_active = any_soft_set or has_custom_interest_weights
    active = bool(raw is not None and (soft_active or hard_active or raw.profile_id))

    use_mobility_crowd = (
        dimensions["walking_tolerance"].raw_value is not None
        or dimensions["crowd_tolerance"].raw_value is not None
    )

    cancel_dim = dimensions["cancellation_importance"]
    effective_flex = bool(
        prefs.flexible_cancellation
        or hc.require_refundable
        or (cancel_dim.raw_value is not None and cancel_dim.effective_value > 0.0)
    )

    if not soft_active:
        weights = dict(DEFAULT_PLAN_WEIGHTS)
    else:
        walk_crowd_w = 14.0 if use_mobility_crowd else 0.0
        convenience = dimensions["convenience_priority"].effective_value
        budget_flex = dimensions["budget_flexibility"].effective_value
        comfort = dimensions["comfort_preference"].effective_value
        cancel_imp = (
            cancel_dim.effective_value
            if cancel_dim.raw_value is not None
            else (0.75 if prefs.flexible_cancellation else 0.15)
        )

        interests_w = 28.0 if has_custom_interest_weights else 25.0
        quality_w = min(26.0, max(8.0, 16.0 + (comfort - 0.5) * 14.0 + (budget_flex - 0.5) * 4.0))
        budget_w = min(26.0, max(6.0, 16.0 - (budget_flex - 0.5) * 12.0 - (convenience - 0.5) * 8.0))
        pace_w = min(28.0, max(8.0, 14.0 + (convenience - 0.5) * 18.0))
        cancel_w = min(16.0, max(3.0, 4.0 + cancel_imp * 11.0)) if effective_flex else 4.0
        reliability_w = 8.0

        weights = _normalize_weights_to_100({
            "interests": interests_w,
            "quality": quality_w,
            "budget": budget_w,
            "pace": pace_w,
            "cancellation": cancel_w,
            "reliability": reliability_w,
            "mobility_crowd": walk_crowd_w,
        })

    return ResolvedTravelDna(
        active=active,
        soft_active=soft_active,
        profile_id=raw.profile_id if raw else None,
        profile_version=(raw.profile_version or 1) if raw else 1,
        session_only=raw.session_only if raw else True,
        dimensions=dimensions,
        interest_weights=interest_weights,
        interest_provenance=interest_provenance,
        hard_constraints=hc,
        weights=weights,
        use_mobility_crowd=use_mobility_crowd,
        effective_flexible_cancellation=effective_flex,
    )


def hard_constraint_violations(offer: dict[str, Any], dna: ResolvedTravelDna, *, experience: bool = False) -> list[str]:
    """Enforce Travel DNA hard restrictions. Hard constraints are NEVER overridden by fit score (AC-12.02)."""
    hc = dna.hard_constraints
    if not has_active_hard_constraints(hc):
        return []
    name = offer.get("display_name") or offer.get("canonical_name") or offer.get("name") or offer.get("id", "Offer")
    issues: list[str] = []

    if hc.require_refundable and offer.get("refundable") is not True:
        status = "non-refundable" if offer.get("refundable") is False else "unconfirmed refundability"
        issues.append(f"{name} has {status}, violating your hard refundable-only constraint.")

    if experience:
        req = offer.get("activity_requirements") or {}
        if hc.wheelchair_accessible_only and req.get("wheelchair_accessible") is not True:
            status = "not wheelchair accessible" if req.get("wheelchair_accessible") is False else "unconfirmed wheelchair accessibility"
            issues.append(f"{name} is {status}, violating your hard accessibility constraint.")

        if hc.max_walking_distance_m is not None:
            walk_m = req.get("walking_distance_m")
            if not is_whole(walk_m):
                issues.append(
                    f"{name} has unconfirmed walking distance, violating your hard {hc.max_walking_distance_m:,}m walking limit."
                )
            elif walk_m > hc.max_walking_distance_m:
                issues.append(
                    f"{name} requires {walk_m:,}m walking, exceeding your hard {hc.max_walking_distance_m:,}m limit."
                )
    return issues


def build_crowd_index(contextual_observations: list[dict[str, Any]]) -> dict[str, float]:
    """Map experience_group_id -> worst crowd load in [0, 1] from persisted contextual observations."""
    loads: dict[str, float] = {}
    for obs in contextual_observations or ():
        if obs.get("observation_type") != "crowd_estimate":
            continue
        gid = obs.get("experience_group_id")
        if not gid:
            continue
        sev = str(obs.get("severity") or "").lower()
        load = _CROWD_SEVERITY_LOAD.get(sev, 0.5)
        if gid not in loads or load > loads[gid]:
            loads[gid] = load
    return loads


def experience_walking_fit(experience: dict[str, Any], dna: ResolvedTravelDna) -> tuple[float, str]:
    """Score [0, 1] matching activity walking/intensity against walking_tolerance; neutral 0.5 when unknown."""
    dim = dna.dimensions["walking_tolerance"]
    if dim.raw_value is None:
        return NEUTRAL_DEFAULT, "neutral_default"
    req = experience.get("activity_requirements")
    if not isinstance(req, dict) or not req:
        return NEUTRAL_DEFAULT, "unknown_requirements"

    loads: list[float] = []
    walk_m = req.get("walking_distance_m")
    if is_whole(walk_m):
        loads.append(min(1.0, walk_m / 4500.0))
    intensity = str(req.get("physical_intensity") or "").lower()
    if intensity in _INTENSITY_LOAD:
        loads.append(_INTENSITY_LOAD[intensity])
    stairs = str(req.get("stair_requirement") or "").lower()
    if stairs in _STAIR_LOAD:
        loads.append(_STAIR_LOAD[stairs])
    if not loads:
        return NEUTRAL_DEFAULT, "unknown_requirements"

    demand = sum(loads) / len(loads)
    tol = dim.effective_value
    # If demand is within traveler tolerance, fit stays high (0.85..1.0); exceeding tolerance lowers fit smoothly.
    if demand <= tol:
        # Slight bonus when active hikers (high tolerance) pick engaging walks rather than 0-effort ones,
        # without ever penalizing easy activities harshly.
        fit_val = 1.0 - 0.12 * (tol - demand)
    else:
        excess = demand - tol
        fit_val = max(0.05, 1.0 - excess * 1.45)
    return round(fit_val, 4), "matched"


def experience_crowd_fit(
    experience: dict[str, Any],
    crowd_by_group: dict[str, float],
    dna: ResolvedTravelDna,
) -> tuple[float, str]:
    """Score [0, 1] matching crowd observations/venue profile against crowd_tolerance; neutral 0.5 when unknown."""
    dim = dna.dimensions["crowd_tolerance"]
    if dim.raw_value is None:
        return NEUTRAL_DEFAULT, "neutral_default"

    gid = experience.get("canonical_id")
    if gid and gid in crowd_by_group:
        crowd_load = crowd_by_group[gid]
        source = "contextual_observation"
    else:
        tags = set(experience.get("interests") or ())
        if tags & _HIGH_CROWD_INTERESTS:
            crowd_load = 0.78
            source = "category_signal"
        elif tags & _QUIET_INTERESTS and not (tags & _HIGH_CROWD_INTERESTS):
            crowd_load = 0.25
            source = "category_signal"
        else:
            return NEUTRAL_DEFAULT, "unknown_crowd"

    tol = dim.effective_value
    if crowd_load <= tol:
        fit_val = 1.0 - 0.08 * (tol - crowd_load)
    else:
        fit_val = max(0.05, 1.0 - (crowd_load - tol) * 1.45)
    return round(fit_val, 4), source


def experience_mobility_crowd_factor(
    experience: dict[str, Any],
    crowd_by_group: dict[str, float],
    dna: ResolvedTravelDna,
) -> float:
    parts: list[float] = []
    if dna.dimensions["walking_tolerance"].raw_value is not None:
        parts.append(experience_walking_fit(experience, dna)[0])
    if dna.dimensions["crowd_tolerance"].raw_value is not None:
        parts.append(experience_crowd_fit(experience, crowd_by_group, dna)[0])
    if not parts:
        return NEUTRAL_DEFAULT
    return sum(parts) / len(parts)


def weighted_interest_fit(
    experiences: list[dict[str, Any]],
    selected_interests: set[str],
    dna: ResolvedTravelDna,
) -> tuple[float, int]:
    """Compute weighted interest alignment in [0, 1] plus integer count of covered selected interests."""
    if not selected_interests:
        return 1.0, 0
    weights = {tag: max(0.0, dna.interest_weights.get(tag, 1.0)) for tag in selected_interests}
    total_w = sum(weights.values())
    if total_w <= 0:
        weights = {tag: 1.0 for tag in selected_interests}
        total_w = float(len(selected_interests))

    covered_tags: set[str] = set()
    per_exp_scores: list[float] = []
    max_single_w = max(weights.values()) if weights else 1.0
    for exp in experiences:
        matched = selected_interests & set(exp.get("interests") or ())
        covered_tags.update(matched)
        if matched:
            best_tag_w = max(weights[t] for t in matched)
            per_exp_scores.append(best_tag_w / max_single_w if max_single_w > 0 else 1.0)
        else:
            per_exp_scores.append(0.0)

    covered_weight_ratio = sum(weights[t] for t in covered_tags) / total_w
    mean_exp_match = sum(per_exp_scores) / len(per_exp_scores) if per_exp_scores else 0.0
    score = 0.65 * covered_weight_ratio + 0.35 * mean_exp_match
    return min(1.0, max(0.0, score)), len(covered_tags)


def active_hard_constraint_labels(hc: HardConstraintsInput) -> list[str]:
    labels: list[str] = []
    if hc.require_refundable:
        labels.append("Refundable offers only (hard constraint)")
    if hc.wheelchair_accessible_only:
        labels.append("Wheelchair-accessible experiences only (hard constraint)")
    if hc.max_walking_distance_m is not None:
        labels.append(f"Max {hc.max_walking_distance_m:,}m walking per experience (hard constraint)")
    if hc.max_daily_travel_minutes is not None:
        labels.append(f"Max {hc.max_daily_travel_minutes} min daily transit (hard constraint)")
    return labels


def build_discovery_dna_summary(dna: ResolvedTravelDna) -> dict[str, Any]:
    """Top-level Travel DNA summary returned on discovery/what-if payloads (FR-12.03 / FR-12.04)."""
    return {
        "active": dna.active,
        "soft_customized": dna.soft_active,
        "algorithm_version": ALGORITHM_VERSION,
        "profile_id": dna.profile_id,
        "profile_version": dna.profile_version,
        "session_only": dna.session_only,
        "score_meaning": SCORE_MEANING,
        "weights": dict(dna.weights),
        "weights_total": round(sum(dna.weights.values()), 2),
        "hard_constraints": dna.hard_constraints.model_dump(),
        "hard_constraints_active": active_hard_constraint_labels(dna.hard_constraints),
        "dimensions": [
            {
                "key": d.key,
                "label": d.label,
                "raw_value": d.raw_value,
                "effective_value": d.effective_value,
                "is_neutral_default": d.is_neutral_default,
                "provenance": d.provenance,
            }
            for d in dna.dimensions.values()
        ],
        "interest_weights": [
            {
                "interest": tag,
                "weight": w,
                "provenance": dna.interest_provenance.get(tag, "explicit"),
            }
            for tag, w in dna.interest_weights.items()
        ],
    }


def build_plan_dna_summary(
    dna: ResolvedTravelDna,
    breakdown: dict[str, float],
    covered: int,
    total_interests: int,
    experiences: list[dict[str, Any]],
    crowd_by_group: dict[str, float],
) -> dict[str, Any]:
    """Per-plan Travel DNA score contribution & transparency payload (FR-12.04)."""
    base = build_discovery_dna_summary(dna)
    labels = {
        "interests": "Interest alignment",
        "quality": "Quality & comfort",
        "budget": "Budget headroom",
        "pace": "Pace & Stay Gravity convenience",
        "cancellation": "Cancellation flexibility",
        "reliability": "Supplier Trust Radar",
        "mobility_crowd": "Walking & crowd fit",
    }
    contributions = []
    for key, max_pts in dna.weights.items():
        earned = breakdown.get(key, 0.0)
        if key == "interests":
            detail = (
                f"Covers {covered} of {total_interests} selected interests (weighted)."
                if total_interests else "No interest filters applied."
            )
        elif key == "mobility_crowd":
            walk_dim = dna.dimensions["walking_tolerance"]
            crowd_dim = dna.dimensions["crowd_tolerance"]
            parts = []
            if walk_dim.raw_value is not None:
                parts.append(f"walking tolerance {round(walk_dim.effective_value * 100)}% ({walk_dim.provenance})")
            if crowd_dim.raw_value is not None:
                parts.append(f"crowd tolerance {round(crowd_dim.effective_value * 100)}% ({crowd_dim.provenance})")
            detail = "Evaluated against " + " and ".join(parts) + "." if parts else "Neutral default applied."
        elif key == "pace":
            conv = dna.dimensions["convenience_priority"]
            detail = (
                f"Stay Gravity & daily cadence weighted by convenience priority ({round(conv.effective_value * 100)}%, {conv.provenance})."
                if not conv.is_neutral_default
                else "Balances daily outing count against Stay Gravity transit minutes."
            )
        elif key == "budget":
            bf = dna.dimensions["budget_flexibility"]
            detail = (
                f"Budget headroom weighted by budget flexibility ({round(bf.effective_value * 100)}%, {bf.provenance})."
                if not bf.is_neutral_default
                else "Rewards lower total trip spend within your hard budget cap."
            )
        elif key == "cancellation":
            detail = (
                "Hard refundable-only filter enforced plus cancellation flexibility scoring."
                if dna.hard_constraints.require_refundable
                else "Scores confirmed refundable terms; unknown policies receive neutral 0.5."
            )
        elif key == "reliability":
            detail = "Derived from Supplier Trust Radar Bayesian reliability scores (neutral 0.5 when unobserved)."
        else:
            detail = "Combines hotel and experience quality ratings."
        contributions.append({
            "key": key,
            "label": labels.get(key, key),
            "earned": earned,
            "max_points": max_pts,
            "detail": detail,
        })

    base["total_score"] = round(sum(breakdown.values()), 2)
    base["contributions"] = contributions
    return base
