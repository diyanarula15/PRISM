"""Clara keeps what the traveler already said: short replies answer her last question and are never asked for again."""
from datetime import date

import pytest

from app.catalog.load import load_catalog
from app.nlp.parser import parse_trip_request
from app.nlp.prism_parser import parse_prism_request

TODAY = date(2027, 3, 1)
EMPTY = {'departure': '', 'country': '', 'start_date': '', 'nights': '', 'adults': '', 'child_ages': '', 'budget': ''}


def chat(*turns, form=None):
    """Replay a conversation the way TalkToFillBar does, returning every response and the final form."""
    form, extra, replies = {**EMPTY, **(form or {})}, {}, []
    for text in turns:
        r = parse_trip_request(text, load_catalog(), TODAY, current_form={**form, **extra}, mode='live_fill')
        for field in r['cleared_fields']:
            form[field] = ''
        for field, value in r['patch'].items():
            form[field] = value
        extra = {k: r[k] for k in ('asked_field', 'pending_children', 'flexible_dates') if r.get(k)}
        replies.append(r)
    return replies, form


def test_short_replies_answer_the_question_clara_just_asked():
    replies, form = chat('Japan from Mumbai', '5', 'two', '3.5', 'the 10th')
    assert form == {
        'departure': 'BOM', 'country': 'Japan', 'start_date': '2027-04-10',
        'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 350000,
    }
    assert [r['asked_field'] for r in replies] == ['nights', 'adults', 'budget', 'start_date', None]
    assert '5 nights noted' in replies[1]['concierge_reply']
    assert '₹3,50,000' in replies[3]['concierge_reply']  # reads back how the bare number was understood


@pytest.mark.parametrize('text', ['purple monkey dishwasher', 'what is the weather like'])
def test_an_unclear_reply_repeats_only_the_open_question(text):
    replies, form = chat('Japan from Mumbai', text)
    reply = replies[-1]['concierge_reply']
    assert 'How many nights' in reply
    assert 'leaving from' not in reply and 'budget' not in reply
    assert (form['country'], form['departure']) == ('Japan', 'BOM')


def test_children_are_remembered_until_their_ages_are_given():
    replies, form = chat('Japan from Mumbai for 5 nights, 2 adults and 2 kids', '4 lakh', '8 April', '6 and 9')
    assert replies[1]['pending_children'] == {'count': 2}
    assert 'child_ages' in replies[1]['remaining_missing']
    assert 'how old are the 2 children' in replies[1]['concierge_reply']
    assert form['child_ages'] == [6, 9]
    assert replies[-1]['pending_children'] is None
    assert replies[-1]['remaining_missing'] == []


def test_bare_numbers_are_not_guessed_when_they_fit_no_answer():
    complete_but_budget = {'departure': 'BOM', 'country': 'Japan', 'start_date': '2027-04-08', 'nights': 5, 'adults': 2, 'child_ages': []}
    replies, form = chat('hello there', '50', form=complete_but_budget)
    assert form['budget'] == ''  # 50 lakh or 50 thousand: ask again
    assert 'budget' in replies[-1]['concierge_reply']


def test_asking_for_a_hotel_is_acknowledged_and_the_rest_carries_to_the_hotel_page():
    replies, _ = chat('5 star hotel in Bangkok')
    assert 'choose the hotel' in replies[0]['concierge_reply']
    replies, form = chat('Japan from Mumbai for 5 nights, 2 adults, 3 lakh, 8 April', 'just the hotel please, no flights')
    assert replies[-1]['metadata']['hotel_only_handoff'] == {
        'destination': 'Japan', 'start_date': '2027-04-08', 'days': 6, 'adults': 2, 'budget': 300000,
    }
    assert form['budget'] == 300000


def test_hotel_page_keeps_earlier_answers():
    def prism(text, form):
        return parse_prism_request(text, reference_date=TODAY, current_form=form)

    form = {'destination': 'Dubai', 'days': 4, 'adults': 2, 'budget': '90000', 'interests': ['food']}
    assert prism('shopping', form)['patch']['interests']  # adds one, never wipes the list
    assert prism('3 people', form)['patch'] == {'adults': 3}
    unclear = prism('4', form)['concierge_reply']
    assert 'Dubai, 4 days, 2 adults, ₹90,000' in unclear and '"4 days" or "4 adults"' in unclear
