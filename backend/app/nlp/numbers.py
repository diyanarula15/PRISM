"""Bounded English/Indian number vocabulary. Decimal is used for money, never float."""
import re
from decimal import Decimal, InvalidOperation

ONES = dict(zip('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(), range(20)))
TENS = dict(zip('twenty thirty forty fifty sixty seventy eighty ninety'.split(), range(20, 100, 10)))
SCALES = {'hundred': 100, 'thousand': 1000, 'thousands': 1000, 'k': 1000, 'grand': 1000,
          'lakh': 100000, 'lakhs': 100000, 'lac': 100000, 'lacs': 100000, 'l': 100000,
          'crore': 10000000, 'crores': 10000000, 'cr': 10000000, 'million': 1000000, 'm': 1000000}
SMALL = r'(?:\d+(?:\.\d+)?|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[ -]+(?:one|two|three|four|five|six|seven|eight|nine))?|(?:' + '|'.join(reversed(list(ONES))) + r')|an?)(?!\w)'
SMALL = r'(?:(?:one|two|three|four|five|six|seven|eight|nine|a)[ -]+hundred(?:[ -]+and)?(?:[ -]+(?:' + '|'.join([*TENS, *ONES]) + r')){0,2}(?!\w)|' + SMALL + r')'
_DIGITS = r'\d+(?:,\d{2,3})*(?:\.\d+)?'
_VALUE_WORDS = r'(?:' + '|'.join([*ONES, *TENS, *SCALES, 'half', 'quarter']) + r')\b'
_WORDS = r'(?:' + '|'.join([*ONES, *TENS, *SCALES, 'and', 'a', 'half', 'quarter']) + r')\b'
_SCALE_AHEAD = r'(?=[ ]*(?:' + '|'.join(SCALES) + r')\b)'
# An amount is words/digits joined by spaces, with guards:
# - a digit may not follow a bare digit ("2027 3 lakh") and may only follow a word when a scale comes next.
# - connectors ("and", "a") may only appear BEFORE another value word/digit, never dangling at the end.
# - bare dash between amounts ("3 lakh - 4 lakh") is a range, never a sum.
MONEY = (
    r'(?>' + _DIGITS + r'|' + _VALUE_WORDS + r'|\ba(?=[ ]+(?:' + '|'.join([*SCALES, 'half', 'quarter']) + r')\b))'
    + r'(?:(?:[ ]+(?:(?:and|a)[ ]+)*|(?<=\d)(?=[a-z])|-(?=[a-z]))' + _VALUE_WORDS
    + r'|(?<=[a-z])[ ]+(?:and[ ]+)?' + _DIGITS + _SCALE_AHEAD + r')*'
)

_COMMA_INTL_RE = re.compile(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?')
_COMMA_IND_RE = re.compile(r'\d{1,2}(?:,\d{2})*,\d{3}(?:\.\d+)?')
_WORD_TOK_RE = re.compile(r'\d+(?:\.\d+)?|[a-z]+')
_NUM_TOK_RE = re.compile(r'\d+(?:\.\d+)?')


def number(text):
    text = text.strip().lower().replace('-', ' ')
    if ',' in text:
        if not (_COMMA_INTL_RE.fullmatch(text) or _COMMA_IND_RE.fullmatch(text)):
            return None
        text = text.replace(',', '')
    try:
        return Decimal(text)
    except InvalidOperation:
        pass
    words = _WORD_TOK_RE.findall(text)
    if not words:
        return None
    current, total, last_scale = Decimal(0), Decimal(0), None
    i = 0
    n = len(words)
    while i < n:
        word = words[i]
        if word == 'and':
            i += 1
            continue
        if word in ('a', 'an'):
            # "half a lakh" / "quarter of a lakh": ignore article right after leading fraction
            if i > 0 and words[i - 1] in ('half', 'quarter'):
                i += 1
                continue
            current += 1
        elif word in ONES:
            current += ONES[word]
        elif word in TENS:
            current += TENS[word]
        elif word in ('half', 'quarter'):
            frac = Decimal('0.5') if word == 'half' else Decimal('0.25')
            # "a lakh and a half" -> 100000 + 50000 (fraction of the preceding scale)
            if last_scale is not None and total > 0 and (current == 0 or (i > 0 and words[i - 1] in ('a', 'an') and current == 1)):
                total += Decimal(last_scale) * frac
                current = Decimal(0)
            else:
                # "one and a half" has an article, not an extra whole unit.
                if i > 0 and words[i - 1] in ('a', 'an') and current >= 1:
                    current -= 1
                current += frac
        elif word in SCALES:
            if word == 'hundred':
                current = (current or 1) * 100
            else:
                # "3 lakh 4 lakh" is two amounts, not 7 lakh: scales must strictly decrease.
                if last_scale is not None and SCALES[word] >= last_scale:
                    return None
                total += (current or 1) * SCALES[word]
                current = Decimal(0)
                last_scale = SCALES[word]
        elif _NUM_TOK_RE.fullmatch(word):
            current += Decimal(word)
        else:
            return None
        i += 1
    return total + current


def integer(text):
    value = number(text)
    return int(value) if value is not None and value == value.to_integral_value() else None
