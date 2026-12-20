"""Unicode, Devanagari, Hinglish, and conservative ASR normalization with reversible
character-span mapping back into the original request text."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, TypeVar
import re
import unicodedata

from app.nlp.numbers import SMALL

_DEV_DIGITS = str.maketrans('०१२३४५६७८९', '0123456789')

_DIGIT_WORDS = {
    'zero': '0', 'one': '1', 'two': '2', 'three': '3', 'four': '4',
    'five': '5', 'six': '6', 'seven': '7', 'eight': '8', 'nine': '9',
}

_ORDINAL_WORDS = {
    'first': '1', 'second': '2', 'third': '3', 'fourth': '4', 'fifth': '5',
    'sixth': '6', 'seventh': '7', 'eighth': '8', 'ninth': '9', 'tenth': '10',
    'eleventh': '11', 'twelfth': '12', 'thirteenth': '13', 'fourteenth': '14',
    'fifteenth': '15', 'sixteenth': '16', 'seventeenth': '17', 'eighteenth': '18',
    'nineteenth': '19', 'twentieth': '20', 'twenty first': '21', 'twenty-first': '21',
    'twenty second': '22', 'twenty-second': '22', 'twenty third': '23', 'twenty-third': '23',
    'twenty fourth': '24', 'twenty-fourth': '24', 'twenty fifth': '25', 'twenty-fifth': '25',
    'twenty sixth': '26', 'twenty-sixth': '26', 'twenty seventh': '27', 'twenty-seventh': '27',
    'twenty eighth': '28', 'twenty-eighth': '28', 'twenty ninth': '29', 'twenty-ninth': '29',
    'thirtieth': '30', 'thirty first': '31', 'thirty-first': '31',
}
_ORDINAL_PAT = '|'.join(sorted(_ORDINAL_WORDS, key=len, reverse=True))
_MONTH_PAT = r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'

_HINDI_SMALL = {
    'ek': '1', 'do': '2', 'dho': '2', 'teen': '3', 'char': '4', 'chaar': '4',
    'panch': '5', 'paanch': '5', 'chhe': '6', 'che': '6', 'chhah': '6',
    'saat': '7', 'aath': '8', 'nau': '9', 'das': '10',
    'gyarah': '11', 'barah': '12', 'pandrah': '15', 'bees': '20', 'pachis': '25',
    'pachees': '25', 'tees': '30', 'chalis': '40', 'chaalis': '40',
    'pachas': '50', 'pachaas': '50', 'saath': '60', 'sattar': '70',
    'assi': '80', 'nabbe': '90',
}

# Precompiled Devanagari travel vocabulary (longest phrases first)
_DEVANAGARI_TERMS: tuple[tuple[str, str], ...] = (
    ('कोई बच्चे नहीं', 'no children'),
    ('कोई बच्चा नहीं', 'no children'),
    ('नई दिल्ली', 'new delhi'),
    ('अबू धाबी', 'abu dhabi'),
    ('साल का बच्चा', 'years old child'),
    ('साल की बच्ची', 'years old child'),
    ('साल के बच्चे', 'years old children'),
    ('साल का', 'years old'),
    ('साल की', 'years old'),
    ('साल के', 'years old'),
    ('साढ़े तीन', '3.5'),
    ('साढ़े दो', '2.5'),
    ('साढ़े चार', '4.5'),
    ('साढ़े पांच', '5.5'),
    ('साढ़े एक', '1.5'),
    ('पौने तीन', '2.75'),
    ('पौने दो', '1.75'),
    ('सवा दो', '2.25'),
    ('सवा तीन', '3.25'),
    ('डेढ़', '1.5'),
    ('ढाई', '2.5'),
    ('बेंगलुरु', 'bengaluru'),
    ('बैंगलोर', 'bengaluru'),
    ('बंगलौर', 'bengaluru'),
    ('दिल्ली', 'delhi'),
    ('मुंबई', 'mumbai'),
    ('बंबई', 'mumbai'),
    ('चेन्नई', 'chennai'),
    ('जापान', 'japan'),
    ('टोक्यो', 'tokyo'),
    ('क्योटो', 'kyoto'),
    ('ओसाका', 'osaka'),
    ('दुबई', 'dubai'),
    ('बाली', 'bali'),
    ('इंडोनेशिया', 'indonesia'),
    ('थाईलैंड', 'thailand'),
    ('बैंकॉक', 'bangkok'),
    ('फुकेट', 'phuket'),
    ('सिंगापुर', 'singapore'),
    ('मलेशिया', 'malaysia'),
    ('वियतनाम', 'vietnam'),
    ('हनोई', 'hanoi'),
    ('जयपुर', 'jaipur'),
    ('मालदीव', 'maldives'),
    ('गोवा', 'goa'),
    ('जनवरी', 'january'),
    ('फरवरी', 'february'),
    ('मार्च', 'march'),
    ('अप्रैल', 'april'),
    ('मई', 'may'),
    ('जून', 'june'),
    ('जुलाई', 'july'),
    ('अगस्त', 'august'),
    ('सितंबर', 'september'),
    ('अक्टूबर', 'october'),
    ('नवंबर', 'november'),
    ('दिसंबर', 'december'),
    ('रातें', 'nights'),
    ('रातों', 'nights'),
    ('रात', 'nights'),
    ('दिनों', 'days'),
    ('दिन', 'days'),
    ('वयस्कों', 'adults'),
    ('वयस्क', 'adults'),
    ('एडल्ट्स', 'adults'),
    ('बच्चों', 'children'),
    ('बच्चे', 'children'),
    ('बच्चा', 'child'),
    ('बेटा', 'son'),
    ('बेटी', 'daughter'),
    ('साल', 'years'),
    ('लाख', 'lakh'),
    ('हज़ार', 'thousand'),
    ('हजार', 'thousand'),
    ('करोड़', 'crore'),
    ('रुपये', 'rupees'),
    ('रुपए', 'rupees'),
    ('बजट', 'budget'),
    ('से', 'se'),
    ('तक', 'tak'),
    ('और', 'and'),
)
_DEVANAGARI_LOOKUP = dict(_DEVANAGARI_TERMS)
_DEVANAGARI_RE = re.compile(
    r'(?<!\w)(?:' + '|'.join(re.escape(k) for k, _ in _DEVANAGARI_TERMS) + r')(?!\w)'
)

_TYPO_MAP = {
    'banglore': 'bengaluru', 'bangaluru': 'bengaluru', 'bengalooru': 'bengaluru',
    'bengalor': 'bengaluru', 'bangalor': 'bengaluru', 'bengluru': 'bengaluru', 'benglaru': 'bengaluru',
    'dilli': 'delhi', 'dehli': 'delhi',
    'mumbay': 'mumbai', 'mubai': 'mumbai',
    'chenai': 'chennai', 'chennaii': 'chennai',
    'japaan': 'japan', 'japn': 'japan',
    'singapur': 'singapore', 'singapoor': 'singapore', 'singpore': 'singapore',
    'thialand': 'thailand', 'thiland': 'thailand', 'thailnd': 'thailand',
    'malesia': 'malaysia', 'malasia': 'malaysia', 'malyasia': 'malaysia',
    'indoneshia': 'indonesia', 'indonecia': 'indonesia',
    'veitnam': 'vietnam', 'vietnaam': 'vietnam',
    'dubay': 'dubai', 'dubaii': 'dubai',
    'kyotto': 'kyoto', 'bangkock': 'bangkok', 'bankok': 'bangkok', 'phukket': 'phuket',
    'kualalumpur': 'kuala lumpur', 'abudhabi': 'abu dhabi',
    'travelling': 'traveling',
}
_TYPO_RE = re.compile(r'\b(?:' + '|'.join(sorted(_TYPO_MAP, key=len, reverse=True)) + r')\b')

# Precompiled safe whole-token / context-gated normalization rules (preserve source spans)
_RULES: tuple[tuple[re.Pattern[str], Any], ...] = (
    (re.compile(r'\s+'), ' '),
    # Devanagari travel vocabulary -> canonical English tokens before downstream rules
    (_DEVANAGARI_RE, lambda m: _DEVANAGARI_LOOKUP[m[0]]),
    # Spoken decimals: "three point five" / "3 point 5" -> "3.5"
    (re.compile(r'\b(\d+|one|two|three|four|five|six|seven|eight|nine)\s+point\s+(\d+|one|two|three|four|five|six|seven|eight|nine)\b'),
     lambda m: f"{_DIGIT_WORDS.get(m[1], m[1])}.{_DIGIT_WORDS.get(m[2], m[2])}"),
    # Hinglish fractional numbers
    (re.compile(r'\b(?:saadhe\s+(?:ek|one|1)|dedh)\b'), '1.5'),
    (re.compile(r'\b(?:saadhe\s+(?:do|two|2)|dhai)\b'), '2.5'),
    (re.compile(r'\bsaadhe\s+(?:teen|three|3)\b'), '3.5'),
    (re.compile(r'\bsaadhe\s+(?:cha?ar|four|4)\b'), '4.5'),
    (re.compile(r'\bsaadhe\s+(?:paa?nch|five|5)\b'), '5.5'),
    (re.compile(r'\bsaadhe\s+(?:chh?e|six|6)\b'), '6.5'),
    (re.compile(r'\bpaune\s+(?:do|two|2)\b'), '1.75'),
    (re.compile(r'\bpaune\s+(?:teen|three|3)\b'), '2.75'),
    (re.compile(r'\bpaune\s+(?:cha?ar|four|4)\b'), '3.75'),
    (re.compile(r'\bsawa\s+(?:ek|one|1)\b'), '1.25'),
    (re.compile(r'\bsawa\s+(?:do|two|2)\b'), '2.25'),
    (re.compile(r'\bsawa\s+(?:teen|three|3)\b'), '3.25'),
    # Hinglish travel phrases & units
    (re.compile(r'\bkoi\s+(?:bachch[ae]|bacch[ae]|bach[ae]|child(?:ren)?|kids?)\s+nahi(?:n)?\b'), 'no children'),
    (re.compile(r'\bhum\s+(?:dono|do)\b'), 'couple'),
    (re.compile(r'\bhazaa?r\b'), 'thousand'),
    (re.compile(r'\braath?(?:ein|en|on|e)?\b'), 'nights'),
    (re.compile(r'\bsaal\s+k[aei]\b'), 'years old'),
    (re.compile(r'\bsaal\b'), 'years'),
    (re.compile(r'\bbachch[eo]n?\b|\bbacch[eo]n?\b'), 'children'),
    (re.compile(r'\bbachcha\b|\bbaccha\b'), 'child'),
    # Hindi small numbers ONLY directly preceding travel units (never corrupts English "do")
    (re.compile(r'\b(' + '|'.join(sorted(_HINDI_SMALL, key=len, reverse=True)) + r')(?=\s+(?:nights?|days?|adults?|child(?:ren)?|kids?|years?|lakhs?|lacs?|crores?|thousands?|log)\b)'),
     lambda m: _HINDI_SMALL[m[1]]),
    # Date ordinals: numeric ("10th") and spoken adjacent to months ("April tenth", "tenth of April")
    (re.compile(r'\b(\d+)(?:st|nd|rd|th)\b'), lambda m: m[1]),
    (re.compile(r'\b(' + _MONTH_PAT + r')\s+(' + _ORDINAL_PAT + r')\b'),
     lambda m: f"{m[1]} {_ORDINAL_WORDS[m[2]]}"),
    (re.compile(r'\b(' + _ORDINAL_PAT + r')(?=\s+of\s+' + _MONTH_PAT + r'\b)'),
     lambda m: _ORDINAL_WORDS[m[1]]),
    # Conservative English typo & ASR homophone repairs
    (re.compile(r'\b(?:nites?|overnights?)\b'), 'nights'),
    (re.compile(r'\byrs?\b'), 'years'),
    (re.compile(r'(?<=\d)yrs?\b'), ' years'),
    (re.compile(r'\b(?:adlts?|adluts?|grown[- ]?ups?)\b'), 'adults'),
    (re.compile(r'\brup(?:ies|es|ee)\b'), 'rupees'),
    # STT homophones gated strictly by numeric/unit context
    (re.compile(r'\$(?=\s*\d+(?:\.\d+)?\s*(?:lakhs?|lacs?|crores?)\b)'), '₹'),
    (re.compile(r'(?<=\d\s)lacks?\b|(?<=\d)lacks?\b|\blacks?\b(?=\s*(?:rupees|inr|rs|only|max|budget|per|\.|,|$))'), 'lakh'),
    (re.compile(r'\bto(?=\s+(?:adults?|couples?|kids?|children|nights?|lakhs?|lacs?)\b)'), 'two'),
    (re.compile(r'\bwon(?=\s+(?:adult|night|child|kid|lakh|lac)\b)'), 'one'),
    (re.compile(r'\btree(?=\s+(?:adults?|nights?|kids?|children|lakhs?|lacs?)\b)'), 'three'),
    (_TYPO_RE, lambda m: _TYPO_MAP[m[0]]),
)

_TOKENIZE_RE = re.compile(r'\d[\d,]*(?:\.\d+)?|[^\W\d_]+|[^\s]')


@dataclass(frozen=True)
class NormalizedText:
    original: str
    text: str
    offsets: tuple[tuple[int, int], ...]

    def span(self, start: int, end: int) -> list[int]:
        return [self.offsets[start][0], self.offsets[end - 1][1]] if end > start else [0, 0]

    def source(self, start: int, end: int) -> str:
        a, b = self.span(start, end)
        return self.original[a:b]


def normalize(text: str) -> NormalizedText:
    chars: list[str] = []
    offsets: list[tuple[int, int]] = []
    for i, char in enumerate(text):
        for part in unicodedata.normalize('NFKC', char).casefold().translate(_DEV_DIGITS):
            code = ord(part)
            if 0x2010 <= code < 0x2016:
                part = '-'
            elif code in (0x2018, 0x2019):
                part = "'"
            elif part.isspace():
                part = ' '
            chars.append(part)
            offsets.append((i, i + 1))
    value = ''.join(chars)
    for pattern, replacement in _RULES:
        if not pattern.search(value):
            continue
        out: list[str] = []
        mapped: list[tuple[int, int]] = []
        cursor = 0
        for match in pattern.finditer(value):
            start, end = match.span()
            if start > cursor:
                out.append(value[cursor:start])
                mapped.extend(offsets[cursor:start])
            new = replacement(match) if callable(replacement) else replacement
            interval = (offsets[start][0], offsets[end - 1][1])
            out.append(new)
            mapped.extend([interval] * len(new))
            cursor = end
        if cursor < len(value):
            out.append(value[cursor:])
            mapped.extend(offsets[cursor:])
        value, offsets = ''.join(out), mapped
    return NormalizedText(text, value, tuple(offsets))


def tokenize(normalized: NormalizedText) -> list[dict[str, Any]]:
    return [
        {
            'text': normalized.source(*m.span()),
            'normalized': m[0],
            'span': normalized.span(*m.span()),
            'category': 'NUMBER' if m[0][0].isdigit() else 'WORD' if m[0].isalpha() else 'PUNCTUATION',
        }
        for m in _TOKENIZE_RE.finditer(normalized.text)
    ]


_T = TypeVar('_T')

# Spoken self-correction cues between an earlier slip and its replacement value
# e.g. "4k, sorry, four lakhs", "5 nights, wait no, 6 nights", "to Bali, I mean Japan".
# Carefully excludes list conjunctions ("and") and non-corrective "no" ("no kids", "no date preferences").
# Explicit spoken retraction cues ("sorry", "scratch that", "I mean", "oops", "make that")
# always scratch the earlier slip in both review and live_fill modes.
EXPLICIT_RETRACTION_RE = re.compile(
    r'\b(?:'
    r'sorry|my\s+bad|oops|pardon|excuse\s+me'
    r'|scratch\s+that|forget\s+that|never\s*mind|cancel\s+that|ignore\s+that'
    r'|i\s+mean|i\s+meant|what\s+i\s+meant(?:\s+was)?'
    r'|make\s+(?:that|it)|change\s+(?:that|it)\s+to|correction'
    r'|wait\s*,?\s*(?:no|sorry|actually|make\s+(?:that|it))|no\s*,?\s*(?:sorry|wait|actually|make\s+(?:that|it)|i\s+mean)|nahi(?:n)?'
    r')\b',
    re.I,
)

# Broader conversational self-correction cues used in live_fill speech/concierge mode
SELF_CORRECTION_BETWEEN_RE = re.compile(
    EXPLICIT_RETRACTION_RE.pattern
    + r'|\b(?:actually|instead|rather|wait(?:\s+actually)?|no(?!\s+(?:kids?|children|child|bacche|dates?|preferences?|more|limit|stops?|layovers?|direct|fixed)))\b',
    re.I,
)

# Softer prose refinement cue when a traveler clarifies an earlier casual mention (e.g. "six days ... probably for six nights")
PROSE_REFINEMENT_RE = re.compile(
    r'\b(?:sorry|actually|probably|maybe|perhaps|around|roughly|make\s+(?:that|it)|i\s+mean|so|well)\b',
    re.I,
)


def bare_correction_re(other_units: str) -> re.Pattern[str]:
    """Match a corrected number that leaves its unit out, right after the count it replaces.

    Covers "5 nights, no wait make it 7" and "5 nights in Bali, sorry 6". ``other_units`` lists the units that
    make the number about something else ("2 adults, actually 4 nights").
    """
    return re.compile(
        r'^(?:\s+(?:in|at|to)\s+[a-z]+(?:\s+[a-z]+)?)?(?:\s*[,;.\u2013\u2014-]+\s*|\s+)'
        r'(?:(?:(?:wait|no|oh|oops|sorry|actually)\s*,?\s*){0,3}'
        r'(?:make\s+(?:that|it)|change\s+(?:that|it)\s+to|i\s+mean|sorry|actually)'
        r'|no\s*,?\s*wait|wait\s*,?\s*no)\s*,?\s+(?!an?\b)(' + SMALL + r')'
        r'(?!,\d|[ -]*(?:' + other_units + r'|kids?|child(?:ren)?|stars?|rooms?|hours?|years?|months?|'
        r'lakhs?|lacs?|crores?|thousands?|k|l|cr|rupees?|inr|rs|%|' + _MONTH_PAT + r')(?!\w))',
        re.I,
    )


def bare_corrections(
    text: str, spans: list[tuple[int, int]], pattern: re.Pattern[str]
) -> list[tuple[str, tuple[int, int]]]:
    """Corrected numbers that directly follow the given counts, as ``(number text, span)``."""
    found: list[tuple[str, tuple[int, int]]] = []
    for _, end in spans:
        m = pattern.match(text[end:])
        if m:
            span = (end + m.start(1), end + m.end(1))
            if not any(a <= span[0] < b for a, b in spans):
                found.append((m[1], span))
    return found


def resolve_self_corrections(
    text: str,
    items: list[_T],
    span_fn: Callable[[_T], tuple[int, int]],
    *,
    max_gap: int = 85,
    conversational: bool = True,
) -> tuple[list[_T], list[_T]]:
    """Scratch earlier candidate values when the speaker explicitly self-corrects.

    Returns ``(kept, scratched)`` preserving left-to-right order. Never triggers on
    plain ranges ("2 lakh to 3 lakh") or multi-city lists ("3 nights Tokyo and 3 nights Kyoto").
    """
    if len(items) < 2:
        return list(items), []
    cue_re = SELF_CORRECTION_BETWEEN_RE if conversational else EXPLICIT_RETRACTION_RE
    ordered = sorted(items, key=lambda it: span_fn(it)[0])
    kept: list[_T] = []
    scratched: list[_T] = []
    for item in ordered:
        start, _ = span_fn(item)
        if kept:
            _, prev_end = span_fn(kept[-1])
            gap = text[prev_end:start] if start >= prev_end else ''
            if 0 <= len(gap) <= max_gap and cue_re.search(gap):
                scratched.append(kept.pop())
        kept.append(item)
    return kept, scratched
