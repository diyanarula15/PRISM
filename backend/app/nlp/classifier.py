"""Pure-Python stdlib runtime inference for `wanderline-nlu-v1`.

Zero external ML dependencies at runtime; loads `nlu_model.json.gz` once via
`@lru_cache`, algebraically pre-fuses the Intent linear + prototype weights,
and compiles all 4 multi-task heads (Intent, 11 PRISM Interests, Pace,
Form-Edit Action) into a single flat vocab-indexed table for single-pass
O(|active_features|) inference (< 1.5 ms end-to-end).

All returned fields are strictly deterministic (zero wall-clock values).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import gzip
import json
import math
from pathlib import Path
import re
from typing import Any

from app.nlp.phonetics import extract_dual_script_features

MODEL_PATH = Path(__file__).resolve().parent / 'nlu_model.json.gz'

# Stage 1: Deterministic safety & domain veto patterns (run before ML fallback)
_FLEX_CANCEL_RE = re.compile(
    r'\b(?:free|flexible|full|easy|no[- ]fee|prefer(?:red)?)\s+cancellation\b'
    r'|\b(?:refundable|non[- ]?refundable)\b',
    re.I,
)
_NEGATED_CANCEL_RE = re.compile(r"\b(?:not|never|don't|do not|no)\s+cancel(?:ing|ling)?\b", re.I)
_EXPLICIT_CANCEL_RE = re.compile(
    r'\b(?:cancel|refund|void|revoke|abort|terminate|call off|withdraw|radd)\b[^.?!]{0,45}\b(?:booking|reservation|trip|holiday|package|ticket|itinerary|wl-\d+|res-\d+|bk-\d+)\b'
    r'|\b(?:booking|reservation)\b[^.?!]{0,30}\b(?:cancel|refund|radd)\b'
    r'|\bmoney back\b[^.?!]{0,25}\b(?:booking|reservation|trip)\b'
    r'|(?:बुकिंग|रिजर्वेशन)[^।?!]{0,25}(?:कैंसिल|रद्द|रिफंड)',
    re.I,
)
_EXPLICIT_LOOKUP_RE = re.compile(
    r'\b(?:show|find|lookup|look up|retrieve|check|track|open|fetch|pull up|view|display|inspect|locate|bring up|where is|status of)\b'
    r'[^.?!]{0,45}\b(?:my\s+)?(?:existing\s+|confirmed\s+|booked\s+|past\s+)?(?:booking|reservation|reference|confirmation|itinerary\s+status|receipt|wl-\d+|res-\d+|bk-\d+)\b'
    r'|\b(?:meri|apni|mera)\s+(?:confirmed\s+)?(?:booking|reservation)\b'
    r'|(?:मेरी\s+बुकिंग|बुकिंग\s+दिखाओ)',
    re.I,
)
_WEATHER_CUE_RE = re.compile(
    r'\b(?:weather|forecast|temperature|humidity|climate|rain(?:y|ing)?|snow|barish|mausam|monsoon|sunny|dry season|how (?:hot|cold|warm))\b'
    r'|(?:मौसम|बारिश|तापमान)',
    re.I,
)
_INFO_CUE_RE = re.compile(
    r'(?:\?|\b(?:tell me about|what is|where is|how far|how long|do indians?|visa|currency|language|capital|famous|safe for|documents|entry rules|travel facts|overview|describe|educate|explain|best time|power plugs?|time zone|background info|baare mein|batao|kaise milta)\b|बारे में|बताओ)',
    re.I,
)
_EXPLICIT_INFO_START_RE = re.compile(
    r'^\s*(?:tell me about|what is|where is|how far is|do indians? need|visa\b|what currency|what language|best time\b|is\s+[a-z]+\s+safe|educate me about|share travel facts|overview of tourism|describe\s+[a-z]+)\b',
    re.I,
)
_BOOKING_CUE_RE = re.compile(
    r'\b(?:booking|reservation|reference|confirmation|receipt|refund|cancel|radd|wl-\d+|res-\d+|bk-\d+)\b|बुकिंग|रिजर्वेशन|कैंसिल|रिफंड',
    re.I,
)
_EXPLICIT_TRIP_PLAN_RE = re.compile(
    r'\b(?:\d+\s*(?:nights?|nites?|raat\w*|adults?|kids?|children)\b'
    r'|\d+\s*n\s*/?\s*\d+\s*d\b'
    r'|\b(?:from|departing|leaving|arriving|check[- ]?in|couple|solo|family of)\b)',
    re.I,
)
_PLAN_DENSITY_RE = re.compile(r'\b(?:nights?|adults?|budget|lakh|starting|arriving)\b', re.I)
_PARTIAL_SLOT_SIGNAL_RE = re.compile(
    r'(?:₹|\b\d+(?:\.\d+)?\s*(?:k|l|cr|m|lakh|lakhs|lac|lacs|crore|nights?|nites?|days?|raat\w*)\b'
    r'|\b(?:lakh|lac|crore|nights?|nites?|days?|raat\w*|adults?|couples?|kids?|children|son|daughter|twins?|toddler|baby|infant|solo|family|parents|husband|wife|budget|from|departing|leaving|starting|start|arriving|tomorrow|today|kal|parso|next\s+\w+|this\s+weekend)\b'
    r'|\b\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?\b|\b\d{4}-\d{2}-\d{2}\b'
    r'|\b(?:flexible(?:\s+(?:with|on|about)(?:\s+(?:the|my|our))?)?\s+dates?|(?:i\'m|we\'re|i am|we are)\s+flexible|dates?\s+(?:are|is)\s+flexible|no\s+(?:fixed\s+)?dates?(?:\s+preferences?)?|don\'t\s+have\s+any\s+date|dates?\s+don\'t\s+matter|any\s+dates?|date\s+prices?|heatmap|price\s+(?:landscape|calendar)|cheapest\s+dates?)\b'
    r'|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august|september|october|november|december)\b'
    r'|\b(?:japan|tokyo|kyoto|osaka|uae|dubai|abu dhabi|thailand|bangkok|phuket|singapore|malaysia|kuala lumpur|penang|langkawi|indonesia|bali|jakarta|vietnam|hanoi|saigon|bengaluru|bangalore|banglore|delhi|mumbai|bombay|chennai|jaipur|blr|del|bom|maa)\b)',
    re.I,
)
_OFF_TOPIC_NOUN_RE = re.compile(
    r'\b(?:pizza|biryani|pasta|burger|swiggy|zomato|uber|ola|cab|dentist|doctor|homework|tax|router|laptop|smartphone|headphones|smartwatch|poem|joke|music|song|alarm|cricket|football|match|stock price|bank balance|cover letter|python code|email)\b',
    re.I,
)
_RESET_FORM_RE = re.compile(
    r'\b(?:start over|reset (?:everything|all|the form|form|planner|the whole planner)|clear (?:everything|all|the form|every(?: single)? field)|wipe (?:everything|the form|all)|empty all|scrap this|restart from blank|flush all|start from scratch|fresh start|sab clear|naya search shuru)\b',
    re.I,
)
_CLEAR_FIELD_RE = re.compile(
    r'\b(?:remove|clear|delete|drop|erase|unset|wipe|take off|omit|strip out|unselect|uncheck|hata do)\b\s+(?:the\s+)?'
    r'(?:children|child(?:ren)?\'?s?\s*ages?|kids?|budget|start date|arrival date|first day|departure(?:\s+(?:city|airport))?|origin|destination|country|nights|days|adults|pace|'
    r'nature|culture|relaxation|adventure|food|history|shopping|nightlife|family|architecture|wellness)\b'
    r'|\bno\s+(?:kids?|children)\s+anymore\b|\bwithout\s+(?:kids?|children)\s+now\b|\bbacche\s+hata\s+do\b',
    re.I,
)
_UPDATE_CUE_RE = re.compile(
    r'\b(?:actually|instead|change|switch|update|modify|revise|alter|replace|swap|adjust|move|shift|push|bump|lower|set|make (?:it|that)|rather|kar do|badal|badha)\b',
    re.I,
)

# High-precision bilingual concept anchors fused with the trained ML interest/pace heads
_INTEREST_ANCHORS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ('nature', re.compile(r'\b(?:nature|natural|beach(?:es)?|waterfalls?|mountains?|valleys?|forests?|jungles?|volcano(?:es)?|coral|reefs?|wildlife|national parks?|botanical|cliffs?|islands?|scenic|greenery|sunrise|pahad|jharne|prakriti)\b|प्रकृति|झरने|पहाड़', re.I)),
    ('culture', re.compile(r'\b(?:cultur(?:e|al)|temples?|shrines?|tradition(?:al|s)?|artisans?|folk|tea ceremon(?:y|ies)|festivals?|crafts?|sanskriti|mandir)\b|संस्कृति|मंदिर', re.I)),
    ('relaxation', re.compile(r'\b(?:relax(?:ing|ation)|relaxed(?!\s+pace)|unwind|chill|lazy mornings?|peaceful|tranquil|quiet beach|downtime|lounging|recharge|hammock|aaram|leisure)\b|आराम|सुकून|शांत', re.I)),
    ('adventure', re.compile(r'\b(?:adventures?|hik(?:e|es|ing)|trek(?:s|king)?|scuba|snorkel(?:ing)?|kayak(?:ing)?|rafting|ziplin(?:e|ing)|bungee|surf(?:ing)?|parasail(?:ing)?|jet ski(?:ing)?|atv|canyoning|adrenaline|cliff jumping|water sports)\b|रोमांच|ट्रेकिंग', re.I)),
    ('food', re.compile(r'\b(?:food(?:ie)?|street food|ramen|sushi|izakayas?|culinary|cuisine|restaurants?|cafes?|coffee shops?|hawker|eateries|gastronomy|cooking class(?:es)?|delicacies|khana peena)\b|खाना|स्ट्रीट फूड', re.I)),
    ('history', re.compile(r'\b(?:histor(?:y|ic|ical)|museums?|forts?|ruins|heritage|monuments?|castles?|archaeolog\w*|dynasty|old town|war memorials?|itihas|purani)\b|इतिहास|किले|स्मारक', re.I)),
    ('shopping', re.compile(r'\b(?:shopping|malls?|boutiques?|souvenirs?|market(?:place)?s?|bazaars?|duty[- ]free|flea markets?|retail|handicrafts?|textiles)\b|शॉपिंग|बाज़ार|खरीदारी', re.I)),
    ('nightlife', re.compile(r'\b(?:nightlife|nightclubs?|club(?:bing|s)?|rooftop bars?|bars|pubs?|cocktails?|speakeas(?:y|ies)|dj|live music|lounges?|party)\b|नाइटलाइफ़|क्लब', re.I)),
    ('family', re.compile(r'\b(?:family[- ]friendly|family fun|kid[- ](?:friendly|approved)|child[- ]friendly|theme parks?|amusement parks?|waterparks?|aquariums?|zoos?|for (?:our )?kids|bacchon ke liye)\b|बच्चों के लिए|परिवार', re.I)),
    ('architecture', re.compile(r'\b(?:architecture|architectural|skyscrapers?|skylines?|palaces?|pavilions?|facades?|domes?|futuristic towers?|iconic buildings?)\b|वास्तुकला|इमारतें', re.I)),
    ('wellness', re.compile(r'\b(?:wellness|spas?|yoga|meditation|massages?|ayurveda|onsen|hot springs?|thermal baths?|mindfulness|detox|holistic|sound healing)\b|स्पा|योग|मसाज|वेलनेस', re.I)),
)

_PACE_ANCHORS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ('relaxed', re.compile(r'\b(?:relaxed|slow[- ]?paced?|slow and easy|slow mornings|easy[- ]?going|leisurely|unhurried|not too rushed|light schedule|easy pace|low pace|aaram se)\b|आराम से', re.I)),
    ('active', re.compile(r'\b(?:active(?!\s+(?:visa|passport|booking|reservation|card|ticket|flight))|packed itinerary|packed schedule|fast[- ]paced|action[- ]packed|high energy|nonstop exploring|busy sightseeing|cram in|see as much as possible|maximize every hour)\b|तेज़ और व्यस्त', re.I)),
    ('balanced', re.compile(r'\b(?:balanced(?!\s+(?:diet|meal))|moderate pace|medium pace|normal pace|mix of sightseeing and rest|mix of activities and leisure|blend of exploring and downtime)\b|संतुलित', re.I)),
)


@dataclass(frozen=True)
class _CompiledModel:
    model_version: str
    vocab_idx: dict[str, int]
    idf: tuple[float, ...]
    # Single-pass flat table: vocab_idx -> tuple[(output_slot, weight), ...]
    # Layout: [0..n_intent) intent (pre-fused linear + pw*proto),
    #         [o_int..o_pace) interests, [o_pace..o_edit) pace, [o_edit..total) edit_action
    fused_table: tuple[tuple[tuple[int, float], ...], ...]
    biases: tuple[float, ...]
    intent_labels: tuple[str, ...]
    plan_idx: int
    intent_temp: float
    intent_min_conf: float
    intent_min_margin: float
    interest_labels: tuple[str, ...]
    interest_thresholds: tuple[float, ...]
    pace_labels: tuple[str, ...]
    pace_min_conf: float
    edit_labels: tuple[str, ...]
    edit_min_conf: float
    o_int: int
    o_pace: int
    o_edit: int


def _accumulate_head(
    per_feat: list[dict[int, float]],
    head: dict[str, Any],
    offset: int,
    mult: float = 1.0,
) -> None:
    for c, (scale, flat) in enumerate(zip(head['scales'], head['postings'])):
        slot = offset + c
        s = scale * mult
        for i in range(0, len(flat), 2):
            f_idx = flat[i]
            row = per_feat[f_idx]
            row[slot] = row.get(slot, 0.0) + flat[i + 1] * s


@lru_cache(maxsize=1)
def load_nlu_model() -> _CompiledModel | None:
    if not MODEL_PATH.is_file():
        return None
    raw = gzip.decompress(MODEL_PATH.read_bytes()).decode('utf-8')
    data = json.loads(raw)
    vocab = data['vocab']
    dim = len(vocab)
    vocab_idx = {k: i for i, k in enumerate(vocab)}
    idf = tuple(float(x) for x in data['idf'])

    intent_d = data['intent']
    cal = intent_d['calibration']
    int_d = data['interests']
    pace_d = data['pace']
    edit_d = data['edit_action']

    n_intent = len(intent_d['labels'])
    n_int = len(int_d['labels'])
    n_pace = len(pace_d['labels'])

    o_int = n_intent
    o_pace = o_int + n_int
    o_edit = o_pace + n_pace

    per_feat: list[dict[int, float]] = [{} for _ in range(dim)]
    _accumulate_head(per_feat, intent_d['linear'], 0, 1.0)
    pw = float(cal.get('proto_weight', 1.0))
    if pw != 0.0:
        _accumulate_head(per_feat, intent_d['prototypes'], 0, pw)
    _accumulate_head(per_feat, int_d['linear'], o_int, 1.0)
    _accumulate_head(per_feat, pace_d['linear'], o_pace, 1.0)
    _accumulate_head(per_feat, edit_d['linear'], o_edit, 1.0)

    fused_table = tuple(tuple(d.items()) for d in per_feat)
    biases = tuple(
        [float(x) for x in intent_d['biases']]
        + [float(x) for x in int_d['biases']]
        + [float(x) for x in pace_d['biases']]
        + [float(x) for x in edit_d['biases']]
    )

    intent_labels = tuple(intent_d['labels'])
    return _CompiledModel(
        model_version=str(data.get('model_version', 'wanderline-nlu-v1')),
        vocab_idx=vocab_idx,
        idf=idf,
        fused_table=fused_table,
        biases=biases,
        intent_labels=intent_labels,
        plan_idx=intent_labels.index('PLAN_HOLIDAY'),
        intent_temp=float(cal.get('temperature', 1.0)),
        intent_min_conf=float(cal.get('min_confidence', 0.42)),
        intent_min_margin=float(cal.get('min_margin', 0.10)),
        interest_labels=tuple(int_d['labels']),
        interest_thresholds=tuple(float(t) for t in int_d['thresholds']),
        pace_labels=tuple(pace_d['labels']),
        pace_min_conf=float(pace_d.get('min_confidence', 0.55)),
        edit_labels=tuple(edit_d['labels']),
        edit_min_conf=float(edit_d.get('min_confidence', 0.55)),
        o_int=o_int,
        o_pace=o_pace,
        o_edit=o_edit,
    )


def _softmax(logits: list[float], temp: float = 1.0) -> list[float]:
    inv_t = 1.0 / temp
    scaled = [z * inv_t for z in logits]
    m = max(scaled)
    exps = [math.exp(z - m) for z in scaled]
    s = sum(exps)
    return [e / s for e in exps]


def _score_all(text: str, model: _CompiledModel) -> list[float]:
    raw = extract_dual_script_features(text)
    vocab_idx = model.vocab_idx
    idf = model.idf
    vec: list[tuple[int, float]] = []
    norm_sq = 0.0
    for k, tf in raw.items():
        idx = vocab_idx.get(k)
        if idx is not None:
            v = tf * idf[idx]
            vec.append((idx, v))
            norm_sq += v * v
    scores = list(model.biases)
    if norm_sq <= 0.0:
        return scores
    inv = 1.0 / math.sqrt(norm_sq)
    table = model.fused_table
    for f_idx, v in vec:
        nv = v * inv
        for slot, w in table[f_idx]:
            scores[slot] += nv * w
    return scores


def classify_utterance(text: str, *, has_context_form: bool = False) -> dict[str, Any]:
    """Run hybrid deterministic-veto + single-pass fused multi-task NLU (< 1.5 ms warm)."""
    model = load_nlu_model()
    clean = (text or '').strip()

    has_flex_cancel = bool(_FLEX_CANCEL_RE.search(clean))
    has_strong_plan = bool(_EXPLICIT_TRIP_PLAN_RE.search(clean))
    has_partial_slot = bool(_PARTIAL_SLOT_SIGNAL_RE.search(clean))
    has_off_topic = bool(_OFF_TOPIC_NOUN_RE.search(clean))
    has_weather_cue = bool(_WEATHER_CUE_RE.search(clean))
    has_info_cue = bool(_INFO_CUE_RE.search(clean))
    has_booking_cue = bool(_BOOKING_CUE_RE.search(clean))
    has_plan_density = bool(_PLAN_DENSITY_RE.search(clean))

    # Stage 1: High-precision deterministic domain & safety guards
    det_intent: str | None = None
    if _EXPLICIT_CANCEL_RE.search(clean) and not _NEGATED_CANCEL_RE.search(clean) and not has_flex_cancel:
        det_intent = 'CANCEL_RESERVATION'
    elif _EXPLICIT_LOOKUP_RE.search(clean):
        det_intent = 'LOOKUP_RESERVATION'
    elif has_weather_cue and not (has_strong_plan and has_plan_density):
        det_intent = 'WEATHER'
    elif _EXPLICIT_INFO_START_RE.search(clean) and not (has_strong_plan and has_plan_density):
        det_intent = 'INFORMATION'
    elif has_off_topic and not has_strong_plan:
        det_intent = 'UNSUPPORTED'

    # Stage 2: Single-pass fused Multi-Task Model Inference
    intent = det_intent or 'PLAN_HOLIDAY'
    intent_source = 'deterministic_guard' if det_intent else 'trained_nlu'
    intent_conf = 0.99 if det_intent else 0.75
    intent_probs: dict[str, float] = {}
    interests: list[str] = []
    interest_scores: dict[str, float] = {}
    pace: str | None = None
    pace_conf = 0.0
    edit_action = 'NEW_OR_ADD'
    edit_conf = 0.7

    if model is not None and clean:
        scores = _score_all(clean, model)
        probs = _softmax(scores[:model.o_int], model.intent_temp)
        intent_probs = {lbl: round(p, 4) for lbl, p in zip(model.intent_labels, probs)}

        if det_intent is None:
            ranked = sorted(range(len(probs)), key=lambda c: probs[c], reverse=True)
            top1, top2 = ranked[0], ranked[1]
            top_lbl = model.intent_labels[top1]
            top_p = probs[top1]
            margin = top_p - probs[top2]
            plan_p = probs[model.plan_idx]

            if top_lbl == 'PLAN_HOLIDAY':
                intent = 'PLAN_HOLIDAY'
                intent_conf = round(top_p, 4)
            elif top_lbl == 'CANCEL_RESERVATION':
                if has_flex_cancel or _NEGATED_CANCEL_RE.search(clean) or not has_booking_cue:
                    intent, intent_conf, intent_source = 'PLAN_HOLIDAY', round(max(plan_p, 0.70), 4), 'safety_override'
                else:
                    intent, intent_conf = top_lbl, round(top_p, 4)
            elif top_lbl == 'LOOKUP_RESERVATION':
                if not has_booking_cue:
                    intent, intent_conf, intent_source = 'PLAN_HOLIDAY', round(max(plan_p, 0.65), 4), 'safety_override'
                else:
                    intent, intent_conf = top_lbl, round(top_p, 4)
            elif top_lbl == 'WEATHER':
                if not has_weather_cue:
                    intent, intent_conf, intent_source = 'PLAN_HOLIDAY', round(max(plan_p, 0.65), 4), 'slot_signal_override'
                else:
                    intent, intent_conf = top_lbl, round(top_p, 4)
            elif top_lbl == 'INFORMATION':
                if not has_info_cue or (has_strong_plan and has_plan_density):
                    intent, intent_conf, intent_source = 'PLAN_HOLIDAY', round(max(plan_p, 0.70), 4), 'slot_signal_override'
                else:
                    intent, intent_conf = top_lbl, round(top_p, 4)
            elif top_lbl == 'UNSUPPORTED':
                if (has_partial_slot or has_strong_plan) and not has_off_topic:
                    intent, intent_conf, intent_source = 'PLAN_HOLIDAY', round(max(plan_p, 0.65), 4), 'slot_signal_override'
                elif has_context_form and (
                    _RESET_FORM_RE.search(clean) or _CLEAR_FIELD_RE.search(clean) or _UPDATE_CUE_RE.search(clean)
                ):
                    intent, intent_conf, intent_source = 'PLAN_HOLIDAY', 0.85, 'edit_context_override'
                elif top_p >= model.intent_min_conf and margin >= model.intent_min_margin:
                    intent, intent_conf = 'UNSUPPORTED', round(top_p, 4)
                else:
                    intent, intent_conf, intent_source = 'PLAN_HOLIDAY', round(plan_p, 4), 'low_conf_defer'

        if intent == 'PLAN_HOLIDAY':
            int_logits = scores[model.o_int:model.o_pace]
            anchor_hits = {tag for tag, pat in _INTEREST_ANCHORS if pat.search(clean)}
            for c, lbl in enumerate(model.interest_labels):
                ml_prob = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, int_logits[c]))))
                boosted = max(ml_prob, 0.92) if lbl in anchor_hits else ml_prob
                interest_scores[lbl] = round(boosted, 4)
                if lbl in anchor_hits or ml_prob >= max(model.interest_thresholds[c], 0.90):
                    interests.append(lbl)

            for pace_lbl, pat in _PACE_ANCHORS:
                if pat.search(clean):
                    pace = pace_lbl
                    pace_conf = 0.95
                    break
            if pace is None:
                pace_probs = _softmax(scores[model.o_pace:model.o_edit], 1.0)
                p_top = max(range(len(pace_probs)), key=lambda c: pace_probs[c])
                p_lbl = model.pace_labels[p_top]
                if p_lbl != 'unspecified' and pace_probs[p_top] >= max(model.pace_min_conf, 0.65):
                    pace = p_lbl
                    pace_conf = round(pace_probs[p_top], 4)

            if _RESET_FORM_RE.search(clean):
                edit_action, edit_conf = 'RESET_FORM', 0.99
            elif _CLEAR_FIELD_RE.search(clean):
                edit_action, edit_conf = 'CLEAR_FIELD', 0.96
            else:
                e_probs = _softmax(scores[model.o_edit:], 1.0)
                e_top = max(range(len(e_probs)), key=lambda c: e_probs[c])
                e_lbl = model.edit_labels[e_top]
                # Safety invariant: RESET_FORM is strictly deterministic (never via ML fallback on "Start <date>")
                if e_lbl not in ('NEW_OR_ADD', 'RESET_FORM') and e_probs[e_top] >= model.edit_min_conf:
                    edit_action = e_lbl
                    edit_conf = round(e_probs[e_top], 4)
                elif _UPDATE_CUE_RE.search(clean) and has_context_form:
                    edit_action = 'UPDATE_FIELD'
                    edit_conf = 0.85
                else:
                    edit_action = 'NEW_OR_ADD'
                    edit_conf = round(e_probs[0], 4)

    return {
        'model_version': model.model_version if model else 'rules-only',
        'intent': intent,
        'intent_confidence': intent_conf,
        'intent_source': intent_source,
        'intent_probs': intent_probs,
        'interests': interests,
        'interest_scores': interest_scores,
        'pace': pace,
        'pace_confidence': pace_conf,
        'edit_action': edit_action,
        'edit_confidence': edit_conf,
    }
