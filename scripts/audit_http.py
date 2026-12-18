"""Measure real, local read/computation requests; never confirms a reservation."""
import json
from pathlib import Path
import platform
import statistics
import sys
from time import perf_counter
from urllib.request import Request, urlopen

ORIGIN = (sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8018').rstrip('/')


def request(path, body=None):
    encoded = json.dumps(body).encode() if body is not None else None
    with urlopen(Request(ORIGIN + path, data=encoded, headers={'Content-Type': 'application/json'}), timeout=45) as response:
        return response.status, json.load(response)


baseline = request('/api/prism/demo')[1]
assert baseline['status'] == 'FOUND' and baseline['search_complete'] is True
empty = request('/api/prism/discover', {'budget': 1000})[1]
assert empty['status'] == 'INFEASIBLE' and empty['search_complete'] is True and not empty['plans']
selected = baseline['recommended']
change = {'preferences': baseline['preferences'], 'selection': selected['selection'],
          'change_kind': 'hotel', 'offer_id': 'fern-ubud-maple-saver'}
rows = []
for label, path, body in [
    ('health', '/api/health', None), ('metadata', '/api/meta', None),
    ('fixture_discovery', '/api/prism/demo', None),
    ('personalized_search', '/api/prism/discover', baseline['preferences']),
    ('hotel_ripple', '/api/prism/ripple', change),
]:
    elapsed = []
    for _ in range(7):
        started = perf_counter()
        status, payload = request(path, body)
        elapsed.append(round((perf_counter() - started) * 1000, 3))
        assert status == 200
        if path.endswith('/ripple'):
            for key, delta in payload['delta'].items():
                before, after = payload['before']['metrics'][key], payload['after']['metrics'][key]
                if before is not None and after is not None:
                    assert abs(after - before - delta) < 0.001
    rows.append({'case': label, 'method': 'POST' if body is not None else 'GET', 'path': path,
                 'samples': len(elapsed), 'durations_ms': elapsed, 'min_ms': min(elapsed),
                 'median_ms': round(statistics.median(elapsed), 3), 'max_ms': max(elapsed)})
report = {'origin': ORIGIN, 'platform': platform.platform(), 'python': sys.version.split()[0],
          'supplier_dataset': {'hotels': sum(len(g['offers']) for g in baseline['hotel_groups']),
                               'experiences': sum(len(g['offers']) for g in baseline['experience_groups'])},
          'description': 'Sequential warm requests over localhost, includes JSON serialization and transport; not a concurrency/load test.',
          'queries': rows}
Path('audit/http_measurements.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report, indent=2))
