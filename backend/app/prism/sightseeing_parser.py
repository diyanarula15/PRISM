"""Pure-Python free-text sightseeing entity & inclusion parser (Upgrade 1B / Feature #04).

Extracts canonical attraction anchors and structured tri-state inclusions directly from
unstructured supplier sightseeing titles and descriptions (e.g. hundreds of Burj Khalifa
variants across 70 suppliers with differing deck levels, prime/non-prime slots, meals,
hotel pickup vs negated "without transfers", light & sound / fountain shows, and combos).

Design invariants:
- Pure stdlib, zero DB/network side effects, `@lru_cache` memoized.
- Explicit negation cues ("without hotel pickup", "no transfers", "ticket only") are
  evaluated BEFORE positive cues so negated inclusions are never misclassified as included.
- Unmentioned fields remain `None` (never coerced to `False` or fabricated).
- Deterministic `variant_signature` partitions hundreds of free-text supplier variants
  into exact comparable inclusion buckets in O(N).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re
from typing import Any

from app.prism.normalize import fold_text

SIGHTSEEING_PARSER_VERSION = "sightseeing-parse-v1"

# Curated landmark canonicalizer for high-volume tourist hubs (extensible without breaking unseen attractions).
_LANDMARK_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:burj\s+khalifa|at\s+the\s+top(?:\s+sky)?|the\s+lounge\s+burj)\b"), "burj khalifa"),
    (re.compile(r"\b(?:dubai\s+aquarium|underwater\s+zoo)\b"), "dubai aquarium"),
    (re.compile(r"\b(?:dubai\s+frame)\b"), "dubai frame"),
    (re.compile(r"\b(?:museum\s+of\s+the\s+future)\b"), "museum of the future"),
    (re.compile(r"\b(?:sky\s+views?\s+observatory)\b"), "sky views observatory"),
    (re.compile(r"\b(?:dubai\s+desert\s+safari|desert\s+safari)\b"), "dubai desert safari"),
    (re.compile(r"\b(?:marina\s+dhow\s+cruise|dhow\s+cruise)\b"), "dhow cruise"),
    (re.compile(r"\b(?:global\s+village)\b"), "global village"),
    (re.compile(r"\b(?:dubai\s+miracle\s+garden|miracle\s+garden)\b"), "miracle garden"),
    (re.compile(r"\b(?:tanah\s+lot)\b"), "tanah lot temple"),
    (re.compile(r"\b(?:tirta\s+empul)\b"), "tirta empul temple"),
    (re.compile(r"\b(?:tegallalang|tegalalang)\b"), "tegallalang rice terrace"),
    (re.compile(r"\b(?:monkey\s+forest)\b"), "sacred monkey forest"),
    (re.compile(r"\b(?:uluwatu\s+temple)\b"), "uluwatu temple"),
    (re.compile(r"\b(?:fushimi\s+inari)\b"), "fushimi inari shrine"),
    (re.compile(r"\b(?:arashiyama\s+bamboo|bamboo\s+grove)\b"), "arashiyama bamboo grove"),
    (re.compile(r"\b(?:kinkaku\s*ji|golden\s+pavilion)\b"), "kinkaku ji"),
    (re.compile(r"\b(?:amber\s+fort|amer\s+fort)\b"), "amber fort"),
    (re.compile(r"\b(?:hawa\s+mahal)\b"), "hawa mahal"),
    (re.compile(r"\b(?:grand\s+palace)\b"), "grand palace"),
    (re.compile(r"\b(?:wat\s+arun)\b"), "wat arun"),
    (re.compile(r"\b(?:mount\s+titlis|mt\s+titlis)\b"), "mount titlis"),
    (re.compile(r"\b(?:jungfraujoch)\b"), "jungfraujoch"),
)

# Secondary attractions that indicate a multi-attraction combo when bundled with another landmark.
_COMBO_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:dubai\s+aquarium|underwater\s+zoo)\b"), "dubai_aquarium"),
    (re.compile(r"\b(?:sky\s+views?\s+observatory|glass\s+slide)\b"), "sky_views_observatory"),
    (re.compile(r"\b(?:dubai\s+frame)\b"), "dubai_frame"),
    (re.compile(r"\b(?:museum\s+of\s+the\s+future)\b"), "museum_of_the_future"),
    (re.compile(r"\b(?:desert\s+safari)\b"), "desert_safari"),
    (re.compile(r"\b(?:dhow\s+cruise)\b"), "dhow_cruise"),
    (re.compile(r"\b(?:global\s+village)\b"), "global_village"),
    (re.compile(r"\b(?:miracle\s+garden)\b"), "miracle_garden"),
    (re.compile(r"\b(?:view\s+at\s+the\s+palm|palm\s+observatory)\b"), "view_at_the_palm"),
)

# Negation-first transfer patterns
_TRANSFER_NEG_RE = re.compile(
    r"\b(?:without\s+(?:hotel\s+)?(?:pick\s*up|pickup|transfers?|transport)|"
    r"no\s+(?:hotel\s+)?(?:pick\s*up|pickup|transfers?|transport)|"
    r"(?:hotel\s+)?(?:pick\s*up|pickup|transfers?)\s+(?:not\s+included|excluded)|"
    r"(?:excl|excluding)\s+(?:hotel\s+)?(?:pick\s*up|pickup|transfers?)|"
    r"self\s+transfer|meeting\s+point\s+only|own\s+transport|direct\s+entry\s+only|"
    r"tickets?\s+only|entry\s+only|admission\s+only)\b"
)
_TRANSFER_OPT_RE = re.compile(
    r"\b(?:optional\s+(?:hotel\s+)?(?:pick\s*up|pickup|transfers?)|"
    r"(?:pick\s*up|pickup|transfers?)\s+(?:optional|at\s+extra\s+cost|available\s+extra))\b"
)
_TRANSFER_PRIV_RE = re.compile(
    r"\b(?:private\s+(?:ac\s+)?(?:hotel\s+)?(?:pick\s*up|pickup|transfers?|car\s+transfer|return\s+transfer|round\s*trip\s+transfer))\b"
)
_TRANSFER_ONEWAY_RE = re.compile(
    r"\b(?:one\s+way\s+(?:hotel\s+)?(?:pick\s*up|pickup|transfer)|pick\s*up\s+only)\b"
)
_TRANSFER_SHARED_RE = re.compile(
    r"\b(?:(?:shared\s+|round\s*trip\s+|two\s+way\s+|return\s+|hotel\s+)?(?:pick\s*up|pickup)(?:\s+and\s+drop(?:\s+off)?)?|"
    r"(?:hotel\s+|shared\s+|round\s*trip\s+|return\s+|two\s+way\s+)transfers?|"
    r"(?:with|w|incl|including)\s+(?:hotel\s+)?(?:pick\s*up|pickup|transfers?)|"
    r"transfers?\s+included|pickup\s+included)\b"
)

# Negation-first meal patterns
_MEAL_NEG_RE = re.compile(
    r"\b(?:without\s+(?:meals?|dinner|lunch|breakfast|food)|"
    r"no\s+(?:meals?|dinner|lunch|breakfast|food)|"
    r"(?:meals?|dinner|lunch)\s+(?:not\s+included|excluded)|"
    r"(?:excl|excluding)\s+(?:meals?|dinner|lunch)|"
    r"tickets?\s+only|entry\s+only|admission\s+only)\b"
)
_MEAL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:buffet\s+dinner|3\s+course\s+dinner|three\s+course\s+dinner|armani\s+dinner|burj\s+club\s+dinner|gala\s+dinner|bbq\s+dinner|dinner)\b"), "dinner"),
    (re.compile(r"\b(?:buffet\s+lunch|3\s+course\s+lunch|three\s+course\s+lunch|rooftop\s+lunch|lunch)\b"), "lunch"),
    (re.compile(r"\b(?:breakfast|morning\s+pastry)\b"), "breakfast"),
    (re.compile(r"\b(?:high\s+tea|afternoon\s+tea|canapes|canap\u00e9s|champagne\s+lounge)\b"), "high_tea"),
    (re.compile(r"\b(?:refreshments|soft\s+drinks|welcome\s+drink|coffee\s+and\s+pastry|cafe\s+treat)\b"), "refreshments"),
)

# Access / observation deck tiers (checked highest tier -> lowest)
_ACCESS_TIER_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:(?:levels?|floors?|l)\s*152|152\s*153|152\s*154|154th|the\s+lounge\s+burj|burj\s+lounge)\b"), "level_152_154_lounge"),
    (re.compile(r"\b(?:(?:levels?|floors?|l)\s*148|124\s*125\s*148|148th|at\s+the\s+top\s+sky|burj\s+khalifa\s+sky|sky\s+level)\b"), "level_124_125_148_sky"),
    (re.compile(r"\b(?:(?:levels?|floors?|l)\s*124|124\s*125|124th|125th|at\s+the\s+top)\b"), "level_124_125"),
    (re.compile(r"\b(?:skip\s+the\s+line|fast\s+track|priority\s+(?:access|entry)|vip\s+(?:access|entry|ticket))\b"), "vip_fast_track"),
    (re.compile(r"\b(?:standard\s+(?:entry|admission|ticket)|general\s+admission|regular\s+entry)\b"), "standard_admission"),
)

# Time-slot tier (CRITICAL: non-prime MUST be checked before prime!)
_NON_PRIME_RE = re.compile(r"\b(?:non\s+prime|nonprime|off\s+peak|offpeak|regular\s+hours?|standard\s+hours?)\b")
_PRIME_RE = re.compile(r"\b(?:prime\s+hours?|prime\s+time|prime\s+slot|\bprime\b|sunset\s+(?:hours?|slot|view|entry|ticket)|golden\s+hour|peak\s+hours?)\b")
_SUNRISE_RE = re.compile(r"\b(?:sunrise\s+(?:hours?|slot|entry|ticket)|early\s+bird\s+sunrise)\b")

# Entertainment / Show add-ons (negation-checked first)
_SHOW_NEG_RE = re.compile(
    r"\b(?:without\s+(?:light\s+and\s+sound|fountain\s+show|shows?)|no\s+(?:fountain\s+show|light\s+and\s+sound|shows?))\b"
)
_SHOW_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:light\s+and\s+sound|sound\s+and\s+light|led\s+light\s+show|projection\s+show)\b"), "light_and_sound_show"),
    (re.compile(r"\b(?:fountain\s+lake\s+ride|abra\s+lake\s+ride|traditional\s+boat\s+fountain)\b"), "fountain_lake_ride"),
    (re.compile(r"\b(?:dubai\s+fountain(?:\s+show|\s+boardwalk)?|fountain\s+show)\b"), "fountain_show"),
    (re.compile(r"\b(?:laser\s+show)\b"), "laser_show"),
    (re.compile(r"\b(?:fireworks\s+show|fireworks)\b"), "fireworks"),
    (re.compile(r"\b(?:kecak\s+(?:fire\s+)?dance|tanoura|cultural\s+show)\b"), "cultural_show"),
)

# Guide & group mode
_GUIDE_NEG_RE = re.compile(r"\b(?:self\s+guided|without\s+guide|no\s+guide|unguided|unassisted)\b")
_GUIDE_PRIV_RE = re.compile(r"\b(?:private\s+(?:tour\s+)?guide|dedicated\s+guide|personal\s+guide)\b")
_GUIDE_AUDIO_RE = re.compile(r"\b(?:audio\s+guide|audioguide|multimedia\s+guide)\b")
_GUIDE_GROUP_RE = re.compile(r"\b(?:guided\s+tour|live\s+guide|tour\s+guide|host\s+escorted|expert\s+guide|local\s+guide)\b")
_SELF_ENTRY_TICKET_RE = re.compile(
    r"\b(?:ticket\s+only|admission\s+only|direct\s+entry|entry\s+only|observation\s+deck|at\s+the\s+top|the\s+lounge)\b"
)

_GROUP_PRIV_RE = re.compile(r"\b(?:private\s+(?:tour|experience|visit|excursion|charter|vip)|exclusively\s+private)\b")
_GROUP_SMALL_RE = re.compile(r"\b(?:small\s+group|semi\s+private|max\s+(?:[4-9]|1[0-2])\s+(?:guests?|pax|people))\b")
_GROUP_SHARED_RE = re.compile(r"\b(?:shared\s+(?:tour|group|excursion)|group\s+tour|sic\s+basis|seat\s+in\s+coach)\b")

# Noise tokens stripped when synthesizing a generic attraction anchor for unseen landmarks
_ANCHOR_STOPWORDS = frozenset({
    "ticket", "tickets", "entry", "admission", "pass", "tour", "tours", "experience",
    "excursion", "combo", "package", "visit", "guided", "private", "shared", "group",
    "with", "without", "incl", "including", "excl", "excluding", "and", "the", "of",
    "in", "at", "on", "to", "from", "by", "for", "only", "plus", "level", "levels",
    "floor", "floors", "prime", "non", "off", "peak", "hours", "hour", "slot", "sunset",
    "sunrise", "morning", "evening", "night", "skip", "line", "fast", "track", "vip",
    "standard", "regular", "general", "hotel", "pickup", "pick", "up", "drop", "transfer",
    "transfers", "dinner", "lunch", "breakfast", "buffet", "meal", "meals", "show",
    "light", "sound", "fountain", "observation", "deck", "sky", "lounge", "dubai",
    "bali", "kyoto", "jaipur", "bangkok", "zurich", "day", "half", "full",
})


@dataclass(frozen=True)
class ParsedSightseeing:
    canonical_attraction: str
    anchor_tokens: tuple[str, ...]
    access_tier: str | None
    time_slot_tier: str | None
    transfer_status: str | None  # included_private | included_shared | included_one_way | optional_paid | excluded | None
    transfers_bool: bool | None
    meals: tuple[str, ...]
    meal_excluded: bool
    show_addons: tuple[str, ...]
    combo_attractions: tuple[str, ...]
    guide_mode: str | None  # private_guide | group_guide | audio_guide | self_guided | None
    guide_bool: bool | None
    group_mode: str | None  # private | small_group | shared_group | None
    variant_signature: str
    parse_confidence: float
    ambiguous_notes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "parser_version": SIGHTSEEING_PARSER_VERSION,
            "canonical_attraction": self.canonical_attraction,
            "anchor_tokens": list(self.anchor_tokens),
            "access_tier": self.access_tier,
            "time_slot_tier": self.time_slot_tier,
            "transfer_status": self.transfer_status,
            "transfers_bool": self.transfers_bool,
            "meals": list(self.meals),
            "meal_excluded": self.meal_excluded,
            "show_addons": list(self.show_addons),
            "combo_attractions": list(self.combo_attractions),
            "guide_mode": self.guide_mode,
            "guide_bool": self.guide_bool,
            "group_mode": self.group_mode,
            "variant_signature": self.variant_signature,
            "parse_confidence": self.parse_confidence,
            "ambiguous_notes": list(self.ambiguous_notes),
        }


def _extract_canonical_attraction(name_folded: str, attraction_folded: str, combined_folded: str) -> tuple[str, tuple[str, ...]]:
    """Resolve canonical attraction anchor from curated landmarks or noise-stripped distinctive tokens."""
    primary_source = attraction_folded or name_folded
    # 1. Check primary source (explicit attraction or title) against curated landmarks first.
    for pat, canonical in _LANDMARK_PATTERNS:
        if primary_source and pat.search(primary_source):
            tokens = tuple(t for t in canonical.split() if len(t) >= 2)
            return canonical, tokens
    # 2. Check combined text if primary source didn't hit a curated landmark.
    for pat, canonical in _LANDMARK_PATTERNS:
        if pat.search(combined_folded):
            tokens = tuple(t for t in canonical.split() if len(t) >= 2)
            return canonical, tokens

    # 3. Fallback for any unseen attraction: strip wrapper/inclusion noise cleanly.
    raw = attraction_folded or name_folded
    # Cut trailing "+ ...", "with ...", "w/ ...", "incl ..." add-on clauses from raw titles when attraction wasn't separate.
    if not attraction_folded and raw:
        raw = re.split(r"\b(?:with|without|incl|including|excl|excluding)\b", raw, maxsplit=1)[0].strip()
    tokens = [
        tok for tok in raw.split()
        if len(tok) >= 3 and tok not in _ANCHOR_STOPWORDS and not tok.isdigit()
    ]
    if not tokens and raw:
        tokens = [tok for tok in raw.split() if len(tok) >= 2 and not tok.isdigit()][:4]
    canonical = " ".join(tokens[:5]) if tokens else raw
    return canonical, tuple(dict.fromkeys(tokens[:6]))


@lru_cache(maxsize=16384)
def _parse_sightseeing_cached(
    name: str,
    description: str,
    attraction: str,
    inclusions_text: str,
    exclusions_text: str,
) -> ParsedSightseeing:
    nf = fold_text(name)
    df = fold_text(description)
    af = fold_text(attraction)
    inc_f = fold_text(inclusions_text)
    exc_f = fold_text(exclusions_text)

    # Keep positive text separate from explicit exclusions so exclusions NEVER trigger positive matches!
    pos_text = " ".join(part for part in (nf, af, inc_f, df) if part)
    neg_text = " ".join(part for part in (nf, df, exc_f) if part)

    canonical_attr, anchor_tokens = _extract_canonical_attraction(nf, af, pos_text)

    # 1. Access / observation deck tier
    access_tier = None
    for pat, tier in _ACCESS_TIER_PATTERNS:
        if pat.search(pos_text):
            access_tier = tier
            break

    # 2. Time-slot tier (non-prime checked BEFORE prime!)
    time_slot_tier = None
    if _NON_PRIME_RE.search(pos_text):
        time_slot_tier = "non_prime"
    elif _PRIME_RE.search(pos_text):
        time_slot_tier = "prime_sunset"
    elif _SUNRISE_RE.search(pos_text):
        time_slot_tier = "sunrise"

    # 3. Transfers (negation-first + exclusions list check!)
    transfer_status = None
    transfers_bool: bool | None = None
    if _TRANSFER_NEG_RE.search(neg_text) or (exc_f and re.search(r"\b(?:pick\s*up|pickup|transfers?|transport)\b", exc_f)):
        transfer_status = "excluded"
        transfers_bool = False
    elif _TRANSFER_OPT_RE.search(pos_text):
        transfer_status = "optional_paid"
        transfers_bool = None
    elif _TRANSFER_PRIV_RE.search(pos_text):
        transfer_status = "included_private"
        transfers_bool = True
    elif _TRANSFER_ONEWAY_RE.search(pos_text):
        transfer_status = "included_one_way"
        transfers_bool = True
    elif _TRANSFER_SHARED_RE.search(pos_text):
        transfer_status = "included_shared"
        transfers_bool = True

    # 4. Meals (negation-first + exclusions list check!)
    meal_excluded = bool(
        _MEAL_NEG_RE.search(neg_text)
        or (exc_f and re.search(r"\b(?:meals?|dinner|lunch|breakfast|food)\b", exc_f))
    )
    found_meals: list[str] = []
    if not meal_excluded:
        for pat, mname in _MEAL_PATTERNS:
            if pat.search(pos_text):
                found_meals.append(mname)
    meals_tuple = tuple(sorted(set(found_meals)))

    # 5. Show / Entertainment add-ons
    show_neg = bool(_SHOW_NEG_RE.search(neg_text))
    found_shows: list[str] = []
    if not show_neg:
        for pat, sname in _SHOW_PATTERNS:
            if pat.search(pos_text):
                found_shows.append(sname)
    shows_tuple = tuple(sorted(set(found_shows)))

    # 6. Combo secondary attractions (excluding the primary attraction itself)
    primary_slug = canonical_attr.replace(" ", "_")
    found_combos: list[str] = []
    for pat, cname in _COMBO_PATTERNS:
        if cname != primary_slug and pat.search(pos_text):
            found_combos.append(cname)
    combos_tuple = tuple(sorted(set(found_combos)))

    # 7. Guide mode (negation-first)
    guide_mode = None
    guide_bool: bool | None = None
    if _GUIDE_NEG_RE.search(neg_text) or (exc_f and re.search(r"\bguide\b", exc_f)):
        guide_mode = "self_guided"
        guide_bool = False
    elif _GUIDE_PRIV_RE.search(pos_text):
        guide_mode = "private_guide"
        guide_bool = True
    elif _GUIDE_AUDIO_RE.search(pos_text):
        guide_mode = "audio_guide"
        guide_bool = True
    elif _GUIDE_GROUP_RE.search(pos_text):
        guide_mode = "group_guide"
        guide_bool = True
    elif access_tier in ("level_124_125", "level_124_125_148_sky", "level_152_154_lounge") or _SELF_ENTRY_TICKET_RE.search(pos_text):
        guide_mode = "self_guided"
        guide_bool = False

    # 8. Private vs shared group mode
    group_mode = None
    if _GROUP_PRIV_RE.search(pos_text):
        group_mode = "private"
    elif _GROUP_SMALL_RE.search(pos_text):
        group_mode = "small_group"
    elif _GROUP_SHARED_RE.search(pos_text):
        group_mode = "shared_group"

    # 9. Confidence & ambiguity diagnostics (used by Operator Review & future Tier-2 LLM escalation)
    ambiguous: list[str] = []
    signals_extracted = sum([
        bool(canonical_attr),
        access_tier is not None,
        time_slot_tier is not None,
        transfer_status is not None,
        bool(meals_tuple) or meal_excluded,
        bool(shows_tuple),
        bool(combos_tuple),
        guide_mode is not None,
    ])
    if not canonical_attr:
        ambiguous.append("UNRESOLVED_ATTRACTION_ANCHOR")
    if transfer_status is None:
        ambiguous.append("TRANSFER_INCLUSION_UNSPECIFIED")
    if access_tier is None and "burj khalifa" in canonical_attr:
        ambiguous.append("BURJ_DECK_LEVEL_UNSPECIFIED")
    confidence = round(min(0.98, 0.45 + 0.09 * signals_extracted - (0.20 if not canonical_attr else 0.0)), 3)

    # 10. Deterministic variant signature for O(N) variant partitioning
    sig_parts = [
        canonical_attr.replace(" ", "_") or "unknown",
        f"access={access_tier or 'unspecified'}",
        f"slot={time_slot_tier or 'unspecified'}",
        f"transfer={transfer_status or 'unspecified'}",
        f"meal={'+'.join(meals_tuple) if meals_tuple else ('none' if meal_excluded else 'unspecified')}",
        f"shows={'+'.join(shows_tuple) if shows_tuple else 'none'}",
        f"combo={'+'.join(combos_tuple) if combos_tuple else 'none'}",
        f"group={group_mode or 'unspecified'}",
    ]
    variant_signature = "|".join(sig_parts)

    return ParsedSightseeing(
        canonical_attraction=canonical_attr,
        anchor_tokens=anchor_tokens,
        access_tier=access_tier,
        time_slot_tier=time_slot_tier,
        transfer_status=transfer_status,
        transfers_bool=transfers_bool,
        meals=meals_tuple,
        meal_excluded=meal_excluded,
        show_addons=shows_tuple,
        combo_attractions=combos_tuple,
        guide_mode=guide_mode,
        guide_bool=guide_bool,
        group_mode=group_mode,
        variant_signature=variant_signature,
        parse_confidence=confidence,
        ambiguous_notes=tuple(ambiguous),
    )


def parse_sightseeing_text(
    name: str | None,
    *,
    description: str | None = None,
    attraction: str | None = None,
    inclusions: list[str] | str | None = None,
    exclusions: list[str] | str | None = None,
) -> ParsedSightseeing:
    """Parse raw supplier sightseeing text into canonical attraction anchor & structured inclusions."""
    inc_str = " ".join(str(x) for x in inclusions) if isinstance(inclusions, (list, tuple)) else str(inclusions or "")
    exc_str = " ".join(str(x) for x in exclusions) if isinstance(exclusions, (list, tuple)) else str(exclusions or "")
    return _parse_sightseeing_cached(
        str(name or ""),
        str(description or ""),
        str(attraction or ""),
        inc_str,
        exc_str,
    )


def parse_sightseeing_offer(offer: dict[str, Any]) -> ParsedSightseeing:
    """Convenience wrapper extracting raw fields from a PRISM experience offer dictionary."""
    vm = offer.get("variant_meta") if isinstance(offer.get("variant_meta"), dict) else {}
    inc_items = vm.get("inclusions_detail") or []
    inc_texts: list[str] = []
    exc_texts: list[str] = []
    for item in inc_items:
        if isinstance(item, dict):
            label = str(item.get("details") or item.get("inclusion_type") or "")
            if item.get("status") == "excluded":
                exc_texts.append(label)
            elif item.get("status") == "included":
                inc_texts.append(label)
    if offer.get("access"):
        inc_texts.append(str(offer["access"]))
    if offer.get("meal"):
        inc_texts.append(str(offer["meal"]))
    return parse_sightseeing_text(
        offer.get("name"),
        description=offer.get("description"),
        attraction=offer.get("attraction"),
        inclusions=inc_texts,
        exclusions=exc_texts,
    )
