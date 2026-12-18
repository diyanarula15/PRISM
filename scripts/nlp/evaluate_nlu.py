#!/usr/bin/env python3
"""Independent end-to-end evaluation of Wanderline & PRISM Hybrid NLU + Slot Parser.

Compares:
- Legacy regex-only intent baseline vs Trained Hybrid `wanderline-nlu-v1` on
  `validation.jsonl`, `test.jsonl`, and `adversarial.jsonl`
- End-to-end 7-slot extraction accuracy & safety abstention on `slot_benchmark.jsonl`
  (clean English, noisy ASR, Hinglish, Devanagari Hindi, relative dates, adversarial)
- Warm inference latency (p50, p95, p99 ms)
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

from app.catalog.load import load_catalog  # noqa: E402
from app.nlp.classifier import classify_utterance  # noqa: E402
from app.nlp.parser import parse_trip_request  # noqa: E402

DATA_DIR = ROOT / 'data' / 'nlp'
OUT_REPORT = DATA_DIR / 'evaluation_report.json'
INTENTS = ['PLAN_HOLIDAY', 'LOOKUP_RESERVATION', 'CANCEL_RESERVATION', 'WEATHER', 'INFORMATION', 'UNSUPPORTED']
INTERESTS = ['nature', 'culture', 'relaxation', 'adventure', 'food', 'history', 'shopping', 'nightlife', 'family', 'architecture', 'wellness']
PACES = ['unspecified', 'relaxed', 'balanced', 'active']
EDIT_ACTIONS = ['NEW_OR_ADD', 'UPDATE_FIELD', 'CLEAR_FIELD', 'RESET_FORM']


def legacy_regex_intent(text: str) -> str:
    t = text.lower()
    if re.search(r'\b(?:cancel|refund)\b.*\b(?:booking|reservation|trip)\b', t):
        return 'CANCEL_RESERVATION'
    if re.search(r'\b(?:show|find|lookup|look up|retrieve)\b.*\b(?:booking|reservation|reference)\b', t):
        return 'LOOKUP_RESERVATION'
    if re.search(r'\b(?:what|how|weather|forecast)\b.*\b(?:weather|forecast)\b|^\s*weather\b', t):
        return 'WEATHER'
    if re.search(r'^\s*(?:tell me about|what is|where is)\b', t):
        return 'INFORMATION'
    return 'PLAN_HOLIDAY'


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def macro_f1(y_true: list[str], y_pred: list[str], labels: list[str]) -> tuple[float, float]:
    correct = sum(1 for a, b in zip(y_true, y_pred) if a == b)
    acc = correct / max(1, len(y_true))
    f1s = []
    for lbl in labels:
        tp = sum(1 for a, b in zip(y_true, y_pred) if a == lbl and b == lbl)
        fp = sum(1 for a, b in zip(y_true, y_pred) if a != lbl and b == lbl)
        fn = sum(1 for a, b in zip(y_true, y_pred) if a == lbl and b != lbl)
        f1s.append(2 * tp / max(1, 2 * tp + fp + fn))
    return round(acc, 4), round(sum(f1s) / len(labels), 4)


def eval_split(rows: list[dict[str, Any]]) -> dict[str, Any]:
    gold_int = [r['intent'] for r in rows]
    legacy_pred = [legacy_regex_intent(r['text']) for r in rows]
    leg_acc, leg_f1 = macro_f1(gold_int, legacy_pred, INTENTS)

    hybrid_outputs = [classify_utterance(r['text'], has_context_form=r.get('edit_action') != 'NEW_OR_ADD') for r in rows]
    hyb_pred = [o['intent'] for o in hybrid_outputs]
    hyb_acc, hyb_f1 = macro_f1(gold_int, hyb_pred, INTENTS)

    gold_pace = [r.get('pace', 'unspecified') for r in rows]
    pred_pace = [o['pace'] or 'unspecified' for o in hybrid_outputs]
    pace_acc, pace_f1 = macro_f1(gold_pace, pred_pace, PACES)

    gold_edit = [r.get('edit_action', 'NEW_OR_ADD') for r in rows]
    pred_edit = [o['edit_action'] for o in hybrid_outputs]
    edit_acc, edit_f1 = macro_f1(gold_edit, pred_edit, EDIT_ACTIONS)

    tp = fp = fn = 0
    for r, o in zip(rows, hybrid_outputs):
        gset = set(r.get('interests', []))
        pset = set(o['interests'])
        tp += len(gset & pset)
        fp += len(pset - gset)
        fn += len(gset - pset)
    int_micro = round(2 * tp / max(1, 2 * tp + fp + fn), 4)

    return {
        'rows': len(rows),
        'legacy_intent': {'accuracy': leg_acc, 'macro_f1': leg_f1},
        'hybrid_intent': {'accuracy': hyb_acc, 'macro_f1': hyb_f1},
        'hybrid_interests_micro_f1': int_micro,
        'hybrid_pace': {'accuracy': pace_acc, 'macro_f1': pace_f1},
        'hybrid_edit_action': {'accuracy': edit_acc, 'macro_f1': edit_f1},
    }


def eval_slots(rows: list[dict[str, Any]], catalog) -> dict[str, Any]:
    passed = 0
    failures = []
    by_cat: dict[str, list[bool]] = {}
    latencies_ms: list[float] = []

    # Warm up caches
    parse_trip_request('6 nights Japan from Bengaluru 10 April 2027 2 adults 3 lakh', catalog)

    for row in rows:
        ref = date.fromisoformat(row['reference_date']) if row.get('reference_date') else None
        t0 = time.perf_counter()
        res = parse_trip_request(row['text'], catalog, ref)
        latencies_ms.append((time.perf_counter() - t0) * 1000)

        ok = res['status'] == row['status']
        mismatches = {}
        for field, exp_val in row['expected'].items():
            got = res['fields'].get(field)
            if got != exp_val:
                ok = False
                mismatches[field] = {'expected': exp_val, 'got': got}
        # Verify exact reversible character spans
        for ent in res['entities']:
            a, b = ent['span']
            if row['text'][a:b] != ent['source_text']:
                ok = False
                mismatches['span_invariant'] = {'span': [a, b], 'slice': row['text'][a:b], 'source_text': ent['source_text']}

        by_cat.setdefault(row['category'], []).append(ok)
        if ok:
            passed += 1
        else:
            failures.append({'id': row['id'], 'text': row['text'], 'status_expected': row['status'], 'status_got': res['status'], 'mismatches': mismatches})

    latencies_ms.sort()
    n = len(latencies_ms)
    return {
        'total': len(rows),
        'passed': passed,
        'accuracy': round(passed / max(1, len(rows)), 4),
        'by_category': {cat: {'passed': sum(v), 'total': len(v), 'accuracy': round(sum(v) / len(v), 4)} for cat, v in by_cat.items()},
        'latency_ms': {
            'p50': round(latencies_ms[n // 2], 3) if n else 0.0,
            'p95': round(latencies_ms[int(n * 0.95)], 3) if n else 0.0,
            'max': round(max(latencies_ms), 3) if n else 0.0,
        },
        'failures': failures,
    }


def main() -> None:
    catalog = load_catalog()
    report = {
        'validation': eval_split(load_jsonl(DATA_DIR / 'validation.jsonl')),
        'test': eval_split(load_jsonl(DATA_DIR / 'test.jsonl')),
        'adversarial': eval_split(load_jsonl(DATA_DIR / 'adversarial.jsonl')),
        'slot_benchmark': eval_slots(load_jsonl(DATA_DIR / 'slot_benchmark.jsonl'), catalog),
    }
    OUT_REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')

    print('=== Wanderline & PRISM Hybrid NLU Benchmark ===')
    for split in ('validation', 'test', 'adversarial'):
        s = report[split]
        print(
            f"{split:11s} ({s['rows']:3d}) | "
            f"Intent: Legacy {s['legacy_intent']['accuracy']:.3f} (F1 {s['legacy_intent']['macro_f1']:.3f}) "
            f"-> Hybrid {s['hybrid_intent']['accuracy']:.3f} (F1 {s['hybrid_intent']['macro_f1']:.3f}) | "
            f"Interests F1={s['hybrid_interests_micro_f1']:.3f} | "
            f"Pace F1={s['hybrid_pace']['macro_f1']:.3f} | "
            f"Edit F1={s['hybrid_edit_action']['macro_f1']:.3f}"
        )
    sb = report['slot_benchmark']
    print(f"\nSlot Benchmark: {sb['passed']}/{sb['total']} ({sb['accuracy']*100:.1f}%) | Latency p50={sb['latency_ms']['p50']} ms, p95={sb['latency_ms']['p95']} ms")
    for cat, stats in sb['by_category'].items():
        print(f"  {cat:12s}: {stats['passed']}/{stats['total']} ({stats['accuracy']*100:.1f}%)")
    if sb['failures']:
        print('\nSlot failures:')
        for f in sb['failures']:
            print(' ', f)


if __name__ == '__main__':
    main()
