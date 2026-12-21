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
    assert result['filters'] == {'date': '2027-04-12', 'transfer': True, 'meal': True, 'meal_type': 'dinner', 'q': 'desert safari'}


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


SNAPSHOTS = {
    "destination": "Dubai",
    "destinations": ["Dubai", "Orlando", "Paris"],
    "categories": ["museum_visit", "tours"],
    "snapshot_dates": ["2026-10-30", "2026-11-06", "2026-11-30", "2027-01-30"],
}


def test_wake_word_and_show_all_with_criteria_do_not_reset_the_search():
    museums = parse_sightseeing_request("Hey Clara, show all museums in Paris", **SNAPSHOTS)
    assert museums["status"] == "UPDATED" and museums["destination"] == "Paris"
    assert museums["filters"] == {"category": "museum_visit"}
    places = parse_sightseeing_request("Clara, show me all Disney World tours in Orlando", **SNAPSHOTS)
    assert places["filters"] == {"q": "disney world"}
    assert parse_sightseeing_request("Hey, Clara. Clear all filters!", **SNAPSHOTS)["reset"]
    assert parse_sightseeing_request("Show me all", **SNAPSHOTS)["reset"]
    assert parse_sightseeing_request("Hey Clara", **SNAPSHOTS)["status"] == "UNSUPPORTED_INTENT"


def test_numeric_identifiers_and_unrecognised_words_stay_in_the_name_search():
    result = parse_sightseeing_request("Show me Burj Khalifa levels 124/125 on 30 January 2027", **SNAPSHOTS)
    assert result["filters"] == {"date": "2027-01-30", "q": "burj khalifa levels 124 125"}
    name = parse_sightseeing_request("Clara, find Parc Astérix plus a Seine river cruise in Paris", **SNAPSHOTS)
    assert name["filters"] == {"q": "parc astérix plus seine river cruise"}


def test_refunds_and_free_cancellation_are_distinct_for_supplier_records():
    result = parse_sightseeing_request("Show me refundable tours in Paris", **SNAPSHOTS)
    assert result["filters"] == {"refundable": True}
    result = parse_sightseeing_request("Tours with free cancellation in Dubai", **SNAPSHOTS)
    assert result["filters"] == {"free_cancellation": True}
    assert parse_sightseeing_request("non-refundable", **SNAPSHOTS)["filters"] == {"refundable": None}


def test_sparse_dates_keep_an_unsupported_day_without_claiming_availability():
    client = TestClient(app)
    url = "/api/prism/sightseeing/parse-request"
    request = {**SNAPSHOTS, "reference_date": "2026-12-21"}
    for phrase, expected in [("30 January", "2027-01-30"), ("6 November", "2026-11-06")]:
        result = client.post(url, json={**request, "text": "Show me refundable tours on " + phrase}).json()
        assert result["filters"] == {"date": expected, "refundable": True}
        assert not result["issues"]
    for day in ("2026-12-01", "2027-04-30"):
        result = client.post(url, json={**request, "text": "Eiffel Tower on " + day}).json()
        assert result["filters"] == {"date": day, "q": "eiffel tower"}
        assert result["issues"][0]["code"] == "NO_SNAPSHOT"
        assert "No supplier data" in result["concierge_reply"]
    for invalid in (["2026-02-30"], ["2026-10-30"] * 32, ["tomorrow"]):
        response = client.post(url, json={"text": "safari", "snapshot_dates": invalid})
        assert response.status_code == 422


def test_distinctive_landmark_and_explicit_supplier_with_snapshot_context():
    request = parse_sightseeing_request("Show all Louvre tickets from supplier B", **SNAPSHOTS)
    assert request["destination"] == "Paris" and request["replace_filters"]
    assert request["filters"] == {"q": "louvre", "supplier": "SupplierB"}
    assert parse_sightseeing_request("Louvre in Dubai", **SNAPSHOTS)["destination"] is None
    assert parse_sightseeing_request("Theme parks in Orlando", **{**SNAPSHOTS, "categories": ["theme_park"]})[
        "filters"] == {"category": "theme_park"}


def test_relative_clause_keeps_the_attraction_and_both_requested_terms():
    result = parse_sightseeing_request(
        "Show me a desert safari that has dinner and free cancellation", **SNAPSHOTS)
    assert result["filters"] == {"q": "desert safari", "meal": True, "meal_type": "dinner",
                                 "free_cancellation": True}
