"""Precompiled overnight stay & day-night cross-check extractor."""
import re
from app.nlp.normalize import PROSE_REFINEMENT_RE, SELF_CORRECTION_BETWEEN_RE, bare_correction_re, bare_corrections, resolve_self_corrections
from app.nlp.numbers import SMALL, integer

# Compact "5N/6D", "5N 6D" or "6D/5N" notation: the night count is explicit, the day count only cross-checks it.
NIGHT_DAY = re.compile(r'(?<!\w)(\d{1,2})\s*n\s*[/&+,-]?\s*(\d{1,2})\s*d(?!\w)')
DAY_NIGHT = re.compile(r'(?<!\w)(\d{1,2})\s*d\s*[/&+,-]?\s*(\d{1,2})\s*n(?!\w)')
BARE_NIGHTS = re.compile(r'(?<![\w.])(\d{1,2})n(?!\w)')
WEEKS = re.compile(
    r'(?<!next )(?<!this )(?<!last )(?<!first )(?<!second )(?<!third )(?<!every )'
    r'\b(?:(an?|one|two|three|\d+) )?(?:weeks?|fortnight)(?: long|-long)?\b'
)
WEEK_AS_DATE_RE = re.compile(r'\b(?:in|within|after|every|per|than)\s+$')
NIGHTS_RANGE_RE = re.compile(r'(?<![\w-])(' + SMALL + r')\s*(?:-|to|or)\s*(' + SMALL + r')[ -]+nights?\b')
NIGHTS_EXPLICIT_RE = re.compile(r'(?<!\w)(' + SMALL + r')[ -]+nights?\b')
DAYS_EXPLICIT_RE = re.compile(r'(?<!\w)(' + SMALL + r')[ -]+days?\b')
BARE_STAY_CORRECTION_RE = bare_correction_re(r'nights?|days?|adults?|friends?|people|persons|travelers|travellers|pax|of\s+us')


def spoken_days(text: str) -> tuple[int | None, int | None, tuple[int, int] | None]:
    """Trip length for planners that count days, after any self-correction: ``(days, nights, span)``.

    ``nights`` is set only when the traveler counted nights (N nights = N + 1 days).
    """
    items: list[tuple[int, int | None, tuple[int, int]]] = []
    for pattern, day_group in ((NIGHT_DAY, 2), (DAY_NIGHT, 1)):
        items.extend((int(m[day_group]), None, m.span()) for m in pattern.finditer(text))
    for pattern, in_nights in ((DAYS_EXPLICIT_RE, False), (NIGHTS_EXPLICIT_RE, True)):
        found = [(m[1], m.span()) for m in pattern.finditer(text)]
        found.extend(bare_corrections(text, [span for _, span in found], BARE_STAY_CORRECTION_RE))
        for raw, span in found:
            count = integer(raw)
            if count is not None:
                items.append((count + 1, count, span) if in_nights else (count, None, span))
    kept, _ = resolve_self_corrections(text, items, lambda item: item[2])
    if not kept:
        return None, None, None
    return next((item for item in kept if item[1] is None), kept[0])  # a day count beats a night count


def extract(ctx):
    for m in NIGHTS_RANGE_RE.finditer(ctx.text):
        ctx.issue('nights', 'NIGHTS_RANGE', 'You gave a range of nights. The form needs one exact number of nights.')

    compact_hits: list[tuple[re.Match[str], int, int]] = []
    for pattern, night_group in ((NIGHT_DAY, 1), (DAY_NIGHT, 2)):
        for m in pattern.finditer(ctx.text):
            compact_hits.append((m, int(m[night_group]), int(m[3 - night_group])))
    if len(compact_hits) > 1:
        compact_hits, _ = resolve_self_corrections(ctx.text, compact_hits, lambda item: item[0].span(), conversational=(ctx.mode == 'live_fill'))
    for m, nights, days_c in compact_hits:
        ctx.add('nights', nights, m.span())
        if days_c != nights + 1:
            ctx.issue('nights', 'DAY_NIGHT_CONFLICT', 'Your day count and overnight stays do not agree. Confirm the number of nights.')

    nights_items: list[tuple[str, tuple[int, int]]] = [
        (m[1], m.span()) for m in NIGHTS_EXPLICIT_RE.finditer(ctx.text)
    ]
    # Handle bare numeric self-corrections right after an explicit nights mention, e.g. "6 nights, wait make it 5".
    if nights_items:
        nights_items.extend(bare_corrections(ctx.text, [span for _, span in nights_items], BARE_STAY_CORRECTION_RE))
    if len(nights_items) > 1:
        nights_items, scratched_n = resolve_self_corrections(ctx.text, nights_items, lambda item: item[1], conversational=(ctx.mode == 'live_fill'))
        if scratched_n and len(nights_items) == 1:
            val_ok = integer(nights_items[0][0])
            if val_ok is not None:
                ctx.assume('nights', f'Used {val_ok} nights after your self-correction.')
    for raw_val, span in nights_items:
        value = integer(raw_val)
        if value is None:
            ctx.issue('nights', 'WHOLE_NIGHTS_NEEDED', 'Enter a whole number of nights.', 'error')
        else:
            ctx.add('nights', value, span, 'NORMALIZED' if not raw_val.isdigit() else 'EXPLICIT')

    if not ctx.claims['nights']:
        bare_matches = list(BARE_NIGHTS.finditer(ctx.text))
        if len(bare_matches) > 1:
            bare_matches, _ = resolve_self_corrections(ctx.text, bare_matches, lambda m: m.span(), conversational=(ctx.mode == 'live_fill'))
        for m in bare_matches:
            ctx.add('nights', int(m[1]), m.span(), 'NORMALIZED')

    if len(nights_items) > 1 and len({integer(raw_val) for raw_val, _ in nights_items}) == 1:
        # Equal repeats ("3 nights Tokyo and 3 nights Kyoto") would otherwise collapse into one count and drop a stay.
        ctx.issue('nights', 'MULTIPLE_NIGHT_COUNTS', 'You gave more than one night count. The form needs the total nights for the whole trip.')

    days = list(DAYS_EXPLICIT_RE.finditer(ctx.text))
    week = WEEKS.search(ctx.text)
    if (days or week) and not ctx.claims['nights']:
        if days:
            day_count = integer(days[0][1])
            rules = (
                ctx.catalog.catalog.destinations.get('rules', {})
                if ctx.catalog is not None else {}
            )
            min_n = int(rules.get('min_nights', 1))
            max_n = int(rules.get('max_nights', 30))
            if day_count is not None and day_count >= 2:
                candidates = [n for n in (day_count - 1, day_count) if min_n <= n <= max_n]
                msg = (
                    f'The form needs nights. For {day_count} days, do you mean {day_count - 1} or {day_count} nights? '
                    'Please specify nights.'
                )
                ctx.issue('nights', 'DAYS_NOT_NIGHTS', msg, candidates=candidates or None)
            else:
                ctx.issue('nights', 'DAYS_NOT_NIGHTS', 'The form needs the number of overnight stays (nights). How many nights will you stay?')
        elif week[1] is None or WEEK_AS_DATE_RE.search(ctx.text[:week.start()]):  # "in a week" or "the week" is not a length
            ctx.issue('nights', 'DAYS_NOT_NIGHTS', 'How many nights will you stay?')
        else:
            count = (1 if week[1] in ('a', 'an') else integer(week[1])) * (14 if 'fortnight' in week[0] else 7)
            ctx.add('nights', count, week.span(), 'NORMALIZED')
            ctx.assume('nights', f'Read "{week[0].strip()}" as {count} nights. Change it in the form if you need to.')
    elif days and ctx.claims['nights']:
        night_claims = ctx.claims['nights']
        nights = {c['value'] for c in night_claims}
        for m in days:
            count = integer(m[1])
            if count is None or count - 1 in nights:
                continue
            # Conversational speech frequently says "six days ... probably for six nights" or
            # "for 5 days, sorry, 6 nights". When an explicit night count appears later and refines
            # or matches a casual earlier day count, prefer the explicit nights with a gentle note.
            if len(nights) == 1:
                night_val = next(iter(nights))
                _, day_orig_end = ctx.normalized.span(*m.span())
                later_nights = [c for c in night_claims if c['span'][0] >= day_orig_end]
                if later_nights:
                    gap = ctx.normalized.original[day_orig_end:later_nights[0]['span'][0]]
                    if (
                        count == night_val
                        or len(gap) >= 12
                        or SELF_CORRECTION_BETWEEN_RE.search(gap)
                        or PROSE_REFINEMENT_RE.search(gap)
                    ):
                        ctx.assume(
                            'nights',
                            f'Used {night_val} nights as specified (over "{ctx.normalized.source(*m.span())}"). Confirm in the form.',
                        )
                        continue
            ctx.issue('nights', 'DAY_NIGHT_CONFLICT', 'Your day count and overnight stays do not agree. Confirm the number of nights.')
