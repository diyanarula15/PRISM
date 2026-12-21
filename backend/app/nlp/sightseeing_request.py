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
    'free_cancellation': (r'free cancell?ation|refundable|cancell?able|cancel (?:for )?free',
                          r'non[ -]?refundable'),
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
    'a an and any are around at available be best book can could do find for from get give go good have i '
    'in is it like looking me my near need of on only options or please see show some something that the '
    'there things to tour tours ticket tickets attraction attractions sightseeing activity activities trip '
    'visit want we what which with would you day days hour hours hr hrs minute minutes under up within than '
    'less max maximum language speaking guide included include including option experience experiences '
    'hello hi hey thanks thank sites site places place world unesco now also then just switch change'.split()
)

_RESET = re.compile(r'\b(?:clear|reset|start over|remove) (?:all|everything|filters?|it all)\b|\bstart over\b|\bshow (?:me )?(?:all|everything)\b')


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
        if lowered and re.search(rf'(?<!\w){re.escape(lowered)}(?!\w)', text):
            return text.replace(lowered, ' '), name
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
) -> dict[str, Any]:
    rest = normalize(text).text.lower()
    patch: dict[str, Any] = {}
    issues: list[dict[str, Any]] = []
    said: list[str] = []

    if _RESET.search(rest):
        return {'status': 'RESET', 'destination': None, 'filters': {}, 'reset': True, 'applied': [], 'issues': [],
                'concierge_reply': 'All filters cleared. What would you like to see?'}

    choices = list(destinations or [])
    heritage = next((name for name in choices if name.lower() == 'world heritage'), None)
    rest, place = _named(rest, [name for name in choices if name != heritage])
    if not place and heritage and re.search(r'\b(?:world heritage|unesco)\b', rest):
        place = heritage
        rest = re.sub(r'\b(?:world heritage|unesco)\b', ' ', rest)
    chosen = place if place and place != destination else None

    rest, country = _named(rest, list(countries or []))
    if country:
        patch['country'] = country
        said.append(country)

    window = None
    if isinstance(date_range, dict) and date_range.get('start') and date_range.get('end'):
        window = {'min_date': date_range['start'], 'max_date': date_range['end']}
    start_iso, _days, evidence, _assumptions, date_issues = _extract_prism_dates(normalize(text).text, reference_date, window)
    if start_iso:
        if window and not window['min_date'] <= start_iso <= window['max_date']:
            issues.append({'field': 'date', 'code': 'OUTSIDE_DATE_WINDOW', 'severity': 'warning',
                           'message': f"Stored availability runs from {window['min_date']} to {window['max_date']}, so I left the date open."})
        else:
            patch['date'] = start_iso
            said.append(f'on {date.fromisoformat(start_iso):%-d %B %Y}')
        rest = rest.replace(normalize(str(evidence or '')).text.lower(), ' ') if evidence else rest
        rest = re.sub(r'\b(?:\d{1,2}(?:st|nd|rd|th)?|jan\w*|feb\w*|mar\w*|apr\w*|may|june?|july?|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*|20\d\d|today|tomorrow|next|this|weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b', ' ', rest)
    issues += [issue for issue in date_issues if issue.get('code') != 'OUTSIDE_DATE_WINDOW']

    rest, minutes = _duration(rest)
    if minutes:
        patch['max_duration_minutes'] = minutes
        said.append(f'up to {minutes // 60} hours' if minutes > 60 else 'up to 1 hour')

    rest, language = _named(rest, list(languages or []))
    if language:
        patch['language'] = language
        said.append(f'{language.title()} guide')

    labels = {'free_cancellation': 'free cancellation', 'transfer': 'transfers included', 'guided': 'guided', 'meal': 'meal included'}
    for key, (wanted, declined) in _FLAGS.items():
        rest, off = _mask(rest, declined)
        if off:
            patch[key] = None
            continue
        rest, on = _mask(rest, wanted)
        if on:
            patch[key] = True
            said.append(labels[key])

    for category in categories or []:
        hint = _CATEGORY_HINTS.get(category) or re.escape(category.replace('_', ' '))
        rest, found = _mask(rest, hint)
        if found:
            patch['category'] = category
            said.append(category.replace('_', ' '))
            break

    words = [word for word in re.findall(r"[a-z][a-z'\-]+", rest) if word not in _FILLER]
    if words:
        patch['q'] = ' '.join(words[:5])
        said.insert(0, f"“{patch['q']}”")

    applied = sorted(key for key, value in patch.items() if value is not None)
    if chosen:
        applied.insert(0, 'destination')
    if not applied and not any(value is None for value in patch.values()) and not place:
        return {'status': 'UNSUPPORTED_INTENT', 'destination': None, 'filters': {}, 'reset': False, 'applied': [], 'issues': issues,
                'concierge_reply': 'Tell me a place, a kind of tour, a date or what should be included, and I will filter the list.'}

    where = chosen or destination or place
    summary = ', '.join(said) if said else 'everything'
    reply = f"Showing {summary} in {where}." if where else f"Showing {summary}."
    if issues:
        reply += ' ' + issues[0]['message']
    return {'status': 'UPDATED', 'destination': chosen, 'filters': patch, 'reset': False, 'applied': applied,
            'issues': issues, 'concierge_reply': reply}
