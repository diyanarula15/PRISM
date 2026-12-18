"""Calendar dates, arrival semantics, check-in/out ranges, and bounded relative-date interpretation."""
import calendar
import re
from datetime import date, timedelta
from app.nlp.normalize import resolve_self_corrections

MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
MONTHS['sept'] = 9
MONTH = '(?:' + '|'.join(sorted(MONTHS, key=len, reverse=True)) + ')'

DAY_MONTH = re.compile(r'\b(?P<day>\d{1,2})\s+(?:of\s+)?(?P<month>' + MONTH + r')(?:\s*,?\s*(?P<year>\d{4}))?\b')
MONTH_DAY = re.compile(r'\b(?P<month>' + MONTH + r')\s+(?:the\s+)?(?P<day>\d{1,2})(?:\s*,?\s*(?P<year>\d{4}))?\b')
ISO = re.compile(r'(?<!\d)(?P<year>\d{4})-(?P<month>\d{1,2})-(?P<day>\d{1,2})(?!\d)')
NUMERIC = re.compile(r'(?<!\d)(?P<day>\d{1,2})/(?P<month>\d{1,2})(?:/(?P<year>\d{2,4}))?(?!\d)')
# Dotted/dashed numeric dates require a 4-digit year so "4-6 nights" is never a date.
DOTTED = re.compile(r'(?<![\d-])(?P<day>\d{1,2})[.-](?P<month>\d{1,2})[.-](?P<year>\d{4})(?!\d)')
FUZZY = re.compile(
    r'\b(?:(?:early|mid|late|end of|beginning of|start of|middle of|(?:first|second|third|last) (?:week|half) of|sometime in|in|during)[ -]*'
    + MONTH + r'(?:\s+\d{4})?|diwali|deepavali|holi|dussehra|navratri|durga puja|christmas|new year|eid|onam|pongal|easter|summer (?:vacation|holidays?))\b'
)
RANGE = re.compile(
    r'\b(?:the\s+)?(?P<first>\d{1,2})\s*(?:to|through|until|-)\s*(?:the\s+)?(?P<last>\d{1,2})\s+(?:of\s+)?(?P<month>'
    + MONTH + r')(?:\s*,?\s*(?P<year>\d{4}))?\b'
)
MONTH_RANGE = re.compile(
    r'\b(?P<month>' + MONTH + r')\s+(?:the\s+)?(?P<first>\d{1,2})\s*(?:to|through|until|-)\s*(?:(?P<end_month>'
    + MONTH + r')\s+)?(?:the\s+)?(?P<last>\d{1,2})(?:\s*,?\s*(?P<year>\d{4}))?\b'
)
DAY_MONTH_RANGE = re.compile(
    r'\b(?:the\s+)?(?P<first>\d{1,2})\s+(?:of\s+)?(?P<month>' + MONTH + r')(?:\s*,?\s*(?P<first_year>\d{4}))?'
    r'\s*(?:to|through|until|-)\s*(?:the\s+)?(?P<last>\d{1,2})\s+(?:of\s+)?(?P<end_month>' + MONTH + r')(?:\s*,?\s*(?P<year>\d{4}))?\b'
)
EVENT_RE = re.compile(
    r'\b(fly out|flying out|depart(?:ing|ure)?|leav(?:e|ing)|start(?:ing)?|arriv(?:e|al|ing)|check[- ]?in|check[- ]?out'
    r'|heading to|going to|flying to|visit(?:ing)?|land(?:ing)?(?: in| at)?|reach(?:ing)?|touch(?:ing)? down)\b'
)
RETURN_PREFIX_RE = re.compile(r'\b(?:return(?:ing)?(?: on)?|check[- ]?out(?: on)?|until|through|to)\s*$')
HINGLISH_RANGE_PREFIX_RE = re.compile(r'\bse\s*$')
RELATIVE_RE = re.compile(
    r'\b(day after tomorrow|parso|parson|tomorrow|kal|today|aaj|next (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|this weekend|next weekend|next week|next month|next '
    + MONTH + r')\b'
)
WEEKDAYS = [d.lower() for d in calendar.day_name]
FLEXIBLE_DATES_RE = re.compile(
    r"\b(?:"
    r"flexible(?:\s+(?:with|on|about)(?:\s+(?:the|my|our))?)?\s+dates?"
    r"|(?:i(?:'m|\s+am)|we(?:'re|\s+are))\s+flexible(?:\s+(?:with|on|about)\s+(?:the\s+|my\s+|our\s+)?(?:dates?|when|timing))?"
    r"|dates?\s+(?:are|is)\s+flexible"
    r"|dates?\s+(?:don't|do\s+not|doesn't)\s+matter"
    r"|don't\s+(?:really\s+)?(?:have|mind)(?:\s+(?:any|a))?(?:\s+(?:fixed|specific|particular))?\s+dates?(?:\s+preferences?)?"
    r"|no\s+(?:fixed|specific|particular)?\s*dates?(?:\s+preferences?)?"
    r"|open\s+to\s+(?:any|different|flexible)\s+dates?"
    r"|any\s+dates?(?:\s+(?:works?|is\s+fine|are\s+fine|preferences?))?"
    r"|(?:not\s+sure|haven't\s+decided|undecided)(?:\s+(?:on|about))?\s+(?:the\s+|a\s+)?dates?"
    r"|whenever\s+(?:is\s+)?(?:cheapest|best|works)"
    r"|(?:cheapest|best|lowest)\s+(?:dates?|date\s+prices?)"
    r"|(?:show|open|see|check|explore|compare)(?:\s+me)?(?:\s+(?:the|all(?:\s+the)?))?\s+(?:flexible\s+)?(?:date\s+prices?|price\s+(?:calendar|landscape|heatmap)|heatmap|dates)"
    r"|date\s+(?:prices?|heatmap|calendar)|price\s+(?:landscape|heatmap)|flexible\s+dates?"
    r")\b"
)


def extract(ctx):
    window = ctx.catalog.catalog.destinations['rules']['data_window']
    years = set(range(date.fromisoformat(window['first_night']).year, date.fromisoformat(window['last_departure']).year + 1))
    consumed, found_dates = [], []

    def year(value):
        if value:
            y_int = int(value)
            if len(value) == 2:
                y_int += 2000
                ctx.assume('start_date', f'Interpreted two-digit year "{value}" as {y_int}.')
            return y_int
        if len(years) == 1:
            result = next(iter(years))
            ctx.assume('start_date', f'The omitted year is {result}, the only year in the active travel catalog.')
            return result
        ctx.issue('start_date', 'MISSING_YEAR', 'Which year does the holiday start?')
        return None

    def make(y, m, d):
        if y is None:
            return None
        try:
            return date(y, m, d)
        except ValueError:
            ctx.issue('start_date', 'INVALID_DATE', 'That calendar date does not exist. Enter a valid destination arrival date.', 'error')
            return None

    def departure_context(start):
        prefix = ctx.text[max(0, start - 70):start]
        # The most recent event word determines whether a date is departure or arrival.
        events = list(EVENT_RE.finditer(prefix))
        return bool(events and events[-1][1].startswith(('fly out', 'flying out', 'depart', 'leav')))

    for pattern in (DAY_MONTH_RANGE, RANGE, MONTH_RANGE):
        for m in pattern.finditer(ctx.text):
            if any(m.start() < b and m.end() > a for a, b in consumed):
                continue
            consumed.append(m.span())
            y_end = year(m['year'])
            y_first = year(m['first_year']) if pattern is DAY_MONTH_RANGE and m['first_year'] else y_end
            month = MONTHS[m['month']]
            end_month = MONTHS[m['end_month']] if pattern in (MONTH_RANGE, DAY_MONTH_RANGE) and m['end_month'] else month
            first, last = make(y_first, month, int(m['first'])), make(y_end, end_month, int(m['last']))
            if departure_context(m.start()):
                ctx.issue('start_date', 'ARRIVAL_DATE_NEEDED', 'This range starts with a departure from India. What date does the holiday arrive in the destination?')
                continue
            if first and last:
                ctx.add('start_date', first.isoformat(), m.span(), 'NORMALIZED')
                if last <= first:
                    ctx.issue('nights', 'INVALID_DATE_RANGE', 'The return date must be after destination arrival.', 'error')
                else:
                    ctx.add('nights', (last - first).days, m.span(), 'INFERRED')
                    ctx.assume('nights', 'The date range is interpreted as destination arrival through return; nights equal the difference between the dates.')

    for pattern in (ISO, NUMERIC, DOTTED, DAY_MONTH, MONTH_DAY):
        for m in pattern.finditer(ctx.text):
            if any(m.start() < b and m.end() > a for a, b in consumed):
                continue
            consumed.append(m.span())
            month_text = m['month']
            month = int(month_text) if month_text.isdigit() else MONTHS[month_text]
            result = make(year(m['year']), month, int(m['day']))
            if pattern in (NUMERIC, DOTTED):
                ctx.assume('start_date', 'Numeric dates use the Indian DD/MM/YYYY convention; review the displayed full date.')
            if not result:
                continue
            if departure_context(m.start()):
                ctx.metadata.setdefault('departure_dates', []).append(result.isoformat())
                continue
            found_dates.append((m, result))

    # Explicit arrival -> return/check-out dates also define nights, across different months if provided.
    # Resolve spoken self-corrections among arrival dates ("10 April, sorry, 12 April") before emitting claims.
    arrivals: list[tuple[re.Match[str], date]] = []
    returns: list[tuple[re.Match[str], date]] = []
    for m, result in sorted(found_dates, key=lambda item: item[0].start()):
        prefix = ctx.text[max(0, m.start() - 28):m.start()]
        returning = bool(RETURN_PREFIX_RE.search(prefix)) or (bool(arrivals) and bool(HINGLISH_RANGE_PREFIX_RE.search(prefix)))
        if returning:
            returns.append((m, result))
        else:
            arrivals.append((m, result))
    if len(arrivals) > 1:
        arrivals, scratched_d = resolve_self_corrections(ctx.text, arrivals, lambda item: item[0].span(), conversational=(ctx.mode == 'live_fill'))
        if scratched_d and len(arrivals) == 1:
            ctx.assume('start_date', f'Used {arrivals[0][1].isoformat()} after your self-correction.')
    previous = None
    for m, result in arrivals:
        ctx.add('start_date', result.isoformat(), m.span(), 'NORMALIZED')
        previous = result
    for m, result in returns:
        if previous:
            nights = (result - previous).days
            if nights > 0:
                ctx.add('nights', nights, m.span(), 'INFERRED')
            else:
                ctx.issue('nights', 'INVALID_DATE_RANGE', 'The return date must follow arrival.', 'error')
        else:
            ctx.metadata['return_date'] = result.isoformat()

    if ctx.metadata.get('departure_dates') and not ctx.claims['start_date']:
        ctx.issue('start_date', 'ARRIVAL_DATE_NEEDED', 'You specified a flight departure date. Please give the destination-local arrival date; a flight has not been chosen yet.')

    for m in RELATIVE_RE.finditer(ctx.text):
        if any(m.start() < b and m.end() > a for a, b in consumed):
            continue
        ref = ctx.reference_date
        if ref is None:
            ctx.issue('start_date', 'REFERENCE_DATE_NEEDED', 'Relative dates need your current local date. Enter an exact destination arrival date.')
            continue
        phrase = m[0]
        if phrase in ('today', 'aaj'):
            days_ahead = 0
        elif phrase in ('tomorrow', 'kal'):
            days_ahead = 1
        elif phrase in ('day after tomorrow', 'parso', 'parson'):
            days_ahead = 2
        elif phrase.startswith('next ') and phrase[5:] in WEEKDAYS:
            days_ahead = (WEEKDAYS.index(phrase[5:]) - ref.weekday()) % 7 or 7
        elif phrase == 'this weekend':
            days_ahead = (5 - ref.weekday()) % 7
        elif phrase == 'next weekend':
            days_ahead = ((5 - ref.weekday()) % 7) + 7
        else:
            ctx.issue('start_date', 'EXACT_DAY_NEEDED', f'Which exact destination arrival day do you mean by "{phrase}"?')
            continue
        if days_ahead > (date.max - ref).days:
            ctx.issue('start_date', 'INVALID_DATE', 'That relative date is outside the supported calendar. Enter an exact destination arrival date.', 'error')
            continue
        result = ref + timedelta(days=days_ahead)
        if departure_context(m.start()):
            ctx.issue('start_date', 'ARRIVAL_DATE_NEEDED', 'Give the destination arrival date rather than the flight departure day.')
            continue
        ctx.add('start_date', result.isoformat(), m.span(), 'INFERRED')
        ctx.assume('start_date', f'"{phrase}" is resolved using your local reference date {ref.isoformat()}.')

    if not ctx.claims['start_date'] and FLEXIBLE_DATES_RE.search(ctx.text):
        ctx.metadata['flexible_dates'] = True

    if not ctx.claims['start_date'] and not ctx.metadata.get('flexible_dates') and not any(i['field'] == 'start_date' for i in ctx.issues):
        for m in FUZZY.finditer(ctx.text):
            if any(m.start() < b and m.end() > a for a, b in consumed):
                continue
            ctx.issue('start_date', 'EXACT_DAY_NEEDED', f'Which exact destination arrival day do you mean by "{ctx.normalized.source(*m.span())}"?')
            break
