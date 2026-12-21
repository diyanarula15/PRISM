"""Clara for sightseeing: text in, listing-filter changes out."""
from datetime import date

from fastapi.testclient import TestClient

from app.main import app
from app.nlp.sightseeing_request import parse_sightseeing_request

CONTEXT = dict(
    reference_date=date(2027, 3, 20),
    destination='Dubai',
    destinations=['Bali', 'Dubai', 'Kyoto', 'World Heritage'],
    categories=['adventure', 'evening_entertainment', 'family_activity', 'museum_visit'],
    languages=['arabic', 'english', 'spanish'],
    countries=[],
    date_range={'start': '2027-04-01', 'end': '2027-04-30'},
)


def test_inclusions_date_and_name_search_are_read_together():
    result = parse_sightseeing_request('Desert safari with dinner and hotel pickup on 12 April', **CONTEXT)
    assert result['status'] == 'UPDATED'
    assert result['destination'] is None
    assert result['filters'] == {'date': '2027-04-12', 'transfer': True, 'meal': True, 'q': 'desert safari'}


def test_a_named_city_switches_destination_and_keeps_the_filters():
    result = parse_sightseeing_request('Museums in Kyoto under 2 hours with an English guide', **CONTEXT)
    assert result['destination'] == 'Kyoto'
    assert result['filters'] == {'max_duration_minutes': 120, 'language': 'english', 'guided': True, 'category': 'museum_visit'}


def test_declined_inclusions_drop_the_filter_and_out_of_window_dates_stay_open():
    result = parse_sightseeing_request('Burj Khalifa tickets without transfers tomorrow', **CONTEXT)
    assert result['filters'] == {'transfer': None, 'q': 'burj khalifa'}
    assert result['issues'][0]['code'] == 'OUTSIDE_DATE_WINDOW'


def test_unesco_opens_the_heritage_collection_without_inventing_filters():
    result = parse_sightseeing_request('show me UNESCO sites', **CONTEXT)
    assert (result['destination'], result['filters']) == ('World Heritage', {})


def test_reset_and_small_talk_change_nothing():
    assert parse_sightseeing_request('clear all filters', **CONTEXT)['reset'] is True
    idle = parse_sightseeing_request('hello there', **CONTEXT)
    assert (idle['status'], idle['filters']) == ('UNSUPPORTED_INTENT', {})


def test_endpoint_validates_and_parses():
    client = TestClient(app)
    ok = client.post('/api/prism/sightseeing/parse-request', json={
        'text': 'refundable half day', 'reference_date': '2027-03-20', 'destination': 'Dubai', 'destinations': ['Dubai'],
    })
    assert ok.status_code == 200
    assert ok.json()['filters'] == {'max_duration_minutes': 240, 'free_cancellation': True}
    assert client.post('/api/prism/sightseeing/parse-request', json={'text': ' '}).status_code == 422
