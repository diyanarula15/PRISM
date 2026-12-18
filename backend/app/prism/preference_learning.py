"""PRISM Feature #25 — Consent-Based Preference Learning (preference-learn-v1).

Pure, privacy-respecting preference learning engine over explicit user-approved feedback:
- Opt-in ONLY: When `learning_consent` is False, NO feedback is collected and NO learned
  suggestions are applied (AC-25.01). Session-only mode works fully without history (AC-25.03).
- Explicit priority: Any explicit preference override ALWAYS takes precedence over inferred
  preferences (AC-25.02).
- Never infers hard constraints (budget caps, wheelchair, refundability requirements) from
  passive or feedback signals — learning affects bounded soft suggestions only (FR-25.04).
- Time-decayed transparent update rules (90-day half-life) that handle contradictory signals
  gracefully and attach exact human-readable `why_inferred` evidence to every suggestion (FR-25.02).
- Zero sensitive or irrelevant personal attributes collected or stored (FR-25.03).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from math import exp, log
from typing import Any

LEARNING_VERSION = "preference-learn-v1"
HALF_LIFE_DAYS = 90.0
DECAY_LAMBDA = log(2.0) / HALF_LIFE_DAYS

ALLOWED_SIGNAL_TYPES = frozenset({
    "explicit_like",
    "explicit_dislike",
    "rejected_recommendation",
    "preference_correction",
    "chosen_objective",
})

ALLOWED_RETENTION_POLICIES = frozenset({
    "session_only",
    "profile_retained",
    "delete_requested",
})

SOFT_LEARNING_FIELDS = (
    "walking_tolerance",
    "crowd_tolerance",
    "convenience_priority",
    "budget_flexibility",
    "comfort_preference",
    "cancellation_importance",
)


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def time_decay_weight(created_at: str | None, *, now: datetime | None = None) -> float:
    """Exponential half-life decay (90d) so stale preference signals fade smoothly."""
    ref = now or datetime.now(timezone.utc)
    dt = _parse_iso(created_at)
    if dt is None:
        return 1.0
    age_days = max(0.0, (ref - dt).total_seconds() / 86400.0)
    return exp(-DECAY_LAMBDA * age_days)


def compute_learned_suggestions(
    profile: dict[str, Any],
    feedback_events: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute transparent, bounded soft preference suggestions from consented feedback.

    Strictly enforces:
    - AC-25.01: If learning_consent is False, returns zero inferred suggestions.
    - AC-25.02: Explicit overrides win over inferred suggestions (flagged as `blocked_by_explicit`).
    - AC-25.03: Cold start (0 events) returns clean neutral baseline with zero errors.
    - FR-25.04: Hard constraints are NEVER modified or inferred.
    """
    consent = bool(profile.get("learning_consent"))
    retention = profile.get("retention_policy") or "session_only"
    provenance = profile.get("provenance") or {}
    explicit_interests = profile.get("interest_weights") or {}

    if not consent or retention == "delete_requested":
        return {
            "learning_version": LEARNING_VERSION,
            "learning_consent": consent,
            "retention_policy": retention,
            "active": False,
            "cold_start": True,
            "signal_count": 0,
            "suggested_pace": None,
            "suggested_soft_dimensions": {},
            "suggested_interest_weights": {},
            "blocked_by_explicit_overrides": [],
            "hard_constraints_untouched": True,
            "notice": (
                "Preference learning is opted out — session-only mode active; no behavioral signals are collected or applied."
            ),
        }

    ref_now = now or datetime.now(timezone.utc)
    # Accumulate signed time-decayed evidence for interests, soft dimensions, and pace.
    interest_pos: dict[str, float] = defaultdict(float)
    interest_neg: dict[str, float] = defaultdict(float)
    interest_cnt: dict[str, int] = defaultdict(int)

    soft_num: dict[str, float] = defaultdict(float)
    soft_den: dict[str, float] = defaultdict(float)
    soft_cnt: dict[str, int] = defaultdict(int)

    pace_scores: dict[str, float] = defaultdict(float)
    pace_cnt: dict[str, int] = defaultdict(int)

    usable_events = 0
    for ev in feedback_events:
        sig = ev.get("signal_type")
        if sig not in ALLOWED_SIGNAL_TYPES or sig == "preference_correction":
            continue
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        w = time_decay_weight(ev.get("created_at"), now=ref_now)
        if w <= 1e-4:
            continue
        usable_events += 1

        # 1. Interest signals from explicit likes / dislikes / rejected recommendations
        tags = payload.get("interests") or ([] if not payload.get("interest") else [payload["interest"]])
        for raw_tag in tags:
            tag = str(raw_tag).strip().lower()
            if not tag:
                continue
            interest_cnt[tag] += 1
            if sig == "explicit_like":
                interest_pos[tag] += w
            elif sig in ("explicit_dislike", "rejected_recommendation"):
                interest_neg[tag] += w

        # 2. Objective / pace affinity signals (never overrides hard budget cap!)
        obj = str(payload.get("objective") or "").strip().lower()
        if sig == "chosen_objective" and obj:
            if "budget" in obj:
                soft_num["budget_flexibility"] += 0.25 * w
                soft_den["budget_flexibility"] += w
                soft_cnt["budget_flexibility"] += 1
            elif "experience" in obj:
                soft_num["comfort_preference"] += 0.72 * w
                soft_den["comfort_preference"] += w
                soft_cnt["comfort_preference"] += 1
                soft_num["budget_flexibility"] += 0.70 * w
                soft_den["budget_flexibility"] += w
                soft_cnt["budget_flexibility"] += 1
            elif "balanced" in obj:
                soft_num["convenience_priority"] += 0.65 * w
                soft_den["convenience_priority"] += w
                soft_cnt["convenience_priority"] += 1

        pace_hint = str(payload.get("pace") or "").strip().lower()
        if pace_hint in ("relaxed", "balanced", "active"):
            mult = 1.0 if sig in ("explicit_like", "chosen_objective") else -0.6
            pace_scores[pace_hint] += mult * w
            pace_cnt[pace_hint] += 1

        # 3. Direct soft-dimension observations (e.g. liked low-walking or low-crowd experience)
        for field in SOFT_LEARNING_FIELDS:
            val = payload.get(field)
            if isinstance(val, (int, float)) and 0.0 <= float(val) <= 1.0:
                target = float(val) if sig != "explicit_dislike" else (1.0 - float(val))
                soft_num[field] += target * w
                soft_den[field] += w
                soft_cnt[field] += 1

    if usable_events == 0:
        return {
            "learning_version": LEARNING_VERSION,
            "learning_consent": True,
            "retention_policy": retention,
            "active": True,
            "cold_start": True,
            "signal_count": 0,
            "suggested_pace": None,
            "suggested_soft_dimensions": {},
            "suggested_interest_weights": {},
            "blocked_by_explicit_overrides": [],
            "hard_constraints_untouched": True,
            "notice": "Learning consent enabled; cold-start neutral defaults remain active until you like, dislike, or choose plans.",
        }

    blocked_explicit: list[dict[str, str]] = []

    # Gradual shrinkage toward neutral 0.5 with prior strength k=2.0 so 1 signal never swings extremes!
    suggested_soft: dict[str, dict[str, Any]] = {}
    for field in SOFT_LEARNING_FIELDS:
        den = soft_den.get(field, 0.0)
        if den <= 0.0:
            continue
        raw_est = (soft_num[field] + 2.0 * 0.5) / (den + 2.0)
        bounded = round(max(0.15, min(0.85, raw_est)), 2)
        if provenance.get(field) == "explicit" and profile.get(field) is not None:
            blocked_explicit.append({
                "field": field,
                "explicit_value": str(profile[field]),
                "inferred_value": str(bounded),
                "reason": "Explicit user preference takes priority over inferred learning (AC-25.02).",
            })
            continue
        suggested_soft[field] = {
            "suggested_value": bounded,
            "confidence": round(den / (den + 2.0), 2),
            "supporting_signals": soft_cnt[field],
            "provenance": "inferred",
            "why_inferred": f"Gradually inferred from {soft_cnt[field]} consented feedback signal(s) with 90-day decay.",
        }

    suggested_interests: dict[str, dict[str, Any]] = {}
    for tag in sorted(interest_cnt):
        pos = interest_pos[tag]
        neg = interest_neg[tag]
        tot = pos + neg
        if tot <= 0.0:
            continue
        # Shrink toward neutral 0.5; contradictory likes+dislikes cancel cleanly toward 0.5
        est = (pos + 1.5 * 0.5) / (tot + 1.5)
        bounded = round(max(0.1, min(0.95, est)), 2)
        if tag in explicit_interests and profile.get("explicit_interest_overrides", {}).get(tag, False):
            blocked_explicit.append({
                "field": f"interest:{tag}",
                "explicit_value": str(explicit_interests[tag]),
                "inferred_value": str(bounded),
                "reason": "Explicit interest weight takes priority over inferred signal (AC-25.02).",
            })
            continue
        direction = "liked" if pos > neg else "disliked" if neg > pos else "mixed feedback on"
        suggested_interests[tag] = {
            "suggested_weight": bounded,
            "confidence": round(tot / (tot + 1.5), 2),
            "supporting_signals": interest_cnt[tag],
            "provenance": "inferred",
            "why_inferred": f"Inferred from {interest_cnt[tag]} consented signal(s) ({direction} {tag}).",
        }

    suggested_pace = None
    if pace_scores:
        best_pace, best_val = max(pace_scores.items(), key=lambda kv: (kv[1], kv[0]))
        if best_val >= 0.75:
            suggested_pace = {
                "pace": best_pace,
                "supporting_signals": pace_cnt[best_pace],
                "why_inferred": f"Chosen or liked {pace_cnt[best_pace]} time(s) under consented learning.",
            }

    return {
        "learning_version": LEARNING_VERSION,
        "learning_consent": True,
        "retention_policy": retention,
        "active": True,
        "cold_start": False,
        "signal_count": usable_events,
        "suggested_pace": suggested_pace,
        "suggested_soft_dimensions": suggested_soft,
        "suggested_interest_weights": suggested_interests,
        "blocked_by_explicit_overrides": blocked_explicit,
        "hard_constraints_untouched": True,
        "notice": (
            f"Derived {len(suggested_soft) + len(suggested_interests)} soft suggestion(s) from "
            f"{usable_events} consented signal(s). Explicit overrides and hard constraints remain untouched."
        ),
    }
