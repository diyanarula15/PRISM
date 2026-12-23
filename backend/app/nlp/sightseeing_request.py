"""Turn a spoken or typed sightseeing request into listing filters.

Parse only: the caller passes the choices the listing page already shows (destinations, categories,
guide languages, countries, date window), so this module reads no catalogue and calls no supplier.
Leftover words become the name search only when `known_words` recognises them: a stray "cheap" or "honeymoon"
would match no tour and empty the list. A filter is set only when the text states it; anything unrecognised is left for the name search.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Callable

from app.nlp.normalize import normalize
from app.nlp.prism_parser import _extract_prism_dates

DURATION_STEPS = (60, 120, 180, 240, 360)

# filter -> (phrases that ask for it, phrases that decline it)
_FLAGS = {
    'free_cancellation': (r'free cancell?ations?|cancel (?:for )?free|cancel (?:at no cost|without (?:a )?fee)|no cancell?ation fees?',
                          r'(?:no|without) free cancell?ation'),
    'refundable': (r'refundable|cancell?able', r'non[ -]?refundable'),
    'transfer': (r'transfers?|pick[ -]?ups?|hotel pick[ -]?up|drop[ -]?offs?|with (?:a )?(?:car|cab|ride)',
                 r'(?:no|without|excluding) (?:transfers?|pick[ -]?ups?)'),
    'guided': (r'guided|(?:with )?(?:a )?(?:tour )?guide',
               r'self[ -]?guided|(?:no|without) (?:a )?guide|unguided'),
    'meal': (r'meals?|dinner|lunch|breakfast|brunch|buffet|bbq|barbecue|food included',
             r'(?:no|without) (?:meals?|food|dinner|lunch)'),
}

_CATEGORY_HINTS = {
    'adventure': r'adventur\w*|thrill\w*|adrenaline',
    'cultural_tour': r'cultur\w*',
    'cultural': r'cultur\w*',
    'day_trip': r'day[ -]?trips?|excursions?',
    'evening_entertainment': r'evening|night ?life|live shows?',
    'theme_park': r'(?:theme|amusement) parks?',
    'family_activity': r'(?:famil(?:y|ies)|kids?|child(?:ren)?|toddlers?)(?:[ -]friendly)?',
    'food_experience': r'food(?:ie)?|culinary|street food|tastings?',
    'heritage': r'heritage|histor\w*',
    'museum_visit': r'museums?|galler(?:y|ies)',
    'nature_excursion': r'nature|wildlife|outdoors?',
    'natural': r'natur\w*|wildlife',
    'mixed': r'mixed',
    'shopping': r'shopping|malls?|souks?|markets?',
    'wellness': r'wellness|spa|relax\w*',
}

_CATEGORY_NAMES = {
    'adventure': 'adventures', 'cultural': 'cultural sites', 'natural': 'natural sites', 'mixed': 'mixed sites',
    'cultural_tour': 'cultural tours', 'day_trip': 'day trips', 'family_activity': 'family activities',
    'food_experience': 'food experiences', 'heritage': 'heritage sites', 'museum_visit': 'museums',
    'nature_excursion': 'nature trips', 'theme_park': 'theme parks', 'wellness': 'wellness experiences',
}

# Words that ask for something without naming a tour.
_FILLER = set(
    'a an and any are around at available be best book can could do find for from get give go good has have having i '
    'in is it like looking me my near need of on only options or please see show some something that the '
    'there things to tour tours ticket tickets package packages attraction attractions sightseeing activity activities trip '
    'visit want we what which with would you day days hour hours hr hrs minute minutes under up within than '
    'less max maximum language speaking guide included include includes including offers offering comes option experience experiences '
    'hello hi hey thanks thank sites site places place unesco now also then just switch change all local '
    'about anything as asap been but by did does doing done else everything explore first fun going great help how if '
    'instead into interesting know let lets list ll look love main may maybe more most much must new next nice no not '
    'nothing off ok okay one ones other our out over pick plan plans planning possible really recommend recommended recommendation '
    'recommendations right see seeing should sir so spend stuff such suggest suggestion suggestions sure take tell them these '
    'they thing think this those time travel traveling travelling try us use very wanna was well when where while who will wish '
    'yes your am im ive id re ve during after before without holiday holidays vacation honeymoon trips journey itinerary '
    'price prices priced cost costs rupee rupees rs inr person each per adult people nights week weeks hotel hotels resort stay room rooms flight flights airport land landing arrive arriving dont cant isnt whats thats lets theres weve havent '
    'mother father mom mum dad parents grandparents wife husband partner girlfriend boyfriend friend friends couple group much far '
    'filter filters search result results popular famous top rated highest highly must-see must-do kya hai mein main ka ki ke ko dikhao '
    'chahiye karo koi kuch accha acha achha'.split()
)

_AMOUNT = re.compile(
    r"(?P<under>under|below|less than|within|up ?to|upto|max(?:imum)?(?: of)?|at most|no more than|budget(?: of)?|not over)?\s*"
    r"(?P<sign>₹|rs\.?|inr)?\s*(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>k\b|thousand|hazar|lakhs?)?\s*(?P<word>rupees?|rs\b|inr)?")
_CHEAP = (r"(?:the )?cheap(?:er|est|ly)?|(?:less|least) (?:expensive|costly)|low(?:er|est)?(?: |-)?(?:prices?|priced|costs?)(?: first)?|inexpensive"
          r"|affordable|economical|budget[- ]friendly|(?:on |within )?(?:a |my |the )?(?:tight |low )?budget|sasta|saste"
          r"|free (?=(?:things|activities|tours?|attractions?|entry|places)\b)")
_BEST = r"(?:top|best|highest|highly)[ -]?rated|best[ -]?reviewed|most popular"
# "Remove the guide filter" clears one choice. "Without a guide" is a preference and stays with the flags below.
_CLEARED = {
    'date': r'dates?|day', 'category': r'categor(?:y|ies)|types?|kinds?', 'max_duration_minutes': r'durations?|time(?: limit)?|length',
    'language': r'languages?', 'max_price_inr': r'prices?(?: limit)?|budget|price range', 'q': r'search(?: words?)?|names?',
    'guided': r'guides?|guided', 'transfer': r'transfers?|pick[ -]?ups?', 'meal': r'meals?|dinner|lunch|breakfast|food',
    'free_cancellation': r'free cancell?ation|cancell?ation',
}


def _day(iso: str) -> str:
    return f'{date.fromisoformat(iso):%-d %B %Y}'


def _amount(text: str) -> tuple[str, int | None]:
    """A price limit: "under 5000", "₹3k", "2,000 rupees". A bare number is never a price."""
    for hit in _AMOUNT.finditer(text):
        if not (hit['under'] or hit['sign'] or hit['word']):
            continue
        value = float(hit['number'].replace(',', '')) * {'k': 1000, 't': 1000, 'h': 1000, 'l': 100000}.get((hit['unit'] or ' ')[0], 1)
        if value >= 100:
            return text[:hit.start()] + ' ' + text[hit.end():], int(value)
    return text, None


# Party size ("for 2", "two of us", "2 adults"); a bare "for N" only when it ends a clause.
_NUMBER = r'(?:20|1\d|\d|one|two|three|four|five|six|seven|eight|nine|ten)'
_PARTY = re.compile(
    rf'\b(?:for\s+(?:the\s+)?)?(?:{_NUMBER}|a\s+couple)\s+(?:people|persons|adults|travell?ers|guests|pax|of\s+us)\b'
    rf'|\bfor\s+(?:the\s+)?(?:{_NUMBER}|a\s+couple)\b(?=\s*(?:,|$)|\s+(?:on|in|at|with|and|from|near)\b)'
)

# “Show all museums in Paris” is a search. Only a standalone clearing instruction resets the form.
_RESET = re.compile(
    r'(?:please )?(?:start over|(?:clear|reset|remove)(?: (?:all|everything|it all))?(?: filters?)?'
    r'|show (?:me )?(?:all|everything)(?: tours| attractions| activities)?)(?: please)?'
)


def _mask(text: str, pattern: str) -> tuple[str, bool]:
    hit = re.search(rf'\b(?:{pattern})\b', text)
    if not hit:
        return text, False
    return re.sub(rf'\b(?:{pattern})\b', ' ', text), True


def _duration(text: str) -> tuple[str, int | None]:
    hit = re.search(r'\b(\d+(?:\.\d+)?|an?|half an?|one|two|three|four|five|six)[ -]?(hours?|hrs?|h|minutes?|mins?)\b', text)
    words = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'half a': 0.5, 'half an': 0.5}
    minutes = None
    if hit:
        amount = words.get(hit.group(1)) or float(hit.group(1)) if hit.group(1) not in words else words[hit.group(1)]
        minutes = amount * (60 if hit.group(2).startswith('h') else 1)
        text = text.replace(hit.group(0), ' ')
    else:
        for pattern, value in ((r'half[ -]?day', 240), (r'quick|short', 120)):
            text, found = _mask(text, pattern)
            if found:
                minutes = value
                break
    if minutes is None:
        return text, None
    return text, next((step for step in DURATION_STEPS if step >= minutes), None)


def _named(text: str, names: list[str]) -> tuple[str, str | None]:
    """Longest listed name that appears as whole words."""
    for name in sorted(names, key=len, reverse=True):
        lowered = normalize(name).text
        if lowered:
            masked, count = re.subn(rf'(?<!\w){re.escape(lowered)}(?!\w)', ' ', text)
            if count:
                return masked, name
    return text, None


def parse_sightseeing_request(
    text: str,
    *,
    reference_date: date | None = None,
    destination: str | None = None,
    destinations: list[str] | None = None,
    categories: list[str] | None = None,
    languages: list[str] | None = None,
    countries: list[str] | None = None,
    date_range: dict[str, str] | None = None,
    snapshot_dates: list[str] | None = None,
    known_words: Callable[[str | None, list[str]], dict[str, str]] | None = None,
) -> dict[str, Any]:
    """`known_words(destination, words)` maps the words that name a tour there to their search form. Without it every leftover word is searched."""
    rest = normalize(text).text.strip(' .?!,')
    rest = re.sub(r'^(?:(?:hi|hello|hey|ok|okay)[\s,.!]+)?clara\b[\s,.:!?]*', '', rest)
    rest = re.sub(
        r'^(?:can|could|would)\s+you\b[\s,.:!?]*(?:please\b[\s,.:!?]*)?(?=(?:show|clear|reset|remove|start over)\b)',
        '', rest,
    )
    patch: dict[str, Any] = {}
    issues: list[dict[str, Any]] = []
    said: list[str] = []

    rest_of_request = rest
    replace_filters = bool(re.match(r'(?:please )?show (?:me )?all\b', rest))
    if _RESET.fullmatch(rest):
        return {'status': 'RESET', 'destination': None, 'filters': {}, 'reset': True, 'applied': [], 'issues': [],
                'concierge_reply': 'All filters cleared. What would you like to see?'}

    choices = list(destinations or [])
    heritage = next((name for name in choices if name.lower() == 'world heritage'), None)
    cleared = []
    for key, names in _CLEARED.items():
        rest, found = _mask(rest, rf"(?:clear|remove|reset|drop|forget|ignore|cancel)(?: the| my| that)? (?:{names})(?: filters?| limit)?"
                            + (rf"|any (?:{names})(?: is fine| works)?" if key in ('date', 'category', 'max_duration_minutes', 'language', 'max_price_inr') else ''))
        if found:
            patch[key] = None
            cleared.append(key)
    rest, place = _named(rest, [name for name in choices if name != heritage])
    if not place and heritage and re.search(r'\b(?:world heritage|unesco)\b', rest):
        place = heritage
        rest = re.sub(r'\b(?:world heritage|unesco)\b', ' ', rest)
    # Infer only distinctive landmarks. An explicit city always wins.
    if not place and snapshot_dates:
        landmarks = {
            'Dubai': r'burj khalifa|dubai frame',
            'Paris': r'louvre|eiffel tower|versailles|montmartre',
            'Orlando': r'kennedy space cent(?:er|re)|disney world|icon park',
        }
        candidates = [city for city, pattern in landmarks.items()
                      if city in choices and re.search(rf'\b(?:{pattern})\b', rest)]
        if len(candidates) == 1:
            place = candidates[0]
    chosen = place if place and place != destination else None

    rest, country = _named(rest, list(countries or []))
    if country:
        patch['country'] = country
        said.append(f'in {country}')

    if snapshot_dates:
        supplier = re.search(r'\bsupplier[ -]?([ab])\b', rest)
        if supplier:
            rest = rest[:supplier.start()] + ' ' + rest[supplier.end():]
            patch['supplier'] = 'Supplier' + supplier[1].upper()
            said.append('Supplier ' + supplier[1].upper())

    window = None
    if snapshot_dates:
        window = {'min_date': min(snapshot_dates), 'max_date': max(snapshot_dates)}
    elif isinstance(date_range, dict) and date_range.get('start') and date_range.get('end'):
        window = {'min_date': date_range['start'], 'max_date': date_range['end']}
    start_iso, _days, evidence, _assumptions, date_issues = _extract_prism_dates(rest, reference_date, window)
    if start_iso:
        if snapshot_dates and start_iso not in snapshot_dates:
            # Preserve the requested date so results cannot silently come from a different snapshot.
            patch['date'] = start_iso
            issues.append({'field': 'date', 'code': 'NO_SNAPSHOT', 'severity': 'warning',
                           'message': f"No supplier data for {start_iso}. Choose a recorded date to compare tours."})
        elif window and not window['min_date'] <= start_iso <= window['max_date']:
            issues.append({'field': 'date', 'code': 'OUTSIDE_DATE_WINDOW', 'severity': 'warning',
                           'message': f"Tours are listed from {_day(window['min_date'])} to {_day(window['max_date'])}, so I left the date open."})
        else:
            patch['date'] = start_iso
            said.append(f'on {_day(start_iso)}')
        if evidence:
            rest = rest.replace(evidence, ' ', 1)
    issues += [issue for issue in date_issues if issue.get('code') != 'OUTSIDE_DATE_WINDOW']

    rest, minutes = _duration(rest)
    if minutes:
        patch['max_duration_minutes'] = minutes
        said.append(f'up to {minutes // 60} hours' if minutes > 60 else 'up to 1 hour')

    rest = _PARTY.sub(' ', rest)
    rest, limit = _amount(rest)
    if limit:
        patch['max_price_inr'] = limit
        said.append(f'under ₹{limit:,}')
    rest = re.sub(r"\b(?:at |by |after |before )?\d{1,2}(?::\d\d)?\s?(?:am|pm)\b", ' ', rest)
    # "Can't walk much" must not search for walks.
    rest = re.sub(r"\b(?:can(?:no|')?t|cannot|unable to|hard to|difficult to|won'?t|doesn'?t|don'?t want to)\s+\w+(?:\s+(?:much|far|long))?", ' ', rest)
    rest, cheap = _mask(rest, _CHEAP)
    rest, best = _mask(rest, _BEST)
    if cheap or best:
        patch['sort'] = 'price' if cheap else None
        if cheap:
            said.append('lowest price first')
    rest = re.sub(rf'\b(?:{_NUMBER}|\d+|a|few|couple of)[ -]?(?:days?|nights?|weeks?)\b', ' ', rest)

    rest, language = _named(rest, list(languages or []))
    if language:
        patch['language'] = language
        said.append(f'{language.title()} guide')

    labels = {'free_cancellation': 'free cancellation', 'refundable': 'refundable', 'transfer': 'transfers included',
              'guided': 'guided', 'meal': 'meal included'}
    for flag, (wanted, declined) in _FLAGS.items():
        # Legacy demos expose one cancellation filter. A supplier's refund flag does not guarantee free cancellation.
        key = 'free_cancellation' if flag == 'refundable' and not snapshot_dates else flag
        rest, off = _mask(rest, declined)
        if off:
            patch[key] = None
            continue
        if key == 'meal' and (kind := re.search(r'\b(breakfast|lunch|dinner|brunch)\b', rest)):
            patch['meal_type'] = kind.group(1)
            labels[key] = f'{kind.group(1)} included'
        rest, on = _mask(rest, wanted)
        if on:
            patch[key] = True
            said.append(labels[key])

    picked = None
    declined_kind = False
    for category in categories or []:
        hint = _CATEGORY_HINTS.get(category) or re.escape(category.replace('_', ' ').casefold())
        rest, off = _mask(rest, rf"(?:skip|no|not(?: interested in| into| keen on)?|avoid|except(?: for)?|without|excluding|exclude|hate|tired of"
                              rf"|(?:do not|don'?t) (?:want|like))(?: any| the| more)? (?:{hint})")
        declined_kind = declined_kind or off
    for category in sorted(categories or [], key=len, reverse=True):
        label = category.replace('_', ' ').casefold()
        if label in _FILLER:
            continue
        hint = _CATEGORY_HINTS.get(category) or re.escape(label)
        rest, found = _mask(rest, hint)
        if found:
            patch['category'] = category
            picked = category
            break
    if declined_kind and not picked:
        patch['category'] = None
    # One category filter at a time: the other kinds' words are not name-search terms either.
    other_kinds = False
    if picked:
        for category in categories or []:
            label = category.replace('_', ' ').casefold()
            if category == picked or label in _FILLER:
                continue
            rest, blanked = _mask(rest, _CATEGORY_HINTS.get(category) or re.escape(label))
            other_kinds = other_kinds or blanked

    # Match the listing endpoint's 200-character limit, keeping accents and identifiers such as level 124.
    words = [word for word in re.findall(r"\w+(?:['-]\w+)*", rest) if word.replace("'", '') not in _FILLER]
    unknown = []
    if words and known_words:
        known = known_words(chosen or destination or place, words)
        words, unknown = [known[word] for word in words if word in known], [word for word in words if word not in known]
    if words:
        patch['q'] = ' '.join(words)[:200]

    where = chosen or destination or place
    # "Tours in Tokyo" names a city this catalogue does not cover.
    elsewhere = unknown and not words and re.search(rf"\b(?:in|to)\s+({'|'.join(map(re.escape, unknown))})$", rest.strip())
    miss = None
    if elsewhere and choices:
        miss = f"I don’t have tours in {elsewhere[1].title()} yet. I cover {', '.join(name for name in choices if name != heritage)}."
    elif unknown:
        miss = f"No tour{f' in {where}' if where else ''} mentions “{' '.join(unknown[:3])}”{', so I left that out' if words or patch else ''}."

    applied = sorted(key for key, value in patch.items() if value is not None)
    if chosen:
        applied.insert(0, 'destination')
    if not applied and not patch and not place:
        if miss:
            return {'status': 'NO_MATCH', 'destination': None, 'filters': {}, 'reset': False, 'applied': [], 'issues': issues,
                    'unknown': unknown, 'concierge_reply': miss}
        return {'status': 'UNSUPPORTED_INTENT', 'destination': None, 'filters': {}, 'reset': False, 'applied': [], 'issues': issues,
                'concierge_reply': issues[0]['message'] if issues else
                'Tell me a place, a kind of tour, a date, a price or what should be included, and I will find it.'}

    # Naming only the city starts afresh there. "What about Kyoto?" carries the last request over instead.
    carry = bool(chosen and not patch and re.match(r'(?:and |now |ok |so )*(?:what about|how about|same|and|also)\b', rest_of_request))
    replace_filters = replace_filters or bool(place and not patch and not carry)
    kinds = [f"“{patch['q']}”"] if patch.get('q') else []
    if picked:
        kinds.append(_CATEGORY_NAMES.get(picked, picked.replace('_', ' ')))
    what = ', '.join(kinds) or ('tours' if said else 'all tours')
    if issues and issues[0]['code'] == 'NO_SNAPSHOT':
        reply = issues[0]['message']
    elif snapshot_dates and patch.get('free_cancellation'):
        reply = 'I’ll check for free cancellation and show the closest options if I can’t confirm it.'
    else:
        reply = f"Showing {what}{f' in {where}' if where else ''}{': ' + ', '.join(said) if said else ''}."
        if carry:
            reply = f'The same search in {where}.'
        elif cleared and not said and not kinds:
            reply = 'Done, I’ve cleared that.'
        if issues:
            reply += ' ' + issues[0]['message']
    if miss:
        reply += ' ' + miss
    if other_kinds:
        reply += ' I can filter one kind of tour at a time.'
    return {'status': 'UPDATED', 'destination': chosen, 'replace_filters': replace_filters, 'carry_filters': carry, 'filters': patch, 'reset': False, 'applied': applied,
            'issues': issues, 'unknown': unknown, 'concierge_reply': reply}
