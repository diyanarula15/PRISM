"""Short replies ("5", "two", "6 and 9", "the 10th") only make sense next to the question Clara just asked.

`expand_reply` rewrites one into the full phrase the ordinary extractors already read, so every range check,
conflict rule and disclosed assumption still applies. Anything that is not clearly a bare reply returns None."""
from __future__ import annotations

from datetime import date, timedelta
import re

from app.nlp.numbers import SMALL, number

_LEAD = (
    r"(?:(?:um+|uh+|ok(?:ay)?|yes|yeah|so|well|just|only|about|around|maybe|probably|say|let'?s\s+(?:say|do)|make\s+it"
    r"|it(?:'s|\s+is|\s+will\s+be)|we(?:'re|\s+are)|there\s+(?:are|will\s+be)|they(?:'re|\s+are)|i\s+think|for|on|the)[\s,]+)*"
)
_TAIL = r'(?:\s*,?\s*(?:please|only|max(?:imum)?|total|in\s+total|thanks?))*\s*[.!]*'
_COUNT_RE = {
    'nights': re.compile(_LEAD + r'(?P<n>' + SMALL + r')' + _TAIL),
    'adults': re.compile(_LEAD + r'(?P<n>' + SMALL + r')(?:\s+(?:people|persons|travell?ers|pax|log))?(?:\s+of\s+us)?' + _TAIL),
}
_AGES_RE = re.compile(_LEAD + r'(?P<ages>' + SMALL + r'(?:\s*(?:,|and|&)\s*(?:and\s+)?' + SMALL + r')*)(?:\s*(?:years?(?:\s+old)?|yrs?))?' + _TAIL)
_AMOUNT_RE = re.compile(_LEAD + r'(?:₹|rs\.?|inr)?\s*(?P<n>\d+(?:,\d{2,3})*(?:\.\d+)?|' + SMALL + r')' + _TAIL)
_DAY_RE = re.compile(_LEAD + r'(?P<day>\d{1,2})(?:st|nd|rd|th)?' + _TAIL)
_NO_CHILDREN_RE = re.compile(r"(?:no|none|nope|nahi|zero|0|no\s+one|not\s+any|we\s+(?:don't|do\s+not)\s+have\s+any)[.!]*")
_ANY_DATE_RE = re.compile(
    _LEAD + r"(?:(?:i'm\s+|we're\s+)?flexible|any\s*time|anything|whenever|any(?:\s+day)?|not\s+sure(?:\s+yet)?|no\s+(?:idea|preference)"
    r"|(?:it\s+)?(?:doesn't|does\s+not)\s+matter|you\s+(?:choose|decide|pick)|kabhi\s+bhi)" + _TAIL
)
# A bare "3" or "3.5" in reply to the INR budget question is lakhs; above this it could be thousands, so ask again.
_MAX_BARE_LAKH = 20


def _day_in_window(day: int, window: tuple[date, date]) -> str | None:
    """The one bookable date with this day of the month, or None when there is none or more than one."""
    first, last = window
    hits = [d for d in (first + timedelta(days=i) for i in range((last - first).days + 1)) if d.day == day]
    return hits[0].isoformat() if len(hits) == 1 else None


def expand_reply(text: str, asked_field: str | None, *, window: tuple[date, date], child_count: int | None = None) -> str | None:
    """`text` is already normalized. Returns the full phrase for a bare reply to `asked_field`, else None."""
    reply = text.strip()
    if asked_field in _COUNT_RE:
        m = _COUNT_RE[asked_field].fullmatch(reply)
        return f"{m['n']} {asked_field}" if m else None
    if asked_field == 'child_ages':
        if _NO_CHILDREN_RE.fullmatch(reply):
            return 'no children'
        m = _AGES_RE.fullmatch(reply)
        return f"{child_count or ''} kids aged {m['ages']}".strip() if m else None
    if asked_field == 'budget':
        m = _AMOUNT_RE.fullmatch(reply)
        value = number(m['n']) if m else None
        if value is None or value <= 0:
            return None
        if value <= _MAX_BARE_LAKH:
            return f"budget {m['n']} lakh"
        return f"budget {m['n']}" if value >= 1000 else None
    if asked_field == 'start_date':
        if _ANY_DATE_RE.fullmatch(reply):
            return 'flexible dates'
        m = _DAY_RE.fullmatch(reply)
        return _day_in_window(int(m['day']), window) if m else None
    return None
