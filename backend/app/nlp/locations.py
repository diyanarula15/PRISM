"""Country/city/airport lexicon derived from the active catalog with catalog-keyed caching,
Hinglish postposition cues, landmark aliases, and gated fuzzy typo recovery."""
from __future__ import annotations

from functools import lru_cache
import re

from app.nlp.normalize import resolve_self_corrections
from app.nlp.phonetics import damerau_levenshtein

ALIASES = {
    'bangalore': 'Bengaluru', 'banglore': 'Bengaluru', 'bombay': 'Mumbai',
    'new delhi': 'Delhi', 'madras': 'Chennai',
    'uae': 'United Arab Emirates', 'u.a.e.': 'United Arab Emirates',
    'emirates': 'United Arab Emirates', 'viet nam': 'Vietnam',
    'saigon': 'Ho Chi Minh City', 'hcmc': 'Ho Chi Minh City',
    'kl': 'Kuala Lumpur', 'japanese': 'Japan',
    # Iconic destination districts/regions (strictly gated by active catalog entries)
    'ubud': 'Bali', 'seminyak': 'Bali', 'kuta': 'Bali', 'canggu': 'Bali', 'nusa dua': 'Bali',
    'shinjuku': 'Tokyo', 'shibuya': 'Tokyo', 'asakusa': 'Tokyo', 'akihabara': 'Tokyo', 'ginza': 'Tokyo',
    'krabi': 'Phuket', 'pattaya': 'Bangkok',
    'sentosa': 'Singapore', 'marina bay': 'Singapore',
    'hoi an': 'Da Nang', 'ha long': 'Hanoi', 'halong': 'Hanoi',
    'burj khalifa': 'Dubai', 'palm jumeirah': 'Dubai', 'marina dubai': 'Dubai',
    'genting': 'Kuala Lumpur', 'batu caves': 'Kuala Lumpur',
}

ORIGIN = (
    r'\b(?:(?:from|leaving(?: from)?|departing(?: from)?|starting from|flying (?:out of|from)|fly (?:out of|from)'
    r'|boarding(?: from)?|taking off from|origin(?: is|:)?|home city(?: is|:)?|departure(?: city| airport)?(?: is|:)?'
    r'|out of|(?:live|living|based)(?: out of| in| at)|we(?: are|\'re) in)\s+'
    r'|ex(?!-?(?:wife|husband|partner|boss|colleague))[- ])(?:an?\s+)?'
)
DEST = (
    r'\b(?:to|visit(?:ing)?|going to|heading to|flying to|destination(?: is|:)?|holiday in|trip (?:in|to)|'
    r'vacation (?:in|to)|travel(?:ing)? (?:to|in)|explore|exploring|looking for)\s+'
)
# Unknown-place cues exclude bare 'to' (which is English's infinitive marker: "want to have a trip", "trying to keep").
DEST_UNKNOWN_FIND_RE = re.compile(
    r'\b(?:destination(?: is|:)?|visit(?:ing)?|heading to|flying to|fly to|travel(?:ing)? to|'
    r'holiday (?:in|to)|trip (?:in|to)|vacation (?:in|to)|going to)\s+'
)

ORIGIN_END_RE = re.compile(ORIGIN + r'$')
DEST_END_RE = re.compile(DEST + r'$')
ORIGIN_FIND_RE = re.compile(ORIGIN)
DEST_FIND_RE = re.compile(DEST)
NEGATED_LOC_RE = re.compile(
    r'\b(?:not(?:\s+(?:going to|visiting|heading to|flying to|traveling to|leaving(?: from)?|from))?|instead of|rather than)\s+$'
)
SELF_CORRECTION_AFTER_RE = re.compile(
    r'^\s*(?:[,;?.!-]+\s*|\s+)(?:sorry|oops|my\s+bad|wait\s+no|no\s+wait|no\s+actually|actually\s+no|sorry\s+no|i\s+mean|scratch\s+that|make\s+(?:that|it))\b'
)
TRANSIT_LOC_RE = re.compile(r'\b(?:via|transit(?:ing)?(?: through)?)\s+$')
SKIP_UNSERVED_PREFIX_RE = re.compile(ORIGIN + r'$|\b(?:not|instead of|rather than|via|transit(?:ing)?(?: through)?)\s+$')
HINGLISH_ORIGIN_SUFFIX_RE = re.compile(r'^\s+se\b')
UNKNOWN_TAIL_RE = re.compile(r'([a-z][a-z ]{0,45}?)(?=\s+(?:to|from|for|on|in|starting|with|budget|and|visiting|se|tak|ko|ke|jaana|ghoomne)\b|[,.;!?\d]|$)')
NON_PLACE_HEAD_RE = re.compile(
    r'^(?:april|apr|jan|feb|mar|may|jun|jul|aug|sep|oct|nov|dec|tomorrow|today|kal|parso|next|'
    r'have|take|do|make|keep|bring|relax|celebrate|escape|enjoy|save|try|help|fill|change|switch|check|look|work|pay|cost|'
    r'travel|go|going|come|leave|fly|flying|plan|planning|find|book|visit|stay|spend|get|see|explore|start|arrive|return|head|'
    r'want|like|need|prefer|be|eat|shop|drink|swim|hike|my|our|your|his|her|their|it|this|that|some|any|all|just|only|around|about|under|within|'
    r'a\s+(?:trip|holiday|vacation|getaway|nice|quick|short|long|budget|luxury|family|solo|couple|hotel|flight|package)|the\s+\d|\d)(?:\b|\s|$)'
)
SKIP_UNKNOWN_NAMES = frozenset({
    'a trip', 'a holiday', 'a vacation', 'my family', 'our family', 'my trip', 'a nice holiday',
    'a getaway', 'the beach', 'the airport', 'a hotel', 'a package', 'us', 'me', 'the', 'a', 'an',
})

UNSERVED = (
    'maldives', 'goa', 'kerala', 'kashmir', 'ladakh', 'manali', 'shimla', 'sri lanka', 'nepal', 'bhutan', 'mauritius', 'seychelles',
    'turkey', 'egypt', 'europe', 'switzerland', 'paris', 'london', 'france', 'italy', 'germany', 'spain', 'greece', 'usa', 'america',
    'australia', 'new zealand', 'canada', 'hong kong', 'china', 'south korea', 'korea', 'cambodia', 'philippines', 'qatar', 'oman',
)
UNSERVED_SET = frozenset(UNSERVED)
UNSERVED_RE = re.compile(r'(?<!\w)(?:' + '|'.join(UNSERVED) + r')(?!\w)')

# Common English words that must never fuzzy-match a location
_FUZZY_STOPWORDS = frozenset({
    'adult', 'adults', 'budget', 'night', 'nights', 'hotel', 'hotels', 'flight', 'flights',
    'family', 'couple', 'people', 'person', 'child', 'children', 'travel', 'traveler', 'holiday',
    'starting', 'arriving', 'leaving', 'return', 'returning', 'around', 'about', 'within', 'under',
    'april', 'march', 'august', 'friday', 'monday', 'sunday', 'weekend', 'tomorrow', 'through',
    'booking', 'cancel', 'refund', 'weather', 'forecast', 'please', 'should', 'would', 'could',
    'change', 'switch', 'update', 'remove', 'clear', 'reset', 'before', 'after', 'during',
    'indian', 'rupees', 'thousand', 'million', 'flexible', 'relaxed', 'balanced', 'active',
    'nature', 'culture', 'history', 'wellness', 'shopping', 'adventure', 'nightlife',
})
_WORD_SCAN_RE = re.compile(r'\b[a-z]{5,18}\b')


def _catalog_key(countries, departures):
    dep_key = tuple((d['city'], d['airport']) for d in departures)
    c_key = tuple(
        (c['code'], c['name'], tuple((ci['name'], tuple(ci.get('airports', ()))) for ci in c['cities']))
        for c in countries
    )
    return dep_key, c_key


@lru_cache(maxsize=16)
def _compiled_lexicon(key):
    dep_key, c_key = key
    lexicon: dict[str, list[tuple[str, str, bool]]] = {}
    dest_airports: dict[str, str] = {}

    def add(alias: str, kind: str, value: str, is_city: bool = False):
        lexicon.setdefault(alias.casefold(), []).append((kind, value, is_city))

    names: dict[str, tuple[str, str, bool]] = {}
    for city, airport in dep_key:
        add(city, 'departure', airport)
        add(airport, 'departure', airport)
        names[city] = ('departure', airport, False)

    for code, cname, cities in c_key:
        names[cname] = ('country', cname, False)
        add(cname, 'country', cname)
        for city_name, airports in cities:
            add(city_name, 'country', cname, True)
            names[city_name] = ('country', cname, True)
            for ap in airports:
                dest_airports[ap.upper()] = cname

    for alias, target in ALIASES.items():
        if target in names:
            add(alias, *names[target])

    pattern = re.compile(
        r'(?<!\w)(?:' + '|'.join(re.escape(k) for k in sorted(lexicon, key=len, reverse=True)) + r')(?!\w)'
    )
    code_patterns = tuple((cname, re.compile(r'\b' + re.escape(code.lower()) + r'\b')) for code, cname, _ in c_key)
    dest_ap_pattern = (
        re.compile(r'\b(?:' + '|'.join(re.escape(ap.lower()) for ap in sorted(dest_airports, key=len, reverse=True)) + r')\b')
        if dest_airports else None
    )
    fuzzy_targets = tuple(
        (k, lexicon[k][0])
        for k in lexicon
        if len(k) >= 5 and ' ' not in k and '.' not in k and len({(kind, val) for kind, val, _ in lexicon[k]}) == 1
    )
    return lexicon, pattern, code_patterns, dest_airports, dest_ap_pattern, fuzzy_targets


def extract(ctx):
    countries = ctx.catalog.catalog.destinations['countries']
    departures = ctx.catalog.catalog.destinations['departure_cities']
    lexicon, pattern, code_patterns, dest_airports, dest_ap_pattern, fuzzy_targets = _compiled_lexicon(
        _catalog_key(countries, departures)
    )

    used: list[tuple[int, int]] = []

    # 2-letter country codes gated by explicit destination cue ("to JP", "destination: AE")
    for cname, code_re in code_patterns:
        for m in code_re.finditer(ctx.text):
            if DEST_END_RE.search(ctx.text[max(0, m.start() - 40):m.start()]):
                ctx.add('country', cname, m.span(), 'NORMALIZED')
                used.append(m.span())

    # Destination 3-letter airport codes ("DXB", "SIN", "NRT") gated by uppercase in original text or explicit dest cue
    if dest_ap_pattern is not None:
        for m in dest_ap_pattern.finditer(ctx.text):
            if any(m.start() < b and m.end() > a for a, b in used):
                continue
            raw_tok = ctx.normalized.source(*m.span())
            prefix = ctx.text[max(0, m.start() - 40):m.start()]
            if NEGATED_LOC_RE.search(prefix) or TRANSIT_LOC_RE.search(prefix):
                continue
            if raw_tok.isupper() or DEST_END_RE.search(prefix):
                cname = dest_airports[m[0].upper()]
                if ORIGIN_END_RE.search(prefix):
                    ctx.issue('departure', 'UNSUPPORTED_DEPARTURE', f'{raw_tok} is not an available departure city.', 'error')
                else:
                    ctx.add('country', cname, m.span(), 'NORMALIZED')
                used.append(m.span())

    # Longest-phrase catalog lexicon matches
    for m in pattern.finditer(ctx.text):
        if any(m.start() < b and m.end() > a for a, b in used):
            continue
        prefix = ctx.text[max(0, m.start() - 45):m.start()]
        suffix = ctx.text[m.end():m.end() + 28]
        if NEGATED_LOC_RE.search(prefix) or SELF_CORRECTION_AFTER_RE.match(suffix):
            used.append(m.span())
            continue
        if TRANSIT_LOC_RE.search(prefix):
            ctx.issue('country', 'TRANSIT_NOT_DESTINATION', f'{ctx.normalized.source(*m.span())} is a transit mention, not the holiday destination.', 'warning')
            continue
        matches = lexicon[m[0]]
        origin_role = bool(ORIGIN_END_RE.search(prefix) or HINGLISH_ORIGIN_SUFFIX_RE.match(suffix))
        kinds = {kind for kind, _, _ in matches}
        if origin_role and 'departure' not in kinds:
            ctx.issue('departure', 'UNSUPPORTED_DEPARTURE', f'{ctx.normalized.source(*m.span())} is not an available departure city.', 'error')
            used.append(m.span())
            continue
        for field, value, is_city in dict.fromkeys(matches):
            if field == 'departure':
                if DEST_END_RE.search(prefix) and not HINGLISH_ORIGIN_SUFFIX_RE.match(suffix):
                    ctx.issue('country', 'UNSUPPORTED_DESTINATION', f'{m[0]} is not a supported destination in this catalog.', 'error')
                else:
                    ctx.add(field, value, m.span(), 'NORMALIZED')
            else:
                ctx.add(field, value, m.span(), 'NORMALIZED' if is_city or m[0] != value.lower() else 'EXPLICIT')
                if is_city:
                    ctx.metadata.setdefault('preferred_cities', []).append(ctx.normalized.source(*m.span()))
            used.append(m.span())

    # Gated fuzzy fallback (Damerau-Levenshtein <= 1) for misspelled catalog places
    for m in _WORD_SCAN_RE.finditer(ctx.text):
        tok = m[0]
        if len(tok) < 6 or tok in _FUZZY_STOPWORDS or tok in lexicon or tok in UNSERVED_SET:
            continue
        if any(m.start() < b and m.end() > a for a, b in used):
            continue
        prefix = ctx.text[max(0, m.start() - 45):m.start()]
        if NEGATED_LOC_RE.search(prefix) or TRANSIT_LOC_RE.search(prefix):
            continue
        best = None
        for cand_key, target_info in fuzzy_targets:
            if abs(len(cand_key) - len(tok)) > 1 or cand_key[0] != tok[0]:
                continue
            d = damerau_levenshtein(tok, cand_key, max_dist=1)
            if d == 1:
                if best is not None:
                    best = None  # Ambiguous fuzzy hit: refuse to guess
                    break
                best = (cand_key, target_info)
        if best is not None:
            cand_key, (field, value, is_city) = best
            if field == 'departure' and DEST_END_RE.search(prefix):
                continue
            ctx.add(field, value, m.span(), 'NORMALIZED')
            ctx.assume(field, f'Interpreted "{ctx.normalized.source(*m.span())}" as {value}.')
            if is_city:
                ctx.metadata.setdefault('preferred_cities', []).append(ctx.normalized.source(*m.span()))
            used.append(m.span())

    # Explicit location cues with no recognized lexicon hit must not silently disappear.
    flagged: set[str] = set()
    for cue_re, field in ((ORIGIN_FIND_RE, 'departure'), (DEST_UNKNOWN_FIND_RE, 'country')):
        # Do not let a speculative heuristic destination cue override an already-matched catalog country.
        if field == 'country' and ctx.claims['country']:
            continue
        for match in cue_re.finditer(ctx.text):
            start = match.end()
            if any(a <= start < b or start == a for a, b in used):
                continue
            tail = ctx.text[start:]
            word = UNKNOWN_TAIL_RE.match(tail)
            if word and word[1].strip() not in SKIP_UNKNOWN_NAMES:
                name = word[1].strip()
                if not NON_PLACE_HEAD_RE.match(name):
                    alternatives = [d['city'] for d in departures] if field == 'departure' else [c['name'] for c in countries]
                    flagged.add(name)
                    ctx.issue(
                        field,
                        'UNSUPPORTED_LOCATION',
                        f'{name.title()} is not available as a {"departure" if field == "departure" else "destination"} in the current catalog.',
                        'error',
                        candidates=alternatives,
                    )

    for m in UNSERVED_RE.finditer(ctx.text):
        prefix = ctx.text[max(0, m.start() - 45):m.start()]
        if m[0] in lexicon or any(m[0] in name for name in flagged) or any(a <= m.start() < b for a, b in used):
            continue
        if SKIP_UNSERVED_PREFIX_RE.search(prefix):
            continue
        severity = 'warning' if ctx.claims['country'] else 'error'
        ctx.issue(
            'country',
            'UNSUPPORTED_LOCATION',
            f'{m[0].title()} is not available as a destination in the current catalog.',
            severity,
            **({} if severity == 'warning' else {'candidates': [c['name'] for c in countries]}),
        )

    for loc_field in ('departure', 'country'):
        if len(ctx.claims[loc_field]) > 1:
            kept, scratched = resolve_self_corrections(ctx.normalized.original, ctx.claims[loc_field], lambda c: tuple(c['span']), conversational=(ctx.mode == 'live_fill'))
            if scratched:
                ctx.claims[loc_field] = kept
                scratched_ids = {id(c) for c in scratched}
                ctx.entities = [e for e in ctx.entities if id(e) not in scratched_ids]
                if len(kept) == 1:
                    ctx.assume(loc_field, f'Used {kept[0]["value"]} after your self-correction.')

    if ctx.metadata.get('preferred_cities'):
        ctx.issue('country', 'CITY_PREFERENCE_ONLY', 'City mentions identify the destination country. They are preferences, not a locked route; the planner still chooses the cities.', 'warning')
