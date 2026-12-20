"""Ditto-style input preparation for learned sightseeing deduplication.

Ditto (Li et al., "Deep Entity Matching with Pre-Trained Language Models", PVLDB 14(1), 2021) treats
entity matching as classifying a pair of serialized records with a pre-trained language model, and adds
three optimizations. This module holds the parts that need no ML library, so the app and the tests can
use them without torch:

* `serialize`       the paper's ``COL <attribute> VAL <value>`` record format.
* domain knowledge  the fields a tour's identity turns on (transfer, guide, meal, duration, access tier)
                    are normalized to fixed words and marked, so "hotel pickup" and "with car" read alike.
* `summarize`       long text is cut down to the tokens that carry information before truncation.
* `augment`         label-preserving edits (drop a span, shuffle attributes, swap sides) for training.

Only fields a supplier feed really carries are serialized. Canonical labels the generator knows
(`attraction`, `included_attractions`), offer ids and supplier product codes are left out on purpose:
they would leak the answer. Prices and suppliers are left out because the same tour is sold at different
prices by different suppliers.

Training and scoring live in `scripts/ditto_matcher.py`.
"""

from __future__ import annotations

import random
import re
from typing import Any

from app.prism.normalize import fold_text

DITTO_INPUT_VERSION = "ditto-input-v1"
CLASSES = ("equivalent", "different_inclusions", "different")
MAX_TEXT_TOKENS = 48

_STOPWORDS = frozenset(
    "a an and at by for from in into of on or the to with your our this that is are be as it its".split()
)
_TRANSFER_WORDS = re.compile(r"\b(pick ?up|drop ?off|transfers?|hotel transfer|shuttle|private car|with car|chauffeur)\b")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def summarize(text: str | None, limit: int = MAX_TEXT_TOKENS) -> str:
    """Keep the informative tokens of a long string, in order (Ditto's summarization step).

    Stopwords go first; if the text is still too long it is cut at `limit` tokens. Numbers are kept
    because durations, group sizes and floor levels tell tours apart.
    """
    tokens = (text or "").split()
    if len(tokens) <= limit:
        return " ".join(tokens)
    kept = [token for token in tokens if token.lower().strip(".,;:()") not in _STOPWORDS]
    return " ".join(kept[:limit])


def _flag(value: Any) -> str:
    return "unknown" if value is None else "yes" if value else "no"


def _duration_bucket(minutes: Any) -> str:
    if not isinstance(minutes, (int, float)) or minutes <= 0:
        return "unknown"
    hours = minutes / 60
    return "under 2h" if hours < 2 else "2 to 4h" if hours < 4 else "4 to 8h" if hours < 8 else "full day"


def attributes(offer: dict[str, Any]) -> list[tuple[str, str]]:
    """The (attribute, value) pairs of one sightseeing offer, with domain knowledge injected.

    Transfer is read from the structured flag when the supplier sent one and from the title otherwise,
    so a feed that only says "with pickup" in the name still gets a comparable value.
    """
    name = str(offer.get("name") or "")
    transfers = offer.get("transfers")
    if transfers is None and _TRANSFER_WORDS.search(fold_text(name)):
        transfers = True
    equipment = ", ".join(sorted(str(item) for item in offer.get("equipment") or ())) or "none"
    return [
        ("name", summarize(name)),
        ("description", summarize(offer.get("description"))),
        ("city", str(offer.get("city") or offer.get("destination") or "")),
        ("access", str(offer.get("access") or "unknown")),
        ("transfer", _flag(transfers)),
        ("guide", _flag(offer.get("guide"))),
        ("meal", str(offer.get("meal") or "none")),
        ("equipment", equipment),
        ("duration", f"{offer.get('duration_minutes') or 'unknown'} min [{_duration_bucket(offer.get('duration_minutes'))}]"),
        ("cancellation", summarize(offer.get("cancellation"), 16)),
    ]


def serialize_attributes(pairs: list[tuple[str, str]]) -> str:
    return " ".join(f"COL {attribute} VAL {value}" for attribute, value in pairs)


def serialize(offer: dict[str, Any]) -> str:
    """One offer as ``COL name VAL ... COL description VAL ...``."""
    return serialize_attributes(attributes(offer))


def augment(left: list[tuple[str, str]], right: list[tuple[str, str]], rng: random.Random):
    """One label-preserving variation of a training pair (Ditto's data augmentation).

    Operators: swap the two records, shuffle attribute order, drop one free-text attribute from both, or
    delete a short span from one free-text value. The inclusion attributes are never dropped or edited:
    they are what separates "equivalent" from "different_inclusions".
    """
    left, right = list(left), list(right)
    operator = rng.choice(("swap", "shuffle", "drop_column", "delete_span"))
    if operator == "swap":
        return right, left
    if operator == "shuffle":
        order = list(range(len(left)))
        rng.shuffle(order)
        return [left[i] for i in order], [right[i] for i in order]
    free_text = ("description", "cancellation", "city")
    if operator == "drop_column":
        gone = rng.choice(free_text)
        return [p for p in left if p[0] != gone], [p for p in right if p[0] != gone]
    side = left if rng.random() < 0.5 else right
    for index, (attribute, value) in enumerate(side):
        tokens = value.split()
        if attribute in ("name", "description") and len(tokens) > 4:
            start = rng.randrange(len(tokens) - 2)
            width = rng.randint(1, 2)
            if not any(_NUMBER.search(token) for token in tokens[start:start + width]):
                side[index] = (attribute, " ".join(tokens[:start] + tokens[start + width:]))
            break
    return left, right
