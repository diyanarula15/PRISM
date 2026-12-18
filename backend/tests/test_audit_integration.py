"""Keep public optimality claims consistent with the actual comparison domain."""
from fastapi.testclient import TestClient

from app.main import app


REQUEST = {'departure': 'BLR', 'country': 'Japan', 'start_date': '2027-04-10',
           'nights': 6, 'adults': 2, 'child_ages': [6], 'budget': 350000}


def test_default_comfort_comparison_is_not_labeled_as_unrestricted_global_minimum():
    with TestClient(app) as client:
        default = client.post('/api/package-options', json=REQUEST)
        assert default.status_code == 200
        comparison = default.json()
        assert comparison['arrival_pickup_scope'] == 'same_day_when_available'
        cheapest = comparison['options'][0]
        assert cheapest['proven_minimum'] is False
        assert cheapest['proven_minimum_within_scope'] is True
        assert 'same-day airport pickup' in comparison['note']
        assert all('Comparison prefers same-day' in reason['text']
                   for option in comparison['options'] for reason in option['why'])

        unrestricted = client.post('/api/package-options', json={**REQUEST, 'objective': 'MINIMUM_COST'})
        assert unrestricted.status_code == 200
        global_search = unrestricted.json()
        assert global_search['arrival_pickup_scope'] == 'all_valid'
        global_cheapest = global_search['options'][0]
        assert global_cheapest['proven_minimum'] is True
        assert global_cheapest['total_inr'] < cheapest['total_inr']
        landscape = client.post('/api/date-prices', json={**REQUEST,
            'range_start': REQUEST['start_date'], 'range_end': REQUEST['start_date']})
        assert landscape.status_code == 200
        day = landscape.json()['dates'][0]
        assert day['proven_minimum'] is True
        assert day['min_total_inr'] == global_cheapest['total_inr']
