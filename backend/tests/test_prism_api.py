"""Contract-level tests against real fixture, matching, planning and HTTP layers."""
from fastapi.testclient import TestClient
from app.main import app


def test_fresh_demo_discovery_and_reset_are_identical():
    with TestClient(app) as client:
        first = client.get('/api/prism/demo')
        assert first.status_code == 200
        baseline = first.json()
        assert baseline['demo'] is True
        assert baseline['recommended']['feasible'] is True
        assert baseline['hotel_groups'] and baseline['experience_groups']
        repeated = client.post('/api/prism/discover', json=baseline['preferences'])
        assert repeated.status_code == 200
        assert repeated.json() == baseline
        assert client.get('/api/prism/demo').json() == baseline
        assert all(plan['feasible'] for plan in baseline['plans'])


def test_real_hotel_switch_preview_changes_cost_and_travel():
    with TestClient(app) as client:
        baseline = client.get('/api/prism/demo').json()
        selected = baseline['recommended']
        candidate = next(
            offer for group in baseline['hotel_groups'] for offer in group['offers']
            if offer['available'] and offer['total_price'] is not None
            and (offer['lat'], offer['lng']) != (selected['hotel']['lat'], selected['hotel']['lng'])
        )
        result = client.post('/api/prism/ripple', json={
            'preferences': baseline['preferences'], 'selection': selected['selection'],
            'change_kind': 'hotel', 'offer_id': candidate['id'],
        })
        assert result.status_code == 200, result.text
        impact = result.json()
        assert impact['before']['selection'] == selected['selection']
        assert impact['after']['hotel']['id'] == candidate['id']
        for key, delta in impact['delta'].items():
            before, after = impact['before']['metrics'][key], impact['after']['metrics'][key]
            if before is not None and after is not None:
                assert abs(delta - (after - before)) < 0.02
        assert impact['delta']['travel_minutes'] != 0
        assert impact['explanations']
        # The preview endpoint has no persistent side effects.
        assert client.get('/api/prism/demo').json()['recommended'] == selected


def test_invalid_dates_payloads_and_unknown_selection_have_useful_errors():
    with TestClient(app) as client:
        for payload in [None, {'start_date': '2027-02-30'}, {'start_date': '2027-04-10junk'},
                        {'days': 0}, {'destination': 'Japan'}, {'adults': 99}, {'budget': -1}]:
            response = client.post('/api/prism/discover', json=payload)
            assert response.status_code == 422, response.text
            assert response.json()['message']
        baseline = client.get('/api/prism/demo').json()
        response = client.post('/api/prism/ripple', json={
            'preferences': baseline['preferences'], 'selection': baseline['recommended']['selection'],
            'change_kind': 'hotel', 'offer_id': 'missing-offer',
        })
        assert response.status_code == 422
        assert response.json()['message']


def test_hard_budget_produces_no_eligible_plan():
    with TestClient(app) as client:
        response = client.post('/api/prism/discover', json={'budget': 1000})
        assert response.status_code == 200
        assert response.json()['recommended'] is None
        assert response.json()['plans'] == []
        assert response.json()['diagnostics']


def test_original_api_remains_available():
    with TestClient(app) as client:
        assert client.get('/api/health').status_code == 200
        assert client.get('/api/meta').status_code == 200
