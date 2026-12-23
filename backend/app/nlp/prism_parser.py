"""PRISM natural-language & voice form-filler.

Reuses the shared Wanderline normalization, date, budget, location, and trained cross-script
NLU primitives (`wanderline-nlu-v1`) and maps spoken/typed requests cleanly into
PRISM's preference controls (`destination`, `start_date`, `days`, `adults`,
`budget`, `pace`, `interests`, `flexible_cancellation`, `min_quality`,
`wheelchair_accessible_only`, `amenities`). Never mutates state or invokes discovery/optimization.
"""
from __future__ import annotations

from datetime import date, timedelta
import re
from typing import Any

from app.lib.money import rupees
from app.nlp import budget as budget_ext, locations as locations_ext, travelers as travelers_ext
from app.nlp.classifier import classify_utterance
from app.nlp.dates import DAY_MONTH, DAY_MONTH_RANGE, DOTTED, ISO, MONTH_DAY, MONTH_RANGE, MONTHS, NUMERIC, RANGE, RELATIVE_RE, WEEKDAYS
from app.nlp.duration import spoken_days
from app.nlp.entities import Context
from app.nlp.normalize import normalize, resolve_self_corrections
from app.nlp.numbers import SMALL, integer

PRISM_DESTINATIONS: tuple[str, ...] = ('Bali', 'Bangkok', 'Singapore', 'Dubai', 'Kyoto', 'Jaipur')
PRISM_INTERESTS: tuple[str, ...] = (
    'nature', 'culture', 'relaxation', 'adventure', 'food',
    'history', 'shopping', 'nightlife', 'family', 'architecture', 'wellness',
)
PRISM_PACES: tuple[str, ...] = ('relaxed', 'balanced', 'active')

_DEST_ALIASES: dict[str, str] = {
    'bali': 'Bali', 'indonesia': 'Bali', 'ubud': 'Bali', 'seminyak': 'Bali', 'kuta': 'Bali', 'canggu': 'Bali', 'nusa dua': 'Bali', 'dps': 'Bali',
    'bangkok': 'Bangkok', 'thailand': 'Bangkok', 'phuket': 'Bangkok', 'krabi': 'Bangkok', 'pattaya': 'Bangkok', 'bkk': 'Bangkok',
    'singapore': 'Singapore', 'sentosa': 'Singapore', 'marina bay': 'Singapore', 'sin': 'Singapore',
    'dubai': 'Dubai', 'uae': 'Dubai', 'u.a.e.': 'Dubai', 'united arab emirates': 'Dubai', 'abu dhabi': 'Dubai', 'emirates': 'Dubai', 'dxb': 'Dubai',
    'kyoto': 'Kyoto', 'japan': 'Kyoto', 'tokyo': 'Kyoto', 'osaka': 'Kyoto', 'kix': 'Kyoto', 'nrt': 'Kyoto',
    'jaipur': 'Jaipur', 'rajasthan': 'Jaipur', 'pink city': 'Jaipur', 'india': 'Jaipur', 'jai': 'Jaipur',
}
_DEST_PATTERN = re.compile(
    r'(?<!\w)(?:' + '|'.join(re.escape(k) for k in sorted(_DEST_ALIASES, key=len, reverse=True)) + r')(?!\w)'
)
_NEGATED_RE = re.compile(r'\b(?:not|instead of|rather than|without|remove|drop|uncheck|unselect|no)\s+$')
# Words long enough to match a misspelled place safely ("Dubaai", "Jaypur")
_FUZZY_DESTS = tuple((k, v) for k, v in _DEST_ALIASES.items() if k.isalpha() and (k == v.lower() or len(k) >= 6))
_FUZZY_WORD_RE = re.compile(r'\b[a-z]{5,18}\b')
# Places travelers name that PRISM has no stays for: the shared unserved list plus the other cities this site mentions
_OTHER_PLACES = locations_ext.UNSERVED + (
    'malaysia', 'kuala lumpur', 'penang', 'langkawi', 'vietnam', 'viet nam', 'hanoi', 'da nang', 'ho chi minh city', 'saigon',
    'jakarta', 'yogyakarta', 'chiang mai', 'mumbai', 'delhi', 'bengaluru', 'chennai', 'kolkata', 'hyderabad', 'pune',
    'rome', 'venice', 'barcelona', 'amsterdam', 'istanbul', 'new york', 'sydney', 'melbourne', 'seoul', 'taiwan',
)
_OTHER_PLACES_RE = re.compile(r'(?<!\w)(?:' + '|'.join(_OTHER_PLACES) + r')(?!\w)')
_COUPLE_RE = re.compile(r'\b(?:a\s+couple|couple|(?:just )?(?:the )?(?:two|2) of us|both of us|me and my (?:wife|husband|partner|spouse|girlfriend|boyfriend))\b(?!\s+of\b)')
_SOLO_RE = re.compile(r'\b(?:solo(?:\s+traveler|\s+trip)?|just me|alone|only me)\b')
_FLEX_TRUE_RE = re.compile(r'\b(?:free|flexible|full|easy)\s+cancellation\b|\brefundable\b', re.I)
_FLEX_FALSE_RE = re.compile(r"\b(?:non[- ]?refundable|no free cancellation|don'?t need flexible|strict cancellation|without flexible cancellation)\b", re.I)
_REMOVE_INT_RE = re.compile(
    r'\b(?:remove|drop|without|no|uncheck|unselect|hata do)\s+(?:the\s+)?('
    + '|'.join(PRISM_INTERESTS) + r')\b',
    re.I,
)

_REPLACE_INT_RE = re.compile(r'\b(?:only|just|instead|rather|switch|change)\b', re.I)
# Below this the pace head is guessing: "blah blah" scores 0.68, while 323 of 324 correct labelled examples score 0.7 or more.
_PACE_MIN_CONFIDENCE = 0.7

# Hotel quality / star rating extraction (matches PrismDemo qualityLevels: 0, 3, 4, 4.5)
_QUALITY_PATTERNS: tuple[tuple[float, re.Pattern[str]], ...] = (
    (4.5, re.compile(r'\b(?:5|five)[ -]*stars?\b|5★|\b(?:luxury|five[- ]star|ultra[- ]luxury)\b', re.I)),
    (4.0, re.compile(r'\b(?:4|four)[ -]*stars?\b|4★|\b(?:upscale|four[- ]star|boutique luxury)\b', re.I)),
    (3.0, re.compile(r'\b(?:3|three)[ -]*stars?\b|3★|\bthree[- ]star\b', re.I)),
    (0.0, re.compile(r'\b(?:any quality|any star|budget hotel|cheapest hotel)\b', re.I)),
)

# Accessibility hard constraint & verified hotel amenities (canonical PRISM amenity keys)
_WHEELCHAIR_RE = re.compile(
    r'\b(?:wheelchair(?:\s+accessible|\s+access|\s+friendly)?|step[- ]?free|mobility[- ]accessible|accessible\s+(?:hotel|stay|room|property))\b',
    re.I,
)
_AMENITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ('wheelchair access', _WHEELCHAIR_RE),
    ('pool', re.compile(r'\b(?:swimming\s+pool|infinity\s+pool|pool(?:side)?)\b', re.I)),
    ('spa', re.compile(r'\b(?:spa|massage|thermal\s+bath)\b', re.I)),
    ('gym', re.compile(r'\b(?:gym|fitness\s+(?:center|centre|room))\b', re.I)),
    ('breakfast', re.compile(r'\b(?:breakfast|bed\s+and\s+breakfast|b&b)\b', re.I)),
    ('wi-fi', re.compile(r'\b(?:wi[- ]?fi|free\s+internet)\b', re.I)),
    ('parking', re.compile(r'\b(?:free\s+parking|valet\s+parking|parking)\b', re.I)),
)

# Leading place pattern for utterances like "Paris for 4 days" or "Rome 5 nights"
_LEADING_PLACE_RE = re.compile(
    r'^\s*(?:(?:a\s+)?(?:trip|holiday|vacation|stay|hotel)\s+(?:in|to)\s+)?'
    r'(?P<place>[a-z][a-z]+(?:\s+(?!for\b)[a-z][a-z]+)?)\s+(?:for\s+)?\d+\s*(?:days?|nights?)\b'
)
_NON_DEST_LEAD_WORDS = frozenset({
    'trip', 'holiday', 'vacation', 'stay', 'hotel', 'hotels', 'resort', 'room', 'plan', 'book', 'find',
    'family', 'couple', 'solo', 'honeymoon', 'budget', 'luxury', 'upscale', 'cheap', 'cheapest',
    'relaxed', 'balanced', 'active', 'weekend', 'next', 'this', 'just', 'only', 'need', 'want',
    'wheelchair', 'accessible', 'flexible', 'free', 'refundable', 'adults', 'people', 'friends',
    'make', 'change', 'switch', 'update', 'set', 'add', 'remove', 'clear', 'reset', 'start',
})


def _kept_so_far(norm_text: str, base: dict[str, Any]) -> str | None:
    """Mid-conversation fallback: say what is already set, never ask for it again."""
    bits = [str(base['destination'])] if base.get('destination') else []
    if base.get('days'):
        bits.append(f"{base['days']} days")
    if base.get('adults'):
        bits.append(f"{base['adults']} adult{'' if str(base['adults']) == '1' else 's'}")
    if str(base.get('budget') or '').isdigit():
        bits.append(rupees(int(base['budget'])))
    if not bits:
        return None
    bare = integer(norm_text) if re.fullmatch(SMALL, norm_text.strip()) else None
    ask = f'Did you mean "{bare} days" or "{bare} adults"?' if bare else 'What would you like to add or change?'
    return f"I have {', '.join(bits)} so far. {ask}"


def _indefinite_article(word: str) -> str:
    return 'an' if word[:1].lower() in ('a', 'e', 'i', 'o', 'u') else 'a'


def _fuzzy_destination(norm_text: str) -> list[tuple[str, tuple[int, int]]]:
    """PRISM destinations that a misspelled word is a single typo away from."""
    hits = []
    for m in _FUZZY_WORD_RE.finditer(norm_text):
        prefix = norm_text[max(0, m.start() - 35):m.start()]
        if (
            m[0] in _DEST_ALIASES or m[0] in locations_ext.FUZZY_STOPWORDS or _OTHER_PLACES_RE.fullmatch(m[0])
            or _NEGATED_RE.search(prefix) or locations_ext.ORIGIN_END_RE.search(prefix)
        ):
            continue
        place = locations_ext.closest_place(m[0], _FUZZY_DESTS)
        if place:
            hits.append((place[1], m.span()))
    return hits


def _without_headcount(normalized) -> str:
    """The request without its group size, so "family of five" is not also read as an interest or a pace."""
    text = normalized.text
    for pattern in (travelers_ext.TOTALS_RE, travelers_ext.N_OF_US_RE, travelers_ext.FRIENDS_GROUP_RE):
        text = pattern.sub(' ', text)
    return text


def _detect_unsupported_destination(norm_text: str, allowed_dests: tuple[str, ...]) -> str | None:
    """Detect an unsupported destination name dynamically without silently falling back to a default."""
    allowed_lower = {d.lower() for d in allowed_dests}
    alias_allowed = {k for k, v in _DEST_ALIASES.items() if v.lower() in allowed_lower}

    # 1. Known places PRISM has no stays for
    for m in _OTHER_PLACES_RE.finditer(norm_text):
        tok = m[0].strip()
        if tok in allowed_lower or tok in alias_allowed:
            continue
        prefix = norm_text[max(0, m.start() - 35):m.start()]
        if (
            _NEGATED_RE.search(prefix) or locations_ext.ORIGIN_END_RE.search(prefix)
            or locations_ext.HINGLISH_ORIGIN_SUFFIX_RE.match(norm_text[m.end():])
        ):
            continue
        return tok.title()

    # 2. Explicit destination cue ("trip to Rome", "holiday in Lisbon", "visit Cairo")
    for m in locations_ext.DEST_UNKNOWN_FIND_RE.finditer(norm_text):
        tail = norm_text[m.end():]
        w = locations_ext.UNKNOWN_TAIL_RE.match(tail)
        if not w:
            continue
        cand = w[1].strip()
        if (
            cand
            and cand not in locations_ext.SKIP_UNKNOWN_NAMES
            and cand not in allowed_lower
            and cand not in alias_allowed
            and not locations_ext.NON_PLACE_HEAD_RE.match(cand)
            and not all(part in _NON_DEST_LEAD_WORDS for part in cand.split())
        ):
            return cand.title()

    # 3. Compact leading "<Place> for N days" / "<Place> N nights"
    m_lead = _LEADING_PLACE_RE.match(norm_text)
    if m_lead:
        cand = m_lead.group('place').strip()
        parts = cand.split()
        if (
            cand not in allowed_lower
            and cand not in alias_allowed
            and not locations_ext.NON_PLACE_HEAD_RE.match(cand)
            and not any(part in _NON_DEST_LEAD_WORDS for part in parts)
        ):
            return cand.title()

    return None


def _extract_prism_dates(text: str, reference_date: date | None, date_window: dict[str, str] | None):
    min_d = str(date_window.get('min_date') or '') if isinstance(date_window, dict) else ''
    max_d = str(date_window.get('max_date') or '') if isinstance(date_window, dict) else ''
    anchor_date = reference_date or date.today()
    effective_floor = min_d if len(min_d) >= 10 else anchor_date.isoformat()
    default_year = int(effective_floor[:4])

    start_iso: str | None = None
    inferred_days: int | None = None
    evidence_date = ''
    assumptions: list[dict[str, str]] = []
    issues: list[dict[str, Any]] = []

    def parse_year(y_raw: str | None, month: int | None = None, day: int | None = None) -> int:
        if not y_raw:
            year = default_year
            try:
                if month and day and date(year, month, day).isoformat() < effective_floor:
                    year += 1
            except ValueError:
                pass
            assumptions.append({'field': 'start_date', 'message': f'Using {year}, the next {year} date in the PRISM planning window.'})
            return year
        y_int = int(y_raw)
        return y_int + 2000 if len(y_raw) == 2 else y_int

    for pat in (DAY_MONTH_RANGE, RANGE, MONTH_RANGE):
        m = pat.search(text)
        if m:
            m1 = MONTHS[m['month']]
            m2 = MONTHS[m['end_month']] if pat in (MONTH_RANGE, DAY_MONTH_RANGE) and m['end_month'] else m1
            y_end = parse_year(m['year'], m1, int(m['first']))
            y_first = parse_year(m['first_year']) if pat is DAY_MONTH_RANGE and m['first_year'] else y_end
            if not m['year'] and (m2, int(m['last'])) < (m1, int(m['first'])):
                y_end += 1
            try:
                d1, d2 = date(y_first, m1, int(m['first'])), date(y_end, m2, int(m['last']))
                if d2 > d1:
                    start_iso = d1.isoformat()
                    inferred_days = (d2 - d1).days + 1
                    evidence_date = m[0]
                    assumptions.append({'field': 'days', 'message': f'Date range spans {inferred_days} days.'})
                    break
            except ValueError:
                issues.append({'field': 'start_date', 'code': 'INVALID_DATE', 'message': 'Enter a valid calendar date.', 'severity': 'error'})

    if start_iso is None:
        for pat in (ISO, NUMERIC, DOTTED, DAY_MONTH, MONTH_DAY):
            m = pat.search(text)
            if not m:
                continue
            m_txt = m['month']
            month = int(m_txt) if m_txt.isdigit() else MONTHS[m_txt]
            try:
                parsed = date(parse_year(m['year'], month, int(m['day'])), month, int(m['day']))
                start_iso = parsed.isoformat()
                evidence_date = m[0]
                break
            except ValueError:
                issues.append({'field': 'start_date', 'code': 'INVALID_DATE', 'message': 'That calendar date does not exist.', 'severity': 'error'})

    if start_iso is None:
        m = RELATIVE_RE.search(text)
        if m:
            phrase = m[0]
            if reference_date is None:
                issues.append({
                    'field': 'start_date',
                    'code': 'EXACT_DAY_NEEDED',
                    'message': f'Please enter an exact start date for "{phrase}".',
                    'severity': 'clarification',
                })
            else:
                delta = None
                if phrase in ('today', 'aaj'):
                    delta = 0
                elif phrase in ('tomorrow', 'kal'):
                    delta = 1
                elif phrase in ('day after tomorrow', 'parso', 'parson'):
                    delta = 2
                elif phrase.startswith('next ') and phrase[5:] in WEEKDAYS:
                    delta = (WEEKDAYS.index(phrase[5:]) - reference_date.weekday()) % 7 or 7
                elif phrase == 'this weekend':
                    delta = (5 - reference_date.weekday()) % 7
                elif phrase == 'next weekend':
                    delta = ((5 - reference_date.weekday()) % 7) + 7
                if delta is not None:
                    start_iso = (reference_date + timedelta(days=delta)).isoformat()
                    evidence_date = phrase
                    assumptions.append({'field': 'start_date', 'message': f'"{phrase}" resolved from {reference_date.isoformat()}.'})
                else:
                    issues.append({
                        'field': 'start_date',
                        'code': 'EXACT_DAY_NEEDED',
                        'message': f'Which exact start date do you mean by "{phrase}"?',
                        'severity': 'clarification',
                    })

    if start_iso and min_d and max_d and (start_iso < min_d or start_iso > max_d):
        issues.append({
            'field': 'start_date',
            'code': 'OUTSIDE_DATE_WINDOW',
            'message': f'Selected date ({start_iso}) is outside the plannable date window ({min_d} to {max_d}).',
            'severity': 'warning',
        })

    return start_iso, inferred_days, evidence_date, assumptions, issues


def parse_prism_request(
    text: str,
    *,
    reference_date: date | None = None,
    current_form: dict[str, Any] | None = None,
    available_destinations: list[str] | None = None,
    supported_date_range: dict[str, str] | None = None,
) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise ValueError('Enter a request containing 1 to 2000 characters.')

    allowed_dests = tuple(available_destinations) if available_destinations else PRISM_DESTINATIONS
    base = dict(current_form or {})
    # The ticked interests are the traveler's own, not the form's starting set, so later ones add to them (same city only).
    interests_chosen = bool(base.pop('interests_chosen', False))
    has_ctx = bool(base)
    nlu = classify_utterance(text, has_context_form=has_ctx)
    normalized = normalize(text)
    norm_text = normalized.text

    issues: list[dict[str, Any]] = []
    assumptions: list[dict[str, str]] = []
    evidence: dict[str, str] = {}
    patch: dict[str, Any] = {}
    removed_interests: list[str] = []
    fuzzy_dests = [] if _DEST_PATTERN.search(norm_text) else _fuzzy_destination(norm_text)
    t_ctx = Context(normalized, None, reference_date, mode='live_fill')
    travelers_ext.extract(t_ctx)

    # Interests and pace are read without the group size ("family of five" says nothing about either).
    without_headcount = _without_headcount(normalized)
    if without_headcount == norm_text:
        tastes = nlu
    elif re.search(r'[^\W\d_]{4,}', without_headcount):
        tastes = classify_utterance(without_headcount, has_context_form=has_ctx)
    else:
        tastes = {'interests': [], 'pace': None, 'pace_confidence': 0.0}

    if nlu['intent'] != 'PLAN_HOLIDAY':
        # Allow hotel/amenity/destination queries like "wheelchair accessible hotel in Singapore" or "Paris for 4 days"
        has_prism_cue = bool(
            _DEST_PATTERN.search(norm_text)
            or fuzzy_dests
            or _WHEELCHAIR_RE.search(norm_text)
            or any(pat.search(norm_text) for _, pat in _QUALITY_PATTERNS)
            or any(pat.search(norm_text) for _, pat in _AMENITY_PATTERNS)
            or _detect_unsupported_destination(norm_text, allowed_dests)
            or (has_ctx and (t_ctx.claims['adults'] or t_ctx.party_total or _COUPLE_RE.search(norm_text) or _SOLO_RE.search(norm_text)))
        )
        if not (nlu['intent'] == 'UNSUPPORTED' and has_prism_cue):
            kept = _kept_so_far(norm_text, base)
            issues.append({
                'field': 'request',
                'code': 'UNSUPPORTED_INTENT',
                'message': 'Speak or type your destination, dates, days, travelers, budget, quality, accessibility, pace, or interests to fill the PRISM planner.',
                'severity': 'error',
            })
            return {
                'intent': nlu['intent'],
                'status': 'UNSUPPORTED_INTENT',
                'action': nlu['intent'],
                'patch': {},
                'merged_fields': base,
                'evidence': {},
                'issues': issues,
                'assumptions': [],
                'next_prompt': issues[0]['message'],
                'concierge_reply': kept or "Tell me which destination, days, budget, quality, pace, or interests you'd like, and I'll arrange the planner for you.",
                'nlu': {
                    'model_version': nlu['model_version'],
                    'intent_confidence': nlu['intent_confidence'],
                    'detected_interests': [],
                    'detected_pace': None,
                },
            }

    if nlu['edit_action'] == 'RESET_FORM':
        return {
            'intent': 'PLAN_HOLIDAY',
            'status': 'RESET',
            'action': 'RESET_FORM',
            'patch': {},
            'merged_fields': {},
            'evidence': {},
            'issues': [],
            'assumptions': [],
            'next_prompt': 'PRISM planner reset to defaults.',
            'concierge_reply': "All reset to a fresh start. Where shall we explore next?",
            'nlu': {
                'model_version': nlu['model_version'],
                'intent_confidence': nlu['intent_confidence'],
                'detected_interests': [],
                'detected_pace': None,
            },
        }

    # 1. Destination (mapped to PRISM's active destinations; never silently fall back on unknown places)
    dest_hits_raw: list[tuple[str, str, tuple[int, int]]] = []
    unseeded_hits: list[str] = []
    for m in _DEST_PATTERN.finditer(norm_text):
        prefix = norm_text[max(0, m.start() - 25):m.start()]
        if _NEGATED_RE.search(prefix):
            continue
        raw_tok = normalized.source(*m.span())
        if len(m[0]) == 3 and m[0] in ('sin', 'dps', 'bkk', 'dxb', 'kix', 'nrt', 'jai') and not raw_tok.isupper():
            continue
        mapped = _DEST_ALIASES[m[0]]
        if mapped in allowed_dests:
            dest_hits_raw.append((mapped, raw_tok, m.span()))
        elif mapped not in unseeded_hits:
            unseeded_hits.append(mapped)
    for mapped, span in fuzzy_dests:
        if mapped in allowed_dests:
            dest_hits_raw.append((mapped, normalized.source(*span), span))
        elif mapped not in unseeded_hits:
            unseeded_hits.append(mapped)
    if len(dest_hits_raw) > 1:
        dest_hits_raw, _ = resolve_self_corrections(norm_text, dest_hits_raw, lambda item: item[2])
    dest_hits: list[tuple[str, str]] = []
    for mapped, raw_tok, _ in dest_hits_raw:
        if mapped not in [d for d, _ in dest_hits]:
            dest_hits.append((mapped, raw_tok))

    unsupported_place: str | None = None
    if len(dest_hits) == 1:
        dest, src = dest_hits[0]
        patch['destination'] = dest
        evidence['destination'] = src
        if src.casefold() != dest.casefold():
            assumptions.append({'field': 'destination', 'message': f'Mapped "{src}" to PRISM destination {dest}.'})
    elif len(dest_hits) > 1:
        issues.append({
            'field': 'destination',
            'code': 'CONFLICT',
            'message': 'You mentioned more than one destination. Choose one.',
            'severity': 'clarification',
            'candidates': [d for d, _ in dest_hits],
        })
    elif unseeded_hits:
        unsupported_place = unseeded_hits[0]
        issues.append({
            'field': 'destination',
            'code': 'UNSUPPORTED_LOCATION',
            'message': f'{unsupported_place} is not loaded in the current PRISM dataset. Choose an active destination: {", ".join(allowed_dests)}.',
            'severity': 'error',
            'candidates': list(allowed_dests),
        })
    else:
        unknown = _detect_unsupported_destination(norm_text, allowed_dests)
        if unknown:
            unsupported_place = unknown
            issues.append({
                'field': 'destination',
                'code': 'UNSUPPORTED_LOCATION',
                'message': f'{unknown} is not available in PRISM yet. Choose one of: {", ".join(allowed_dests)}.',
                'severity': 'error',
                'candidates': list(allowed_dests),
            })

    # 2. Start date (+ range-inferred days)
    start_iso, range_days, date_src, date_assumptions, date_issues = _extract_prism_dates(
        norm_text, reference_date, supported_date_range
    )
    assumptions.extend(date_assumptions)
    issues.extend(date_issues)
    if start_iso:
        patch['start_date'] = start_iso
        evidence['start_date'] = date_src

    # 3. Days (explicit days, N/D compact, or nights -> nights + 1 days), after any self-correction
    days_val, nights_val, days_span = spoken_days(norm_text)
    days_src = normalized.source(*days_span) if days_span else ''
    if nights_val is not None:
        assumptions.append({'field': 'days', 'message': f'Converted {nights_val} nights to {days_val} days for PRISM.'})
    if days_val is None and range_days is not None:
        days_val, days_src = range_days, date_src

    if days_val is not None:
        if 3 <= days_val <= 7:
            patch['days'] = days_val
            evidence['days'] = days_src
        else:
            issues.append({
                'field': 'days',
                'code': 'DAYS_OUT_OF_RANGE',
                'message': (
                    f'PRISM plans support 3 to 7 days (heard {days_val}).' if nights_val is None
                    else f'{nights_val} night{"" if nights_val == 1 else "s"} makes {days_val} days, and PRISM plans support 3 to 7 days. Try 2 to 6 nights.'
                ),
                'severity': 'error',
            })

    # 4. Adults (1..4 in PRISM) + honest disclosure when children are mentioned
    adults_val: int | None = None
    adults_src = ''
    child_count = t_ctx.metadata.get('child_count') or 0
    kids_mentioned = child_count > 0 or bool(
        travelers_ext.CHILD_MENTION_RE.search(norm_text) and not travelers_ext.NO_CHILDREN_RE.search(norm_text)
    )
    adult_claims = t_ctx.claims['adults']
    if adult_claims:
        adults_val = adult_claims[0]['value']
        adults_src = adult_claims[0]['source_text']
    elif t_ctx.party_total:
        people, party_span = t_ctx.party_total
        adults_src = normalized.source(*party_span)
        if kids_mentioned and not 0 < child_count < people:
            issues.append({
                'field': 'adults',
                'code': 'PARTY_COMPOSITION_NEEDED',
                'message': f'How many of the {people} are adults?',
                'severity': 'clarification',
            })
        else:
            adults_val = people - child_count
            if not child_count and adults_val <= 4 and norm_text[party_span[0]:party_span[1]].startswith('family'):
                issues.append({
                    'field': 'adults',
                    'code': 'COUNTED_AS_ADULTS',
                    'message': f"I've counted all {people} as adults, because children aren't priced separately here.",
                    'severity': 'warning',
                })
    elif _COUPLE_RE.search(norm_text):
        adults_val = 2
        adults_src = normalized.source(*_COUPLE_RE.search(norm_text).span())
    elif _SOLO_RE.search(norm_text):
        adults_val = 1
        adults_src = normalized.source(*_SOLO_RE.search(norm_text).span())

    if adults_val is not None:
        if 1 <= adults_val <= 4:
            patch['adults'] = adults_val
            evidence['adults'] = adults_src
        else:
            issues.append({
                'field': 'adults',
                'code': 'ADULTS_OUT_OF_RANGE',
                'message': f'PRISM supports 1 to 4 adults (heard {adults_val}).' + (' For a bigger group, try Full packages.' if adults_val > 4 else ''),
                'severity': 'error',
            })

    if kids_mentioned:
        issues.append({
            'field': 'adults',
            'code': 'CHILDREN_NOT_SUPPORTED',
            'message': "PRISM currently plans adult occupancy only; children aren't modelled in hotel/activity occupancy yet.",
            'severity': 'warning',
        })

    # 5. Budget (reuse shared INR budget extractor cleanly)
    dummy_ctx = Context(normalized, None, reference_date)
    if adults_val is not None:
        dummy_ctx.claims['adults'].append({'value': adults_val, 'status': 'EXPLICIT', 'source_text': adults_src, 'span': [0, 0]})
        dummy_ctx.claims['child_ages'].append({'value': [], 'status': 'INFERRED', 'source_text': '', 'span': [0, 0]})
    elif base.get('adults'):
        try:
            dummy_ctx.claims['adults'].append({'value': int(base['adults']), 'status': 'EXPLICIT', 'source_text': '', 'span': [0, 0]})
            dummy_ctx.claims['child_ages'].append({'value': [], 'status': 'INFERRED', 'source_text': '', 'span': [0, 0]})
        except (TypeError, ValueError):
            pass
    budget_ext.extract(dummy_ctx)
    b_fields, _, b_ev = dummy_ctx.resolve()
    for iss in dummy_ctx.issues:
        if iss['field'] == 'budget':
            issues.append(iss)
    for asm in dummy_ctx.assumptions:
        if asm['field'] == 'budget':
            assumptions.append(asm)
    if b_fields['budget'] is not None:
        if 1000 <= b_fields['budget'] <= 10000000:
            patch['budget'] = b_fields['budget']
            evidence['budget'] = ' / '.join(b_ev.get('budget', []))
        else:
            issues.append({
                'field': 'budget',
                'code': 'BUDGET_OUT_OF_RANGE',
                'message': 'PRISM budget must be between ₹1,000 and ₹1,00,00,000.',
                'severity': 'error',
            })

    # 6. Pace (trained NLU + concept anchors)
    if tastes['pace'] in PRISM_PACES and tastes['pace_confidence'] >= _PACE_MIN_CONFIDENCE:
        patch['pace'] = tastes['pace']
        evidence['pace'] = f"NLU ({int(tastes['pace_confidence'] * 100)}%)"

    # 7. Interests (trained NLU + concept anchors, with add/remove support over current_form)
    for m in _REMOVE_INT_RE.finditer(text):
        tag = m[1].lower()
        if tag in PRISM_INTERESTS and tag not in removed_interests:
            removed_interests.append(tag)
    detected_interests = [t for t in tastes['interests'] if t in PRISM_INTERESTS and t not in removed_interests]
    existing_interests = list(base.get('interests') or [])
    if patch.get('pace') == 'relaxed' and detected_interests == ['relaxation'] and existing_interests:
        detected_interests = []  # "relaxed" on its own is the pace, not a new list of interests
    if detected_interests or removed_interests:
        if removed_interests and (nlu['edit_action'] == 'CLEAR_FIELD' or not detected_interests):
            next_interests = [t for t in existing_interests if t not in removed_interests]
        elif re.search(r'\b(?:add|also|plus|include)\b', text, re.I) or (
            interests_chosen and not _REPLACE_INT_RE.search(text)
            and patch.get('destination', base.get('destination')) == base.get('destination')
        ):
            next_interests = list(dict.fromkeys([*existing_interests, *detected_interests]))
            next_interests = [t for t in next_interests if t not in removed_interests]
        else:
            next_interests = detected_interests
        patch['interests'] = next_interests
        evidence['interests'] = ', '.join(next_interests) if next_interests else 'cleared'

    # 8. Flexible cancellation
    if _FLEX_FALSE_RE.search(text):
        patch['flexible_cancellation'] = False
        evidence['flexible_cancellation'] = 'non-refundable'
    elif _FLEX_TRUE_RE.search(text):
        patch['flexible_cancellation'] = True
        evidence['flexible_cancellation'] = 'flexible cancellation'

    # 9. Hotel quality / star tier (`min_quality`)
    for q_val, q_pat in _QUALITY_PATTERNS:
        m_q = q_pat.search(norm_text)
        if m_q:
            patch['min_quality'] = q_val
            evidence['min_quality'] = normalized.source(*m_q.span())
            break

    # 10. Wheelchair accessibility hard constraint & verified hotel amenities
    m_wc = _WHEELCHAIR_RE.search(norm_text)
    if m_wc and not _NEGATED_RE.search(norm_text[max(0, m_wc.start() - 20):m_wc.start()]):
        patch['wheelchair_accessible_only'] = True
        evidence['wheelchair_accessible_only'] = normalized.source(*m_wc.span())

    matched_amenities: list[str] = []
    amenity_sources: list[str] = []
    for canon_amenity, a_pat in _AMENITY_PATTERNS:
        m_a = a_pat.search(norm_text)
        if m_a and not _NEGATED_RE.search(norm_text[max(0, m_a.start() - 20):m_a.start()]):
            if canon_amenity not in matched_amenities:
                matched_amenities.append(canon_amenity)
                amenity_sources.append(normalized.source(*m_a.span()))
    if matched_amenities:
        patch['amenities'] = matched_amenities
        evidence['amenities'] = ', '.join(amenity_sources)

    merged = {**base, **patch}
    filled_names = list(patch.keys())
    has_errors = any(i['severity'] == 'error' for i in issues)
    has_clarifications = any(i['severity'] == 'clarification' for i in issues)
    if has_errors:
        next_prompt = next(i['message'] for i in issues if i['severity'] == 'error')
        status = 'NEEDS_CORRECTION'
    elif has_clarifications:
        next_prompt = next(i['message'] for i in issues if i['severity'] == 'clarification')
        status = 'NEEDS_DETAILS'
    elif not filled_names and not issues:
        next_prompt = f'No PRISM fields detected. Try specifying a destination ({", ".join(allowed_dests[:3])}), days, adults, budget, pace, or interests.'
        status = 'NEEDS_DETAILS'
    else:
        next_prompt = f"Updated {', '.join(k.replace('_', ' ') for k in filled_names)}." if filled_names else issues[0]['message']
        status = 'READY'

    dest_now = merged.get('destination')
    warning_notes = [i['message'] for i in issues if i['severity'] == 'warning']
    if status == 'READY' and filled_names:
        summary_bits = []
        if 'destination' in patch:
            summary_bits.append(str(patch['destination']))
        if 'days' in patch:
            summary_bits.append(f"{patch['days']} days")
        if 'adults' in patch:
            summary_bits.append(f"{patch['adults']} adult{'' if patch['adults'] == 1 else 's'}")
        if 'min_quality' in patch:
            q_label = 'any hotel quality' if patch['min_quality'] == 0 else f"{patch['min_quality']:g}★+ hotels"
            summary_bits.append(q_label)
        if patch.get('wheelchair_accessible_only'):
            summary_bits.append('wheelchair-accessible stays')
        features = [a for a in patch.get('amenities', []) if a != 'wheelchair access']  # named just above
        if features:
            summary_bits.append(f"hotels with {' and '.join(features)}")
        if 'pace' in patch:
            summary_bits.append(f"{_indefinite_article(patch['pace'])} {patch['pace']} pace")
        if 'budget' in patch:
            summary_bits.append(rupees(int(patch['budget'])))
        if detected_interests and patch.get('interests'):
            summary_bits.append(' and '.join(detected_interests))
        detail_txt = ', '.join(summary_bits) if summary_bits else 'your preferences'
        dest_clause = f" for {dest_now}" if (dest_now and 'destination' not in patch) else ''
        cta = f"Tap Find {dest_now} holidays whenever you're ready." if dest_now else "Tap Find holidays whenever you're ready."
        warn_suffix = f" Note: {' '.join(warning_notes)}" if warning_notes else ''
        concierge_reply = f"Updated {detail_txt}{dest_clause}. {cta}{warn_suffix}"
    elif status in ('NEEDS_CORRECTION', 'NEEDS_DETAILS') and (has_errors or has_clarifications):
        concierge_reply = next_prompt
    elif warning_notes:
        concierge_reply = ' '.join(warning_notes)
    else:
        concierge_reply = _kept_so_far(norm_text, base) or (
            "Tell me which destination, days, budget, quality, accessibility, pace, or interests you're looking for."
        )

    return {
        'intent': 'PLAN_HOLIDAY',
        'status': status,
        'action': nlu['edit_action'],
        'patch': patch,
        'merged_fields': merged,
        'evidence': evidence,
        'issues': issues,
        'assumptions': assumptions,
        'next_prompt': next_prompt,
        'concierge_reply': concierge_reply,
        'nlu': {
            'model_version': nlu['model_version'],
            'intent_confidence': nlu['intent_confidence'],
            'detected_interests': detected_interests,
            'detected_pace': tastes['pace'],
        },
    }
