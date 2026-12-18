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


def _format_date_human(iso_date: str) -> str:
    try:
        d = date.fromisoformat(iso_date)
        return d.strftime('%-d %B')
    except ValueError:
        return iso_date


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
) -> tuple[str, str | None, list[dict[str, Any]]]:
    """Deterministic, refined British travel-concierge response + UI action + quick picks."""
    if intent != 'PLAN_HOLIDAY':
        if intent == 'WEATHER':
            return (
                "I'm your holiday planner rather than a weather desk. Tell me where you'd love to go, for how many nights, and your budget, and I'll arrange the form for you.",
                None,
                [],
            )
        if intent in ('LOOKUP_RESERVATION', 'CANCEL_RESERVATION'):
            return (
                "For an existing booking, please use Find booking in the top bar. If you'd like to plan a new getaway, just tell me where you're dreaming of going.",
                None,
                [],
            )
        return (
            "Tell me where you'd love to travel, which city you're leaving from, how many nights, and your budget, and I'll fill everything in for you.",
            None,
            [],
        )

    if edit_action == 'RESET_FORM' and cleared_fields:
        return (
            "All cleared, a fresh canvas. Tell me about the trip you have in mind whenever you're ready.",
            None,
            [],
        )

    errors = [i for i in issues if i['severity'] == 'error']
    if errors:
        return errors[0]['message'], None, []

    clarifications = [i for i in issues if i['severity'] == 'clarification' and i['code'] != 'MISSING_FIELD']
    if clarifications:
        c0 = clarifications[0]
        if c0.get('candidates'):
            opts = ' or '.join(str(x) for x in c0['candidates'][:3])
            return f"Both sound lovely. Would you prefer {opts}? Just tap or say which one.", None, []
        return c0['message'], None, []

    # Crisp, natural British concierge acknowledgement; avoids robotically reciting
    # every slot already shown in the live progress chips, and enables instant 0ms offline TTS hits.
    if 'country' in patch:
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

    landscape_ready = bool(
        merged.get('departure') and merged.get('country') and merged.get('nights') and merged.get('adults')
    )
    departures = catalog.catalog.destinations['departure_cities']
    countries = catalog.catalog.destinations['countries']

    # User explicitly said they are flexible with dates / asked for date prices heatmap
    if flexible_dates and not merged.get('start_date'):
        if landscape_ready:
            dest_label = merged.get('country') or 'your trip'
            return (
                f"{ack}Opening the flexible date prices for {dest_label} right now so you can pick the best fare.",
                'OPEN_PRICE_LANDSCAPE',
                [{'action': 'OPEN_PRICE_LANDSCAPE', 'label': 'Open flexible date prices →'}],
            )
        # Missing a prerequisite before we can compute the heatmap, so ask cleanly.
        prereq_missing = [f for f in ('departure', 'country', 'nights', 'adults') if not merged.get(f)]
        first = prereq_missing[0]
        if first == 'departure':
            return (
                f"{ack}I'll open the flexible date prices next. Please, could you tell me which city you're planning to leave from?",
                'OFFER_PRICE_LANDSCAPE',
                [{'field': 'departure', 'label': d['city'], 'value': d['airport']} for d in departures],
            )
        if first == 'country':
            return (
                f"{ack}I'd love to pull up the flexible date prices. Which destination country did you have in mind?",
                'OFFER_PRICE_LANDSCAPE',
                [{'field': 'country', 'label': c['name'], 'value': c['name']} for c in countries],
            )
        if first == 'nights':
            return (
                f"{ack}I can open the flexible date prices right away. How many nights would you like to stay?",
                'OFFER_PRICE_LANDSCAPE',
                [{'field': 'nights', 'label': f'{n} nights', 'value': str(n)} for n in (4, 5, 6, 7)],
            )
        return (
            f"{ack}To calculate the flexible date prices, how many adults are travelling?",
            'OFFER_PRICE_LANDSCAPE',
            [{'field': 'adults', 'label': 'Solo', 'value': '1'}, {'field': 'adults', 'label': '2 adults', 'value': '2'}, {'field': 'adults', 'label': '3 adults', 'value': '3'}, {'field': 'adults', 'label': '4 adults', 'value': '4'}],
        )

    # All required fields ready!
    if not remaining_missing:
        dep_city = _city_for_code(catalog, merged.get('departure'))
        dest = merged.get('country') or ''
        n = merged.get('nights')
        start_h = _format_date_human(merged['start_date']) if merged.get('start_date') else ''
        return (
            "Everything is beautifully in place. Whenever you're ready, tap Find Holidays and I'll arrange the best options.",
            None,
            [{'action': 'OPEN_PRICE_LANDSCAPE', 'label': 'Compare nearby date prices →'}],
        )

    # Prioritize natural travel-agent question order (departure -> country -> nights -> adults -> budget -> start_date)
    # Asking start_date once core trip is known allows immediate flexible-dates heatmap offer!
    priority = ('country', 'departure', 'nights', 'adults', 'budget', 'start_date')
    next_field = next((f for f in priority if f in remaining_missing), remaining_missing[0])
    offer_dates = 'start_date' in remaining_missing
    ui_action = 'OFFER_PRICE_LANDSCAPE' if (offer_dates and landscape_ready) else None

    if next_field == 'departure':
        return (
            f"{ack}Please, could you tell me which city you're planning to leave from?",
            ui_action,
            [{'field': 'departure', 'label': d['city'], 'value': d['airport']} for d in departures],
        )
    if next_field == 'country':
        return (
            f"{ack}Where are you dreaming of flying off to?",
            ui_action,
            [{'field': 'country', 'label': c['name'], 'value': c['name']} for c in countries],
        )
    if next_field == 'nights':
        return (
            f"{ack}How many nights were you hoping to stay?",
            ui_action,
            [{'field': 'nights', 'label': f'{n} nights', 'value': str(n)} for n in (4, 5, 6, 7)],
        )
    if next_field == 'adults':
        return (
            f"{ack}Who will be joining you: how many adults, and any children?",
            ui_action,
            [{'field': 'adults', 'label': 'Solo', 'value': '1'}, {'field': 'adults', 'label': '2 adults', 'value': '2'}, {'field': 'adults', 'label': '3 adults', 'value': '3'}, {'field': 'adults', 'label': '4 adults', 'value': '4'}],
        )
    if next_field == 'budget':
        return (
            f"{ack}And what total budget in rupees would you like me to stay comfortably within?",
            ui_action,
            [
                {'field': 'budget', 'label': '₹2 lakh', 'value': '200000'},
                {'field': 'budget', 'label': '₹3 lakh', 'value': '300000'},
                {'field': 'budget', 'label': '₹3.5 lakh', 'value': '350000'},
                {'field': 'budget', 'label': '₹5 lakh', 'value': '500000'},
            ],
        )
    # next_field == 'start_date' (all other core slots known!)
    # Compute sample start-date quick picks dynamically from the active catalog window (never hardcoded).
    win = catalog.catalog.destinations['rules']['data_window']
    first_d = date.fromisoformat(win['first_night'])
    last_d = date.fromisoformat(win['last_departure'])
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
        )
    return (
        f"{ack}When would you like to arrive, or are you flexible with your dates?",
        'OFFER_PRICE_LANDSCAPE',
        sample_dates,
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
    normalized = normalize(text)
    ctx = Context(normalized, catalog, reference_date, mode=mode)
    intent = nlu['intent']
    edit_action = nlu['edit_action']

    cleared_fields: list[str] = []
    # If ML returned UNSUPPORTED (not weather/cancel/lookup/info), check whether the user named a catalog place
    # (e.g. "Yogyakarta temples") so real destination mentions are never misclassified as off-topic.
    if intent == 'UNSUPPORTED':
        probe_ctx = Context(normalized, catalog, reference_date, mode=mode)
        locations.extract(probe_ctx)
        if probe_ctx.claims['country'] or probe_ctx.claims['departure']:
            intent = 'PLAN_HOLIDAY'

    if intent == 'PLAN_HOLIDAY':
        if edit_action == 'RESET_FORM' and (mode == 'live_fill' or has_ctx):
            cleared_fields = list(FIELDS)
        elif edit_action == 'CLEAR_FIELD' and (mode == 'live_fill' or has_ctx):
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
    if intent == 'PLAN_HOLIDAY' and not ctx.entities and not ctx.issues and not cleared_fields and not flexible_dates_this_turn:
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
        if _HOTEL_ONLY_RE.search(ctx.text):
            preferred_cities = ctx.metadata.get('preferred_cities') or []
            handoff_dest = preferred_cities[0] if preferred_cities else fields.get('country')
            handoff_days = (fields['nights'] + 1) if isinstance(fields.get('nights'), int) else None
            ctx.metadata['hotel_only_requested'] = True
            ctx.metadata['hotel_only_handoff'] = {
                'destination': handoff_dest,
                'start_date': fields.get('start_date'),
                'days': handoff_days,
                'adults': fields.get('adults'),
                'budget': fields.get('budget'),
            }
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
    base_form = _normalize_current_form(current_form)
    patch: dict[str, Any] = {}
    if intent == 'PLAN_HOLIDAY' and edit_action != 'RESET_FORM':
        for field in FIELDS:
            if fields[field] is not None and not _is_field_blocked(field, interpretations, ctx.issues):
                # Do not silently clear existing child ages if user only spoke about budget/date/city in turn 2
                if field == 'child_ages' and fields[field] == [] and interpretations[field]['status'] == 'INFERRED' and base_form.get('child_ages'):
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
    if merged_fields['adults'] is not None and merged_fields['child_ages'] is None and not any(
        i['field'] == 'child_ages' and i['code'] != 'MISSING_FIELD' for i in ctx.issues
    ):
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
    concierge_reply, ui_action, quick_picks = _build_concierge(
        intent=intent,
        edit_action=edit_action,
        patch=patch,
        cleared_fields=cleared_fields,
        merged=merged_fields,
        remaining_missing=remaining_missing if (has_ctx or mode == 'live_fill') else missing,
        issues=ctx.issues,
        flexible_dates=effective_flexible_dates,
        catalog=catalog,
    )
    if ctx.metadata.get('hotel_only_requested') and intent == 'PLAN_HOLIDAY':
        handoff = ctx.metadata.get('hotel_only_handoff') or {}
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
