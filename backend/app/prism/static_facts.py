"""Filterable facts extracted once from a supplier's static sightseeing record.

A listing page cannot filter on free cancellation, transfer, guide language or meals if those are only
known after a per-tour detail call to the supplier. Suppliers publish that content as static data, so it
is extracted once per record into fixed fields and re-extracted only when the record's content hash
changes (see `repositories.prism_intelligence.refresh_experience_static_facts`).

A fact the record does not state is None (or an empty list), never a guess: a filter then leaves the
listing out instead of promising something the supplier did not say.
"""

from __future__ import annotations

import re
from typing import Any

from app.prism.normalize import fold_text
from app.prism.sightseeing_parser import parse_sightseeing_offer

EXTRACTOR_VERSION = "static-facts-v1"

_FREE_WINDOW = re.compile(r"free cancellation\D{0,24}?(\d+)\s*(h|hr|hrs|hour|hours|day|days)\b")
_NON_REFUNDABLE = re.compile(r"non[ -]?refundable|no refunds?|not refundable")
LANGUAGES = ("english", "spanish", "french", "german", "italian", "portuguese", "russian", "arabic", "hindi",
             "mandarin", "chinese", "japanese", "korean", "thai", "indonesian", "dutch", "turkish")
_LANGUAGE_CODES = {"en": "english", "es": "spanish", "fr": "french", "de": "german", "it": "italian",
                   "pt": "portuguese", "ru": "russian", "ar": "arabic", "hi": "hindi", "zh": "chinese",
                   "ja": "japanese", "ko": "korean", "th": "thai", "id": "indonesian", "nl": "dutch", "tr": "turkish"}
_LANGUAGE_IN_TEXT = re.compile(r"\b(" + "|".join(LANGUAGES) + r")\b")


def _cancellation(offer: dict[str, Any]) -> tuple[bool | None, int | None]:
    text = fold_text(str(offer.get("cancellation") or ""))
    if _NON_REFUNDABLE.search(text):
        return False, None
    if "free cancellation" in text:
        window = _FREE_WINDOW.search(text)
        if window is None:
            return True, None
        amount = int(window.group(1))
        return True, amount * 24 if window.group(2).startswith("day") else amount
    if offer.get("refundable") is False:
        return False, None
    return None, None


def _languages(offer: dict[str, Any]) -> list[str]:
    stated = offer.get("guide_languages") or offer.get("languages") or offer.get("language_options")
    found: set[str] = set()
    if isinstance(stated, (list, tuple)):
        for value in stated:
            folded = fold_text(str(value))
            found.add(_LANGUAGE_CODES.get(folded, folded))
    else:
        text = fold_text(f"{offer.get('name') or ''} {offer.get('description') or ''}")
        found.update(_LANGUAGE_IN_TEXT.findall(text))
    return sorted(language for language in found if language in LANGUAGES)


def extract_static_facts(offer: dict[str, Any]) -> dict[str, Any]:
    """The listing-filter facts of one sightseeing offer. Pure: the same record always gives the same facts."""
    parsed = parse_sightseeing_offer(offer)
    free_cancellation, free_cancel_hours = _cancellation(offer)
    transfer = offer.get("transfers")
    if transfer is None:
        transfer = parsed.transfers_bool
    guided = offer.get("guide")
    if guided is None:
        guided = parsed.guide_bool
    meals = sorted(set(parsed.meals) | ({fold_text(str(offer["meal"]))} if offer.get("meal") else set()))
    if meals:
        meal_included = True
    elif parsed.meal_excluded or ("meal" in offer and offer["meal"] is None):
        meal_included = False  # the supplier says so, or sends an explicit empty meal field
    else:
        meal_included = None
    duration = offer.get("duration_minutes")
    return {
        "free_cancellation": free_cancellation,
        "free_cancel_hours": free_cancel_hours,
        "transfer_included": None if transfer is None else bool(transfer),
        "guided": None if guided is None else bool(guided),
        "guide_mode": parsed.guide_mode,
        "languages": _languages(offer),
        "meal_included": meal_included,
        "meals": meals,
        "duration_minutes": duration if isinstance(duration, int) and duration > 0 else None,
        "group_mode": parsed.group_mode,
        "access_tier": parsed.access_tier,
    }
