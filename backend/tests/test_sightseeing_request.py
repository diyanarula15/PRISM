"""Clara for sightseeing: text in, listing-filter changes out."""
from datetime import date

import pytest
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


# Stands in for the catalogue: each word of a listed name, with the form the search matches.
def known(destination, words):
    listed = {'Dubai': 'desert safari burj khalifa cruise', 'Bali': 'waterfall temple beach', 'Kyoto': 'temple night market'}
    names = listed.get(destination, '').split()
    return {word: stem for word in words for stem in (word, word.removesuffix('s')) if stem in names}


@pytest.mark.parametrize('text, destination, filters', [
    # everyday words are never searched as a tour name
    ('holiday activities in Dubai', None, {}),
    ('things to do on our honeymoon in Bali', 'Bali', {}),
    ('what should we do in Dubai for 3 days', None, {}),
    ('romantic cruise for two', None, {'q': 'cruise'}),
    ('waterfalls in Bali', 'Bali', {'q': 'waterfall'}),
    # price
    ('cheapest tours', None, {'sort': 'price'}),
    ('free things to do', None, {'sort': 'price'}),
    ('tours under 5,000 rupees', None, {'max_price_inr': 5000}),
    ('desert safari under ₹3k', None, {'q': 'desert safari', 'max_price_inr': 3000}),
    ('museums under 2 hours', None, {'category': 'museum_visit', 'max_duration_minutes': 120}),
    ('burj khalifa for 4 people', None, {'q': 'burj khalifa'}),
    # taking something back
    ('any date', None, {'date': None}),
    ('remove the guide filter', None, {'guided': None}),
    ('not interested in museums', None, {'category': None}),
    ('skip museums, show me something for kids', None, {'category': 'family_activity'}),
])
def test_everyday_requests(text, destination, filters):
    result = parse_sightseeing_request(text, **CONTEXT, known_words=known)
    assert (result['status'], result['destination'], result['filters']) == ('UPDATED', destination, filters)


def test_nothing_found_is_said_plainly_and_changes_nothing():
    for text, reply in [
        ('waterfalls', 'No tour in Dubai mentions “waterfalls”.'),
        ('tours in Tokyo', 'I don’t have tours in Tokyo yet. I cover Bali, Dubai, Kyoto.'),
    ]:
        result = parse_sightseeing_request(text, **CONTEXT, known_words=known)
        assert (result['status'], result['filters'], result['concierge_reply']) == ('NO_MATCH', {}, reply)
    partly = parse_sightseeing_request('romantic cruise', **CONTEXT, known_words=known)
    assert partly['concierge_reply'] == 'Showing “cruise” in Dubai. No tour in Dubai mentions “romantic”, so I left that out.'


def test_another_city_carries_the_search_over_only_when_asked():
    assert parse_sightseeing_request('what about Kyoto', **CONTEXT)['carry_filters'] is True
    fresh = parse_sightseeing_request('tours in Kyoto', **CONTEXT)
    assert fresh['carry_filters'] is False and fresh['replace_filters'] is True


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


@pytest.mark.parametrize("text, categories, filters", [
    ("evening tour with local food for 2 on 12 April", CONTEXT["categories"] + ["food_experience"],
     {"category": "evening_entertainment", "date": "2027-04-12"}),
    ("museum tickets for two people", CONTEXT["categories"], {"category": "museum_visit"}),
    ("burj khalifa level 124", CONTEXT["categories"], {"q": "burj khalifa level 124"}),
])
def test_party_size_is_not_a_search_word_and_one_category_filter_applies(text, categories, filters):
    result = parse_sightseeing_request(text, **{**CONTEXT, "categories": categories})
    assert result["filters"] == filters
