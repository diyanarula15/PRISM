"""Reuse existing request rules, and Pydantic for every complete interpretation."""
from datetime import date, timedelta

from pydantic import ValidationError
from app.models import TripRequest
from app.rules.request import check_request

API = {'departure_airport': 'departure', 'destination_country': 'country', 'start_date': 'start_date',
       'nights': 'nights', 'adults': 'adults', 'children_ages': 'child_ages', 'budget': 'budget'}
RULE_FIELDS = {'R-REQ-1': ['departure'], 'R-REQ-2': ['country'], 'R-REQ-3': ['nights'],
               'R-REQ-4': ['start_date'], 'R-REQ-5': ['start_date', 'nights'], 'R-REQ-6': ['adults'],
               'R-REQ-7': ['child_ages'], 'R-REQ-8': ['budget']}


def _fmt_day(iso_or_date) -> str:
    d = iso_or_date if isinstance(iso_or_date, date) else date.fromisoformat(str(iso_or_date)[:10])
    return f"{d.day} {d:%b %Y}"


def _friendly_rule_message(rule: str, fields: dict, catalog, fallback: str) -> str:
    dest = catalog.catalog.destinations
    rules = dest['rules']
    window = rules['data_window']
    first = date.fromisoformat(window['first_night'])
    last = date.fromisoformat(window['last_departure'])
    mn, mx = int(rules['min_nights']), int(rules['max_nights'])
    nights = fields.get('nights')
    eff_nights = nights if isinstance(nights, int) and mn <= nights <= mx else mn
    latest_start = last - timedelta(days=eff_nights)

    if rule == 'R-REQ-1':
        cities = ', '.join(f"{d['city']} ({d['airport']})" for d in dest['departure_cities'])
        return f"Choose a supported departure city: {cities}."
    if rule == 'R-REQ-2':
        countries = ', '.join(c['name'] for c in dest['countries'])
        return f"Choose a supported destination country: {countries}."
    if rule == 'R-REQ-3':
        return f"Trips must be between {mn} and {mx} nights (you asked for {nights})."
    if rule == 'R-REQ-4':
        return (
            f"Trips can currently start between {_fmt_day(first)} and {_fmt_day(latest_start)} "
            f"(travel window ends {_fmt_day(last)}). Pick a start date in that window."
        )
    if rule == 'R-REQ-5':
        return (
            f"A {eff_nights}-night trip must start on or before {_fmt_day(latest_start)} so you return "
            f"by {_fmt_day(last)}."
        )
    if rule == 'R-REQ-6':
        return "Enter at least 1 adult traveler."
    if rule == 'R-REQ-7':
        return "Enter each child's whole-year age from 0 to 17."
    if rule == 'R-REQ-8':
        return "Enter a positive whole INR budget."
    return fallback


def validate(ctx, fields, interpretations):
    raw = {key: fields[value] for key, value in API.items()}
    dest = ctx.catalog.catalog.destinations
    rules = dest['rules']
    window = rules['data_window']
    first = date.fromisoformat(window['first_night'])
    last = date.fromisoformat(window['last_departure'])
    mn = int(rules['min_nights'])
    eff_nights = fields['nights'] if isinstance(fields.get('nights'), int) and fields['nights'] >= mn else mn
    latest_start = last - timedelta(days=eff_nights)

    for violation in check_request(raw, ctx.catalog):
        relevant = RULE_FIELDS.get(violation.rule, [])
        if not relevant or any(fields[field] is None for field in relevant):
            continue
        friendly = _friendly_rule_message(violation.rule, fields, ctx.catalog, violation.message)
        # An arrival outside the window does not make an independently valid night count unknown.
        for field in (['start_date'] if violation.rule == 'R-REQ-5' else relevant):
            ctx.issue(field, violation.rule, friendly, 'error')
            interpretations[field].update(status='UNSUPPORTED', message=friendly)

    if fields['start_date'] is not None and fields['start_date'] > window['last_departure'] and not any(
            i['field'] == 'start_date' and i['severity'] == 'error' for i in ctx.issues):
        message = (
            f"Trips can currently start between {_fmt_day(first)} and {_fmt_day(latest_start)} "
            f"(travel window ends {_fmt_day(last)}). Pick a start date in that window."
        )
        ctx.issue('start_date', 'OUTSIDE_DATE_WINDOW', message, 'error')
        interpretations['start_date'].update(status='UNSUPPORTED', message=message)

    if fields['budget'] is not None and fields['budget'] <= 0:
        ctx.issue('budget', 'POSITIVE_BUDGET_NEEDED', 'Enter a positive whole INR budget.', 'error')
        interpretations['budget']['status'] = 'UNSUPPORTED'

    if fields['adults'] is not None:
        cap = max(f['seats_left'] for f in ctx.catalog.catalog.flights)
        party = fields['adults'] + len(fields['child_ages'] or [])
        if party > cap:
            message = f'At most {cap} travelers can be accommodated; every traveler needs a flight seat.'
            ctx.issue('adults', 'INVALID_TRIP_REQUEST', message, 'error')
            interpretations['adults'].update(status='UNSUPPORTED', message=message)

    if all(value is not None for value in fields.values()) and not any(i['severity'] != 'warning' for i in ctx.issues):
        try:
            TripRequest.model_validate(raw, context={'catalog': ctx.catalog})
        except ValidationError as exc:
            for error in exc.errors():
                field = API.get(str(error['loc'][0]), 'adults') if error['loc'] else 'adults'
                message = error['msg'].removeprefix('Value error, ')
                ctx.issue(field, 'INVALID_TRIP_REQUEST', message, 'error')
                interpretations[field].update(status='UNSUPPORTED', message=message)
