"""Tests for trained hybrid NLU v2, bilingual/ASR slot parsing, Talk-to-Fill live mode,
PRISM natural-language parsing, and bounded RAM-only Speech API endpoints."""
from __future__ import annotations

from datetime import date
import pytest
from fastapi.testclient import TestClient

from app.catalog.load import load_catalog
from app.db import connect
from app.main import app
from app.nlp.classifier import classify_utterance, load_nlu_model
from app.nlp.parser import parse_trip_request
from app.nlp.prism_parser import parse_prism_request
from app.services import speech as speech_service

CATALOG = load_catalog()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('HOLIDAY_DB_PATH', str(tmp_path / 'nlp_v2.db'))
    with TestClient(app) as c:
        yield c


def _table_counts():
    with connect() as conn:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {n: conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}


def test_trained_nlu_model_artifact_loads_and_classifies_multitask():
    model = load_nlu_model()
    assert model is not None
    assert model.model_version == 'wanderline-nlu-v1'

    res = classify_utterance('Snorkeling, volcano hike and kayaking in Bali for 5 days, very packed schedule')
    assert res['intent'] == 'PLAN_HOLIDAY'
    assert 'adventure' in res['interests']
    assert 'nature' in res['interests']
    assert res['pace'] == 'active'

    res_oos = classify_utterance('Order two pizzas for dinner under 1000 rupees')
    assert res_oos['intent'] == 'UNSUPPORTED'

    res_weather = classify_utterance('Kyoto ka mausam kaisa rehta hai April mein?')
    assert res_weather['intent'] == 'WEATHER'

    res_flex = classify_utterance('Free cancellation hotel in Bali 4 days 2 adults 65000')
    assert res_flex['intent'] == 'PLAN_HOLIDAY'


@pytest.mark.parametrize('text,expected', [
    (
        'uh yeah japan from bangaluru starting 10th of april 2027 six nights to adults budget 3.5 lacks',
        ('BLR', 'Japan', '2027-04-10', 6, 2, [], 350000),
    ),
    (
        'Delhi se Japan jaana hai 10 April 2027 ko 6 raat ke liye, hum dono, budget saadhe teen lakh',
        ('DEL', 'Japan', '2027-04-10', 6, 2, [], 350000),
    ),
    (
        'Mumbai se Dubai 5 raatein 10 April 2027 do adults aur ek bachcha 6 saal ka, budget dhai lakh',
        ('BOM', 'United Arab Emirates', '2027-04-10', 5, 2, [6], 250000),
    ),
    (
        'दिल्ली से जापान 10 अप्रैल 2027 6 रातें 2 वयस्क बजट 3.5 लाख',
        ('DEL', 'Japan', '2027-04-10', 6, 2, [], 350000),
    ),
    (
        'Check in 10 April 2027 check out 16 April 2027 in Kyoto from Delhi, me and my girlfriend, budget 3 lakh',
        ('DEL', 'Japan', '2027-04-10', 6, 2, [], 300000),
    ),
    (
        'From the 10th to the 15th of April 2027 in Singapore, flying from Chennai, 2 grownups, spend up to 2 lakh',
        ('MAA', 'Singapore', '2027-04-10', 5, 2, [], 200000),
    ),
    (
        'Bali from Bangalore starting April tenth 2027 for 4 nights, me and my 6 year old, budget half a lakh',
        ('BLR', 'Indonesia', '2027-04-10', 4, 1, [6], 50000),
    ),
    (
        'Boarding from Chennai to SIN on 11 April 2027, staying 4 nights, solo traveler, budget a lakh and a half',
        ('MAA', 'Singapore', '2027-04-11', 4, 1, [], 150000),
    ),
])
def test_bilingual_asr_and_idiom_parsing_preserves_exact_spans(text, expected):
    r = parse_trip_request(text, CATALOG)
    assert tuple(r['fields'].values()) == expected
    assert r['status'] == 'READY' and r['can_search'] is True
    for ent in r['entities']:
        a, b = ent['span']
        assert text[a:b] == ent['source_text']


def test_gated_fuzzy_location_and_no_dad_airport_false_positive():
    r = parse_trip_request('Singapre from Bengaluru 10 April 2027 4 nights 2 adults 2 lakh', CATALOG)
    assert r['fields']['country'] == 'Singapore'
    assert any('Singapore' in a['message'] for a in r['assumptions'])

    # Lowercase "dad" must NEVER resolve to Da Nang (DAD) airport!
    r2 = parse_trip_request('2 adults and my dad', CATALOG)
    assert r2['fields']['country'] is None


def test_live_fill_incremental_multiturn_edit_clear_and_reset(client):
    before = _table_counts()

    # Turn 1: partial voice utterance
    r1 = client.post('/api/parse-trip-request', json={
        'text': '6 nights in Japan from Bengaluru for 2 adults',
        'mode': 'live_fill',
        'current_form': {'departure': '', 'country': '', 'start_date': '', 'nights': '', 'adults': '', 'child_ages': '', 'budget': ''},
    })
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1['patch']['departure'] == 'BLR'
    assert b1['patch']['country'] == 'Japan'
    assert b1['patch']['nights'] == 6
    assert b1['patch']['adults'] == 2
    assert 'start_date' in b1['remaining_missing']
    assert 'budget' in b1['remaining_missing']

    # Turn 2: add missing date & budget + child age incrementally
    form_t1 = {'departure': 'BLR', 'country': 'Japan', 'start_date': '', 'nights': '6', 'adults': '2', 'child_ages': '', 'budget': ''}
    r2 = client.post('/api/parse-trip-request', json={
        'text': 'Arriving 10 April 2027, budget 3.5 lakh, our daughter is 6',
        'mode': 'live_fill',
        'current_form': form_t1,
    })
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2['patch'] == {'start_date': '2027-04-10', 'child_ages': [6], 'budget': 350000}
    assert b2['merged_fields']['country'] == 'Japan'
    assert b2['merged_fields']['nights'] == 6
    assert b2['remaining_missing'] == []

    # Turn 3: conversational single-field edit
    form_t2 = {'departure': 'BLR', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': '6', 'adults': '2', 'child_ages': '6', 'budget': '350000'}
    r3 = client.post('/api/parse-trip-request', json={
        'text': 'Actually make it 5 nights and budget 4 lakh',
        'mode': 'live_fill',
        'current_form': form_t2,
    })
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3['action'] == 'UPDATE_FIELD'
    assert b3['patch'] == {'nights': 5, 'budget': 400000}
    # Existing child age is NOT silently erased by unrelated edit
    assert 'child_ages' not in b3['patch']

    # Turn 4: clear a specific field
    r4 = client.post('/api/parse-trip-request', json={
        'text': 'Remove children ages',
        'mode': 'live_fill',
        'current_form': form_t2,
    })
    assert r4.status_code == 200
    b4 = r4.json()
    assert b4['action'] == 'CLEAR_FIELD'
    assert 'child_ages' in b4['cleared_fields']

    # Turn 5: reset everything
    r5 = client.post('/api/parse-trip-request', json={
        'text': 'Start over and clear everything',
        'mode': 'live_fill',
        'current_form': form_t2,
    })
    assert r5.status_code == 200
    b5 = r5.json()
    assert b5['action'] == 'RESET_FORM'
    assert len(b5['cleared_fields']) == 7
    assert _table_counts() == before


def test_prism_parse_endpoint_extracts_preferences_and_edits(client):
    before = _table_counts()
    r = client.post('/api/prism/parse-request', json={
        'text': '5 days in Kyoto starting 10 April 2027 for 2 adults, relaxed pace, street food, temples and nature, budget 80k, flexible cancellation',
        'supported_date_range': {'min_date': '2027-04-01', 'max_date': '2027-04-30'},
    })
    assert r.status_code == 200
    body = r.json()
    assert body['status'] == 'READY'
    patch = body['patch']
    assert patch['destination'] == 'Kyoto'
    assert patch['start_date'] == '2027-04-10'
    assert patch['days'] == 5
    assert patch['adults'] == 2
    assert patch['budget'] == 80000
    assert patch['pace'] == 'relaxed'
    assert patch['flexible_cancellation'] is True
    assert {'food', 'culture', 'nature'}.issubset(set(patch['interests']))

    # Incremental PRISM edit: add wellness & switch destination to Bali
    r2 = client.post('/api/prism/parse-request', json={
        'text': 'Switch to Ubud and add spa wellness, non-refundable is fine',
        'current_form': body['merged_fields'],
    })
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2['patch']['destination'] == 'Bali'
    assert b2['patch']['flexible_cancellation'] is False
    assert 'wellness' in b2['patch']['interests']
    assert 'food' in b2['patch']['interests']

    # Extra unknown field rejected with 422
    bad = client.post('/api/prism/parse-request', json={'text': 'Bali', 'rogue': 1})
    assert bad.status_code == 422
    assert _table_counts() == before


def test_prism_parser_converts_nights_to_days_and_flags_bounds():
    res = parse_prism_request('3 nights in Jaipur from 12 April 2027, 2 adults, palaces and heritage, ₹55,000', reference_date=date(2027, 4, 1))
    assert res['patch']['destination'] == 'Jaipur'
    assert res['patch']['days'] == 4
    assert any('nights' in a['message'] for a in res['assumptions'])
    assert 'history' in res['patch']['interests'] or 'architecture' in res['patch']['interests']

    too_long = parse_prism_request('12 days in Bali for 6 adults')
    assert too_long['status'] == 'NEEDS_CORRECTION'
    assert any(i['code'] == 'DAYS_OUT_OF_RANGE' for i in too_long['issues'])
    assert any(i['code'] == 'ADULTS_OUT_OF_RANGE' for i in too_long['issues'])


def test_speech_api_status_security_and_bounds(client, monkeypatch):
    monkeypatch.delenv('SPEECH_UPSTREAM_URL', raising=False)
    monkeypatch.setenv('SPEECH_INPROCESS', 'off')
    monkeypatch.setattr(speech_service, '_init_checked', False)
    monkeypatch.setattr(speech_service, '_state', 'browser-fallback')
    monkeypatch.setattr(speech_service, '_model', None)

    st = client.get('/api/speech/status')
    assert st.status_code == 200
    st_body = st.json()
    assert st_body['state'] == 'browser-fallback'
    assert st_body['available'] is False
    assert 'en-IN' in st_body['languages']

    # Disallowed cross-origin blocked with 403
    r_origin = client.post(
        '/api/speech/transcribe',
        content=b'fake-audio',
        headers={'Content-Type': 'audio/webm', 'Origin': 'https://evil.example.com'},
    )
    assert r_origin.status_code == 403

    # Non-audio content type blocked with 415
    r_ct = client.post('/api/speech/transcribe', content=b'hello', headers={'Content-Type': 'text/plain'})
    assert r_ct.status_code == 415

    # Empty audio blocked with 400
    r_empty = client.post('/api/speech/transcribe', content=b'', headers={'Content-Type': 'audio/webm'})
    assert r_empty.status_code == 400

    # Oversized payload blocked with 413
    monkeypatch.setattr('app.routes.speech.MAX_BYTES', 16)
    r_big = client.post('/api/speech/transcribe', content=b'0' * 32, headers={'Content-Type': 'audio/webm'})
    assert r_big.status_code == 413

    # Clean 503 when local model is unavailable (frontend falls back to Web Speech API)
    monkeypatch.setattr('app.routes.speech.MAX_BYTES', 8 * 1024 * 1024)
    r_unavail = client.post('/api/speech/transcribe', content=b'RIFF1234', headers={'Content-Type': 'audio/webm'})
    assert r_unavail.status_code == 503

    # Successful transcription path returns exact schema
    monkeypatch.setattr(
        'app.routes.speech.transcribe_audio_bytes',
        lambda payload, **kwargs: {'text': '6 nights in Japan from Bengaluru', 'provider': 'faster-whisper', 'model': 'faster-whisper-small', 'elapsedMs': 42},
    )
    r_ok = client.post(
        '/api/speech/transcribe',
        content=b'RIFF1234',
        headers={'Content-Type': 'audio/webm', 'X-Speech-Context': 'wanderline', 'X-Speech-Language': 'en-IN'},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()['text'] == '6 nights in Japan from Bengaluru'


@pytest.mark.parametrize('text,expected', [
    (
        'There are two of us flying from Mumbai to Dubai on 10 April 2027 for 5 nights, budget 2.5 lakh',
        ('BOM', 'United Arab Emirates', '2027-04-10', 5, 2, [], 250000),
    ),
    (
        'Flying out of Mumbai, heading to Bali on the 12th of April 2027 for 6 nights, 2 adults, 3 lakh',
        ('BOM', 'Indonesia', '2027-04-12', 6, 2, [], 300000),
    ),
    (
        'Leaving from Bangalore and landing in Tokyo on 10 April 2027 for 6 nights, 2 adults, 3.5 lakh',
        ('BLR', 'Japan', '2027-04-10', 6, 2, [], 350000),
    ),
    (
        'Japan from Bengaluru 10 April 2027 6 nights 2 adults and two children, 5 and 8 years old, budget 3.5 lakh',
        ('BLR', 'Japan', '2027-04-10', 6, 2, [5, 8], 350000),
    ),
    (
        'Singapore from Chennai 10 April 2027 4 nights 2 adults and 2 kids, 6 and 9, budget 2.5 lakh',
        ('MAA', 'Singapore', '2027-04-10', 4, 2, [6, 9], 250000),
    ),
    (
        'Thailand from Delhi 10 April 2027 5 nights 2 adults with a 6 and 9 year old, budget 2 lakh',
        ('DEL', 'Thailand', '2027-04-10', 5, 2, [6, 9], 200000),
    ),
    (
        'Japan from Delhi 10 Apr - 16 Apr 2027 2 adults budget 3.5 lakh',
        ('DEL', 'Japan', '2027-04-10', 6, 2, [], 350000),
    ),
    (
        'Bali from Mumbai 10 April 2027 5 nights 2 adults 300000',
        ('BOM', 'Indonesia', '2027-04-10', 5, 2, [], 300000),
    ),
    (
        'Mumbai se Dubai jaana hai, paanch raate, 12 April 2027, dho adults, budget dhai lakh.',
        ('BOM', 'United Arab Emirates', '2027-04-12', 5, 2, [], 250000),
    ),
    (
        'Delhi se Japan, 10 April 2027, 6 raathe, hum dono, budget, saadhe teen lakh, rupees.',
        ('DEL', 'Japan', '2027-04-10', 6, 2, [], 350000),
    ),
    (
        'From Chennai to Singapore, 10 April to 15 April 2027, two adults and two kids aged 5 and 8, under $2.5 lakh.',
        ('MAA', 'Singapore', '2027-04-10', 5, 2, [5, 8], 250000),
    ),
])
def test_audit_spoken_redteam_and_whisper_regressions(text, expected):
    r = parse_trip_request(text, CATALOG, date(2027, 4, 1))
    assert tuple(r['fields'].values()) == expected
    assert r['status'] == 'READY' and r['can_search'] is True
    for ent in r['entities']:
        a, b = ent['span']
        assert text[a:b] == ent['source_text']


def test_prism_api_accepts_live_demo_supported_date_range_and_comma_budget(client):
    # Regression: /api/prism/demo returns boolean has_dated_quotes inside supported_date_range
    r = client.post('/api/prism/parse-request', json={
        'text': '5 days in Kyoto starting 10 April 2027 for 2 adults, relaxed pace, street food, temples and nature, budget, 80,000, flexible cancellation.',
        'supported_date_range': {
            'min_date': '2027-04-01',
            'max_date': '2027-04-30',
            'reference_date': '2027-04-01',
            'dataset_profile': 'fixture',
            'has_dated_quotes': False,
        },
    })
    assert r.status_code == 200
    patch = r.json()['patch']
    assert patch['destination'] == 'Kyoto'
    assert patch['days'] == 5
    assert patch['adults'] == 2
    assert patch['budget'] == 80000
    assert patch['pace'] == 'relaxed'
    assert patch['flexible_cancellation'] is True

    # Standalone pace + bare ungrouped budget + trailing comma
    r2 = client.post('/api/prism/parse-request', json={
        'text': '4 days in Bali, 2 adults, 65000, hiking, snorkeling and surfing, active',
    })
    assert r2.status_code == 200
    p2 = r2.json()['patch']
    assert p2['destination'] == 'Bali'
    assert p2['budget'] == 65000
    assert p2['pace'] == 'active'
    assert 'adventure' in p2['interests']

    # Unseeded destination produces clarification candidates rather than silent drop
    r3 = client.post('/api/prism/parse-request', json={
        'text': '5 days in Kyoto',
        'available_destinations': ['Bali'],
    })
    assert r3.status_code == 200
    assert any(i['code'] == 'UNSUPPORTED_LOCATION' and i['candidates'] == ['Bali'] for i in r3.json()['issues'])


@pytest.mark.parametrize('text,expected', [
    (
        "I want to have a trip to Japan for like six nights, I'm going with my family, my family includes me, my brother and my parents, but all of us are adults, I want it under the budget of 3.5 lakhs and it works.",
        {'country': 'Japan', 'nights': 6, 'adults': 4, 'child_ages': [], 'budget': 350000},
    ),
    (
        "Hey so I'm looking to take a nice holiday to Bali from Mumbai around 10 April 2027 for about 5 nights, it's just me and my wife, trying to keep the budget under 2.5 lakhs.",
        {'departure': 'BOM', 'country': 'Indonesia', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 250000},
    ),
    (
        "I'm going to Japan.",
        {'country': 'Japan', 'budget': None},
    ),
    (
        "I need to book a holiday to Japan, landing at 10 a.m. on 10 April 2027 from Bengaluru for 6 nights, 2 adults, no budget yet.",
        {'departure': 'BLR', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 2, 'child_ages': [], 'budget': None},
    ),
    (
        "We're looking to visit Thailand from Chennai starting 11 April 2027, staying 6 nights, we want to stay at a grand hotel, 2 adults and our 7 year old kid, budget 3 lakhs.",
        {'departure': 'MAA', 'country': 'Thailand', 'start_date': '2027-04-11', 'nights': 6, 'adults': 2, 'child_ages': [7], 'budget': 300000},
    ),
    (
        "So yeah I'm flying from Delhi, wait no from Mumbai to Japan on 10 April 2027 for 6 nights, 2 adults, budget 3.5 lakh.",
        {'departure': 'BOM', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 2, 'child_ages': [], 'budget': 350000},
    ),
    (
        "We want to go to Bali, no actually Japan, from Bengaluru on 10 April 2027, 6 nights, 2 adults, 3.5 lakh.",
        {'departure': 'BLR', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 2, 'child_ages': [], 'budget': 350000},
    ),
    (
        "We're not going to Bali, we want to go to Thailand from Mumbai on 10 April 2027 for 5 nights, 2 adults, 2 lakh.",
        {'departure': 'BOM', 'country': 'Thailand', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 200000},
    ),
    (
        "Um so there are four of us, all adults, we want to fly from Bangalore to Japan on the 10th of April 2027 for 6 nights, don't want to spend more than 4 lakhs.",
        {'departure': 'BLR', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 4, 'child_ages': [], 'budget': 400000},
    ),
    (
        "I'll be leaving from Chennai to visit Singapore on 11 April 2027, staying for 4 nights, it's just me, keep the total cost below 1.8 lakhs.",
        {'departure': 'MAA', 'country': 'Singapore', 'start_date': '2027-04-11', 'nights': 4, 'adults': 1, 'child_ages': [], 'budget': 180000},
    ),
    (
        "I'm traveling with my partner and my mother to Japan from Chennai on 10 April 2027 for 6 nights, everyone is an adult, budget 4.5 lakh.",
        {'departure': 'MAA', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 3, 'child_ages': [], 'budget': 450000},
    ),
])
def test_conversational_english_contractions_infinitives_companions_and_self_corrections(text, expected):
    r = parse_trip_request(text, CATALOG, date(2027, 4, 1), mode='live_fill')
    for field, val in expected.items():
        assert r['fields'][field] == val, f'{field}: got {r["fields"][field]!r}, expected {val!r}; issues={r["issues"]}'
    assert not any(i['code'] == 'UNSUPPORTED_LOCATION' for i in r['issues'])


def test_prism_conversational_english_contractions_and_companions():
    r = parse_prism_request(
        "Hey I'm planning a 4-day Bali holiday starting 12 April 2027, it's me, my wife and my brother, all adults, budget is like 75,000, we want wellness spas and beaches, slow pace.",
        reference_date=date(2027, 4, 1),
    )
    assert r['patch']['destination'] == 'Bali'
    assert r['patch']['start_date'] == '2027-04-12'
    assert r['patch']['days'] == 4
    assert r['patch']['adults'] == 3
    assert r['patch']['budget'] == 75000
    assert r['patch']['pace'] == 'relaxed'
    assert {'nature', 'wellness'}.issubset(set(r['patch']['interests']))


def test_concierge_conversational_prompts_and_flexible_dates_heatmap_flow(client):
    # Turn 1: user gives Japan, 6 nights, family of 4 adults, 3.5 lakh (no departure or date yet)
    r1 = client.post('/api/parse-trip-request', json={
        'text': "I want to have a trip to Japan for like six nights, I'm going with my family, my family includes me, my brother and my parents, but all of us are adults, I want it under the budget of 3.5 lakhs",
        'mode': 'live_fill',
        'current_form': {'departure': '', 'country': '', 'start_date': '', 'nights': '', 'adults': '', 'child_ages': '', 'budget': ''},
    })
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1['patch'] == {'country': 'Japan', 'nights': 6, 'adults': 4, 'child_ages': [], 'budget': 350000}
    assert 'leave from' in b1['concierge_reply'].lower()
    assert any(p.get('value') == 'BLR' for p in b1['quick_picks'])

    # Turn 2: user replies "from Bengaluru" -> Clara asks about date & offers flexible date prices!
    r2 = client.post('/api/parse-trip-request', json={
        'text': 'from Bengaluru',
        'mode': 'live_fill',
        'current_form': {'departure': '', 'country': 'Japan', 'start_date': '', 'nights': '6', 'adults': '4', 'child_ages': '', 'budget': '350000'},
    })
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2['patch'] == {'departure': 'BLR'}
    assert b2['ui_action'] == 'OFFER_PRICE_LANDSCAPE'
    assert 'flexible date prices' in b2['concierge_reply'].lower()

    # Turn 3: user says "I'm flexible with the dates" -> triggers automatic OPEN_PRICE_LANDSCAPE!
    r3 = client.post('/api/parse-trip-request', json={
        'text': "I'm flexible with the dates",
        'mode': 'live_fill',
        'current_form': {'departure': 'BLR', 'country': 'Japan', 'start_date': '', 'nights': '6', 'adults': '4', 'child_ages': '', 'budget': '350000'},
    })
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3['intent'] == 'PLAN_HOLIDAY'
    assert b3['flexible_dates'] is True
    assert b3['ui_action'] == 'OPEN_PRICE_LANDSCAPE'
    assert 'opening the flexible date prices' in b3['concierge_reply'].lower()


def test_speech_speak_endpoint_security_validation_and_audio_response(client, monkeypatch):
    monkeypatch.delenv('SPEECH_UPSTREAM_URL', raising=False)
    monkeypatch.setenv('SPEECH_INPROCESS', 'off')
    monkeypatch.setattr(speech_service, '_tts_init_checked', False)
    monkeypatch.setattr(speech_service, '_tts_state', 'browser-fallback')
    monkeypatch.setattr(speech_service, '_kokoro', None)
    speech_service._tts_cache.clear()

    # Cross-origin blocked with 403
    r_origin = client.post('/api/speech/speak', json={'text': 'Hello'}, headers={'Origin': 'https://evil.example.com'})
    assert r_origin.status_code == 403

    # Empty / unknown-field payloads rejected with 422
    assert client.post('/api/speech/speak', json={'text': '   '}).status_code == 422
    assert client.post('/api/speech/speak', json={'text': 'Hello', 'extra': 1}).status_code == 422

    # Clean 503 when local TTS unavailable
    assert client.post('/api/speech/speak', json={'text': 'Hello'}).status_code == 503

    # Successful synthesis returns WAV audio bytes with headers
    monkeypatch.setattr(
        'app.routes.speech.synthesize_speech_bytes',
        lambda text, **kwargs: (b'RIFF0000WAVE', 'audio/wav', {'provider': 'kokoro-onnx', 'voice': 'velvet_british', 'elapsedMs': 18}),
    )
    r_ok = client.post('/api/speech/speak', json={'text': 'Lovely, Japan for six nights.', 'voice': 'velvet_british'})
    assert r_ok.status_code == 200
    assert r_ok.headers['content-type'].startswith('audio/wav')
    assert r_ok.headers['x-tts-provider'] == 'kokoro-onnx'
    assert r_ok.content == b'RIFF0000WAVE'


def test_spoken_self_correction_and_multi_turn_flexible_dates_memory(client):
    # User's real spoken utterance: casual "six days ... probably for six nights",
    # "family of four ... all of us are adults", "don't have any date preferences",
    # and spoken budget self-correction "4k, sorry, four lakhs".
    r1 = client.post('/api/parse-trip-request', json={
        'text': (
            "Hi, I want to go to Japan for six days with my family of four, "
            "my brother, my mother, my father, and me. All of us are adults. "
            "I don't have any date preferences, probably for six nights. "
            "My budget is 4k, sorry, four lakhs. Yes."
        ),
        'mode': 'live_fill',
        'current_form': {},
    })
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1['patch'] == {'country': 'Japan', 'nights': 6, 'adults': 4, 'child_ages': [], 'budget': 400000}
    assert b1['flexible_dates'] is True
    assert b1['ui_action'] == 'OFFER_PRICE_LANDSCAPE'
    assert not [i for i in b1['issues'] if i['code'] != 'MISSING_FIELD']
    assert 'leave from' in b1['concierge_reply'].lower()

    # Turn 2: User only answers "Bengaluru" -> remembers flexible_dates=True and opens heatmap automatically!
    r2 = client.post('/api/parse-trip-request', json={
        'text': 'Bengaluru',
        'mode': 'live_fill',
        'current_form': {
            **b1['merged_fields'],
            'flexible_dates': b1['flexible_dates'],
            'last_ui_action': b1['ui_action'],
        },
    })
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2['patch'] == {'departure': 'BLR'}
    assert b2['ui_action'] == 'OPEN_PRICE_LANDSCAPE'
    assert 'opening the flexible date prices' in b2['concierge_reply'].lower()

    # Affirmative reply ("Yes please") right after Clara offered flexible date prices also opens heatmap
    r_yes = client.post('/api/parse-trip-request', json={
        'text': 'Yes please',
        'mode': 'live_fill',
        'current_form': {
            'departure': 'BLR', 'country': 'Japan', 'start_date': '',
            'nights': '6', 'adults': '4', 'child_ages': '', 'budget': '400000',
            'last_ui_action': 'OFFER_PRICE_LANDSCAPE',
        },
    })
    assert r_yes.status_code == 200
    assert r_yes.json()['ui_action'] == 'OPEN_PRICE_LANDSCAPE'


@pytest.mark.parametrize('text,expected', [
    ('5 nights, sorry, 6 nights in Thailand from Delhi, oops, Bengaluru for 2 adults, budget 2.5 lakh',
     {'departure': 'BLR', 'country': 'Thailand', 'nights': 6, 'adults': 2, 'budget': 250000}),
    ('To Bali, I mean Japan, for 4 nights from Mumbai, 2 adults, scratch that, 4 adults, budget 3 lakh',
     {'departure': 'BOM', 'country': 'Japan', 'nights': 4, 'adults': 4, 'budget': 300000}),
    ('Starting 10 April, sorry, 15 April in Singapore from Chennai for 4 nights, 2 adults, 1.8 lakh',
     {'departure': 'MAA', 'country': 'Singapore', 'start_date': '2027-04-15', 'nights': 4, 'adults': 2, 'budget': 180000}),
    ('Trip to Japan with my family of four, all of us are adults, 6 nights, budget 3.5 lakh',
     {'country': 'Japan', 'nights': 6, 'adults': 4, 'child_ages': [], 'budget': 350000}),
])
def test_self_correction_and_family_adults_variants(text, expected):
    res = parse_trip_request(text, load_catalog(), mode='live_fill', current_form={})
    for k, v in expected.items():
        assert res['patch'].get(k) == v, f'Failed on "{text}": {res["patch"]} / {res["issues"]}'
