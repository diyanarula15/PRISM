#!/usr/bin/env python3
"""Exercise real PRISM HTTP discovery, hotel/experience previews and stateless reset.

Run with a running backend: .venv/bin/python scripts/prism_smoke.py
Optional first argument is the backend origin, e.g. http://127.0.0.1:8001.
"""
import json
import sys
from urllib.request import Request, urlopen


def main():
    origin = (sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8000').rstrip('/')

    def call(path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = Request(origin + '/api/' + path, data=data, headers={'Content-Type': 'application/json'})
        with urlopen(req, timeout=30) as response:
            return json.load(response)

    baseline = call('prism/demo')
    assert baseline['demo'] is True
    plan = baseline['recommended']
    assert plan and plan['feasible']
    assert call('prism/discover', baseline['preferences']) == baseline
    checks = 0
    feasible_switches = 0
    for group in baseline['hotel_groups']:
        for hotel in group['offers']:
            if hotel['id'] == plan['hotel']['id'] or not hotel['available'] or hotel['total_price'] is None:
                continue
            impact = call('prism/ripple', {
                'preferences': baseline['preferences'], 'selection': plan['selection'],
                'change_kind': 'hotel', 'offer_id': hotel['id'],
            })
            assert impact['after']['hotel']['id'] == hotel['id']
            for metric, delta in impact['delta'].items():
                before = impact['before']['metrics'][metric]
                after = impact['after']['metrics'][metric]
                if before is not None and after is not None:
                    assert abs(after - before - delta) < 0.02, metric
            checks += 1
            feasible_switches += int(impact['after']['feasible'])
    assert checks and feasible_switches

    original = plan['selection']['experience_offer_ids'][0]
    replacement = next(offer for group in baseline['experience_groups'] for offer in group['offers']
                       if offer['available'] and offer['total_price'] is not None
                       and offer['id'] not in plan['selection']['experience_offer_ids'])
    impact = call('prism/ripple', {
        'preferences': baseline['preferences'], 'selection': plan['selection'],
        'change_kind': 'experience', 'offer_id': replacement['id'], 'replace_offer_id': original,
    })
    assert replacement['id'] in impact['after']['selection']['experience_offer_ids']
    assert impact['explanations']
    assert call('prism/demo') == baseline
    print(f'PASS: baseline search, {checks} hotel previews ({feasible_switches} feasible), '
          'experience preview, delta arithmetic and fresh reset.')


if __name__ == '__main__':
    main()
