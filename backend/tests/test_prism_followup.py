"""Regressions for adversarial supplier numeric data at the HTTP boundary."""
import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.prism import inventory
from app.prism.planning import evaluate
from test_prism_planning import activity, hotel, selection


@pytest.mark.parametrize('field', ['occupancy', 'size_sqm', 'base_price'])
def test_extreme_supplier_integer_cannot_crash_discovery(tmp_path, monkeypatch, field):
    raw = json.loads(inventory._INVENTORY_PATH.read_text())
    offer = raw['hotels'][0]
    target = offer['room'] if field in ('occupancy', 'size_sqm') else offer
    target[field] = 10 ** 400
    source = tmp_path / 'inventory.json'
    source.write_text(json.dumps(raw))
    monkeypatch.setattr(inventory, '_INVENTORY_PATH', source)
    monkeypatch.setenv('HOLIDAY_DB_PATH', str(tmp_path / 'db.sqlite'))
    with TestClient(app, raise_server_exceptions=False) as client:
        result = client.get('/api/prism/demo')
    assert result.status_code == 200, result.text
    offers = [o for group in result.json()['hotel_groups'] for o in group['offers']]
    normalized = next(o for o in offers if o['id'] == offer['id'])
    checked = normalized['room'] if field in ('occupancy', 'size_sqm') else normalized
    assert checked[field] is None


def test_supplier_components_cannot_create_an_inexact_all_in_quote(tmp_path, monkeypatch):
    raw = json.loads(inventory._INVENTORY_PATH.read_text())
    offer = raw['hotels'][0]
    offer.update(base_price=inventory.MAX_SAFE_INTEGER, taxes=1, mandatory_fees=0)
    source = tmp_path / 'inventory.json'
    source.write_text(json.dumps(raw))
    monkeypatch.setattr(inventory, '_INVENTORY_PATH', source)
    normalized = inventory.load_inventory()['hotels'][0]
    assert normalized['total_price'] is None


@pytest.mark.parametrize('kind', ['hotel', 'activity', 'aggregate'])
def test_derived_totals_remain_exact_or_unknown_and_infeasible(kind):
    maximum = inventory.MAX_SAFE_INTEGER
    stay = hotel('stay', price=maximum if kind == 'hotel' else 1)
    outings = [activity('visit', price=maximum if kind == 'activity' else 1)]
    if kind == 'aggregate':
        stay['total_price'] = maximum // 3
    result = evaluate({}, selection('stay', 'visit'), {'hotels': [stay], 'experiences': outings})
    assert not result['feasible']
    assert result['metrics']['total'] is None
    assert any('safely representable' in issue for issue in result['violations'])
    assert all(value is None or abs(value) <= maximum for value in result['metrics'].values())
