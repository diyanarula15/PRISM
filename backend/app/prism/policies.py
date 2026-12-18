"""Commercial policy normalization, exact integer FX conversion, and price component reconciliation.

Monetary arithmetic uses exact integer arithmetic only (whole INR or currency minor units scaled
by integer rate_micros = INR * 1_000_000 per source unit). Generated fixture exchange rates are
explicitly tagged as sample_fixture/synthetic and never presented as live market rates.
"""

from __future__ import annotations

import re
from typing import Any

from app.lib.catalog_identity import canonical_hash
from app.prism.normalize import clean_text, fold_text, is_whole

# Reproducible fixture exchange rates (1 unit of source currency -> INR * 1_000_000).
# Explicitly marked data_origin='sample_fixture' with reference timestamp.
FIXTURE_FX_EFFECTIVE_AT = "2027-04-01T00:00:00Z"
FIXTURE_FX_SOURCE = "prism_sample_fx_table_v1"

# Source currency -> rate_micros (INR per 1 unit * 1,000,000) and currency decimal precision.
CURRENCY_SPECS: dict[str, dict[str, Any]] = {
    "INR": {"decimals": 0, "rate_micros": 1_000_000, "symbol": "₹"},
    "USD": {"decimals": 2, "rate_micros": 84_500_000, "symbol": "$"},
    "SGD": {"decimals": 2, "rate_micros": 63_200_000, "symbol": "S$"},
    "AED": {"decimals": 2, "rate_micros": 23_010_000, "symbol": "AED"},
    "THB": {"decimals": 2, "rate_micros": 2_480_000, "symbol": "฿"},
    "JPY": {"decimals": 0, "rate_micros": 560_000, "symbol": "¥"},
    "IDR": {"decimals": 0, "rate_micros": 5_350, "symbol": "Rp"},
    "EUR": {"decimals": 2, "rate_micros": 91_400_000, "symbol": "€"},
}

_FREE_HOURS_RE = re.compile(r"(\d+)\s*(?:h|hr|hrs|hour|hours)\b", re.IGNORECASE)
_FREE_DAYS_RE = re.compile(r"(\d+)\s*(?:d|day|days)\b", re.IGNORECASE)
_PENALTY_PCT_RE = re.compile(r"(\d{1,3})\s*%\s*(?:penalty|fee|charge)?\s*(?:within|under|less than)?\s*(\d+)?\s*(h|hr|hrs|hour|hours|d|day|days)?", re.IGNORECASE)
_DEPOSIT_PCT_RE = re.compile(r"(\d{1,3})\s*%\s*deposit", re.IGNORECASE)


def convert_to_inr(amount: int | None, currency: str | None, *, rate_micros: int | None = None) -> int | None:
    """Convert an exact integer major-unit amount in source currency to whole integer INR.

    Uses integer rounding `(amount * rate_micros + 500_000) // 1_000_000` with zero float math. The rate
    comes from the caller (`fx.get_rate_micros`, which reads `prism_exchange_rates`); there is no hidden
    fixture-table fallback here. Returns None if the amount is invalid or no rate is given for a non-INR amount.
    """
    if amount is None or not is_whole(amount):
        return None
    if not currency:
        return None
    code = currency.strip().upper()
    if code == "INR":
        return amount
    micros = rate_micros
    if micros is None or not is_whole(micros) or micros <= 0:
        return None
    return (amount * micros + 500_000) // 1_000_000


def parse_cancellation_policy(
    text: str | None,
    *,
    refundable: bool | None = None,
    timezone: str = "UTC",
) -> dict[str, Any]:
    """Parse structured or unstructured supplier cancellation text into a normalized tiered policy.

    Preserves tiered penalty conditions rather than reducing complex policies to a single boolean.
    """
    cleaned = clean_text(text)
    folded = fold_text(cleaned) if cleaned else ""

    if not cleaned and refundable is None:
        policy = {
            "original_text": None,
            "classification": "unknown",
            "refundable_status": "unknown",
            "free_cancellation_hours": None,
            "applicable_timezone": timezone,
            "penalty_tiers": [],
            "interpretation_confidence": 0.0,
        }
    elif (
        refundable is False
        or "non refundable" in folded
        or "nonrefundable" in folded
        or "no refund" in folded
        or folded in {"nrf", "nonref"}
    ):
        policy = {
            "original_text": cleaned,
            "classification": "non_refundable",
            "refundable_status": "non_refundable",
            "free_cancellation_hours": 0,
            "applicable_timezone": timezone,
            "penalty_tiers": [
                {"hours_before_checkin": None, "penalty_type": "percent", "penalty_value": 100}
            ],
            "interpretation_confidence": 0.98 if cleaned else 0.85,
        }
    else:
        free_hours: int | None = None
        m_hr = _FREE_HOURS_RE.search(cleaned or "")
        m_day = _FREE_DAYS_RE.search(cleaned or "")
        if m_hr:
            free_hours = int(m_hr.group(1))
        elif m_day:
            free_hours = int(m_day.group(1)) * 24

        penalty_tiers: list[dict[str, Any]] = []
        if cleaned:
            for pct_str, win_str, unit_str in _PENALTY_PCT_RE.findall(cleaned):
                pct = int(pct_str)
                if 0 < pct <= 100:
                    hrs = None
                    if win_str:
                        hrs = int(win_str) * (24 if (unit_str or "").lower().startswith("d") else 1)
                    penalty_tiers.append(
                        {"hours_before_checkin": hrs, "penalty_type": "percent", "penalty_value": pct}
                    )

        if "free" in folded or refundable is True:
            if free_hours is None:
                free_hours = 48
            if not penalty_tiers:
                penalty_tiers = [
                    {"hours_before_checkin": free_hours, "penalty_type": "percent", "penalty_value": 100}
                ]
            if len(penalty_tiers) > 1 or any(t["penalty_value"] < 100 for t in penalty_tiers):
                classification = "moderate_tiered"
                refundable_status = "partially_refundable" if free_hours < 24 else "refundable"
            elif free_hours >= 24:
                classification = "free_cancel_flexible"
                refundable_status = "refundable"
            else:
                classification = "strict_partial"
                refundable_status = "partially_refundable"
            confidence = 0.95 if cleaned else 0.78
        elif penalty_tiers or "partial" in folded or "penalty" in folded:
            classification = "strict_partial"
            refundable_status = "partially_refundable"
            confidence = 0.82
        else:
            classification = "unknown"
            refundable_status = "unknown"
            confidence = 0.45

        policy = {
            "original_text": cleaned,
            "classification": classification,
            "refundable_status": refundable_status,
            "free_cancellation_hours": free_hours,
            "applicable_timezone": timezone,
            "penalty_tiers": penalty_tiers,
            "interpretation_confidence": confidence,
        }

    phash = canonical_hash(policy)
    policy["policy_hash"] = phash
    policy["policy_id"] = f"cpol-{phash[:12]}"
    return policy


def parse_payment_policy(text: str | None) -> dict[str, Any]:
    """Parse supplier payment terms into a structured payment policy."""
    cleaned = clean_text(text)
    folded = fold_text(cleaned) if cleaned else ""

    if not cleaned:
        policy = {
            "payment_type": "unknown",
            "deposit_percent": None,
            "payment_deadline_hours": None,
            "original_text": None,
            "restrictions": {},
        }
    elif "deposit" in folded or "partial" in folded:
        match = _DEPOSIT_PCT_RE.search(cleaned)
        pct = int(match.group(1)) if match else 25
        m_day = _FREE_DAYS_RE.search(cleaned)
        deadline = int(m_day.group(1)) * 24 if m_day else 168
        policy = {
            "payment_type": "partial_deposit",
            "deposit_percent": min(max(pct, 1), 99),
            "payment_deadline_hours": deadline,
            "original_text": cleaned,
            "restrictions": {"balance_due_before_arrival": True},
        }
    elif "property" in folded or "hotel" in folded or "arrival" in folded or "venue" in folded:
        policy = {
            "payment_type": "pay_at_property",
            "deposit_percent": 0,
            "payment_deadline_hours": 0,
            "original_text": cleaned,
            "restrictions": {"card_guarantee_may_apply": True},
        }
    elif "later" in folded or "defer" in folded:
        m_day = _FREE_DAYS_RE.search(cleaned)
        deadline = int(m_day.group(1)) * 24 if m_day else 72
        policy = {
            "payment_type": "pay_later",
            "deposit_percent": 0,
            "payment_deadline_hours": deadline,
            "original_text": cleaned,
            "restrictions": {},
        }
    elif "prepay" in folded or "prepaid" in folded or "advance" in folded or "instant" in folded:
        policy = {
            "payment_type": "prepaid",
            "deposit_percent": 100,
            "payment_deadline_hours": None,
            "original_text": cleaned,
            "restrictions": {"full_payment_at_booking": True},
        }
    else:
        policy = {
            "payment_type": "unknown",
            "deposit_percent": None,
            "payment_deadline_hours": None,
            "original_text": cleaned,
            "restrictions": {},
        }

    phash = canonical_hash(policy)
    policy["policy_hash"] = phash
    policy["policy_id"] = f"ppol-{phash[:12]}"
    return policy


def reconcile_price_components(components: list[dict[str, Any]]) -> dict[str, int]:
    """Reconcile itemized integer price components into exact base, tax, fee, discount, and total.

    Raises ValueError if any non-discount component is negative or any discount is positive.
    Optional components are excluded from mandatory total_payable_amount.
    """
    base = 0
    taxes = 0
    fees = 0
    discounts = 0
    for comp in components:
        ctype = comp["component_type"]
        amt = comp["amount_minor"]
        obligation = comp.get("obligation", "mandatory")
        if type(amt) is not int:
            raise ValueError(f"Component '{ctype}' amount must be an exact integer, got {type(amt).__name__}.")
        if ctype == "discount":
            if amt > 0:
                raise ValueError(f"Discount component must be <= 0, got {amt}.")
            if obligation == "mandatory":
                discounts += -amt
        else:
            if amt < 0:
                raise ValueError(f"Non-discount component '{ctype}' cannot be negative ({amt}).")
            if obligation != "mandatory":
                continue
            if ctype == "base_price":
                base += amt
            elif ctype == "tax":
                taxes += amt
            else:
                fees += amt
    total = base + taxes + fees - discounts
    if total < 0:
        raise ValueError(f"Reconciled total cannot be negative ({total}).")
    return {
        "base_amount": base,
        "mandatory_taxes": taxes,
        "mandatory_fees": fees,
        "discount_amount": discounts,
        "total_payable_amount": total,
    }
