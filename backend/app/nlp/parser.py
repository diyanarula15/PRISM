"""Hybrid deterministic + trained NLU natural-language input adapter for Wanderline.
Never invokes planning or database writes."""
from __future__ import annotations

from datetime import date, timedelta
import re
from typing import Any

from app.lib.money import rupees
from app.nlp import budget, dates, duration, locations, travelers
from app.nlp.classifier import classify_utterance
from app.nlp.entities import Context, FIELDS
from app.nlp.followup import expand_reply
from app.nlp.normalize import normalize, tokenize
from app.nlp.validation import validate

_PREFERENCE_WARNING_RE = re.compile(r'\b(?:direct flights?|nonstop|\d[ -]star|vegetarian|vegan)\b')
_HOTEL_ONLY_RE = re.compile(
    r'\b(?:(?:just|only)\s+(?:need\s+|want\s+|looking\s+for\s+|book(?:ing)?\s+)?(?:a\s+)?(?:hotel|stay|room|accommodation|resort)'
    r'|hotel(?:s)?\s+only|stay\s+only|without\s+flights?|no\s+flights?|skip\s+(?:the\s+)?flights?'
    r'|already\s+(?:have|booked)\s+(?:my\s+|our\s+)?flights?)\b',
    re.I,
)
_AFFIRMATIVE_FLEX_RE = re.compile(r"^\s*(?:yes(?:\s+please)?|yeah|yep|sure|please|ok(?:ay)?|go\s+ahead|show\s+(?:me|them|all|options)|open\s+(?:it|them)|let(?:'s| us)\s+see|haan|ha|dikhao|chalega)[.!?\s]*$", re.I)
# The trained edit head reads terse phrases such as "5 nights" as CLEAR_FIELD, so clearing also needs an actual clear word.
_CLEAR_WORD_RE = re.compile(r"\b(?:clear|remove|delete|erase|reset|forget|drop|blank|empty|unset|undo|scrap|cancel|hata\w*|no|without|skip|don't)\b", re.I)
_HOTEL_MENTION_RE = re.compile(r'\b(?:hotels?|resorts?|[1-5][ -]?stars?)\b')
_APPLYABLE_STATUSES = frozenset({'EXPLICIT', 'NORMALIZED', 'INFERRED'})

_FIELD_LABELS = {
    'departure': 'Leaving from',
    'country': 'Destination',
    'start_date': 'First day',
    'nights': 'Nights',
    'adults': 'Adults',
    'child_ages': "Children's ages",
    'budget': 'Budget',
}
_MISSING_MESSAGES = {
    'departure': 'Which supported city are you departing from?',
    'country': 'Which destination country?',
    'start_date': 'What is the destination-local arrival date?',
    'nights': 'How many nights will you stay?',
    'adults': 'How many adults are traveling?',
    'child_ages': "Give each child's whole-year age, or say adults only.",
    'budget': 'What is the total INR budget?',
}
_CLEAR_TARGETS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ('child_ages', re.compile(r'\b(?:children|child(?:ren)?\'?s?\s*ages?|kids?|bacche)\b', re.I)),
    ('budget', re.compile(r'\bbudget\b', re.I)),
    ('start_date', re.compile(r'\b(?:start date|arrival date|first day|date)\b', re.I)),
    ('departure', re.compile(r'\b(?:departure(?:\s+(?:city|airport))?|origin|leaving from)\b', re.I)),
    ('country', re.compile(r'\b(?:destination|country)\b', re.I)),
    ('nights', re.compile(r'\b(?:nights?|duration)\b', re.I)),
    ('adults', re.compile(r'\badults?\b', re.I)),
)


def recognize_intent(text: str, *, has_context_form: bool = False) -> str:
    return classify_utterance(text, has_context_form=has_context_form)['intent']


def _normalize_current_form(raw: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {f: None for f in FIELDS}
    out: dict[str, Any] = {}
    for field in FIELDS:
        val = raw.get(field)
        if val is None or val == '':
            out[field] = None
        elif field == 'child_ages':
            if isinstance(val, list):
                out[field] = val
            elif isinstance(val, str):
                parts = [p.strip() for p in val.split(',') if p.strip()]
                out[field] = [int(p) for p in parts if p.isdigit()] if parts else []
            else:
                out[field] = None
        elif field in ('nights', 'adults', 'budget'):
            cleaned = str(val).replace(',', '').replace('₹', '').strip()
            out[field] = int(cleaned) if cleaned.isdigit() else None
        else:
            out[field] = str(val).strip() or None
    return out


def _format_inr_spoken(amount: int) -> str:
    return rupees(amount)


def _city_for_code(catalog, code: str | None) -> str:
    if not code:
        return ''
    for d in catalog.catalog.destinations['departure_cities']:
        if d['airport'] == code:
            return d['city']
    return code


def _date_window(catalog) -> tuple[date, date]:
    win = catalog.catalog.destinations['rules']['data_window']
    return date.fromisoformat(win['first_night']), date.fromisoformat(win['last_departure'])


def _pending_children(current_form: dict[str, Any] | None) -> dict[str, Any] | None:
    """Children mentioned in an earlier turn whose ages are still owed: {'count': n or None}."""
    raw = current_form.get('pending_children') if isinstance(current_form, dict) else None
    if not isinstance(raw, dict):
        return None
    count = raw.get('count')
    return {'count': count if isinstance(count, int) and not isinstance(count, bool) and 1 <= count <= 20 else None}


def _format_date_human(iso_date: str) -> str:
    try:
        d = date.fromisoformat(iso_date)
        return d.strftime('%-d %B')
    except ValueError:
        return iso_date


def _reply_noted(patch: dict[str, Any], catalog) -> str:
    """Read back a short reply, so the traveler sees how "3.5" or "the 10th" was understood."""
    if 'nights' in patch:
        return f"{patch['nights']} night{'' if patch['nights'] == 1 else 's'}"
    if 'adults' in patch:
        return f"{patch['adults']} adult{'' if patch['adults'] == 1 else 's'}"
    if 'child_ages' in patch:
        ages = patch['child_ages']
        return f"{'a child' if len(ages) == 1 else 'children'} aged {' and '.join(str(a) for a in ages)}" if ages else 'no children'
    if 'budget' in patch:
        return f"{_format_inr_spoken(patch['budget'])} in total"
    return _format_date_human(patch['start_date']) if 'start_date' in patch else 'that'


def _build_concierge(
    *,
    intent: str,
    edit_action: str,
    patch: dict[str, Any],
    cleared_fields: list[str],
    merged: dict[str, Any],
    remaining_missing: list[str],
    issues: list[dict[str, Any]],
    flexible_dates: bool,
    catalog,
    has_known: bool = False,
    short_reply: bool = False,
    hotel_mentioned: bool = False,
    pending_children: dict[str, Any] | None = None,
) -> tuple[str, str | None, list[dict[str, Any]], str | None]:
    """Deterministic, refined British travel-concierge response + UI action + quick picks + the field it asks for."""
    if intent != 'PLAN_HOLIDAY':
        if intent == 'WEATHER':
            ack = "I'm your holiday planner rather than a weather desk. "
            opener = ack + "Tell me where you'd love to go, for how many nights, and your budget, and I'll arrange the form for you."
        elif intent in ('LOOKUP_RESERVATION', 'CANCEL_RESERVATION'):
            ack = 'For an existing booking, please use Find booking in the top bar. '
            opener = ack + "If you'd like to plan a new getaway, just tell me where you're dreaming of going."
        else:
            ack = "Sorry, I didn't quite catch that. "
            opener = "Tell me where you'd love to travel, which city you're leaving from, how many nights, and your budget, and I'll fill everything in for you."
        if not has_known:
            return opener, None, [], None
        # Mid-conversation: keep everything already given and ask only for what is still missing.
        if not remaining_missing:
            return f"{ack}Everything you've told me is still in place: tap Find Holidays, or tell me what to change.", None, [], None
    else:
        if edit_action == 'RESET_FORM' and cleared_fields:
            return (
                "All cleared, a fresh canvas. Tell me about the trip you have in mind whenever you're ready.",
                None,
                [],
                None,
            )

        errors = [i for i in issues if i['severity'] == 'error']
        if errors:
            return errors[0]['message'], None, [], errors[0]['field'] if errors[0]['field'] in FIELDS else None

        clarifications = [
            i for i in issues
            if i['severity'] == 'clarification' and i['code'] != 'MISSING_FIELD' and not i.get('carried')
        ]
        if clarifications:
            c0 = clarifications[0]
            asked = c0['field'] if c0['field'] in FIELDS else None
            if c0.get('candidates'):
                opts = ' or '.join(str(x) for x in c0['candidates'][:3])
                return f"Both sound lovely. Would you prefer {opts}? Just tap or say which one.", None, [], asked
            return c0['message'], None, [], asked

        # Crisp, natural British concierge acknowledgement; avoids robotically reciting
        # every slot already shown in the live progress chips, and enables instant 0ms offline TTS hits.
        if short_reply and patch:
            ack = f'Lovely, {_reply_noted(patch, catalog)} noted. '
        elif 'country' in patch:
            ack = f"Lovely, I've noted your trip to {patch['country']}. "
        elif 'departure' in patch:
            dep_city = _city_for_code(catalog, patch['departure'])
            ack = f"Lovely, leaving from {dep_city}. "
        elif patch:
            ack = "Lovely, I've updated those details for you. "
        else:
            ack = ''
        if cleared_fields and not ack:
            ack = "Done, I've cleared that for you. "
        if hotel_mentioned:
            ack += "You'll choose the hotel itself once your trip is built. "

    landscape_ready = bool(
        merged.get('departure') and merged.get('country') and merged.get('nights') and merged.get('adults')
    )
    departures = catalog.catalog.destinations['departure_cities']
    countries = catalog.catalog.destinations['countries']
    picks_for: dict[str, list[dict[str, Any]]] = {
        'departure': [{'field': 'departure', 'label': d['city'], 'value': d['airport']} for d in departures],
        'country': [{'field': 'country', 'label': c['name'], 'value': c['name']} for c in countries],
        'nights': [{'field': 'nights', 'label': f'{n} nights', 'value': str(n)} for n in (4, 5, 6, 7)],
        'adults': [
            {'field': 'adults', 'label': 'Solo', 'value': '1'},
            {'field': 'adults', 'label': '2 adults', 'value': '2'},
            {'field': 'adults', 'label': '3 adults', 'value': '3'},
            {'field': 'adults', 'label': '4 adults', 'value': '4'},
        ],
        'child_ages': [],
        'budget': [
            {'field': 'budget', 'label': '₹2 lakh', 'value': '200000'},
            {'field': 'budget', 'label': '₹3 lakh', 'value': '300000'},
            {'field': 'budget', 'label': '₹3.5 lakh', 'value': '350000'},
            {'field': 'budget', 'label': '₹5 lakh', 'value': '500000'},
        ],
    }

    # User explicitly said they are flexible with dates / asked for date prices heatmap
    if flexible_dates and not merged.get('start_date'):
        if landscape_ready:
            dest_label = merged.get('country') or 'your trip'
            return (
                f"{ack}Opening the flexible date prices for {dest_label} right now so you can pick the best fare.",
                'OPEN_PRICE_LANDSCAPE',
                [{'action': 'OPEN_PRICE_LANDSCAPE', 'label': 'Open flexible date prices →'}],
                None,
            )
        # Missing a prerequisite before we can compute the heatmap, so ask cleanly.
        first = next(f for f in ('departure', 'country', 'nights', 'adults') if not merged.get(f))
        question = {
            'departure': "I'll open the flexible date prices next. Please, could you tell me which city you're planning to leave from?",
            'country': "I'd love to pull up the flexible date prices. Which destination country did you have in mind?",
            'nights': 'I can open the flexible date prices right away. How many nights would you like to stay?',
            'adults': 'To calculate the flexible date prices, how many adults are travelling?',
        }[first]
        return f'{ack}{question}', 'OFFER_PRICE_LANDSCAPE', picks_for[first], first

    # All required fields ready!
    if not remaining_missing:
        return (
            "Everything is beautifully in place. Whenever you're ready, tap Find Holidays and I'll arrange the best options.",
            None,
            [{'action': 'OPEN_PRICE_LANDSCAPE', 'label': 'Compare nearby date prices →'}],
            None,
        )

    # Prioritize natural travel-agent question order (country -> departure -> party -> budget -> start_date)
    # Asking start_date once core trip is known allows immediate flexible-dates heatmap offer!
    priority = ('country', 'departure', 'nights', 'adults', 'child_ages', 'budget', 'start_date')
    next_field = next((f for f in priority if f in remaining_missing), remaining_missing[0])
    offer_dates = 'start_date' in remaining_missing
    ui_action = 'OFFER_PRICE_LANDSCAPE' if (offer_dates and landscape_ready) else None

    if next_field != 'start_date':
        count = (pending_children or {}).get('count')
        question = {
            'country': 'Where are you dreaming of flying off to?',
            'departure': "Please, could you tell me which city you're planning to leave from?",
            'nights': 'How many nights were you hoping to stay?',
            'adults': 'Who will be joining you: how many adults, and any children?',
            'child_ages': (
                'And how old is your child?' if count == 1
                else f"And how old are the {count} children? I need each child's age." if count
                else "And how old are the children? I need each child's age."
            ),
            'budget': 'And what total budget in rupees would you like me to stay comfortably within?',
        }[next_field]
        return f'{ack}{question}', ui_action, picks_for[next_field], next_field

    # next_field == 'start_date' (all other core slots known!)
    # Compute sample start-date quick picks dynamically from the active catalog window (never hardcoded).
    first_d, last_d = _date_window(catalog)
    min_n = int(catalog.catalog.destinations['rules'].get('min_nights', 3))
    latest_d = last_d - timedelta(days=int(merged.get('nights') or min_n))
    span_days = max(0, (latest_d - first_d).days)
    sample_dates = []
    for frac in (0.35, 0.55):
        cand = first_d + timedelta(days=min(span_days, round(span_days * frac)))
        iso = cand.isoformat()
        if iso not in [item['value'] for item in sample_dates]:
            sample_dates.append({'field': 'start_date', 'label': f"{cand.day} {cand:%b %Y}", 'value': iso})
    if landscape_ready:
        return (
            f"{ack}Do you have a first day in mind, or would you like me to show you the flexible date prices so you can pick the best fare?",
            'OFFER_PRICE_LANDSCAPE',
            [{'action': 'OPEN_PRICE_LANDSCAPE', 'label': 'Show flexible date prices →'}, *sample_dates],
            'start_date',
        )
    return (
        f"{ack}When would you like to arrive, or are you flexible with your dates?",
        'OFFER_PRICE_LANDSCAPE',
        sample_dates,
        'start_date',
    )


def _build_next_prompt(missing: list[str], issues: list[dict[str, Any]]) -> str:
    errors = [i for i in issues if i['severity'] == 'error']
    if errors:
        return errors[0]['message']
    clarifications = [i for i in issues if i['severity'] == 'clarification' and i['code'] != 'MISSING_FIELD']
    if clarifications:
        return clarifications[0]['message']
    if not missing:
        return 'All trip details filled. Review and choose Find Holidays.'
    shown = [_FIELD_LABELS[f] for f in missing[:3]]
    suffix = f' (+{len(missing) - 3} more)' if len(missing) > 3 else ''
    hints = []
    if 'departure' in missing:
        hints.append('"from Bengaluru"')
    if 'country' in missing:
        hints.append('"to Japan"')
    if 'start_date' in missing:
        hints.append('a start date in the available window')
    if 'nights' in missing:
        hints.append('"6 nights"')
    if 'adults' in missing:
        hints.append('"2 adults"')
    if 'budget' in missing:
        hints.append('"budget 3.5 lakh"')
    example = f". Try {', '.join(hints[:2])}" if hints else ''
    return f"Still need: {', '.join(shown)}{suffix}{example}."


def _is_field_blocked(field: str, interpretations: dict[str, Any], issues: list[dict[str, Any]]) -> bool:
    status = interpretations.get(field, {}).get('status')
    if status and status not in _APPLYABLE_STATUSES:
        return True
    return any(
        i['field'] == field and (i['severity'] != 'warning' or bool(i.get('candidates')))
        for i in issues
    )


def parse_trip_request(
    text: str,
    catalog,
    reference_date: date | None = None,
    *,
    current_form: dict[str, Any] | None = None,
    mode: str = 'review',
):
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise ValueError('Enter a request containing 1 to 2000 characters.')
    has_ctx = isinstance(current_form, dict) and any(v not in (None, '', []) for v in current_form.values())
    nlu = classify_utterance(text, has_context_form=has_ctx or mode == 'live_fill')
    base_form = _normalize_current_form(current_form)
    has_known = any(base_form[f] not in (None, []) for f in FIELDS)
    asked_before = current_form.get('asked_field') if isinstance(current_form, dict) else None
    carried_children = None if base_form['child_ages'] else _pending_children(current_form)
    normalized = normalize(text)
    # A bare "5" or "6 and 9" is read as the answer to the question Clara just asked.
    expanded = expand_reply(
        normalized.text, asked_before, window=_date_window(catalog), child_count=(carried_children or {}).get('count'),
    ) if asked_before else None
    if expanded:
        normalized = normalize(expanded)
    ctx = Context(normalized, catalog, reference_date, mode=mode)
    intent = 'PLAN_HOLIDAY' if expanded else nlu['intent']
    edit_action = 'NEW_OR_ADD' if expanded else nlu['edit_action']

    cleared_fields: list[str] = []
    hotel_only = bool(_HOTEL_ONLY_RE.search(ctx.text))
    if hotel_only and has_known and intent == 'UNSUPPORTED':
        intent = 'PLAN_HOLIDAY'  # "just the hotel, no flights" part-way through a trip
    # If ML returned UNSUPPORTED (not weather/cancel/lookup/info), check whether the user named a catalog place
    # (e.g. "Yogyakarta temples") so real destination mentions are never misclassified as off-topic.
    if intent == 'UNSUPPORTED':
        probe_ctx = Context(normalized, catalog, reference_date, mode=mode)
        locations.extract(probe_ctx)
        if probe_ctx.claims['country'] or probe_ctx.claims['departure']:
            intent = 'PLAN_HOLIDAY'
        elif has_known and len(text.split()) <= 6:
            # Mid-conversation, a terse detail ("2 people", "a fortnight") is an answer, not an off-topic request.
            for extractor in (dates, duration, travelers, budget):
                extractor.extract(probe_ctx)
            if probe_ctx.entities or any(i['field'] == 'adults' for i in probe_ctx.issues):
                intent = 'PLAN_HOLIDAY'

    if intent == 'PLAN_HOLIDAY':
        if edit_action == 'RESET_FORM' and (mode == 'live_fill' or has_ctx):
            cleared_fields = list(FIELDS)
        elif edit_action == 'CLEAR_FIELD' and (mode == 'live_fill' or has_ctx) and _CLEAR_WORD_RE.search(text):
            cleared_fields = [f for f, pat in _CLEAR_TARGETS if pat.search(text)]
        if edit_action != 'RESET_FORM':
            locations.extract(ctx)
            dates.extract(ctx)
            duration.extract(ctx)
            travelers.extract(ctx)
            budget.extract(ctx)

    fields, interpretations, evidence = ctx.resolve()
    prior_flexible = bool(isinstance(current_form, dict) and current_form.get('flexible_dates'))
    prior_offered_landscape = bool(isinstance(current_form, dict) and current_form.get('last_ui_action') == 'OFFER_PRICE_LANDSCAPE')
    affirmative_landscape = bool(
        prior_offered_landscape
        and edit_action != 'RESET_FORM'
        and not ctx.entities
        and _AFFIRMATIVE_FLEX_RE.match(text)
    )
    if affirmative_landscape:
        intent = 'PLAN_HOLIDAY'
        ctx.metadata['flexible_dates'] = True
    flexible_dates_this_turn = bool(ctx.metadata.get('flexible_dates'))
    if intent == 'PLAN_HOLIDAY' and not ctx.entities and not ctx.issues and not cleared_fields and not flexible_dates_this_turn and not (hotel_only and has_known):
        intent = 'UNSUPPORTED'

    if intent != 'PLAN_HOLIDAY':
        ctx.issue(
            'request',
            'UNSUPPORTED_INTENT',
            'This input fills a holiday search form. For an existing booking use Find reservation; for a new trip give destination, dates, travelers and budget.',
            'error',
        )
    else:
        validate(ctx, fields, interpretations)
        if hotel_only:
            ctx.metadata['hotel_only_requested'] = True
            ctx.issue(
                'request',
                'HOTEL_ONLY_REQUESTED',
                'This full-package planner always includes flights. Use Hotels & stays (PRISM) to book a hotel without flights.',
                'warning',
            )
        if _PREFERENCE_WARNING_RE.search(ctx.text):
            ctx.issue(
                'request',
                'UNSUPPORTED_PREFERENCE',
                'Only the seven displayed trip fields are applied. Flight/hotel/meal preferences are not extra planner constraints.',
                'warning',
            )
        if nlu['interests']:
            ctx.metadata['detected_interests'] = nlu['interests']
        if nlu['pace']:
            ctx.metadata['detected_pace'] = nlu['pace']

    # Children stay owed an age until it is given, so answering another question never quietly drops them.
    ages_settled = interpretations['child_ages']['status'] in ('EXPLICIT', 'NORMALIZED') or 'child_ages' in cleared_fields
    ages_asked_now = any(i['field'] == 'child_ages' and i['code'] != 'MISSING_FIELD' for i in ctx.issues)
    if edit_action == 'RESET_FORM' or ages_settled:
        pending_children = None
    elif ages_asked_now:
        pending_children = {'count': ctx.metadata.get('child_count') or (carried_children or {}).get('count')}
    else:
        pending_children = carried_children
        if carried_children and intent == 'PLAN_HOLIDAY':
            ctx.issue('child_ages', 'MISSING_CHILD_AGE', _MISSING_MESSAGES['child_ages'], carried=True)

    missing = [field for field in FIELDS if fields[field] is None]
    for field in missing:
        if not any(i['field'] == field for i in ctx.issues):
            ctx.issue(field, 'MISSING_FIELD', _MISSING_MESSAGES[field])

    blocked = any(i['severity'] != 'warning' for i in ctx.issues)
    can_search = intent == 'PLAN_HOLIDAY' and not missing and not blocked
    status = (
        'UNSUPPORTED_INTENT'
        if intent != 'PLAN_HOLIDAY'
        else 'READY'
        if can_search
        else 'NEEDS_CORRECTION'
        if any(i['severity'] == 'error' or i['code'] == 'CONFLICT' for i in ctx.issues)
        else 'NEEDS_DETAILS'
    )

    # Incremental Talk-to-Fill patch & merged state (never mutates stateless `fields` contract)
    patch: dict[str, Any] = {}
    if intent == 'PLAN_HOLIDAY' and edit_action != 'RESET_FORM':
        for field in FIELDS:
            if fields[field] is not None and not _is_field_blocked(field, interpretations, ctx.issues):
                # Do not silently clear existing child ages if user only spoke about budget/date/city in turn 2
                if field == 'child_ages' and fields[field] == [] and interpretations[field]['status'] == 'INFERRED' and (base_form.get('child_ages') or pending_children):
                    continue
                patch[field] = fields[field]
    merged_fields = dict(base_form)
    for f in cleared_fields:
        merged_fields[f] = [] if f == 'child_ages' else None
    merged_fields.update(patch)
    remaining_missing = [
        f for f in FIELDS
        if merged_fields[f] is None or (f == 'child_ages' and merged_fields[f] is None and merged_fields['adults'] is None)
    ]
    # If adults are already set in merged_fields and child_ages is None with no child issue, treat child_ages as optional
    if merged_fields['adults'] is not None and merged_fields['child_ages'] is None and not pending_children:
        remaining_missing = [f for f in remaining_missing if f != 'child_ages']

    next_prompt = (
        'Form cleared. Speak or type your trip details to fill.'
        if edit_action == 'RESET_FORM' and cleared_fields
        else _build_next_prompt(remaining_missing if (has_ctx or mode == 'live_fill') else missing, ctx.issues)
    )
    effective_flexible_dates = bool(
        (flexible_dates_this_turn or (prior_flexible and (has_ctx or mode == 'live_fill')))
        and not merged_fields.get('start_date')
        and edit_action != 'RESET_FORM'
    )
    concierge_reply, ui_action, quick_picks, asked_field = _build_concierge(
        intent=intent,
        edit_action=edit_action,
        patch=patch,
        cleared_fields=cleared_fields,
        merged=merged_fields,
        remaining_missing=remaining_missing if (has_ctx or mode == 'live_fill') else missing,
        issues=ctx.issues,
        flexible_dates=effective_flexible_dates and intent == 'PLAN_HOLIDAY',
        catalog=catalog,
        has_known=has_known,
        short_reply=bool(expanded),
        hotel_mentioned=bool(_HOTEL_MENTION_RE.search(ctx.text)) or any(h['name'].lower() in ctx.text for h in catalog.catalog.hotels),
        pending_children=pending_children,
    )
    if ctx.metadata.get('hotel_only_requested') and intent == 'PLAN_HOLIDAY':
        # Hand over the whole conversation, not just this sentence, so the hotel page never asks again.
        preferred_cities = ctx.metadata.get('preferred_cities') or []
        nights = merged_fields['nights']
        handoff = ctx.metadata['hotel_only_handoff'] = {
            'destination': preferred_cities[0] if preferred_cities else merged_fields['country'],
            'start_date': merged_fields['start_date'],
            'days': nights + 1 if isinstance(nights, int) else None,
            'adults': merged_fields['adults'],
            'budget': merged_fields['budget'],
        }
        asked_field = None
        if ui_action is None:
            ui_action = 'SUGGEST_HOTEL_ONLY'
        dest_hint = handoff.get('destination') or 'your destination'
        concierge_reply = (
            f"This planner always bundles return flights. If you only want a hotel in {dest_hint}, "
            "open Hotels & stays (PRISM) to plan and book without flights."
        )
        quick_picks = [
            {'action': 'OPEN_HOTEL_ONLY', 'label': f'Plan hotel-only in {dest_hint} →', 'handoff': handoff},
            *quick_picks,
        ]

    return {
        'intent': intent,
        'status': status,
        'fields': fields,
        'interpretations': interpretations,
        'issues': ctx.issues,
        'missing_fields': missing,
        'assumptions': ctx.assumptions,
        'evidence': evidence,
        'entities': ctx.entities,
        'tokens': tokenize(normalized),
        'original_text': text,
        'normalized_text': normalized.text,
        'reference_date': reference_date.isoformat() if reference_date else None,
        'metadata': ctx.metadata,
        'can_search': can_search,
        'can_submit': can_search,
        # Extended v2 Talk-to-Fill & trained NLU metadata (strictly additive)
        'action': edit_action if intent == 'PLAN_HOLIDAY' else intent,
        'patch': patch,
        'cleared_fields': cleared_fields,
        'merged_fields': merged_fields,
        'remaining_missing': remaining_missing,
        'next_prompt': next_prompt,
        'concierge_reply': concierge_reply,
        'ui_action': ui_action,
        'asked_field': asked_field,
        'pending_children': pending_children,
        'flexible_dates': effective_flexible_dates,
        'quick_picks': quick_picks,
        'nlu': {
            'model_version': nlu['model_version'],
            'intent_confidence': nlu['intent_confidence'],
            'intent_source': nlu['intent_source'],
            'edit_action': edit_action,
            'edit_confidence': nlu['edit_confidence'],
            'detected_interests': nlu['interests'],
            'detected_pace': nlu['pace'],
        },
    }
