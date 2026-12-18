"""INR amounts, ceilings/targets and explicitly disclosed per-person normalization."""
import re
from app.lib.money import rupees
from app.nlp.normalize import resolve_self_corrections
from app.nlp.numbers import MONEY, number

PREFIX = re.compile(
    r'(?:\bbudget(?:\s+(?:is|of|hai|like|around|about|under|within|approximately|roughly|maximum|max|cap|limit)){0,3}'
    r'|\b(?:spend(?:ing)?(?:\s+up\s+to)?|willing\s+to\s+spend|cost(?:\s+under)?|price\s+limit|cap(?:\s+of)?|limit(?:\s+of)?|total(?:\s+spend)?)'
    r'|\b(?:under|within|below|up to|upto|maximum|max|not more than|around|about|approximately|roughly)(?:\s+(?:the\s+)?budget(?:\s+of)?)?|₹|\brs\.?|\binr)'
    r'\s*[,:=]?\s*(?:like\s+)?(?:₹|inr|rs\.?\s*)?\s*(?P<amount>' + MONEY + r')',
    re.I,
)
SUFFIX = re.compile(r'(?<!\w)(?P<amount>' + MONEY + r')\s*(?:rupees?\b|inr\b|rs\b|tak\b|ke\s+andar\b)|(?<!\w)(?P<scaled>' + MONEY + r')')
NEG_MONEY_RE = re.compile(r'(?:₹|budget(?: is| of)?|inr|rs\.?)\s*[-\u2212]\s*\d')
FOREIGN_CCY_RE = re.compile(r'\$|\b(?:usd|dollars?|eur|euros?|gbp|pounds?|aed|dirhams?)\b')
# A standalone scale match MUST carry a real numeric quantity, never bare 'm' in "I'm" / "a.m.", bare 'l'/'k'/'cr', or "a grand hotel".
HAS_QUANTIFIED_SCALE_RE = re.compile(
    r'(?:\d(?:[\d,.]*\d)?\s*(?:lakhs?|lacs?|l|crores?|cr|thousands?|k|grand|million|m)\b'
    r'|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen'
    r'|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|half(?:\s+a)?|quarter(?:\s+of\s+a)?|an?)\s+(?:lakhs?|lacs?|crores?|thousands?|million)\b'
    r'|\b(?:two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)\s+grand\b)'
)
EXCLUDED_BEFORE_RE = re.compile(r'\b(?:instead of|rather than|not)\s*₹?\s*$')
CEILING_PREFIX_RE = re.compile(r'\b(?:under|within|below|up to|upto|maximum|max|not more than|cap|limit)\b')
CEILING_SUFFIX_RE = re.compile(r'^\s*(?:tak|ke\s+andar)\b')
APPROX_PREFIX_RE = re.compile(r'\b(?:around|about|approximately|roughly)\b')
PER_PERSON_RE = re.compile(r'\s*(?:rupees?\s*)?(?:per (?:person|head|traveler|traveller)|each|pp)\b')
BARE_GROUPED_RE = re.compile(r'(?<!\d,)(?<![\d.])(\d{1,2}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+)(?![\d]|\.\d|,\d)')
BARE_UNGROUPED_RE = re.compile(r'(?<!\d,)(?<![\d./#-])([1-9]\d{4,6})(?![\d./-]|,\d)')
BARE_NON_MONEY_AFTER_RE = re.compile(r'^\s*(?:nights?|days?|adults?|kids?|children|people|years?|months?|pin|pincode|zip|flight|phone|mobile)\b')
BARE_NON_MONEY_BEFORE_RE = re.compile(r'(?:wl|res|bk|ref|id|pin|zip|flight|#|\+)\s*[-:]?\s*$')
BUDGET_RANGE_RE = re.compile(r'\b(?:budget|between)\b[^.;!?]{0,30}\d+(?:\.\d+)?\s*(?:to|or|-)\s*\d+(?:\.\d+)?\s*(?:lakh|lac|k|l)\b')


def extract(ctx):
    if NEG_MONEY_RE.search(ctx.text):
        ctx.issue('budget', 'POSITIVE_BUDGET_NEEDED', 'Enter a positive INR budget.', 'error')
        return
    if FOREIGN_CCY_RE.search(ctx.text):
        ctx.issue('budget', 'INR_BUDGET_NEEDED', 'The budget must be in INR. Enter a rupee amount; no exchange-rate conversion is performed.', 'error')
        return
    found, covered = [], []
    for pattern in (PREFIX, SUFFIX):
        for m in pattern.finditer(ctx.text):
            if any(m.start() < b and m.end() > a for a, b in covered):
                continue
            covered.append(m.span())
            raw = m.groupdict().get('amount') or m.groupdict().get('scaled')
            if m.groupdict().get('scaled') and not HAS_QUANTIFIED_SCALE_RE.search(raw):
                continue
            value = number(raw)
            if value is None or value != value.to_integral_value():
                ctx.issue('budget', 'INVALID_INR_AMOUNT', 'Enter a whole INR amount, using valid comma grouping.', 'error')
                continue
            if abs(value) > 9007199254740991:
                ctx.issue('budget', 'BUDGET_TOO_LARGE', 'That INR amount is too large to represent exactly in the search form.', 'error')
                continue
            before = ctx.text[max(0, m.start() - 28):m.start()]
            # "not more than" is a ceiling, while "not 2 lakh" is an excluded amount.
            if EXCLUDED_BEFORE_RE.search(before):
                continue
            prefix = (before + m[0].split(raw)[0]).strip()
            suffix = ctx.text[m.end():m.end() + 35]
            ceiling = bool(CEILING_PREFIX_RE.search(prefix) or CEILING_SUFFIX_RE.match(suffix))
            approximate = bool(APPROX_PREFIX_RE.search(prefix))
            per_person = bool(PER_PERSON_RE.match(suffix))
            found.append((m, int(value), 'ceiling' if ceiling else 'approximate' if approximate else 'target', per_person))

    if not found:
        # A lone grouped amount ("1,50,000") or bare 5-7 digit integer ("65000", "300000") from speech/typing.
        bare = BARE_GROUPED_RE.search(ctx.text)
        if bare and int(bare[1].replace(',', '')) >= 10000:
            ctx.add('budget', int(bare[1].replace(',', '')), bare.span(1), 'INFERRED')
            ctx.assume('budget', 'A bare grouped number was read as the total INR budget; confirm it.')
            ctx.metadata['budget_semantics'] = 'target'
        else:
            for ub in BARE_UNGROUPED_RE.finditer(ctx.text):
                before = ctx.text[max(0, ub.start() - 16):ub.start()]
                after = ctx.text[ub.end():ub.end() + 20]
                if EXCLUDED_BEFORE_RE.search(before) or BARE_NON_MONEY_BEFORE_RE.search(before) or BARE_NON_MONEY_AFTER_RE.match(after):
                    continue
                val = int(ub[1])
                if 10000 <= val <= 9999999:
                    ctx.add('budget', val, ub.span(1), 'INFERRED')
                    ctx.assume('budget', 'A bare number was read as the total INR budget; confirm it.')
                    ctx.metadata['budget_semantics'] = 'target'
                    break

    if len(found) > 1:
        found, scratched = resolve_self_corrections(ctx.text, found, lambda item: item[0].span(), conversational=(ctx.mode == 'live_fill'))
        if scratched and len(found) == 1:
            ctx.assume('budget', f'Used {rupees(found[0][1])} after your self-correction.')

    ceilings = [item for item in found if item[2] == 'ceiling']
    selected = ceilings or found
    if ceilings and len(found) > len(ceilings):
        ctx.metadata['budget_targets'] = [v for _, v, kind, _ in found if kind != 'ceiling']
        ctx.assume('budget', 'The explicitly stated maximum is used as the form budget; the other amount remains a target.')
        if any(target > ceiling for _, target, kind, _ in found if kind != 'ceiling' for _, ceiling, _, _ in ceilings):
            ctx.issue('budget', 'TARGET_ABOVE_MAXIMUM', 'Your budget target is above the stated maximum. Which amount should be used?')

    for match, amount, kind, per_person in selected:
        if per_person:
            adults = {c['value'] for c in ctx.claims['adults']}
            children = ctx.claims['child_ages']
            blocked = any(i['field'] in ('adults', 'child_ages') and i['severity'] != 'warning' for i in ctx.issues)
            if len(adults) != 1 or not children or blocked:
                ctx.issue('budget', 'PER_PERSON_TOTAL_NEEDED', 'This is a per-person budget. Confirm the full adult/child party before proposing a group total.')
                continue
            party = next(iter(adults)) + len(children[0]['value'])
            unit = amount
            amount *= party
            ctx.assume('budget', f'Proposed group budget: INR {unit} per person × {party} travelers = INR {amount}.')
        ctx.add('budget', amount, match.span(), 'NORMALIZED')
        ctx.metadata['budget_semantics'] = kind
        if kind == 'approximate':
            ctx.assume('budget', 'This amount is approximate, not a guaranteed hard ceiling. Confirm it before applying it to the form.')

    if BUDGET_RANGE_RE.search(ctx.text):
        ctx.issue('budget', 'BUDGET_RANGE', 'You gave a budget range. What exact maximum INR amount should the form use?')
