"""Counts are interpreted in their local relationship/age context, never as free numbers."""
import re
from app.nlp.normalize import resolve_self_corrections
from app.nlp.numbers import SMALL, integer

MONTHS = r'jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august|september|october|november|december'
CHILD = r'(?:children|child|kids?|sons?|daughters?|twins?|bab(?:y|ies)|infants?)'

ADULTS_EXPLICIT_RE = re.compile(r'(?<!\w)(' + SMALL + r')\s+adults?\b|\badults?\s*[:=]?\s*(' + SMALL + r')')
PREDICATE_ADULT_PREFIX_RE = re.compile(r'\b(?:is|am|are|be|as|as\s+an?)\s+$')
COUPLE_RE = re.compile(r'\b(?:(' + SMALL + r')\s+couples?|(?:we(?: are|\x27re) )?(?:a )?couple)\b(?!\s+of\b)')
TWO_OF_US_RE = re.compile(r'\b(?:(?:just )?(?:the )?(?:two|2) of us|both of us)\b')
PARTNER_NOUN = r'(?:wife|husband|partner|spouse|girlfriend|boyfriend|fianc[eé]e?)'
RELATIONSHIP_RE = re.compile(
    r'\b(?:me|myself|i(?:\x27m)?)\b[^.;!?]{0,75}?\b(?:my|our)\s+' + PARTNER_NOUN + r'\b'
    r'|\bwith\s+my\s+' + PARTNER_NOUN + r'\b'
    r'|\bmy\s+' + PARTNER_NOUN + r'\b[^.;!?]{0,25}?\b(?:and i|and me|with me)\b'
)
SPOUSES_RE = re.compile(r'\b(?:husband|wife)\b[ ,&]*(?:and|&)?\s*\b(?:wife|husband)\b')
PARENTS_RE = re.compile(r'\bmy parents and (?:i|me)\b')
SOLO_RE = re.compile(r'\b(?:solo(?:\s+traveler|\s+trip)?|traveling alone|(?:just|only) me(?!\s*(?:,\s*(?:my|our|and|plus)\b|\band\b|\bwith\b|\bplus\b|\+)))\b')
N_OF_US_RE = re.compile(r'(?<!\w)(' + SMALL + r')\s+of\s+us\b')
SOLO_PARENT_RE = re.compile(r'\b(?:me|myself|i)\s+(?:and|with)\s+(?:my\s+)?(?:' + SMALL + r'[ -]*years?[ -]*old|\w+\s+(?:son|daughter|kid|child))\b')
EXTRA_REL_RE = re.compile(
    r'(?:\band\b|\bwith\b|\bplus\b|\+|,)\s*(?:my |our |an? |\d+ |one |two |three )?(?:senior |elderly |old )?'
    r'(?:parents?|mother|father|mom|mum|dad|grand\w+|in-laws?|friends?|brothers?|sisters?|uncles?|aunts?|cousins?|colleagues?)\b'
)
# First-person enumerated adult companions (e.g. "me, my brother and my parents" -> 4, "me and my two friends" -> 3)
SPEAKER_SELF_RE = re.compile(r'\b(?:me|myself|i(?:\x27m|\x27d|\x27ll)?|we(?:\x27re|\s+are)?)\b')
COMPANION_ITEM_RE = re.compile(
    r'\b(?:(?:my|our)\s+)?(?:(?P<qty>' + SMALL + r')\s+)?(?:(?:senior|elderly|older|younger|best|close)\s+)?'
    r'(?P<role>parents|parent|mother|mom|mum|father|dad|wife|husband|partner|spouse|girlfriend|boyfriend|fianc[eé]e?'
    r'|brothers?|sisters?|friends?|colleagues?|cousins?|uncles?|aunts?|in-laws)\b'
)
PLURAL_ROLES = frozenset({'brothers', 'sisters', 'friends', 'colleagues', 'cousins', 'uncles', 'aunts'})
PAIR_ROLES = frozenset({'parents', 'in-laws'})
CHILD_COUNT_RE = re.compile(r'(?<!\w)(' + SMALL + r')\s+' + CHILD + r'\b')
CHILD_MENTION_RE = re.compile(r'\b' + CHILD + r'\b|\b(?:toddler|teenager)\b')
NO_CHILDREN_RE = re.compile(
    r'\b(?:no (?:children|kids)|without (?:children|kids)|adults only|just adults|only adults|child[- ]free'
    r'|all(?: of us)? (?:are )?adults|both(?: of us)? (?:are )?adults|every(?:one|body) is an adult)\b'
)
AGE_LIST_RE = re.compile(
    r'\b(?:aged?|ages?(?: are| is)?|kids?(?: are| is)?|child(?:ren)?(?: are| is)?)\s*[,:=]?\s*\(?\s*('
    + SMALL + r'(?:\s*(?:,|and|&)\s*' + SMALL + r')*)'
)
SMALL_RE = re.compile(SMALL)
AGE_STOP_RE = re.compile(r'(?:\.\d|[ -]*(?:nights?|days?|adults?|lakhs?|lacs?|crores?|l|k|cr|m|people|travelers|travellers|rupees|inr|rs|' + MONTHS + r')\b)')
YEARS_OLD_RE = re.compile(r'(?<!\w)(' + SMALL + r'(?:\s*(?:,|and|&)\s*' + SMALL + r')*)[ -]*(?:years?[ -]+old|years?\s+old|yo\b|y/o\b)')
ADULT_FOLLOW_RE = re.compile(r'\s*(?:wife|husband|mother|father|parent|adult|partner|spouse|girlfriend|boyfriend)\b')
TWINS_FOLLOW_RE = re.compile(r'\s+twins?\b')
KIN_IS_AGE_RE = re.compile(r'\b(?:son|daughter|child|kid|baby|infant)(?:\s+is|\s+of\s+age)?\s+(' + SMALL + r')\b')
MONTHS_OLD_RE = re.compile(r'(' + SMALL + r')[ -]+months?[ -]+old\b')
TOTALS_RE = re.compile(r'(?<!\w)(' + SMALL + r')\s+(?:people|persons|travelers|travellers|pax|log)\b|\bfamily of\s+(' + SMALL + r')')
# Standalone adult group phrasings: "3 friends", "4 colleagues", "for 2 from Delhi", "2+2"
FRIENDS_GROUP_RE = re.compile(r'(?<!\w)(' + SMALL + r')\s+(?:friends?|buddies|colleagues?|mates|couples?\s+friends)\b')
FOR_PARTY_RE = re.compile(
    r'\bfor\s+(' + SMALL + r')\b'
    r'(?!\s*(?:nights?|days?|weeks?|fortnights?|hours?|mins?|minutes?|months?|years?|lakhs?|lacs?|crores?|thousands?|k|l|cr|rupees?|inr|rs|adults?|kids?|children|people|persons|travelers|travellers|pax|friends?|couples?|rooms?|stars?|%|-|\+|to|or)\b|\s*\d)',
)
ADULT_PLUS_CHILD_RE = re.compile(
    r'(?<!\w)(\d{1,2})\s*\+\s*(\d{1,2})(?!\w)(?!\s*(?:nights?|days?|lakhs?|lacs?|k|cr|rupees?|inr|rs|hours?|%))'
)
BARE_ADULT_CORRECTION_RE = re.compile(
    r'^\s*(?:[,;.-]+\s*|\s+)(?:(?:wait|no)\s*,?\s*)?'
    r'(?:make\s+(?:that|it)|change\s+(?:that|it)\s+to|i\s+mean|sorry|actually)\s+(' + SMALL + r')'
    r'(?!\s*(?:nights?|days?|kids?|children|lakhs?|lacs?|crores?|thousands?|k|l|cr|rupees?|inr|rs|years?|months?|%)\b)',
    re.I,
)


def extract(ctx):
    explicit = []
    for m in ADULTS_EXPLICIT_RE.finditer(ctx.text):
        raw_qty = (m[1] or m[2] or '').strip()
        # Ignore predicate phrases like "everyone is an adult" (not an explicit count of 1).
        if raw_qty in ('a', 'an') and PREDICATE_ADULT_PREFIX_RE.search(ctx.text[max(0, m.start() - 16):m.start()]):
            continue
        count = integer(raw_qty)
        explicit.append((count, m.span()))
    # Support bare numeric self-corrections immediately after an explicit adult count, e.g. "2 adults, wait make it 3".
    if explicit:
        extra_explicit = []
        for _, (_, end_pos) in explicit:
            m_corr = BARE_ADULT_CORRECTION_RE.match(ctx.text[end_pos:])
            if m_corr:
                span = (end_pos + m_corr.start(1), end_pos + m_corr.end(1))
                if not any(s[0] <= span[0] < s[1] for _, s in explicit):
                    extra_explicit.append((integer(m_corr[1]), span))
        explicit.extend(extra_explicit)

    # Enumerate named first-person adult companions (e.g. "me, my brother and my parents" -> 4)
    enumerated_adults = None
    enumerated_span = None
    enumerated_labels = []
    if not explicit and SPEAKER_SELF_RE.search(ctx.text):
        comp_matches = list(COMPANION_ITEM_RE.finditer(ctx.text))
        # Only count companions when preceded by possessive/preposition/conjunction (my/our/with/and/qty)
        valid_comps = []
        for cm in comp_matches:
            prefix = ctx.text[max(0, cm.start() - 18):cm.start()]
            if cm[0].startswith(('my ', 'our ')) or cm.group('qty') or re.search(r'(?:\bwith|\band|,|\+|\bincludes?)\s+$', prefix):
                valid_comps.append(cm)
        if valid_comps:
            ambiguous_plural = False
            total_companions = 0
            seen_roles = set()
            has_mom_or_dad = any(cm.group('role') in ('mother', 'mom', 'mum', 'father', 'dad') for cm in valid_comps)
            for cm in valid_comps:
                role = cm.group('role')
                qty_raw = cm.group('qty')
                if qty_raw is not None:
                    q = integer(qty_raw)
                    if q is None or q <= 0:
                        ambiguous_plural = True
                        break
                    total_companions += q
                    enumerated_labels.append(cm[0].strip())
                elif role in PLURAL_ROLES:
                    # Uncounted plural like "my friends" or "my brothers" -> refuse to guess
                    ambiguous_plural = True
                    break
                elif role in PAIR_ROLES:
                    if role == 'parents' and has_mom_or_dad:
                        continue
                    if role not in seen_roles:
                        seen_roles.add(role)
                        total_companions += 2
                        enumerated_labels.append(cm[0].strip())
                else:
                    canon = 'mom' if role in ('mother', 'mom', 'mum') else 'dad' if role in ('father', 'dad') else role
                    if canon not in seen_roles:
                        seen_roles.add(canon)
                        total_companions += 1
                        enumerated_labels.append(cm[0].strip())
            if not ambiguous_plural and total_companions > 0:
                enumerated_adults = 1 + total_companions
                enumerated_span = (valid_comps[0].start(), valid_comps[-1].end())

    inferred = []
    for m in COUPLE_RE.finditer(ctx.text):
        inferred.append((2 * (integer(m[1]) if m[1] else 1), m.span()))
    two_us = TWO_OF_US_RE.search(ctx.text)
    if two_us and not inferred:
        inferred.append((2, two_us.span()))
    relationship = RELATIONSHIP_RE.search(ctx.text)
    spouses = SPOUSES_RE.search(ctx.text)
    parents = PARENTS_RE.search(ctx.text)
    if enumerated_adults is not None and not inferred:
        inferred.append((enumerated_adults, enumerated_span))
        if enumerated_adults >= 3:
            ctx.assume('adults', f'Counted {enumerated_adults} adults (you + {", ".join(enumerated_labels)}). Confirm in the form.')
    else:
        if relationship:
            inferred.append((2, relationship.span()))
        if spouses and not relationship:
            inferred.append((2, spouses.span()))
        if parents:
            inferred.append((3, parents.span()))
    # "2+2" shorthand (e.g. "2+2, kids 4 and 7" or "2+2 family"): adults + children
    plus_child_counts: list[tuple[int, tuple[int, int]]] = []
    if not explicit and not inferred:
        for m_pc in ADULT_PLUS_CHILD_RE.finditer(ctx.text):
            a_cnt, c_cnt = int(m_pc[1]), int(m_pc[2])
            if 1 <= a_cnt <= 20 and 0 <= c_cnt <= 20:
                inferred.append((a_cnt, m_pc.span()))
                if c_cnt > 0:
                    plus_child_counts.append((c_cnt, m_pc.span()))
                ctx.assume('adults', f'Interpreted "{m_pc[0]}" as {a_cnt} adult{"s" if a_cnt != 1 else ""} and {c_cnt} child{"ren" if c_cnt != 1 else ""}.')
                break

    # Standalone "3 friends" / "4 colleagues" (when not already enumerated with first-person "me and 2 friends")
    if not explicit and not inferred and enumerated_adults is None:
        m_fr = FRIENDS_GROUP_RE.search(ctx.text)
        if m_fr:
            fr_count = integer(m_fr[1])
            if fr_count is not None and fr_count >= 1:
                inferred.append((fr_count, m_fr.span()))
                ctx.assume('adults', f'Interpreted "{ctx.normalized.source(*m_fr.span())}" as {fr_count} adult{"s" if fr_count != 1 else ""}. Confirm in the form.')

    solo = SOLO_RE.search(ctx.text)
    if solo and not inferred:
        inferred.append((1, solo.span()))
    elif not relationship and not spouses and not inferred:
        solo_parent = SOLO_PARENT_RE.search(ctx.text)
        if solo_parent:
            inferred.append((1, solo_parent.span()))

    # "Thailand for 2 from Delhi" -> 2 adults (only when no other traveler count was found)
    if not explicit and not inferred:
        m_for = FOR_PARTY_RE.search(ctx.text)
        if m_for:
            for_n = integer(m_for[1])
            if for_n is not None and 1 <= for_n <= 12:
                inferred.append((for_n, m_for.span()))
                ctx.assume('adults', f'Interpreted "{ctx.normalized.source(*m_for.span())}" as {for_n} adult{"s" if for_n != 1 else ""}.')

    if len(explicit) > 1:
        explicit, scratched_a = resolve_self_corrections(ctx.text, explicit, lambda item: item[1], conversational=(ctx.mode == 'live_fill'))
        if scratched_a and len(explicit) == 1 and explicit[0][0] is not None:
            ctx.assume('adults', f'Used {explicit[0][0]} adults after your self-correction.')
    for count, span in explicit:
        if count is None:
            ctx.issue('adults', 'INVALID_ADULT_COUNT', 'Enter a whole adult count.', 'error')
        else:
            ctx.add('adults', count, span)
    if not explicit:
        for count, span in inferred:
            ctx.add('adults', count, span, 'INFERRED')
    elif any(count is not None and n > count for n, _ in inferred for count, _ in explicit):
        ctx.issue('adults', 'ADULT_COUNT_CONFLICT', 'The relationships mentioned include more adults than your explicit adult count.')

    extra = EXTRA_REL_RE.search(ctx.text)
    if extra and not parents and enumerated_adults is None and (explicit or inferred):
        ctx.issue('adults', 'EXTRA_TRAVELERS_MENTIONED', f'You also mentioned "{extra[0].lstrip(" ,+").strip()}". How many adults are traveling in total?')

    child_counts = [(integer(m[1]), m.span()) for m in CHILD_COUNT_RE.finditer(ctx.text)]
    if plus_child_counts:
        child_counts.extend(plus_child_counts)
    children_mentioned = bool(CHILD_MENTION_RE.search(ctx.text)) or bool(plus_child_counts)
    no_children = NO_CHILDREN_RE.search(ctx.text)
    if no_children:
        child_counts.append((0, no_children.span()))

    ages, spans, consumed = [], [], []
    for m in AGE_LIST_RE.finditer(ctx.text):
        prefix = ctx.text[max(0, m.start() - 55):m.start()]
        if not CHILD_MENTION_RE.search(prefix) and not m[0].startswith(('kid', 'child')):
            continue
        values = []
        last_end = m.end()
        for n in SMALL_RE.finditer(m[1]):
            after = ctx.text[m.start(1) + n.end():]
            if AGE_STOP_RE.match(after):
                break
            parsed_age = integer(n[0])
            # Never swallow a bare INR budget (4+ digits or >= 1000, e.g. "child 6, 350000") as a child age.
            if values and (parsed_age is None or parsed_age >= 1000 or (n[0].isdigit() and len(n[0]) >= 4)):
                break
            values.append(parsed_age)
            last_end = m.start(1) + n.end()
        if not values or any(v is None for v in values):
            continue
        if 'twin' in prefix and len(values) == 1:
            values *= 2
        ages.extend(values)
        spans.append((m.start(), last_end))
        consumed.append((m.start(), last_end))

    for m in YEARS_OLD_RE.finditer(ctx.text):
        if any(m.start() < b and m.end() > a for a, b in consumed):
            continue
        following = ctx.text[m.end():m.end() + 25]
        if ADULT_FOLLOW_RE.match(following):
            continue
        values = []
        for n in SMALL_RE.finditer(m[1]):
            v = integer(n[0])
            if v is not None:
                values.append(v)
        if values:
            if len(values) == 1 and TWINS_FOLLOW_RE.match(following):
                values *= 2
            ages.extend(values)
            spans.append(m.span())
            consumed.append(m.span())

    for m in KIN_IS_AGE_RE.finditer(ctx.text):
        if not any(m.start() < b and m.end() > a for a, b in consumed):
            after = ctx.text[m.end():]
            if AGE_STOP_RE.match(after):
                continue
            value = integer(m[1])
            if value is not None:
                ages.append(value)
                spans.append(m.span())
                consumed.append(m.span())

    if MONTHS_OLD_RE.search(ctx.text):
        ctx.issue('child_ages', 'WHOLE_YEAR_AGE_NEEDED', "The form accepts whole-year ages only. Enter the infant's age in completed whole years; months are not converted automatically.")

    counts = {n for n, _ in child_counts if n is not None}
    if len(counts) > 1:
        ctx.issue('child_ages', 'CHILD_COUNT_CONFLICT', 'You gave different child counts. Confirm the number and each age.')
    count = next(iter(counts)) if len(counts) == 1 else None
    if count is not None:
        ctx.metadata['child_count'] = count
    if no_children and ages:
        ctx.issue('child_ages', 'CHILD_COUNT_CONFLICT', 'You said no children but also gave child ages.')
    elif count is not None and count != len(ages):
        child_word = 'child' if count == 1 else 'children'
        age_word = 'age' if len(ages) == 1 else 'ages'
        ctx.issue('child_ages', 'MISSING_CHILD_AGE' if count > len(ages) else 'CHILD_COUNT_CONFLICT', f'You mentioned {count} {child_word} but provided {len(ages)} {age_word}. Give one whole-year age for each child.')
    elif ages:
        if any(not 0 <= age <= 17 for age in ages):
            ctx.issue('child_ages', 'CHILD_AGE_OUT_OF_RANGE', 'Children must be aged 0 through 17. Count travelers aged 18 or older as adults.', 'error')
        start, end = min(a for a, _ in spans), max(b for _, b in spans)
        ctx.add('child_ages', ages, (start, end), 'NORMALIZED')
        ctx.metadata['child_count'] = len(ages)
    elif count == 0 or (not children_mentioned and (explicit or inferred)):
        span = no_children.span() if no_children else (explicit or inferred)[0][1]
        ctx.add('child_ages', [], span, 'EXPLICIT' if no_children else 'INFERRED')
        if not no_children:
            ctx.assume('child_ages', 'No children were mentioned in the stated party. Add ages in the form if children are traveling.')
    elif children_mentioned:
        ctx.issue('child_ages', 'MISSING_CHILD_AGE', 'What are the ages of the children? Do not use a guessed age for a toddler or teenager.')

    totals = [(integer(m[1] or m[2]), m.span()) for m in TOTALS_RE.finditer(ctx.text)]
    if len(totals) > 1:
        totals, _ = resolve_self_corrections(ctx.text, totals, lambda item: item[1], conversational=(ctx.mode == 'live_fill'))
    for m in N_OF_US_RE.finditer(ctx.text):
        n_us = integer(m[1])
        if n_us is not None and n_us > 2:
            if no_children and not ctx.claims['adults']:
                ctx.add('adults', n_us, m.span(), 'INFERRED')
            elif not ctx.claims['adults']:
                totals.append((n_us, m.span()))
    adult_values = {c['value'] for c in ctx.claims['adults']}
    for total, span in totals:
        kids = len(ctx.claims['child_ages'][0]['value']) if ctx.claims['child_ages'] else 0
        if not adult_values and total is not None:
            if kids and total > kids:
                ctx.add('adults', total - kids, span, 'INFERRED')
                ctx.assume('adults', f'{total} travelers minus {kids} children gives {total - kids} adults.')
                adult_values = {total - kids}
            elif no_children and total > 0:
                ctx.add('adults', total, span, 'INFERRED')
                adult_values = {total}
    for total, _ in totals:
        if len(adult_values) != 1 or not ctx.claims['child_ages']:
            ctx.issue('adults', 'PARTY_COMPOSITION_NEEDED', "How many adults are traveling, and are any travelers under 18? Give every child's age.")
        elif total != next(iter(adult_values)) + len(ctx.claims['child_ages'][0]['value']):
            ctx.issue('adults', 'PARTY_COUNT_CONFLICT', 'The total traveler count does not match the adults plus children.')
