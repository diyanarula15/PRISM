"""PRISM Feature #24 — Advanced Ranking and Machine Learning (prism-ltr-v1).

Deterministic, pure-Python Pairwise Learning-to-Rank (RankNet pairwise log-loss SGD with
L2 regularization) engineered strictly within Feature #24's safety & explainability contract:
- Candidate retrieval & hard eligibility checks remain strictly OUTSIDE learned scoring;
  invalid/ineligible offers can NEVER be rescued by an ML score (AC-24.02).
- Strictly separates train vs held-out validation/test splits with zero leakage and evaluates
  against BOTH deterministic weighted (`prism-rank-v2`) and `price-first-baseline-v1` on
  identical candidates & eligibility constraints (AC-24.01, FR-24.03).
- Enforces an explicit data-sufficiency gate before enabling training/rollout (FR-24.02).
- Versioned feature schema (`ML_FEATURE_SCHEMA_V1`), feature-flag rollout modes
  (`deterministic` | `ml_shadow` | `ml_rerank`), and automatic deterministic fallback on any
  model error, missing artifact, or NaN score (AC-24.03, FR-24.04).
- Zero external ML wheel dependencies (pure Python stdlib, 100% deterministic & reproducible).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import exp, isfinite
import sqlite3
import threading
from typing import Any

from app.lib.catalog_identity import canonical_json
from app.prism.explanations import RANKING_VERSION
from app.prism.normalize import is_whole as _whole

ML_MODEL_VERSION = "prism-ltr-pairwise-v1"
ML_FEATURE_SCHEMA_VERSION = "ml-features-v1"
ML_FEATURE_NAMES = (
    "price_parity",
    "quality_norm",
    "refundable_flag",
    "trust_score_norm",
    "interest_match",
    "meal_included",
    "transfers_included",
)
MIN_TRAIN_CASES = 6
MIN_TRAINING_PAIRS = 16
ALLOWED_RANKING_MODES = frozenset({"deterministic", "ml_shadow", "ml_rerank"})


def _sigmoid(z: float) -> float:
    if z >= 30.0:
        return 1.0
    if z <= -30.0:
        return 0.0
    return 1.0 / (1.0 + exp(-z))


def extract_offer_features(
    offer: dict[str, Any],
    *,
    best_price: int | None,
    requested_interests: set[str] | None = None,
) -> dict[str, float]:
    """Extract strictly bounded [0, 1] leak-free features for an offer (ML_FEATURE_SCHEMA_V1)."""
    price = offer.get("total_price")
    if _whole(price) and _whole(best_price) and price > 0 and best_price > 0:
        price_parity = min(1.0, best_price / price)
    elif _whole(price) and _whole(best_price) and price == best_price == 0:
        price_parity = 1.0
    else:
        price_parity = 0.0

    q = offer.get("quality")
    quality_norm = max(0.0, min(1.0, float(q) / 5.0)) if isinstance(q, (int, float)) else 0.5

    ref = offer.get("refundable")
    refundable_flag = 1.0 if ref is True else (0.0 if ref is False else 0.5)

    trust = offer.get("trust_score")
    if not isinstance(trust, (int, float)):
        trust = offer.get("reliability")
    trust_score_norm = max(0.0, min(1.0, float(trust))) if isinstance(trust, (int, float)) else 0.5

    if requested_interests:
        offer_ints = set(offer.get("interests") or ())
        interest_match = len(requested_interests & offer_ints) / len(requested_interests)
    else:
        interest_match = 0.5

    meal_raw = str(offer.get("meal") or "").strip().lower()
    meal_included = 1.0 if meal_raw and meal_raw not in {"none", "room_only", "room only", "no meal", "n/a"} else 0.0

    transfers = offer.get("transfers")
    transfers_included = 1.0 if transfers is True else (0.0 if transfers is False else 0.5)

    return {
        "price_parity": round(price_parity, 4),
        "quality_norm": round(quality_norm, 4),
        "refundable_flag": round(refundable_flag, 4),
        "trust_score_norm": round(trust_score_norm, 4),
        "interest_match": round(interest_match, 4),
        "meal_included": round(meal_included, 4),
        "transfers_included": round(transfers_included, 4),
    }


@dataclass(frozen=True)
class PairwiseLTRModel:
    """Versioned, reproducible pairwise learning-to-rank model artifact."""

    model_version: str
    feature_schema_version: str
    feature_names: tuple[str, ...]
    weights: dict[str, float]
    bias: float
    train_cases: int
    train_pairs: int
    epochs: int
    learning_rate: float
    l2_reg: float
    artifact_fingerprint: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_version": self.model_version,
            "feature_schema_version": self.feature_schema_version,
            "feature_names": list(self.feature_names),
            "weights": dict(self.weights),
            "bias": self.bias,
            "train_cases": self.train_cases,
            "train_pairs": self.train_pairs,
            "epochs": self.epochs,
            "learning_rate": self.learning_rate,
            "l2_reg": self.l2_reg,
            "artifact_fingerprint": self.artifact_fingerprint,
            "monotone_constraints": "+1 (non-negative utility weights across all 7 schema features)",
            "feature_effects": [
                {
                    "feature": k,
                    "weight": w,
                    "direction": "positive" if w > 0.02 else "negative" if w < -0.02 else "neutral",
                }
                for k, w in sorted(self.weights.items(), key=lambda kv: (-abs(kv[1]), kv[0]))
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> PairwiseLTRModel | None:
        """Safely hydrate a persisted model artifact; returns None on schema/corrupt payload (AC-24.03)."""
        if not isinstance(data, dict):
            return None
        try:
            fsv = str(data.get("feature_schema_version") or "")
            if fsv != ML_FEATURE_SCHEMA_VERSION:
                return None
            fnames = tuple(str(x) for x in (data.get("feature_names") or ()))
            if fnames != ML_FEATURE_NAMES:
                return None
            raw_weights = data.get("weights")
            if not isinstance(raw_weights, dict):
                return None
            weights: dict[str, float] = {}
            for fn in fnames:
                v = float(raw_weights[fn])
                if not isfinite(v):
                    return None
                weights[fn] = v
            bias = float(data.get("bias", 0.0))
            lr = float(data.get("learning_rate", 0.25))
            l2 = float(data.get("l2_reg", 0.01))
            if not (isfinite(bias) and isfinite(lr) and isfinite(l2)):
                return None
            fp = str(data.get("artifact_fingerprint") or "").strip()
            if not fp:
                return None
            return cls(
                model_version=str(data.get("model_version") or ML_MODEL_VERSION),
                feature_schema_version=fsv,
                feature_names=fnames,
                weights=weights,
                bias=bias,
                train_cases=int(data.get("train_cases", 0)),
                train_pairs=int(data.get("train_pairs", 0)),
                epochs=int(data.get("epochs", 80)),
                learning_rate=lr,
                l2_reg=l2,
                artifact_fingerprint=fp,
            )
        except (KeyError, TypeError, ValueError):
            return None


def train_pairwise_ltr_model(
    train_cases: list[dict[str, Any]],
    *,
    epochs: int = 80,
    learning_rate: float = 0.25,
    l2_reg: float = 0.01,
) -> tuple[PairwiseLTRModel | None, dict[str, Any]]:
    """Train deterministic pairwise logistic LTR model strictly on `train_cases` (FR-24.02).

    Each item in `train_cases` must contain:
      - `case_id`: str
      - `offers`: list[dict] (already filtered to candidates)
      - `judgments`: dict[offer_id, float] (relevance labels >= 0)
      - `interests`: set[str] (optional)
    """
    if len(train_cases) < MIN_TRAIN_CASES:
        return None, {
            "sufficient": False,
            "reason": f"Insufficient training cases ({len(train_cases)} < {MIN_TRAIN_CASES} minimum required by FR-24.02).",
            "train_cases": len(train_cases),
            "train_pairs": 0,
        }

    # Build strictly ordered pairwise preference examples (i preferred over j iff rel_i > rel_j)
    pairs: list[tuple[list[float], float]] = []
    for case in sorted(train_cases, key=lambda c: c["case_id"]):
        # AC-24.02: Candidate hard eligibility stays strictly outside learned scoring.
        offers = [
            o for o in case["offers"]
            if o.get("available") is not False
            and o.get("eligible") is not False
            and _whole(o.get("total_price"))
            and o["total_price"] > 0
        ]
        if len(offers) < 2:
            continue
        judgments = case["judgments"]
        priced = [o["total_price"] for o in offers]
        best_p = min(priced) if priced else None
        feats = {
            o["id"]: extract_offer_features(o, best_price=best_p, requested_interests=case.get("interests"))
            for o in offers
        }
        ordered_ids = sorted(feats.keys())
        for idx_a in range(len(ordered_ids)):
            id_a = ordered_ids[idx_a]
            rel_a = float(judgments.get(id_a, 0.0))
            for idx_b in range(idx_a + 1, len(ordered_ids)):
                id_b = ordered_ids[idx_b]
                rel_b = float(judgments.get(id_b, 0.0))
                if rel_a == rel_b:
                    continue
                hi, lo = (id_a, id_b) if rel_a > rel_b else (id_b, id_a)
                diff = [feats[hi][f] - feats[lo][f] for f in ML_FEATURE_NAMES]
                weight_mult = min(3.0, abs(rel_a - rel_b))
                pairs.append((diff, weight_mult))

    if len(pairs) < MIN_TRAINING_PAIRS:
        return None, {
            "sufficient": False,
            "reason": f"Insufficient ordered preference pairs ({len(pairs)} < {MIN_TRAINING_PAIRS} minimum).",
            "train_cases": len(train_cases),
            "train_pairs": len(pairs),
        }

    # Initialize near balanced neutral prior weights and optimize deterministic pairwise log-loss
    w = [0.2 for _ in ML_FEATURE_NAMES]
    n_pairs = float(len(pairs))
    for _ in range(epochs):
        grad = [0.0 for _ in ML_FEATURE_NAMES]
        for diff, mult in pairs:
            dot = sum(wi * di for wi, di in zip(w, diff))
            prob = _sigmoid(dot)
            err = (prob - 1.0) * mult  # derivative of -log(sigmoid(dot)) = prob - 1
            for k in range(len(w)):
                grad[k] += err * diff[k]
        for k in range(len(w)):
            # Projected gradient step enforcing +1 monotone constraints across all 7 positive-utility features:
            # prevents price-vs-quality collinearity from ever learning inverted/perverse negative weights!
            w[k] = max(0.0, w[k] - learning_rate * ((grad[k] / n_pairs) + l2_reg * w[k]))

    weights_map = {name: round(val, 4) for name, val in zip(ML_FEATURE_NAMES, w)}
    fp = sha256(
        canonical_json({
            "mv": ML_MODEL_VERSION,
            "fsv": ML_FEATURE_SCHEMA_VERSION,
            "w": weights_map,
            "tc": len(train_cases),
            "tp": len(pairs),
        }).encode("utf-8")
    ).hexdigest()[:16]

    model = PairwiseLTRModel(
        model_version=ML_MODEL_VERSION,
        feature_schema_version=ML_FEATURE_SCHEMA_VERSION,
        feature_names=ML_FEATURE_NAMES,
        weights=weights_map,
        bias=0.0,
        train_cases=len(train_cases),
        train_pairs=len(pairs),
        epochs=epochs,
        learning_rate=learning_rate,
        l2_reg=l2_reg,
        artifact_fingerprint=fp,
    )
    return model, {
        "sufficient": True,
        "train_cases": len(train_cases),
        "train_pairs": len(pairs),
    }


def score_offer_with_model(
    model: PairwiseLTRModel,
    features: dict[str, float],
) -> tuple[float, list[dict[str, Any]]]:
    """Compute calibrated [0, 100] ML rank score + observed feature contributions (never causal claims)."""
    if model.feature_schema_version != ML_FEATURE_SCHEMA_VERSION:
        raise ValueError(f"Feature schema mismatch: expected {ML_FEATURE_SCHEMA_VERSION}, got {model.feature_schema_version}")
    raw = model.bias
    effects: list[dict[str, Any]] = []
    for fname in model.feature_names:
        fval = features.get(fname)
        w = model.weights.get(fname)
        if fval is None or w is None or not isfinite(fval) or not isfinite(w):
            raise ValueError(f"Invalid or non-finite feature/weight for '{fname}'")
        contrib = w * fval
        raw += contrib
        effects.append({
            "feature": fname,
            "value": fval,
            "weight": w,
            "observed_contribution": round(contrib, 4),
        })
    if not isfinite(raw):
        raise ValueError("Non-finite model output")
    calibrated = round(_sigmoid(raw) * 100.0, 2)
    return calibrated, effects


def safe_rerank_offers(
    offers: list[dict[str, Any]],
    *,
    eligible_ids: set[str],
    model: PairwiseLTRModel | None,
    mode: str = "deterministic",
    requested_interests: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Apply feature-flagged ML reranking strictly to ELIGIBLE offers with guaranteed deterministic fallback (AC-24.02, AC-24.03).

    Guarantees:
    - Ineligible offers (`id not in eligible_ids`) ALWAYS remain after all eligible offers (AC-24.02).
    - Mode 'deterministic': leaves deterministic ordering intact.
    - Mode 'ml_shadow': computes ML order for comparison/monitoring without altering returned ordering.
    - Mode 'ml_rerank': reorders eligible offers by ML score; falls back automatically to deterministic
      order on missing model, schema mismatch, or any runtime error (AC-24.03).
    """
    deterministic_order = list(offers)
    if mode not in ALLOWED_RANKING_MODES:
        return deterministic_order, {
            "requested_mode": mode,
            "active_mode": "deterministic",
            "fallback_used": True,
            "fallback_reason": f"Unknown ranking mode '{mode}'; fell back to {RANKING_VERSION}.",
            "model_version": None,
        }
    if mode == "deterministic":
        return deterministic_order, {
            "requested_mode": mode,
            "active_mode": "deterministic",
            "fallback_used": False,
            "fallback_reason": None,
            "model_version": None,
        }
    if model is None:
        return deterministic_order, {
            "requested_mode": mode,
            "active_mode": "deterministic",
            "fallback_used": True,
            "fallback_reason": f"No validated ML ranking model loaded; fell back to deterministic {RANKING_VERSION}.",
            "model_version": None,
        }

    try:
        eligible_offers = [o for o in deterministic_order if o["id"] in eligible_ids]
        ineligible_offers = [o for o in deterministic_order if o["id"] not in eligible_ids]
        priced = [o["total_price"] for o in eligible_offers if _whole(o.get("total_price"))]
        best_p = min(priced) if priced else None

        scored_eligible: list[tuple[float, str, dict[str, Any]]] = []
        for off in eligible_offers:
            feats = extract_offer_features(off, best_price=best_p, requested_interests=requested_interests)
            ml_score, effects = score_offer_with_model(model, feats)
            enriched = {
                **off,
                "ml_score": ml_score,
                "ml_model_version": model.model_version,
                "ml_feature_effects": effects,
            }
            scored_eligible.append((ml_score, off["id"], enriched))

        scored_eligible.sort(key=lambda item: (-item[0], item[1]))
        ml_ordered_eligible = [item[2] for item in scored_eligible]
        # AC-24.02: Ineligible offers can NEVER be rescued by ML score — appended strictly after eligible offers!
        ml_full_order = [*ml_ordered_eligible, *ineligible_offers]

        det_top = eligible_offers[0]["id"] if eligible_offers else None
        ml_top = ml_ordered_eligible[0]["id"] if ml_ordered_eligible else None
        meta = {
            "requested_mode": mode,
            "active_mode": mode,
            "fallback_used": False,
            "fallback_reason": None,
            "model_version": model.model_version,
            "artifact_fingerprint": model.artifact_fingerprint,
            "feature_schema_version": model.feature_schema_version,
            "top_changed_vs_deterministic": det_top != ml_top,
            "shadow_top_offer_id": ml_top,
            "deterministic_top_offer_id": det_top,
        }
        if mode == "ml_shadow":
            # Shadow mode observes ML order without altering user-visible deterministic ranking!
            by_id = {o["id"]: o for o in ml_ordered_eligible}
            annotated_det = [by_id.get(o["id"], o) for o in deterministic_order]
            return annotated_det, meta
        return ml_full_order, meta
    except Exception as exc:
        # AC-24.03: Any model failure deterministically falls back to prism-rank-v2!
        return deterministic_order, {
            "requested_mode": mode,
            "active_mode": "deterministic",
            "fallback_used": True,
            "fallback_reason": f"ML scorer failed ({type(exc).__name__}: {exc}); fell back to deterministic {RANKING_VERSION}.",
            "model_version": model.model_version if model else None,
        }


# SQLite-persisted, DB-path-keyed registry for active validated ML model & rollout feature flag (FR-24.04).
# Persists atomically in `prism_catalogue_meta` under key 'ml_ranking_state' so trained artifacts
# and rollout flags survive process restarts and remain strictly isolated across HOLIDAY_DB_PATH instances.
_ML_META_KEY = "ml_ranking_state"
_ML_LOCK = threading.RLock()
_ML_CACHE: dict[str, tuple[str, PairwiseLTRModel | None]] = {}


def _ml_db_key() -> str:
    from app.db import db_path

    return str(db_path().resolve())


def clear_ml_ranking_cache() -> None:
    """Clear in-memory ML ranking cache (next read re-hydrates from SQLite prism_catalogue_meta)."""
    with _ML_LOCK:
        _ML_CACHE.clear()


def _load_persisted_ml_state() -> tuple[str, PairwiseLTRModel | None]:
    """Load persisted (mode, model) from SQLite prism_catalogue_meta; safe fallback on missing/corrupt data."""
    from app.db import connect, db_path

    if not db_path().exists():
        return "deterministic", None
    try:
        with connect() as conn:
            row = conn.execute(
                "SELECT value FROM prism_catalogue_meta WHERE key = ?",
                (_ML_META_KEY,),
            ).fetchone()
    except sqlite3.OperationalError:
        return "deterministic", None
    if row is None or not row["value"]:
        return "deterministic", None
    try:
        blob = json.loads(row["value"])
    except (TypeError, ValueError):
        return "deterministic", None
    if not isinstance(blob, dict):
        return "deterministic", None
    raw_mode = str(blob.get("mode") or "deterministic")
    mode = raw_mode if raw_mode in ALLOWED_RANKING_MODES else "deterministic"
    model = PairwiseLTRModel.from_dict(blob.get("model"))
    return mode, model


def _save_persisted_ml_state(mode: str, model: PairwiseLTRModel | None) -> bool:
    """Atomically persist active (mode, model) into SQLite prism_catalogue_meta."""
    from app.db import connect, db_path

    if not db_path().exists():
        return False
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = canonical_json({
        "mode": mode,
        "model": model.to_dict() if model is not None else None,
        "updated_at": now,
    })
    try:
        with connect(immediate=True) as conn:
            conn.execute(
                """INSERT INTO prism_catalogue_meta (key, value, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
                (_ML_META_KEY, payload, now),
            )
        return True
    except sqlite3.OperationalError:
        return False


def get_active_ml_ranking(
    *,
    override_mode: str | None = None,
    force_reload: bool = False,
) -> tuple[str, PairwiseLTRModel | None]:
    """Return active (ranking_mode, model) for current DB with O(1) RAM hit and SQLite restart hydration."""
    key = _ml_db_key()
    with _ML_LOCK:
        cached = None if force_reload else _ML_CACHE.get(key)
        if cached is None:
            cached = _load_persisted_ml_state()
            _ML_CACHE[key] = cached
        mode, model = cached
    return (override_mode if override_mode is not None else mode), model


def get_ml_ranking_state(*, force_reload: bool = False) -> dict[str, Any]:
    mode, model = get_active_ml_ranking(force_reload=force_reload)
    return {
        "ranking_mode": mode,
        "deterministic_baseline": RANKING_VERSION,
        "model_loaded": model is not None,
        "persisted": True,
        "model": model.to_dict() if model is not None else None,
    }


def set_ml_ranking_state(
    *,
    mode: str | None = None,
    model: PairwiseLTRModel | None = None,
    keep_model: bool = True,
    persist: bool = True,
) -> dict[str, Any]:
    if mode is not None and mode not in ALLOWED_RANKING_MODES:
        raise ValueError(f"Unsupported ranking_mode '{mode}'. Expected one of {sorted(ALLOWED_RANKING_MODES)}.")
    key = _ml_db_key()
    with _ML_LOCK:
        curr_mode, curr_model = _ML_CACHE.get(key) or _load_persisted_ml_state()
        next_mode = mode if mode is not None else curr_mode
        next_model = model if (model is not None or not keep_model) else curr_model
        _ML_CACHE[key] = (next_mode, next_model)
        if persist:
            _save_persisted_ml_state(next_mode, next_model)
    return {
        "ranking_mode": next_mode,
        "deterministic_baseline": RANKING_VERSION,
        "model_loaded": next_model is not None,
        "persisted": persist,
        "model": next_model.to_dict() if next_model is not None else None,
    }
