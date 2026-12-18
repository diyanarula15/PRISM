"""Cross-script Devanagari -> phonetic Roman transliteration, Hinglish folding,
sublinear dual-script TF features, and bounded Damerau-Levenshtein distance.

Single source of truth shared between offline training (`scripts/nlp/train_nlu.py`)
and online pure-Python runtime inference (`backend/app/nlp/classifier.py`) so
training and inference feature spaces match 100%.
"""
from __future__ import annotations

from functools import lru_cache
import math
import re
import unicodedata

_DEVANAGARI_RE = re.compile(r'[\u0900-\u097F]')
_TOKEN_RE = re.compile(r'[\u0900-\u097F]+|[a-z0-9]+')

_DEV_DIGITS = str.maketrans('०१२३४५६७८९', '0123456789')

_CONSONANTS: dict[str, str] = {
    'क': 'k', 'ख': 'kh', 'ग': 'g', 'घ': 'gh', 'ङ': 'n',
    'च': 'ch', 'छ': 'chh', 'ज': 'j', 'झ': 'jh', 'ञ': 'n',
    'ट': 't', 'ठ': 'th', 'ड': 'd', 'ढ': 'dh', 'ण': 'n',
    'त': 't', 'थ': 'th', 'द': 'd', 'ध': 'dh', 'न': 'n',
    'प': 'p', 'फ': 'ph', 'ब': 'b', 'भ': 'bh', 'म': 'm',
    'य': 'y', 'र': 'r', 'ल': 'l', 'ळ': 'l', 'व': 'v',
    'श': 'sh', 'ष': 'sh', 'स': 's', 'ह': 'h',
    'ड़': 'd', 'ढ़': 'dh',
    'क़': 'k', 'ख़': 'kh', 'ग़': 'g', 'ज़': 'j', 'फ़': 'f',
}

_INDEP_VOWELS: dict[str, str] = {
    'अ': 'a', 'आ': 'aa', 'इ': 'i', 'ई': 'i', 'उ': 'u', 'ऊ': 'u',
    'ऋ': 'ri', 'ए': 'e', 'ऐ': 'ai', 'ओ': 'o', 'औ': 'au', 'ऑ': 'o', 'ॲ': 'e',
}

_MATRAS: dict[str, str] = {
    '\u093E': 'a',   # ा
    '\u093F': 'i',   # ि
    '\u0940': 'i',   # ी
    '\u0941': 'u',   # ु
    '\u0942': 'u',   # ू
    '\u0943': 'ri',  # ृ
    '\u0945': 'e',   # ॅ
    '\u0947': 'e',   # े
    '\u0948': 'ai',  # ै
    '\u0949': 'o',   # ॉ
    '\u094B': 'o',   # ो
    '\u094C': 'au',  # ौ
}

_HALANT = '\u094D'
_NUKTA = '\u093C'
_ANUSVARA = '\u0902'
_CHANDRABINDU = '\u0901'
_VISARGA = '\u0903'

_NUKTA_MAP = {'फ': 'f', 'ज': 'j', 'क': 'k', 'ख': 'kh', 'ग': 'g', 'ड': 'd', 'ढ': 'dh'}

_PHONETIC_SUBS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r'ph'), 'f'),
    (re.compile(r'q'), 'k'),
    (re.compile(r'z'), 'j'),
    (re.compile(r'w'), 'v'),
    (re.compile(r'ee'), 'i'),
    (re.compile(r'oo'), 'u'),
    (re.compile(r'aa+'), 'a'),
    (re.compile(r'([a-z])\1+'), r'\1'),
)


def transliterate_devanagari_word(word: str) -> str:
    """Transliterate a Devanagari token to phonetic Roman Hindi with schwa deletion."""
    if not _DEVANAGARI_RE.search(word):
        return word
    chars = list(word.translate(_DEV_DIGITS))
    n = len(chars)
    out: list[str] = []
    prev_vowel = False
    i = 0
    while i < n:
        ch = chars[i]
        if ch in _CONSONANTS:
            base = _CONSONANTS[ch]
            if i + 1 < n and chars[i + 1] == _NUKTA:
                base = _NUKTA_MAP.get(ch, base)
                i += 1
            nxt = chars[i + 1] if i + 1 < n else None
            if nxt == _HALANT:
                out.append(base)
                prev_vowel = False
                i += 2
                continue
            if nxt in _MATRAS:
                out.append(base + _MATRAS[nxt])
                prev_vowel = True
                i += 2
                continue
            is_last = i == n - 1
            followed_by_nasal_only = nxt in (_ANUSVARA, _CHANDRABINDU) and i + 1 == n - 1
            nxt2 = chars[i + 2] if i + 2 < n else None
            nxt3 = chars[i + 3] if i + 3 < n else None
            nxt_cons_with_matra = (
                nxt in _CONSONANTS
                and (nxt2 in _MATRAS or (nxt2 == _NUKTA and nxt3 in _MATRAS))
            )
            delete_schwa = (is_last and bool(out)) or (
                prev_vowel and nxt_cons_with_matra and not followed_by_nasal_only
            )
            if delete_schwa:
                out.append(base)
                prev_vowel = False
            else:
                out.append(base + 'a')
                prev_vowel = True
            i += 1
            continue
        if ch in _INDEP_VOWELS:
            out.append(_INDEP_VOWELS[ch])
            prev_vowel = True
        elif ch in (_ANUSVARA, _CHANDRABINDU):
            out.append('n')
            prev_vowel = False
        elif ch == _VISARGA:
            out.append('h')
            prev_vowel = False
        elif ch.isascii():
            out.append(ch)
            prev_vowel = ch in 'aeiou'
        i += 1
    return ''.join(out)


@lru_cache(maxsize=4096)
def fold_phonetic(token: str) -> str:
    """Canonical phonetic Roman form unifying Devanagari Hindi, Hinglish, and English typos."""
    rom = transliterate_devanagari_word(token.lower())
    if not rom or rom.isdigit():
        return rom
    s = rom
    for pattern, repl in _PHONETIC_SUBS:
        s = pattern.sub(repl, s)
    return s


def tokenize_for_nlu(text: str) -> list[str]:
    """Fast, consistent tokenizer preserving Devanagari and ASCII alphanumeric tokens."""
    clean = unicodedata.normalize('NFKC', text or '').casefold().translate(_DEV_DIGITS)
    return _TOKEN_RE.findall(clean)


def extract_dual_script_features(text: str) -> dict[str, float]:
    """L2-normalized dual-script sublinear TF features (`1 + ln(tf)`).

    Feature families:
    - Original tokens: `w:` unigrams, `b:` bigrams, `c3:` / `c4:` char n-grams
    - Phonetic Roman tokens: `pw:` unigrams, `pb:` bigrams, `pc3:` / `pc4:` char n-grams
    - Structural cues: `s:` shape flags (question mark, currency, digits, reference-like token)
    """
    tokens = tokenize_for_nlu(text)
    if not tokens:
        return {}

    counts: dict[str, int] = {}

    def bump(key: str) -> None:
        counts[key] = counts.get(key, 0) + 1

    # Mask raw multi-digit numbers to structural buckets so arbitrary dates/prices generalize
    def shape_token(tok: str) -> str:
        if tok.isdigit():
            if len(tok) == 4 and tok.startswith('20'):
                return '<YEAR>'
            if len(tok) >= 5:
                return '<BIGNUM>'
            return '<NUM>'
        return tok

    shaped = [shape_token(t) for t in tokens]
    n = len(shaped)
    for i, w in enumerate(shaped):
        bump(f'w:{w}')
        if i + 1 < n:
            bump(f'b:{w}_{shaped[i + 1]}')
        if not w.startswith('<') and len(w) >= 2:
            padded = f'^{w}$'
            L = len(padded)
            if L >= 3:
                for j in range(L - 2):
                    bump(f'c3:{padded[j:j + 3]}')
            if L >= 4:
                for j in range(L - 3):
                    bump(f'c4:{padded[j:j + 4]}')

    phonetic = [t if t.startswith('<') else fold_phonetic(t) for t in shaped]
    for i, p in enumerate(phonetic):
        if not p:
            continue
        bump(f'pw:{p}')
        if i + 1 < n and phonetic[i + 1]:
            bump(f'pb:{p}_{phonetic[i + 1]}')
        if not p.startswith('<') and len(p) >= 2:
            padded = f'^{p}$'
            L = len(padded)
            if L >= 3:
                for j in range(L - 2):
                    bump(f'pc3:{padded[j:j + 3]}')
            if L >= 4:
                for j in range(L - 3):
                    bump(f'pc4:{padded[j:j + 4]}')

    if '?' in text:
        bump('s:question')
    if '₹' in text:
        bump('s:inr_symbol')
    if re.search(r'\b[A-Z]{2,4}[- ]?\d{3,8}\b', text):
        bump('s:ref_code')

    weighted: dict[str, float] = {}
    norm_sq = 0.0
    for key, count in counts.items():
        sublinear = 1.0 + math.log(count)
        if key.startswith('pw:'):
            scale = 1.25
        elif key.startswith('w:'):
            scale = 1.15
        elif key.startswith('pb:'):
            scale = 0.95
        elif key.startswith('b:'):
            scale = 0.85
        elif key.startswith('s:'):
            scale = 0.90
        elif key.startswith(('pc4:', 'c4:')):
            scale = 0.60
        else:
            scale = 0.50
        val = sublinear * scale
        weighted[key] = val
        norm_sq += val * val

    if norm_sq > 0.0:
        inv = 1.0 / math.sqrt(norm_sq)
        for key in weighted:
            weighted[key] *= inv
    return weighted


def damerau_levenshtein(a: str, b: str, max_dist: int = 2) -> int:
    """Bounded optimal string alignment distance (returns max_dist + 1 if exceeded)."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > max_dist:
        return max_dist + 1
    if la == 0:
        return lb
    if lb == 0:
        return la

    prev2 = list(range(lb + 1))
    prev = list(range(lb + 1))
    curr = [0] * (lb + 1)

    for i in range(1, la + 1):
        curr[0] = i
        row_min = i
        ai = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ai == b[j - 1] else 1
            best = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and ai == b[j - 2] and a[i - 2] == b[j - 1]:
                trans = prev2[j - 2] + 1
                if trans < best:
                    best = trans
            curr[j] = best
            if best < row_min:
                row_min = best
        if row_min > max_dist:
            return max_dist + 1
        prev2, prev, curr = prev, curr, prev2
    return prev[lb]
