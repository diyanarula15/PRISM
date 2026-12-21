"""Turn a spoken or typed sightseeing request into listing filters.

Parse only: the caller passes the choices the listing page already shows (destinations, categories,
guide languages, countries, date window), so this module reads no catalogue and calls no supplier.
A filter is set only when the text states it; anything unrecognised is left for the name search.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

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
    'family_activity': r'famil(?:y|ies)|kids?|children',
    'food_experience': r'food(?:ie)?|culinary|street food|tastings?',
    'heritage': r'heritage|histor\w*',
    'museum_visit': r'museums?|galler(?:y|ies)',
    'nature_excursion': r'nature|wildlife|outdoors?',
    'natural': r'natur\w*|wildlife',
    'mixed': r'mixed',
    'shopping': r'shopping|malls?|souks?|markets?',
    'wellness': r'wellness|spa|relax\w*',
}

_FILLER = set(
    'a an and any are around at available be best book can could do find for from get give go good has have having i '
    'in is it like looking me my near need of on only options or please see show some something that the '
    'there things to tour tours ticket tickets package packages attraction attractions sightseeing activity activities trip '
    'visit want we what which with would you day days hour hours hr hrs minute minutes under up within than '
    'less max maximum language speaking guide included include includes including offers offering comes option experience experiences '
    'hello hi hey thanks thank sites site places place unesco now also then just switch change all'.split()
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
) -> dict[str, Any]:
    rest = normalize(text).text.strip(' .?!,')
    rest = re.sub(r'^(?:(?:hi|hello|hey|ok|okay)[\s,.!]+)?clara\b[\s,.:!?]*', '', rest)
    rest = re.sub(
        r'^(?:can|could|would)\s+you\b[\s,.:!?]*(?:please\b[\s,.:!?]*)?(?=(?:show|clear|reset|remove|start over)\b)',
        '', rest,
    )
    patch: dict[str, Any] = {}
    issues: list[dict[str, Any]] = []
    said: list[str] = []

    replace_filters = bool(re.match(r'(?:please )?show (?:me )?all\b', rest))
    if _RESET.fullmatch(rest):
        return {'status': 'RESET', 'destination': None, 'filters': {}, 'reset': True, 'applied': [], 'issues': [],
                'concierge_reply': 'All filters cleared. What would you like to see?'}

    choices = list(destinations or [])
    heritage = next((name for name in choices if name.lower() == 'world heritage'), None)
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
        said.append(country)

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
                           'message': f"Stored availability runs from {window['min_date']} to {window['max_date']}, so I left the date open."})
        else:
            patch['date'] = start_iso
            said.append(f'on {date.fromisoformat(start_iso):%-d %B %Y}')
        if evidence:
            rest = rest.replace(evidence, ' ', 1)
    issues += [issue for issue in date_issues if issue.get('code') != 'OUTSIDE_DATE_WINDOW']

    rest, minutes = _duration(rest)
    if minutes:
        patch['max_duration_minutes'] = minutes
        said.append(f'up to {minutes // 60} hours' if minutes > 60 else 'up to 1 hour')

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

    for category in sorted(categories or [], key=len, reverse=True):
        label = category.replace('_', ' ').casefold()
        if label in _FILLER:
            continue
        hint = _CATEGORY_HINTS.get(category) or re.escape(label)
        rest, found = _mask(rest, hint)
        if found:
            patch['category'] = category
            said.append(category.replace('_', ' '))
            break

    # Match the listing endpoint's 200-character limit, keeping accents and identifiers such as level 124.
    words = [word for word in re.findall(r"\w+(?:['-]\w+)*", rest) if word not in _FILLER]
    if words:
        patch['q'] = ' '.join(words)[:200]
        said.insert(0, f"“{patch['q']}”")

    applied = sorted(key for key, value in patch.items() if value is not None)
    if chosen:
        applied.insert(0, 'destination')
    if not applied and not any(value is None for value in patch.values()) and not place:
        return {'status': 'UNSUPPORTED_INTENT', 'destination': None, 'filters': {}, 'reset': False, 'applied': [], 'issues': issues,
                'concierge_reply': 'Tell me a place, a kind of tour, a date or what should be included, and I will filter the list.'}

    where = chosen or destination or place
    summary = ', '.join(said) if said else 'everything'
    if issues and issues[0]['code'] == 'NO_SNAPSHOT':
        reply = issues[0]['message']
    elif snapshot_dates and patch.get('free_cancellation'):
        reply = 'I’ll check for free cancellation and show the closest options if I can’t confirm it.'
    else:
        reply = f"Showing {summary} in {where}." if where else f"Showing {summary}."
        if issues:
            reply += ' ' + issues[0]['message']
    return {'status': 'UPDATED', 'destination': chosen, 'replace_filters': replace_filters, 'filters': patch, 'reset': False, 'applied': applied,
            'issues': issues, 'concierge_reply': reply}
