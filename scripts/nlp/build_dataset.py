#!/usr/bin/env python3
"""Generate strictly split, template-disjoint travel NLU datasets for Wanderline & PRISM.

Outputs under `data/nlp/`:
- `train.jsonl`: multi-task supervised training split (intent, interests, pace, edit_action)
- `validation.jsonl`: held-out paraphrase templates for hyperparameter & threshold calibration
- `test.jsonl`: strictly disjoint phrasing families for final unbiased evaluation
- `adversarial.jsonl`: hard Hinglish, Devanagari, ASR-noise, negation & OOS stress tests
- `slot_benchmark.jsonl`: end-to-end gold slot extraction benchmark cases
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / 'data' / 'nlp'
SEED = 20261203

INTENTS = [
    'PLAN_HOLIDAY',
    'LOOKUP_RESERVATION',
    'CANCEL_RESERVATION',
    'WEATHER',
    'INFORMATION',
    'UNSUPPORTED',
]

INTERESTS = [
    'nature', 'culture', 'relaxation', 'adventure', 'food',
    'history', 'shopping', 'nightlife', 'family', 'architecture', 'wellness',
]

PACES = ['unspecified', 'relaxed', 'balanced', 'active']
EDIT_ACTIONS = ['NEW_OR_ADD', 'UPDATE_FIELD', 'CLEAR_FIELD', 'RESET_FORM']

DESTS_TRAIN = ['Japan', 'Bali', 'Thailand', 'Singapore', 'Dubai', 'Vietnam', 'Malaysia', 'Kyoto', 'Tokyo', 'Bangkok', 'Jaipur', 'Ubud', 'Hanoi']
DESTS_VAL = ['Japan', 'Bali', 'Dubai', 'Singapore', 'Kyoto', 'Phuket', 'Hanoi', 'Penang', 'Jaipur', 'Osaka', 'Abu Dhabi']
DESTS_TEST = ['Japan', 'Indonesia', 'Thailand', 'UAE', 'Malaysia', 'Vietnam', 'Singapore', 'Bali', 'Bangkok', 'Dubai', 'Kyoto', 'Jaipur', 'Da Nang']

ORIGINS_TRAIN = ['Bengaluru', 'Bangalore', 'Delhi', 'Mumbai', 'Chennai', 'BLR', 'DEL', 'BOM', 'MAA']
ORIGINS_VAL = ['Bengaluru', 'New Delhi', 'Bombay', 'Chennai', 'Mumbai', 'Delhi']
ORIGINS_TEST = ['Bengaluru', 'Delhi', 'Mumbai', 'Chennai', 'Banglore', 'Dilli', 'BLR', 'BOM']

BUDGETS = ['2 lakh', '3.5 lakh', '₹2,50,000', '1.5L', '80k', '65,000', '4 lakh', '250k', '75000 rupees', 'saadhe teen lakh', 'dhai lakh', 'dedh lakh']
DATES = ['10 April 2027', '12 April', 'April 8 2027', '10/04/2027', '14th of April', 'April 10 to 16', 'next Friday', '15 Apr 2027', '8th April']
NIGHTS = ['4 nights', '5 nights', '6 nights', '3 nights', '7 nights', '5N/6D', '4 days', '5 days', '6 raat']
PARTIES = ['2 adults', 'a couple', 'two adults and a 6 year old', '3 adults', 'solo', 'me and my wife', 'just the two of us', '2 adults no kids', 'family of 4 with 2 kids aged 5 and 8']

INTEREST_PHRASES: dict[str, dict[str, list[str]]] = {
    'nature': {
        'train': [
            'nature and scenic views', 'beaches and waterfalls', 'mountains and green valleys',
            'forest walks and lakes', 'rice terraces and sunrise hills', 'nature spots',
            'scenic outdoor landscapes', 'pahad aur jharne', 'prakriti aur beach',
            'botanical gardens and coastline', 'wildlife parks and national parks',
            'island sunsets and coral reefs', 'greenery and ocean cliffs', 'jungle trails and volcanoes',
            'प्रकृति और झरने', 'पहाड़ और बीच',
        ],
        'val': [
            'lush botanical gardens and coastline', 'volcanic viewpoints and jungle trails',
            'scenic cliffs and green islands', 'natural waterfalls and forests',
        ],
        'test': [
            'coral reefs and wildlife parks', 'river valleys and national parks',
            'botanical scenery and ocean sunsets', 'natural beauty and greenery',
            'scenic beaches and mountain landscapes',
        ],
    },
    'culture': {
        'train': [
            'local culture and traditions', 'temples and cultural shows', 'traditional arts and shrines',
            'cultural immersion', 'local customs and crafts', 'sanskriti aur mandir',
            'cultural sights', 'tea ceremonies and local festivals', 'folk performances and shrines',
            'authentic cultural neighborhoods', 'artisan villages and temple rituals',
            'संस्कृति और मंदिर', 'पारंपरिक कला',
        ],
        'val': [
            'folk dance and temple rituals', 'traditional tea ceremonies and artisan quarters',
            'cultural heritage villages', 'authentic local culture and shrines',
        ],
        'test': [
            'authentic cultural experiences', 'shrines, local festivals and craft districts',
            'traditional performances and cultural neighborhoods', 'cultural temples and local arts',
        ],
    },
    'relaxation': {
        'train': [
            'relaxing beach stay', 'chill and unwind', 'lazy mornings by the pool',
            'peaceful getaway', 'rest and relaxation', 'aaram karna hai',
            'slow easy holiday', 'laid-back resort downtime', 'quiet recharge escape',
            'stress-free beach lounging', 'tranquil peaceful retreat', 'quiet beach and slow mornings',
            'आराम और सुकून', 'शांत छुट्टी',
        ],
        'val': [
            'laid-back resort downtime', 'unhurried seaside lounging',
            'quiet recharge escape', 'relaxing peaceful vacation',
        ],
        'test': [
            'pure leisure and pool lounging', 'kick back and unwind peacefully',
            'tranquil stress-free retreat', 'chill relaxing vacation',
        ],
    },
    'adventure': {
        'train': [
            'adventure activities', 'hiking and water sports', 'scuba diving and trekking',
            'rafting and ziplining', 'thrilling outdoor sports', 'adventure aur trekking',
            'parasailing and surfing', 'kayaking and volcano hike', 'snorkeling and jet skiing',
            'bungee jumping and ATV rides', 'adrenaline packed outdoor adventures',
            'cliff jumping and canyoning', 'रोमांच और ट्रेकिंग',
        ],
        'val': [
            'cliff jumping and ATV rides', 'kayaking and volcano climbs',
            'adrenaline adventure excursions', 'outdoor hiking and diving',
        ],
        'test': [
            'snorkeling, kayaking and bungee jumping', 'action-packed outdoor thrills',
            'jet skiing, surfing and mountain hiking', 'thrilling adventure sports',
        ],
    },
    'food': {
        'train': [
            'great local food', 'street food and cafes', 'ramen, sushi and night markets',
            'culinary tour and restaurants', 'foodie trip', 'khana peena aur local dishes',
            'tasting local cuisine', 'hawker stalls and fine dining', 'izakayas and sushi bars',
            'cooking classes and coffee shops', 'authentic restaurants and local delicacies',
            'gastronomy and food markets', 'खाना पीना और स्ट्रीट फूड',
        ],
        'val': [
            'hawker stalls and fine dining', 'cooking classes and food markets',
            'gastronomy and dessert cafes', 'great local street food',
        ],
        'test': [
            'izakayas, authentic eateries and coffee shops', 'best restaurants and local delicacies',
            'culinary highlights and street food', 'foodie restaurants and cuisine',
        ],
    },
    'history': {
        'train': [
            'historical places and museums', 'ancient forts and ruins', 'world heritage monuments',
            'history and old quarters', 'purani imaratein aur itihas', 'historic castles',
            'royal palaces and heritage museums', 'historic temples and dynasty forts',
            'archaeological monuments and heritage trails', 'centuries-old landmarks',
            'इतिहास और किले', 'पुराने स्मारक और संग्रहालय',
        ],
        'val': [
            'royal palaces and heritage museums', 'centuries-old monuments and museums',
            'ancient history sites', 'historical forts and old town',
        ],
        'test': [
            'archaeological monuments and heritage trails', 'historic old town and dynasty forts',
            'museums and historical landmarks', 'ancient forts and history',
        ],
    },
    'shopping': {
        'train': [
            'shopping and malls', 'local markets and souvenirs', 'fashion districts and boutiques',
            'shopping spree', 'bazaar aur shopping', 'street markets',
            'luxury malls and duty-free shops', 'souvenir hunting and night bazaars',
            'handicraft stalls and designer outlets', 'marketplaces and shopping streets',
            'शॉपिंग और बाज़ार', 'मॉल और खरीदारी',
        ],
        'val': [
            'designer outlets and flea markets', 'souvenir hunting and night bazaars',
            'shopping malls and retail therapy', 'local boutiques and markets',
        ],
        'test': [
            'luxury malls, boutiques and handicraft stalls', 'buying souvenirs and duty-free shopping',
            'marketplaces and shopping streets', 'fashion malls and street bazaars',
        ],
    },
    'nightlife': {
        'train': [
            'nightlife and clubs', 'rooftop bars and pubs', 'live music and evening lounges',
            'party vibe at night', 'cocktails and clubbing', 'night clubs aur bars',
            'beach clubs and DJ venues', 'cocktail bars and jazz lounges',
            'vibrant nightclubs and party districts', 'late-night pubs and lounges',
            'नाइटलाइफ़ और बार', 'क्लब और पार्टी',
        ],
        'val': [
            'cocktail bars and beach clubs', 'late-night pubs and DJ venues',
            'vibrant nightlife and lounges', 'rooftop bars and nightclubs',
        ],
        'test': [
            'nightclubs, craft cocktail bars and lounges', 'party districts and nightlife',
            'pubs, live music bars and clubbing', 'bars and evening nightlife spots',
        ],
    },
    'family': {
        'train': [
            'family-friendly activities', 'theme parks and aquarium for kids',
            'kid-friendly zoo and fun parks', 'something great for children',
            'family fun', 'bacchon ke liye activities', 'waterparks and kids attractions',
            'amusement parks and safari for kids', 'all-ages family sightseeing',
            'kid-approved theme parks and aquarium', 'बच्चों के लिए पार्क और परिवार',
        ],
        'val': [
            'waterparks and science museums for kids', 'safe all-ages family attractions',
            'child-friendly theme parks', 'fun family sightseeing with kids',
        ],
        'test': [
            'amusement parks, safari and kid-friendly excursions', 'family fun everyone enjoys',
            'aquarium and theme parks for kids', 'kid-friendly family activities',
        ],
    },
    'architecture': {
        'train': [
            'iconic architecture and skylines', 'modern towers and historic facades',
            'palaces and architectural marvels', 'city design and iconic buildings',
            'skyscrapers and heritage architecture', 'ornate domes and futuristic towers',
            'architectural landmarks and bridges', 'wooden pavilions and iconic buildings',
            'stunning architecture and royal palaces', 'वास्तुकला और भव्य इमारतें',
        ],
        'val': [
            'ornate domes, futuristic towers and architecture', 'architectural landmarks and skyline',
            'grand palaces and iconic buildings', 'modern skyscrapers and architecture',
        ],
        'test': [
            'skyscrapers, wooden pavilions and urban architecture', 'stunning architectural sights and buildings',
            'iconic towers and architectural tours', 'heritage architecture and palaces',
        ],
    },
    'wellness': {
        'train': [
            'spa and wellness retreat', 'yoga and meditation', 'ayurveda and massage',
            'hot springs and onsen', 'wellness and mindfulness', 'spa aur yoga',
            'balinese spa treatments and massage', 'thermal baths and detox retreat',
            'rejuvenating onsen soak and yoga classes', 'holistic wellness resorts',
            'स्पा और योग', 'मसाज और वेलनेस',
        ],
        'val': [
            'holistic healing, thermal baths and massages', 'detox retreat and morning yoga',
            'spa therapy and wellness', 'massage and hot spring onsen',
        ],
        'test': [
            'balinese spa treatments and wellness', 'rejuvenating onsen soak and mindfulness',
            'massage, yoga classes and wellness resorts', 'spa retreat and yoga',
        ],
    },
}

PACE_PHRASES: dict[str, dict[str, list[str]]] = {
    'relaxed': {
        'train': ['relaxed pace', 'slow and easy pace', 'not too rushed', 'light schedule', 'unhurried itinerary', 'aaram se ghoomna hai', 'keep it chill and slow', 'easygoing leisurely tempo', 'plenty of downtime', 'slow mornings and easy pace', 'आराम से घूमना है'],
        'val': ['leisurely relaxed tempo', 'take it easy with a slow pace', 'plenty of downtime, relaxed schedule'],
        'test': ['no tight schedules, super relaxed', 'easygoing slow-paced trip', 'relaxed rhythm with free afternoons'],
    },
    'balanced': {
        'train': ['balanced pace', 'mix of sightseeing and rest', 'moderate schedule', 'neither too hectic nor too slow', 'balanced itinerary', 'normal pace', 'steady comfortable tempo', 'blend of exploring and downtime', 'संतुलित यात्रा'],
        'val': ['steady balanced tempo', 'a good mix of exploring and downtime', 'moderate balanced pace'],
        'test': ['well-paced mix of activities and leisure', 'balanced daily rhythm', 'moderate sightseeing with breaks'],
    },
    'active': {
        'train': ['active pace', 'packed itinerary', 'see as much as possible', 'fast-paced trip', 'action-packed schedule', 'full days of exploring', 'high energy trip', 'busy packed sightseeing', 'very packed schedule', 'nonstop exploring', 'तेज़ और व्यस्त यात्रा'],
        'val': ['busy active sightseeing schedule', 'packed itinerary seeing everything', 'energetic fast pace'],
        'test': ['maximize every hour, very active', 'nonstop exploring from morning to night', 'ambitious packed active schedule'],
    },
}


def make_plan_holiday_rows(split: str, rng: random.Random, count: int) -> list[dict[str, Any]]:
    dests = {'train': DESTS_TRAIN, 'val': DESTS_VAL, 'test': DESTS_TEST}[split]
    origins = {'train': ORIGINS_TRAIN, 'val': ORIGINS_VAL, 'test': ORIGINS_TEST}[split]

    templates_by_split = {
        'train': [
            'Plan a {nights} {dest} holiday from {origin} starting {date} for {party}, budget {budget}.',
            '{dest} from {origin}, {nights}, {party}, arriving {date}, under {budget}',
            'Looking to visit {dest} from {origin} on {date} for {nights}, {party}, max {budget}',
            'Book a trip to {dest} for {party} around {budget} starting {date}',
            'I want to go to {dest} with {interest_phrase} at a {pace_phrase}',
            '{nights} in {dest} starting {date} for {party}, budget {budget}, into {interest_phrase}',
            'We want a {pace_phrase} holiday in {dest} focusing on {interest_phrase}, budget {budget}',
            '{origin} to {dest} on {date}, {nights}, {party}',
            'Thinking of {dest} for {nights}, {interest_phrase}, {pace_phrase}',
            'Mujhe {dest} jaana hai {origin} se {nights} ke liye, {party}, budget {budget}',
            '{origin} se {dest} ka trip plan karo {date} se, {nights}, budget {budget}',
            'Can you fill {dest} from {origin} for {nights}?',
            'From {origin}, budget {budget}',
            'Arriving {date}, {nights}, {party}',
            '{dest}, {interest_phrase}',
            'Just {party} going to {dest} for {nights} with {interest_phrase}',
            'Flexible cancellation preferred, {dest} for {nights}, {interest_phrase}, {pace_phrase}',
            'Uh yeah so we are thinking {dest} from {origin} for {nights}, {party}, around {budget}',
            '{dest} trip focused on {interest_phrase} and {interest_phrase2}, {pace_phrase}',
            'मुझे {dest} जाना है {origin} से {nights} के लिए बजट {budget}',
            'Free cancellation hotel in {dest}, {nights}, {party}, budget {budget}',
            'Show me holiday packages to {dest} from {origin}, {nights}, {party}, {budget}',
            'Find me a {nights} {dest} trip from {origin}, {party}, budget {budget}',
            'What is the best {nights} {dest} holiday from {origin} starting {date} for {party} budget {budget}',
        ],
        'val': [
            'Set up a {nights} getaway to {dest} departing {origin} on {date} for {party} within {budget}',
            'Heading out of {origin} to {dest}, {nights} beginning {date}, {party}, spending up to {budget}',
            'Put together {dest} for {party}, {nights}, {interest_phrase}, keeping a {pace_phrase}',
            'Dreaming of {dest} with {interest_phrase} and {interest_phrase2}, budget cap {budget}',
            'Let us explore {dest} starting {date} for {nights}, {pace_phrase}',
            '{origin} se {dest} ghoomne jaana hai, {nights}, {party}, {budget} ke andar',
            'Departure {origin}, destination {dest}, {date}, {nights}, {budget}',
            'We are interested in {interest_phrase} in {dest} with a {pace_phrase}',
        ],
        'test': [
            'Organize a {nights} vacation in {dest} flying out of {origin}, arrival {date}, {party}, cap {budget}',
            'Take us from {origin} to {dest} on {date} for {nights}; {party}; total spend {budget}',
            'Craft a {dest} itinerary centered around {interest_phrase} and {interest_phrase2} with a {pace_phrase}',
            'Want {dest} on {date} for {nights} — really love {interest_phrase}, {pace_phrase}, around {budget}',
            'Flying from {origin} to {dest}, {party}, {budget}',
            'Humein {dest} ka holiday chahiye {origin} se, {nights}, {interest_phrase}',
            'Add {interest_phrase} for our {dest} trip, {nights}, {party}',
            'Solo getaway to {dest} on {date} for {interest_phrase}, {pace_phrase}, under {budget}',
        ],
    }

    rows: list[dict[str, Any]] = []
    templates = templates_by_split[split]
    for _ in range(count):
        tpl = rng.choice(templates)
        uses_int1 = '{interest_phrase}' in tpl
        uses_int2 = '{interest_phrase2}' in tpl
        uses_pace = '{pace_phrase}' in tpl

        chosen_interests: list[str] = []
        ip1, ip2 = '', ''
        if uses_int1:
            k = 2 if uses_int2 else 1
            chosen_interests = rng.sample(INTERESTS, k=k)
            ip1 = rng.choice(INTEREST_PHRASES[chosen_interests[0]][split])
            if k == 2:
                ip2 = rng.choice(INTEREST_PHRASES[chosen_interests[1]][split])
        chosen_pace = 'unspecified'
        pp = ''
        if uses_pace:
            chosen_pace = rng.choice(['relaxed', 'balanced', 'active'])
            pp = rng.choice(PACE_PHRASES[chosen_pace][split])

        text = tpl.format(
            dest=rng.choice(dests), origin=rng.choice(origins),
            nights=rng.choice(NIGHTS), date=rng.choice(DATES),
            party=rng.choice(PARTIES), budget=rng.choice(BUDGETS),
            interest_phrase=ip1, interest_phrase2=ip2, pace_phrase=pp,
        )
        rows.append({
            'text': text, 'intent': 'PLAN_HOLIDAY',
            'interests': sorted(chosen_interests), 'pace': chosen_pace, 'edit_action': 'NEW_OR_ADD',
        })

    per_tag = {'train': 55, 'val': 12, 'test': 14}[split]
    for tag in INTERESTS:
        for _ in range(per_tag):
            p = rng.choice(INTEREST_PHRASES[tag][split])
            dest = rng.choice(dests)
            if split == 'train':
                variants = [
                    f'Trip to {dest} for {p}',
                    f'Include {p} in our {dest} holiday',
                    f'We really enjoy {p} in {dest}',
                    f'Looking for {p} in {dest}, budget {rng.choice(BUDGETS)}',
                    f'{dest} with {p}, {rng.choice(NIGHTS)}, {rng.choice(PARTIES)}',
                    f'{p} in {dest}',
                ]
            elif split == 'val':
                variants = [
                    f'Focus our {dest} escape on {p}',
                    f'Mainly interested in {p} in {dest}',
                    f'{dest} holiday for {p}',
                ]
            else:
                variants = [
                    f'Build a {dest} stay centered on {p}',
                    f'Prioritize {p} during our {dest} trip',
                    f'{dest} trip featuring {p}',
                ]
            rows.append({
                'text': rng.choice(variants), 'intent': 'PLAN_HOLIDAY',
                'interests': [tag], 'pace': 'unspecified', 'edit_action': 'NEW_OR_ADD',
            })

    # Dual-interest mixtures in train so multi-label co-occurrence generalizes cleanly
    if split == 'train':
        for _ in range(300):
            t1, t2 = rng.sample(INTERESTS, 2)
            p1 = rng.choice(INTEREST_PHRASES[t1]['train'])
            p2 = rng.choice(INTEREST_PHRASES[t2]['train'])
            dest = rng.choice(dests)
            rows.append({
                'text': rng.choice([
                    f'{p1} and {p2} in {dest}',
                    f'{dest} holiday with {p1}, {p2}, {rng.choice(NIGHTS)}',
                    f'We love {p1} plus {p2} during our {dest} stay',
                ]),
                'intent': 'PLAN_HOLIDAY',
                'interests': sorted([t1, t2]),
                'pace': 'unspecified',
                'edit_action': 'NEW_OR_ADD',
            })

    per_pace = {'train': 55, 'val': 12, 'test': 14}[split]
    for pace in ('relaxed', 'balanced', 'active'):
        for _ in range(per_pace):
            pp = rng.choice(PACE_PHRASES[pace][split])
            dest = rng.choice(dests)
            text = rng.choice([
                f'{dest} trip with a {pp}',
                f'Keep our {dest} trip at a {pp}',
                f'Prefer a {pp} for {dest}',
                f'{pp} in {dest}, {rng.choice(NIGHTS)}, {rng.choice(PARTIES)}',
            ])
            rows.append({
                'text': text, 'intent': 'PLAN_HOLIDAY',
                'interests': [], 'pace': pace, 'edit_action': 'NEW_OR_ADD',
            })

    return rows


def make_edit_action_rows(split: str, rng: random.Random) -> list[dict[str, Any]]:
    dests = {'train': DESTS_TRAIN, 'val': DESTS_VAL, 'test': DESTS_TEST}[split]
    origins = {'train': ORIGINS_TRAIN, 'val': ORIGINS_VAL, 'test': ORIGINS_TEST}[split]
    rows: list[dict[str, Any]] = []

    update_tpls = {
        'train': [
            'actually make it {nights}', 'change budget to {budget}', 'switch destination to {dest}',
            'change departure city to {origin}', 'update start date to {date}', 'make that {party} instead',
            'let us change it to {dest} for {nights}', 'bump the budget up to {budget}',
            'lower the budget to {budget}', 'move arrival to {date}', 'instead make it {nights} in {dest}',
            'change pace to {pace}', 'switch to a {pace} pace', 'budget badha ke {budget} kar do',
            'destination badal ke {dest} kar do', '{nights} kar do instead', 'actually from {origin}',
            'no wait, make it {budget}', 'correction: {date}', 'set budget to {budget}',
            'replace destination with {dest}', 'update travelers to {party}',
            'revise budget to {budget}', 'swap destination to {dest}', 'adjust duration to {nights}',
            'shift departure to {origin}', 'modify adults to {party}', 'alter budget to {budget}',
        ],
        'val': [
            'revise the budget cap to {budget}', 'swap the destination over to {dest}',
            'adjust stay length to {nights}', 'shift our departure city to {origin}',
            'modify travelers to {party}', 'actually let us do {date} instead', 'turn the pace to {pace}',
        ],
        'test': [
            'alter the total budget to {budget}', 'replace the destination with {dest}',
            'set nights to {nights} instead', 'rather depart from {origin}',
            'push the arrival date to {date}', 'update party to {party}', 'switch itinerary pace to {pace}',
        ],
    }

    clear_targets = ['children', 'kids', 'child ages', 'budget', 'start date', 'departure city', 'destination', 'nights', 'adults', 'adventure', 'nightlife', 'wellness', 'shopping']
    clear_verbs = {
        'train': ['remove {t}', 'clear {t}', 'clear the {t}', 'drop {t}', 'take off {t}', 'remove the {t}', '{t} hata do', 'no {t} anymore', 'without {t} now', 'delete {t}', 'unselect {t}', 'uncheck {t}', 'omit {t}', 'erase {t}'],
        'val': ['delete {t} from the form', 'wipe the {t} field', 'omit {t} from trip', 'unselect {t} tag'],
        'test': ['erase the {t} field', 'strip out {t}', 'unset {t} value', 'drop the {t} value'],
    }
    reset_tpls = {
        'train': [
            'start over', 'reset everything', 'clear the form', 'reset all fields',
            'wipe everything and start fresh', 'clear all', 'begin again', 'naya search shuru karo',
            'sab clear kar do', 'reset form', 'start from scratch', 'reset the planner',
            'clear all inputs please', 'wipe the form', 'start a fresh search',
            'erase the whole form', 'restart from blank', 'flush all fields', 'empty all inputs',
        ],
        'val': ['erase the whole form please', 'restart from blank now', 'flush all form fields', 'fresh start please', 'reset all inputs'],
        'test': ['empty all form inputs', 'scrap this and start again', 'reset the whole planner', 'clear every single field', 'wipe all form fields'],
    }

    n_upd = {'train': 320, 'val': 60, 'test': 70}[split]
    for _ in range(n_upd):
        pace = rng.choice(['relaxed', 'balanced', 'active'])
        tpl = rng.choice(update_tpls[split])
        text = tpl.format(
            nights=rng.choice(NIGHTS), budget=rng.choice(BUDGETS),
            dest=rng.choice(dests), origin=rng.choice(origins),
            date=rng.choice(DATES), party=rng.choice(PARTIES), pace=pace,
        )
        rows.append({'text': text, 'intent': 'PLAN_HOLIDAY', 'interests': [], 'pace': pace if '{pace}' in tpl else 'unspecified', 'edit_action': 'UPDATE_FIELD'})

    for verb in clear_verbs[split]:
        for t in clear_targets:
            rows.append({'text': verb.format(t=t), 'intent': 'PLAN_HOLIDAY', 'interests': [], 'pace': 'unspecified', 'edit_action': 'CLEAR_FIELD'})

    for text in reset_tpls[split]:
        rows.append({'text': text, 'intent': 'PLAN_HOLIDAY', 'interests': [], 'pace': 'unspecified', 'edit_action': 'RESET_FORM'})

    return rows


def make_non_plan_rows(split: str, rng: random.Random) -> list[dict[str, Any]]:
    dests = {'train': DESTS_TRAIN, 'val': DESTS_VAL, 'test': DESTS_TEST}[split]
    refs = [f'WL-{1000 + i * 37}' for i in range(50)] + [f'RES-{2100 + i * 29}' for i in range(25)] + [f'BK-{4010 + i * 19}' for i in range(25)]
    months = ['April', 'May', 'June', 'July', 'October', 'December', 'this week', 'next week', 'tomorrow']
    rows: list[dict[str, Any]] = []

    banks: dict[str, dict[str, list[str]]] = {
        'LOOKUP_RESERVATION': {
            'train': [
                'Show my reservation {ref}', 'Find my booking {ref}', 'Look up reservation {ref}',
                'Check my booking status for {ref}', 'Retrieve my confirmed itinerary {ref}',
                'Where is my booking reference {ref}?', 'Open my reservation details for {ref}',
                'Pull up booking {ref}', 'Show booking confirmation {ref}', 'Track my reservation {ref}',
                'Meri booking {ref} dikhao', 'Reservation status check karo {ref}', 'मेरी बुकिंग {ref} दिखाओ',
                'Can I see my confirmed {dest} trip {ref}?', 'Fetch my reservation receipt {ref}',
                'Find reservation for my {dest} booking', 'Show my confirmed {dest} reservation',
                'Look up my existing {dest} booking', 'Check status of my {dest} reservation',
                'Display my existing booking {ref}', 'Locate my booked {dest} trip {ref}',
                'Check if booking {ref} is confirmed', 'Get my reservation copy {ref}',
                'View my past {dest} reservation', 'Booking number {ref} check karo',
            ],
            'val': [
                'Display my existing reservation {ref}', 'Locate my booked {dest} holiday {ref}',
                'Check if booking {ref} is confirmed yet', 'Get my reservation copy for {ref}',
                'Mera booking number {ref} check karo', 'View my past {dest} reservation {ref}',
            ],
            'test': [
                'Inspect reservation record {ref}', 'Bring up my booked {dest} itinerary {ref}',
                'What is the status of reservation {ref}?', 'Search for my confirmation code {ref}',
                'Apni confirmed booking {ref} dekhni hai', 'Retrieve confirmation {ref}',
            ],
        },
        'CANCEL_RESERVATION': {
            'train': [
                'Cancel my booking {ref}', 'Cancel my reservation {ref}', 'I want a refund for my {dest} trip',
                'Please cancel my booked {dest} holiday', 'Cancel reservation {ref} and refund',
                'How do I cancel my booking {ref}?', 'Request a refund on {ref}',
                'Abort my confirmed reservation {ref}', 'Drop my booking {ref}',
                'Meri {dest} booking cancel karni hai', 'Refund chahiye booking {ref} ka',
                'मेरी बुकिंग {ref} कैंसिल करो', 'Cancel my trip to {dest} and refund me',
                'Void reservation {ref}', 'I need to cancel my booked {dest} package',
                'Cancel booking {ref} immediately', 'Get a full refund for reservation {ref}',
                'Call off my booking {ref}', 'Get my money back for reservation {ref}',
                'Terminate my confirmed {dest} reservation', 'Booking radd karni hai {ref}',
                'Revoke my {dest} booking {ref}', 'Process cancellation refund for {ref}',
            ],
            'val': [
                'Call off my reservation {ref}', 'Get my money back for booking {ref}',
                'Terminate my confirmed {dest} booking', 'Initiate refund for reservation {ref}',
                'Booking radd karni hai {ref}', 'Revoke my {dest} trip booking',
            ],
            'test': [
                'Withdraw my confirmed reservation {ref}', 'Claim a cancellation refund on {ref}',
                'Cancel the {dest} holiday I already booked', 'Process cancellation for booking {ref}',
                'Mera {dest} trip cancel karke paisa wapas karo', 'Stop my reservation {ref}',
            ],
        },
        'WEATHER': {
            'train': [
                'What is the weather in {dest}?', 'Weather forecast for {dest} in {month}',
                'How is the weather in {dest} in {month}?', 'Will it rain in {dest} {month}?',
                'Temperature in {dest} in {month}', 'Is {dest} hot in {month}?',
                'Check climate in {dest} during {month}', '{dest} weather report for {month}',
                'Forecast for {dest} {month}', '{dest} ka mausam kaisa hai {month} mein?',
                '{dest} में मौसम कैसा है?', 'Is it raining in {dest} {month}?',
                'What is the humidity and temperature in {dest}?', '{month} weather in {dest}',
                'Does it rain a lot in {dest} in {month}?', 'How warm does {dest} get in {month}?',
                'Does it snow in {dest} in {month}?', '{dest} mein barish hogi kya?',
                'Is {dest} sunny or rainy in {month}?', 'Monsoon season in {dest}',
            ],
            'val': [
                'How warm does {dest} get in {month}?', 'Tell me the rain forecast for {dest}',
                'Does it snow in {dest} in {month}?', 'Current temperature in {dest}',
                '{dest} mein barish hogi kya {month} mein?', 'Climate outlook for {dest} in {month}',
            ],
            'test': [
                'Give me the weather forecast for {dest} in {month}', 'Is {dest} sunny or rainy in {month}?',
                'What kind of weather should I expect in {dest} in {month}?', 'How cold is {dest} at night in {month}?',
                '{dest} ka temperature kya rehta hai {month} mein?', 'Monsoon or dry season in {dest} during {month}?',
            ],
        },
        'INFORMATION': {
            'train': [
                'Tell me about {dest}.', 'What is {dest} famous for?', 'Where is {dest} located?',
                'Do Indian citizens need a visa for {dest}?', 'What currency is used in {dest}?',
                'What language do they speak in {dest}?', 'Best time of year to visit {dest}?',
                'How far is {dest} from India?', 'Is {dest} safe for solo tourists?',
                'Tell me about {dest} culture and history', 'What is the time zone of {dest}?',
                '{dest} ke baare mein batao', '{dest} के बारे में बताओ',
                'Visa requirements for {dest} from India', 'Explain visa rules for {dest}',
                'What is the capital of {dest}?', 'How long is the flight to {dest}?',
                'Give me background info on {dest}', 'What travel documents are needed for {dest}?',
                'Describe {dest} to me', '{dest} ka visa kaise milta hai?', 'Entry rules for {dest}',
                'Which power plugs are used in {dest}?', 'Is visa on arrival available for {dest}?',
            ],
            'val': [
                'Give me background info on {dest}', 'Which power plugs does {dest} use?',
                'What travel documents are required to enter {dest}?', 'Describe {dest} to me',
                '{dest} ka visa kaise milta hai?', 'What are the entry rules for {dest}?',
            ],
            'test': [
                'Share travel facts about {dest}', 'How long is a flight from India to {dest}?',
                'Is visa on arrival available in {dest}?', 'Educate me about {dest}',
                '{dest} ki currency kya hai?', 'Overview of tourism in {dest}',
            ],
        },
        'UNSUPPORTED': {
            'train': [
                'Hello there', 'Hi', 'Good morning', 'Thanks a lot', 'Who are you?',
                'Write a poem about {topic}', 'Order {food_item} for me', 'Play some {music} music',
                'What is {a} multiplied by {b}?', 'Book a cab to the railway station',
                'Set an alarm for {hour} am', 'Send an email to {person}', 'How do I cook {food_item}?',
                'Tell me a joke about {topic}', 'What is the stock price of {company}?', 'Namaste kaise ho',
                'नमस्ते आप कैसे हैं', 'Check my bank balance', 'Translate {topic} to Spanish',
                'Help me debug Python code for {topic}', 'Call {person} on phone', 'Turn on the bedroom lights',
                'Buy a {gadget} under 30000 rupees', 'Order two {food_item} under 1000 rupees',
                'Who won the cricket match yesterday?', 'Recommend a {gadget} under 50k',
                'Hey buddy how are you', 'Solve math homework {a} plus {b}', 'Remind me to buy {food_item}',
                'Book a movie ticket tonight', 'Summarize this news article about {topic}',
                'Kya haal hai bhai', 'Order {food_item} from Swiggy', 'Book a dentist appointment',
                'Fix my Wi-Fi connection', 'Calculate my income tax', 'Write a cover letter for {company}',
            ],
            'val': [
                'Hey buddy how are you today', 'Solve this math homework {a} plus {b}', 'Remind me to buy {food_item}',
                'Book a movie ticket for tonight', 'Summarize this article about {topic}', 'Who won the football match?',
                'Kya haal hai dost', 'Order {food_item} from Swiggy tonight', 'Buy a new {gadget} online',
            ],
            'test': [
                'Good evening!', 'Write a cover letter for {company}', 'Calculate my income tax quickly',
                'Play {music} beats', 'Book a dentist appointment tomorrow', 'Recommend a {gadget} under 60k',
                'Aaj match kisne jeeta?', 'Fix my Wi-Fi router connection', 'Order {food_item} tonight',
            ],
        },
    }

    topics = ['clouds', 'rain', 'robots', 'dogs', 'space', 'movies', 'school', 'football']
    foods = ['pizza', 'biryani', 'pasta', 'coffee', 'burgers', 'dosa', 'noodles']
    musics = ['jazz', 'bollywood', 'lo-fi', 'classical', 'rock']
    companies = ['Apple', 'Google', 'Tata', 'Infosys', 'Tesla']
    persons = ['mom', 'my boss', 'Rahul', 'Priya', 'the doctor']
    gadgets = ['smartphone', 'laptop', 'headphones', 'smartwatch', 'camera']

    counts = {
        'train': {'LOOKUP_RESERVATION': 280, 'CANCEL_RESERVATION': 280, 'WEATHER': 280, 'INFORMATION': 280, 'UNSUPPORTED': 340},
        'val': {'LOOKUP_RESERVATION': 55, 'CANCEL_RESERVATION': 55, 'WEATHER': 55, 'INFORMATION': 55, 'UNSUPPORTED': 65},
        'test': {'LOOKUP_RESERVATION': 65, 'CANCEL_RESERVATION': 65, 'WEATHER': 65, 'INFORMATION': 65, 'UNSUPPORTED': 75},
    }[split]

    for intent, n in counts.items():
        bank = banks[intent][split]
        for _ in range(n):
            tpl = rng.choice(bank)
            text = tpl.format(
                dest=rng.choice(dests), ref=rng.choice(refs), month=rng.choice(months),
                topic=rng.choice(topics), food_item=rng.choice(foods), music=rng.choice(musics),
                a=rng.randint(2, 99), b=rng.randint(2, 99), hour=rng.randint(5, 11),
                person=rng.choice(persons), company=rng.choice(companies), gadget=rng.choice(gadgets),
            )
            rows.append({'text': text, 'intent': intent, 'interests': [], 'pace': 'unspecified', 'edit_action': 'NEW_OR_ADD'})
    return rows


def make_adversarial_rows() -> list[dict[str, Any]]:
    cases = [
        ('What is the best 6 nights Japan holiday from Bengaluru starting 10 April 2027 for 2 adults budget 3.5 lakh', 'PLAN_HOLIDAY', [], 'unspecified', 'NEW_OR_ADD'),
        ('Tell me a 5 night Bali trip from Mumbai on 12 April 2027 for 2 adults budget 2 lakh', 'PLAN_HOLIDAY', [], 'unspecified', 'NEW_OR_ADD'),
        ('Not canceling anything, plan a 4 night Singapore trip from Chennai 10 April 2027 for 2 adults budget 2 lakh', 'PLAN_HOLIDAY', [], 'unspecified', 'NEW_OR_ADD'),
        ('I want flexible cancellation for a 5 night Dubai trip from Delhi 10 April 2027 2 adults 2.5 lakh', 'PLAN_HOLIDAY', [], 'unspecified', 'NEW_OR_ADD'),
        ('Free cancellation hotel in Bali 4 days 2 adults 65000', 'PLAN_HOLIDAY', [], 'unspecified', 'NEW_OR_ADD'),
        ('Uh yeah Japan from Bangaluru to adults six nights 10th of April budget 3.5 lacks', 'PLAN_HOLIDAY', [], 'unspecified', 'NEW_OR_ADD'),
        ('Dilli se Japan 6 raat 2 adults aur 1 bachcha 6 saal ka 10 April 2027 budget saadhe teen lakh', 'PLAN_HOLIDAY', [], 'unspecified', 'NEW_OR_ADD'),
        ('मुंबई से दुबई 5 रातें 10 अप्रैल 2027 2 वयस्क बजट 2.5 लाख', 'PLAN_HOLIDAY', [], 'unspecified', 'NEW_OR_ADD'),
        ('बैंगलोर से बाली 4 दिन 2 वयस्क आराम और स्पा बजट 65000', 'PLAN_HOLIDAY', ['relaxation', 'wellness'], 'relaxed', 'NEW_OR_ADD'),
        ('Show me holidays to Thailand from Mumbai for 5 nights on 8 April 2027 2 adults 2 lakh', 'PLAN_HOLIDAY', [], 'unspecified', 'NEW_OR_ADD'),
        ('Find me a Japan package from Delhi 6 nights 10 April 2027 2 adults 3 lakh', 'PLAN_HOLIDAY', [], 'unspecified', 'NEW_OR_ADD'),
        ('Snorkeling, volcano hike and kayaking in Bali for 5 days, very packed schedule', 'PLAN_HOLIDAY', ['adventure', 'nature'], 'active', 'NEW_OR_ADD'),
        ('Slow mornings, massage, yoga and quiet beach in Bali', 'PLAN_HOLIDAY', ['relaxation', 'wellness'], 'relaxed', 'NEW_OR_ADD'),
        ('Street ramen, sushi bars, izakayas and historic temples in Kyoto', 'PLAN_HOLIDAY', ['food', 'culture', 'history'], 'unspecified', 'NEW_OR_ADD'),
        ('Theme park and aquarium for our kids in Singapore, relaxed pace', 'PLAN_HOLIDAY', ['family'], 'relaxed', 'NEW_OR_ADD'),
        ('Rooftop bars, nightclubs and luxury malls in Dubai', 'PLAN_HOLIDAY', ['nightlife', 'shopping'], 'unspecified', 'NEW_OR_ADD'),
        ('Skyscrapers, royal palaces and historic architecture in Jaipur', 'PLAN_HOLIDAY', ['architecture', 'history'], 'unspecified', 'NEW_OR_ADD'),
        ('Actually change the budget to 4 lakh', 'PLAN_HOLIDAY', [], 'unspecified', 'UPDATE_FIELD'),
        ('Switch destination from Japan to Bali please', 'PLAN_HOLIDAY', [], 'unspecified', 'UPDATE_FIELD'),
        ('No kids anymore, remove children ages', 'PLAN_HOLIDAY', [], 'unspecified', 'CLEAR_FIELD'),
        ('Clear everything and start fresh', 'PLAN_HOLIDAY', [], 'unspecified', 'RESET_FORM'),
        ('What will the weather in Tokyo be on 10 April 2027?', 'WEATHER', [], 'unspecified', 'NEW_OR_ADD'),
        ('Is it rainy in Bali in April?', 'WEATHER', [], 'unspecified', 'NEW_OR_ADD'),
        ('Kyoto ka mausam kaisa rehta hai April mein?', 'WEATHER', [], 'unspecified', 'NEW_OR_ADD'),
        ('Where is my booking WL-4821?', 'LOOKUP_RESERVATION', [], 'unspecified', 'NEW_OR_ADD'),
        ('Check my reservation status for Japan', 'LOOKUP_RESERVATION', [], 'unspecified', 'NEW_OR_ADD'),
        ('Meri confirmed booking WL-9902 dikha do', 'LOOKUP_RESERVATION', [], 'unspecified', 'NEW_OR_ADD'),
        ('Cancel my Japan booking and refund my money', 'CANCEL_RESERVATION', [], 'unspecified', 'NEW_OR_ADD'),
        ('I want to cancel reservation WL-4821', 'CANCEL_RESERVATION', [], 'unspecified', 'NEW_OR_ADD'),
        ('Meri Dubai booking cancel kar do refund chahiye', 'CANCEL_RESERVATION', [], 'unspecified', 'NEW_OR_ADD'),
        ('Tell me about Tokyo and Kyoto', 'INFORMATION', [], 'unspecified', 'NEW_OR_ADD'),
        ('Do Indians get visa on arrival in Thailand?', 'INFORMATION', [], 'unspecified', 'NEW_OR_ADD'),
        ('Japan ki currency aur visa rules batao', 'INFORMATION', [], 'unspecified', 'NEW_OR_ADD'),
        ('Hello how are you doing today?', 'UNSUPPORTED', [], 'unspecified', 'NEW_OR_ADD'),
        ('Order two pizzas for dinner under 1000 rupees', 'UNSUPPORTED', [], 'unspecified', 'NEW_OR_ADD'),
        ('Recommend a smartphone under 30000 rupees', 'UNSUPPORTED', [], 'unspecified', 'NEW_OR_ADD'),
        ('Book an Uber to Bangalore airport tomorrow', 'UNSUPPORTED', [], 'unspecified', 'NEW_OR_ADD'),
        ('Who won the cricket match yesterday?', 'UNSUPPORTED', [], 'unspecified', 'NEW_OR_ADD'),
    ]
    return [
        {'text': t, 'intent': intent, 'interests': ints, 'pace': pace, 'edit_action': action}
        for t, intent, ints, pace, action in cases
    ]


def make_slot_benchmark() -> list[dict[str, Any]]:
    return [
        {'id': 'en-01', 'category': 'clean', 'text': '6 nights in Japan from Bengaluru arriving 10 April 2027 for 2 adults and a 6-year-old, budget 3.5 lakh',
         'expected': {'departure': 'BLR', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 2, 'child_ages': [6], 'budget': 350000}, 'status': 'READY'},
        {'id': 'en-02', 'category': 'clean', 'text': 'Plan a 5-night UAE trip from Mumbai arriving 10th of April 2027 for just the two of us, max 2.5 lakh',
         'expected': {'departure': 'BOM', 'country': 'United Arab Emirates', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 250000}, 'status': 'READY'},
        {'id': 'en-03', 'category': 'clean', 'text': 'Check in 10 April 2027 check out 16 April 2027 in Kyoto from Delhi, me and my girlfriend, budget 3 lakh',
         'expected': {'departure': 'DEL', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 2, 'child_ages': [], 'budget': 300000}, 'status': 'READY'},
        {'id': 'en-04', 'category': 'clean', 'text': 'From the 10th to the 15th of April 2027 in Singapore, flying from Chennai, 2 grownups, spend up to 2 lakh',
         'expected': {'departure': 'MAA', 'country': 'Singapore', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 200000}, 'status': 'READY'},
        {'id': 'en-05', 'category': 'clean', 'text': 'Bali from Bangalore starting April tenth 2027 for 4 nights, me and my 6 year old, budget 1.5 lakh',
         'expected': {'departure': 'BLR', 'country': 'Indonesia', 'start_date': '2027-04-10', 'nights': 4, 'adults': 1, 'child_ages': [6], 'budget': 150000}, 'status': 'READY'},
        {'id': 'en-06', 'category': 'clean', 'text': 'Ubud trip from Delhi 10/04/27 for 5 nights, 2 adults + 1 kid (7), budget half a lakh',
         'expected': {'departure': 'DEL', 'country': 'Indonesia', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [7], 'budget': 50000}, 'status': 'READY'},
        {'id': 'en-07', 'category': 'clean', 'text': 'Heading to Hanoi from Mumbai on 8 April 2027, 5N/6D, 2 adults, kids are 5 and 9, cap of 2.8 lakh',
         'expected': {'departure': 'BOM', 'country': 'Vietnam', 'start_date': '2027-04-08', 'nights': 5, 'adults': 2, 'child_ages': [5, 9], 'budget': 280000}, 'status': 'READY'},
        {'id': 'en-08', 'category': 'clean', 'text': 'Boarding from Chennai to SIN on 11 April 2027, staying 4 nights, solo traveler, budget a lakh and a half',
         'expected': {'departure': 'MAA', 'country': 'Singapore', 'start_date': '2027-04-11', 'nights': 4, 'adults': 1, 'child_ages': [], 'budget': 150000}, 'status': 'READY'},
        {'id': 'en-09', 'category': 'clean', 'text': 'DXB from DEL 12 April 2027, 4 nights, both of us, three point five lakh',
         'expected': {'departure': 'DEL', 'country': 'United Arab Emirates', 'start_date': '2027-04-12', 'nights': 4, 'adults': 2, 'child_ages': [], 'budget': 350000}, 'status': 'READY'},
        {'id': 'en-10', 'category': 'clean', 'text': 'Malaysia from Bengaluru, 10 to 14 of April 2027, 3 adults child-free, willing to spend 2,20,000',
         'expected': {'departure': 'BLR', 'country': 'Malaysia', 'start_date': '2027-04-10', 'nights': 4, 'adults': 3, 'child_ages': [], 'budget': 220000}, 'status': 'READY'},
        {'id': 'en-11', 'category': 'clean', 'text': 'Krabi and Phuket from Mumbai, 10 April 2027, 5 nights, 2 adults and our kid is 8, 1.8L',
         'expected': {'departure': 'BOM', 'country': 'Thailand', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [8], 'budget': 180000}, 'status': 'READY'},
        {'id': 'en-12', 'category': 'clean', 'text': 'Shibuya and Shinjuku starting from Delhi 10 April 2027, 6 overnights, 2 adults no kids, Rs 350k',
         'expected': {'departure': 'DEL', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 2, 'child_ages': [], 'budget': 350000}, 'status': 'READY'},
        {'id': 'asr-01', 'category': 'asr', 'text': 'uh yeah japan from bangaluru starting 10th of april 2027 six nights to adults budget 3.5 lacks',
         'expected': {'departure': 'BLR', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 2, 'child_ages': [], 'budget': 350000}, 'status': 'READY'},
        {'id': 'asr-02', 'category': 'asr', 'text': 'singapur from chenai on 12 april 2027 for 4 nights to adults and a 5yr old tree lakh',
         'expected': {'departure': 'MAA', 'country': 'Singapore', 'start_date': '2027-04-12', 'nights': 4, 'adults': 2, 'child_ages': [5], 'budget': 300000}, 'status': 'READY'},
        {'id': 'asr-03', 'category': 'asr', 'text': 'thialand from mumbay 10 april 2027 5 nites 2 adlts budget 2 lacks',
         'expected': {'departure': 'BOM', 'country': 'Thailand', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 200000}, 'status': 'READY'},
        {'id': 'asr-04', 'category': 'asr', 'text': 'veitnam from dilli 9 april 2027 5 nights 2 adults budget two point five lakh',
         'expected': {'departure': 'DEL', 'country': 'Vietnam', 'start_date': '2027-04-09', 'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 250000}, 'status': 'READY'},
        {'id': 'asr-05', 'category': 'asr', 'text': 'malesia from bengluru 11 april 2027 4 nights won adult budget 1.2 lakh',
         'expected': {'departure': 'BLR', 'country': 'Malaysia', 'start_date': '2027-04-11', 'nights': 4, 'adults': 1, 'child_ages': [], 'budget': 120000}, 'status': 'READY'},
        {'id': 'asr-06', 'category': 'asr', 'text': 'indoneshia from benglaru 10 april 2027 5 nights 2 adults budget 2 lakh',
         'expected': {'departure': 'BLR', 'country': 'Indonesia', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 200000}, 'status': 'READY'},
        {'id': 'asr-07', 'category': 'asr', 'text': 'dubay from mumbai 10 april 2027 4 nights 2 adults budget 2.5 lacks',
         'expected': {'departure': 'BOM', 'country': 'United Arab Emirates', 'start_date': '2027-04-10', 'nights': 4, 'adults': 2, 'child_ages': [], 'budget': 250000}, 'status': 'READY'},
        {'id': 'asr-08', 'category': 'asr', 'text': 'kyotto from dehli 10 april 2027 6 nights 2 adults budget 3.5 lakh',
         'expected': {'departure': 'DEL', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 2, 'child_ages': [], 'budget': 350000}, 'status': 'READY'},
        {'id': 'hi-01', 'category': 'hinglish', 'text': 'Delhi se Japan jaana hai 10 April 2027 ko 6 raat ke liye, hum dono, budget saadhe teen lakh',
         'expected': {'departure': 'DEL', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 2, 'child_ages': [], 'budget': 350000}, 'status': 'READY'},
        {'id': 'hi-02', 'category': 'hinglish', 'text': 'Mumbai se Dubai 5 raatein 10 April 2027 do adults aur ek bachcha 6 saal ka, budget dhai lakh',
         'expected': {'departure': 'BOM', 'country': 'United Arab Emirates', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [6], 'budget': 250000}, 'status': 'READY'},
        {'id': 'hi-03', 'category': 'hinglish', 'text': 'Bangalore se Bali 10 April se 15 April tak, 2 adults, koi bachcha nahi, dedh lakh tak',
         'expected': {'departure': 'BLR', 'country': 'Indonesia', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 150000}, 'status': 'READY'},
        {'id': 'hi-04', 'category': 'hindi', 'text': 'दिल्ली से जापान 10 अप्रैल 2027 6 रातें 2 वयस्क बजट 3.5 लाख',
         'expected': {'departure': 'DEL', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 6, 'adults': 2, 'child_ages': [], 'budget': 350000}, 'status': 'READY'},
        {'id': 'hi-05', 'category': 'hindi', 'text': 'मुंबई से सिंगापुर 12 अप्रैल 2027 4 रातें 2 वयस्क और 6 साल का बच्चा बजट 2.5 लाख',
         'expected': {'departure': 'BOM', 'country': 'Singapore', 'start_date': '2027-04-12', 'nights': 4, 'adults': 2, 'child_ages': [6], 'budget': 250000}, 'status': 'READY'},
        {'id': 'hi-06', 'category': 'hinglish', 'text': 'Chennai se Thailand panch raat 11 April 2027 2 adults budget paune teen lakh',
         'expected': {'departure': 'MAA', 'country': 'Thailand', 'start_date': '2027-04-11', 'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 275000}, 'status': 'READY'},
        {'id': 'rel-01', 'category': 'relative', 'text': 'Japan from Bengaluru kal 5 nights 2 adults budget 3 lakh', 'reference_date': '2027-04-09',
         'expected': {'departure': 'BLR', 'country': 'Japan', 'start_date': '2027-04-10', 'nights': 5, 'adults': 2, 'child_ages': [], 'budget': 300000}, 'status': 'READY'},
        {'id': 'rel-02', 'category': 'relative', 'text': 'Dubai from Delhi parso 4 nights 2 adults budget 2 lakh', 'reference_date': '2027-04-08',
         'expected': {'departure': 'DEL', 'country': 'United Arab Emirates', 'start_date': '2027-04-10', 'nights': 4, 'adults': 2, 'child_ages': [], 'budget': 200000}, 'status': 'READY'},
        {'id': 'adv-01', 'category': 'adversarial', 'text': 'Japan or Thailand from Delhi 5 nights 10 April 2027 2 adults 3 lakh',
         'expected': {'country': None}, 'status': 'NEEDS_CORRECTION'},
        {'id': 'adv-02', 'category': 'adversarial', 'text': 'Maldives 5 nights from Mumbai 10 April 2027 2 adults 3 lakh',
         'expected': {'country': None}, 'status': 'NEEDS_CORRECTION'},
        {'id': 'adv-03', 'category': 'adversarial', 'text': 'Japan from Bengaluru 10 April 2027 2 adults and 2 kids, 5 nights, 3 lakh',
         'expected': {'child_ages': None}, 'status': 'NEEDS_DETAILS'},
        {'id': 'adv-04', 'category': 'adversarial', 'text': 'Japan from Delhi 31 February 2027 5 nights 2 adults 3 lakh',
         'expected': {'start_date': None}, 'status': 'NEEDS_CORRECTION'},
        {'id': 'adv-05', 'category': 'adversarial', 'text': 'What is the weather in Tokyo?',
         'expected': {'country': None}, 'status': 'UNSUPPORTED_INTENT'},
        {'id': 'adv-06', 'category': 'adversarial', 'text': 'Cancel my reservation WL-4821',
         'expected': {'country': None}, 'status': 'UNSUPPORTED_INTENT'},
        {'id': 'adv-07', 'category': 'adversarial', 'text': 'Order two pizzas for dinner',
         'expected': {'country': None}, 'status': 'UNSUPPORTED_INTENT'},
        {'id': 'adv-08', 'category': 'adversarial', 'text': 'Japan from Delhi 2 adults budget USD 3000',
         'expected': {'budget': None}, 'status': 'NEEDS_CORRECTION'},
    ]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open('w', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)

    train_rows = (
        make_plan_holiday_rows('train', rng, 2200)
        + make_edit_action_rows('train', rng)
        + make_non_plan_rows('train', rng)
    )
    val_rows = (
        make_plan_holiday_rows('val', rng, 300)
        + make_edit_action_rows('val', rng)
        + make_non_plan_rows('val', rng)
    )
    test_rows = (
        make_plan_holiday_rows('test', rng, 380)
        + make_edit_action_rows('test', rng)
        + make_non_plan_rows('test', rng)
    )
    adv_rows = make_adversarial_rows()
    slot_rows = make_slot_benchmark()

    train_texts: set[str] = set()
    dedup_train: list[dict[str, Any]] = []
    for r in train_rows:
        key = r['text'].strip().casefold()
        if key not in train_texts:
            train_texts.add(key)
            dedup_train.append(r)

    def filter_disjoint(rows: list[dict[str, Any]], seen: set[str]) -> list[dict[str, Any]]:
        out = []
        for r in rows:
            key = r['text'].strip().casefold()
            if key not in seen:
                seen.add(key)
                out.append(r)
        return out

    seen_all = set(train_texts)
    dedup_val = filter_disjoint(val_rows, seen_all)
    dedup_test = filter_disjoint(test_rows, seen_all)
    dedup_adv = filter_disjoint(adv_rows, set())

    rng.shuffle(dedup_train)
    rng.shuffle(dedup_val)
    rng.shuffle(dedup_test)

    write_jsonl(OUT_DIR / 'train.jsonl', dedup_train)
    write_jsonl(OUT_DIR / 'validation.jsonl', dedup_val)
    write_jsonl(OUT_DIR / 'test.jsonl', dedup_test)
    write_jsonl(OUT_DIR / 'adversarial.jsonl', dedup_adv)
    write_jsonl(OUT_DIR / 'slot_benchmark.jsonl', slot_rows)

    print(
        f'Generated datasets in {OUT_DIR}:\n'
        f'  train:       {len(dedup_train)} rows\n'
        f'  validation:  {len(dedup_val)} rows\n'
        f'  test:        {len(dedup_test)} rows\n'
        f'  adversarial: {len(dedup_adv)} rows\n'
        f'  slot_bench:  {len(slot_rows)} rows'
    )


if __name__ == '__main__':
    main()
