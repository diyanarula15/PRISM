#!/usr/bin/env python3
"""Train & calibrate `wanderline-nlu-v1`: a compact, zero-dependency, cross-script
multi-task Travel NLU model (Intent + 11 PRISM Interests + Pace + Form-Edit Action).

Trains using PyTorch vectorized CPU BLAS (AdamW + cosine schedule + class-balanced loss)
with per-class INT8 symmetric quantization, calibrates temperature scaling, prototype
fusion weight, and per-tag interest thresholds STRICTLY on `data/nlp/validation.jsonl`,
then reports unbiased metrics on `test.jsonl` and `adversarial.jsonl`.
"""
from __future__ import annotations

import gzip
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

from app.nlp.phonetics import extract_dual_script_features  # noqa: E402

DATA_DIR = ROOT / 'data' / 'nlp'
MODEL_OUT = ROOT / 'backend' / 'app' / 'nlp' / 'nlu_model.json.gz'
REPORT_OUT = DATA_DIR / 'training_report.json'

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


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def build_vocab_and_idf(
    train_rows: list[dict[str, Any]],
    train_raw: list[dict[str, float]],
    max_features: int = 6500,
) -> tuple[list[str], list[float], dict[str, int]]:
    n_docs = len(train_rows)
    df: Counter[str] = Counter()
    task_df: Counter[str] = Counter()
    for row, feats in zip(train_rows, train_raw):
        is_special = (
            row['intent'] != 'PLAN_HOLIDAY'
            or bool(row.get('interests'))
            or row.get('pace', 'unspecified') != 'unspecified'
            or row.get('edit_action', 'NEW_OR_ADD') != 'NEW_OR_ADD'
        )
        for k in feats:
            df[k] += 1
            if is_special:
                task_df[k] += 1

    candidates = [k for k, c in df.items() if c >= 2 and c < n_docs * 0.92]

    def priority(k: str) -> float:
        family_bonus = 2.8 if k.startswith(('w:', 'pw:', 's:')) else 1.8 if k.startswith(('b:', 'pb:')) else 1.0
        idf_est = math.log((1.0 + n_docs) / (1.0 + df[k])) + 1.0
        return family_bonus * (df[k] + 4.0 * task_df[k]) * idf_est

    candidates.sort(key=priority, reverse=True)
    vocab = candidates[:max_features]
    vocab_idx = {k: i for i, k in enumerate(vocab)}
    idf = [round(math.log((1.0 + n_docs) / (1.0 + df[k])) + 1.0, 5) for k in vocab]
    return vocab, idf, vocab_idx


def vectorize_raw(raw_list: list[dict[str, float]], vocab_idx: dict[str, int], idf: list[float]) -> list[list[tuple[int, float]]]:
    out: list[list[tuple[int, float]]] = []
    for raw in raw_list:
        vec: list[tuple[int, float]] = []
        norm_sq = 0.0
        for k, tf in raw.items():
            idx = vocab_idx.get(k)
            if idx is not None:
                v = tf * idf[idx]
                vec.append((idx, v))
                norm_sq += v * v
        if norm_sq > 0.0:
            inv = 1.0 / math.sqrt(norm_sq)
            vec = [(i, v * inv) for i, v in vec]
        out.append(vec)
    return out


def compute_prototypes(vecs: list[list[tuple[int, float]]], labels: list[int], num_classes: int, dim: int) -> list[list[float]]:
    sums = [[0.0] * dim for _ in range(num_classes)]
    for vec, y in zip(vecs, labels):
        row = sums[y]
        for i, v in vec:
            row[i] += v
    protos: list[list[float]] = []
    for c in range(num_classes):
        row = sums[c]
        norm = math.sqrt(sum(v * v for v in row))
        protos.append([v / norm for v in row] if norm > 1e-12 else [0.0] * dim)
    return protos


def build_dense_tensor(vecs: list[list[tuple[int, float]]], dim: int):
    import numpy as np
    import torch

    X = np.zeros((len(vecs), dim), dtype=np.float32)
    for r, vec in enumerate(vecs):
        for c, v in vec:
            X[r, c] = v
    return torch.from_numpy(X)


def train_multiclass_head(
    X_dense,
    train_vecs: list[list[tuple[int, float]]],
    train_y: list[int],
    num_classes: int,
    dim: int,
    *,
    epochs: int = 260,
    lr: float = 0.08,
    weight_decay: float = 1e-4,
) -> tuple[list[list[float]], list[float]]:
    if X_dense is not None:
        import torch
        import torch.nn.functional as F

        torch.manual_seed(20261203)
        y = torch.tensor(train_y, dtype=torch.long)
        n = len(train_y)
        counts = Counter(train_y)
        w_cls = torch.tensor(
            [min(5.0, max(0.5, n / (num_classes * max(1, counts[c])))) for c in range(num_classes)],
            dtype=torch.float32,
        )
        W = torch.zeros((dim, num_classes), dtype=torch.float32, requires_grad=True)
        b = torch.zeros((num_classes,), dtype=torch.float32, requires_grad=True)
        opt = torch.optim.AdamW([W, b], lr=lr, weight_decay=weight_decay)
        sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)

        for _ in range(epochs):
            opt.zero_grad()
            logits = X_dense @ W + b
            loss = F.cross_entropy(logits, y, weight=w_cls, label_smoothing=0.015)
            loss.backward()
            opt.step()
            sched.step()
        return W.detach().t().tolist(), b.detach().tolist()

    W = [[0.0] * dim for _ in range(num_classes)]
    b = [0.0] * num_classes
    counts = Counter(train_y)
    n = len(train_vecs)
    cls_w = [min(5.0, max(0.5, n / (num_classes * max(1, counts[c])))) for c in range(num_classes)]
    for epoch in range(24):
        step = 0.25 / (1.0 + 0.1 * epoch)
        for vec, y in zip(train_vecs, train_y):
            logits = [b[c] + sum(W[c][i] * v for i, v in vec) for c in range(num_classes)]
            m = max(logits)
            exps = [math.exp(z - m) for z in logits]
            s = sum(exps)
            cw = cls_w[y]
            for c in range(num_classes):
                grad = ((exps[c] / s) - (1.0 if c == y else 0.0)) * cw
                b[c] -= step * grad
                wc = W[c]
                for i, v in vec:
                    wc[i] -= step * (grad * v + weight_decay * wc[i])
    return W, b


def train_multilabel_head(
    X_dense,
    train_vecs: list[list[tuple[int, float]]],
    train_Y: list[list[int]],
    num_labels: int,
    dim: int,
    *,
    epochs: int = 320,
    lr: float = 0.10,
    weight_decay: float = 1e-4,
) -> tuple[list[list[float]], list[float]]:
    if X_dense is not None:
        import torch
        import torch.nn.functional as F

        torch.manual_seed(20261203)
        Y = torch.tensor(train_Y, dtype=torch.float32)
        n = len(train_Y)
        pos_counts = Y.sum(dim=0).clamp(min=1.0)
        pos_weight = ((n - pos_counts) / pos_counts).clamp(2.0, 12.0)

        W = torch.zeros((dim, num_labels), dtype=torch.float32, requires_grad=True)
        b = torch.full((num_labels,), -2.0, dtype=torch.float32, requires_grad=True)
        opt = torch.optim.AdamW([W, b], lr=lr, weight_decay=weight_decay)
        sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)

        for _ in range(epochs):
            opt.zero_grad()
            logits = X_dense @ W + b
            loss = F.binary_cross_entropy_with_logits(logits, Y, pos_weight=pos_weight)
            loss.backward()
            opt.step()
            sched.step()
        return W.detach().t().tolist(), b.detach().tolist()

    W = [[0.0] * dim for _ in range(num_labels)]
    b = [-2.0] * num_labels
    for epoch in range(24):
        step = 0.25 / (1.0 + 0.1 * epoch)
        for vec, yrow in zip(train_vecs, train_Y):
            for c in range(num_labels):
                z = b[c] + sum(W[c][i] * v for i, v in vec)
                p = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, z))))
                pw = 5.0 if yrow[c] else 1.0
                grad = (p - yrow[c]) * pw
                b[c] -= step * grad
                wc = W[c]
                for i, v in vec:
                    wc[i] -= step * (grad * v + weight_decay * wc[i])
    return W, b


def quantize_sparse_matrix(W: list[list[float]], prune_ratio: float = 0.012) -> dict[str, Any]:
    scales: list[float] = []
    postings: list[list[int]] = []
    kept = 0
    total = 0
    for row in W:
        max_abs = max((abs(v) for v in row), default=0.0)
        scale = max_abs / 127.0 if max_abs > 1e-12 else 1.0
        cutoff = max_abs * prune_ratio
        scales.append(round(scale, 6))
        flat: list[int] = []
        for idx, v in enumerate(row):
            total += 1
            if abs(v) >= cutoff and abs(v) > 1e-6:
                q = max(-127, min(127, int(round(v / scale))))
                if q != 0:
                    flat.append(idx)
                    flat.append(q)
                    kept += 1
        postings.append(flat)
    return {'scales': scales, 'postings': postings, 'nnz': kept, 'density': round(kept / max(1, total), 4)}


def invert_quantized(head: dict[str, Any]) -> dict[int, list[tuple[int, float]]]:
    inv: dict[int, list[tuple[int, float]]] = {}
    for c, (scale, flat) in enumerate(zip(head['scales'], head['postings'])):
        for i in range(0, len(flat), 2):
            inv.setdefault(flat[i], []).append((c, flat[i + 1] * scale))
    return inv


def score_batch(vecs: list[list[tuple[int, float]]], head: dict[str, Any], biases: list[float]) -> list[list[float]]:
    inv = invert_quantized(head)
    out: list[list[float]] = []
    for vec in vecs:
        scores = list(biases)
        for f_idx, val in vec:
            pairs = inv.get(f_idx)
            if pairs:
                for c, w in pairs:
                    scores[c] += val * w
        out.append(scores)
    return out


def softmax(logits: list[float], temp: float = 1.0) -> list[float]:
    inv_t = 1.0 / temp
    scaled = [z * inv_t for z in logits]
    m = max(scaled)
    exps = [math.exp(z - m) for z in scaled]
    s = sum(exps)
    return [e / s for e in exps]


def calibrate_intent_head(
    val_vecs: list[list[tuple[int, float]]],
    val_y: list[int],
    lin_head: dict[str, Any],
    lin_b: list[float],
    proto_head: dict[str, Any],
) -> dict[str, Any]:
    num_classes = len(INTENTS)
    lin_logits = score_batch(val_vecs, lin_head, lin_b)
    proto_sims = score_batch(val_vecs, proto_head, [0.0] * num_classes)

    best_score = -1e9
    best_cfg = {'proto_weight': 0.5, 'temperature': 1.0, 'min_confidence': 0.42, 'min_margin': 0.10}
    for pw in (0.0, 0.25, 0.5, 1.0, 1.5, 2.0):
        for temp in (0.7, 0.85, 1.0, 1.2, 1.5):
            nll = 0.0
            tp = [0] * num_classes
            fp = [0] * num_classes
            fn = [0] * num_classes
            for ll, ps, y in zip(lin_logits, proto_sims, val_y):
                fused = [ll[c] + pw * ps[c] for c in range(num_classes)]
                probs = softmax(fused, temp)
                nll -= math.log(max(1e-9, probs[y]))
                pred = max(range(num_classes), key=lambda c: probs[c])
                if pred == y:
                    tp[y] += 1
                else:
                    fp[pred] += 1
                    fn[y] += 1
            f1s = [2 * tp[c] / max(1, 2 * tp[c] + fp[c] + fn[c]) for c in range(num_classes)]
            macro_f1 = sum(f1s) / num_classes
            avg_nll = nll / max(1, len(val_y))
            objective = macro_f1 - 0.10 * avg_nll
            if objective > best_score:
                best_score = objective
                best_cfg = {'proto_weight': pw, 'temperature': temp, 'min_confidence': 0.42, 'min_margin': 0.10}
    return best_cfg


def calibrate_interest_thresholds(
    val_vecs: list[list[tuple[int, float]]],
    val_Y: list[list[int]],
    head: dict[str, Any],
    biases: list[float],
) -> list[float]:
    raw_scores = score_batch(val_vecs, head, biases)
    all_probs = [[1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, z)))) for z in row] for row in raw_scores]
    thresholds: list[float] = []
    for c in range(len(INTERESTS)):
        best_th, best_f1 = 0.50, -1.0
        for th_int in range(25, 85, 3):
            th = th_int / 100.0
            tp = fp = fn = 0
            for probs, yrow in zip(all_probs, val_Y):
                pred = 1 if probs[c] >= th else 0
                gold = yrow[c]
                if pred and gold:
                    tp += 1
                elif pred and not gold:
                    fp += 1
                elif not pred and gold:
                    fn += 1
            f1 = 2 * tp / max(1, 2 * tp + fp + fn)
            if f1 > best_f1:
                best_f1 = f1
                best_th = th
        thresholds.append(round(best_th, 2))
    return thresholds


def evaluate_split(
    rows: list[dict[str, Any]],
    vecs: list[list[tuple[int, float]]],
    artifact: dict[str, Any],
) -> dict[str, Any]:
    intent_cfg = artifact['intent']
    interest_cfg = artifact['interests']
    pace_cfg = artifact['pace']
    edit_cfg = artifact['edit_action']

    def eval_multiclass(gold_names: list[str], labels: list[str], head: dict[str, Any], biases: list[float], proto: dict[str, Any] | None = None, pw: float = 0.0, temp: float = 1.0):
        idx_map = {l: i for i, l in enumerate(labels)}
        k = len(labels)
        lin_batch = score_batch(vecs, head, biases)
        proto_batch = score_batch(vecs, proto, [0.0] * k) if (proto is not None and pw != 0.0) else None
        tp, fp, fn = [0] * k, [0] * k, [0] * k
        correct = 0
        for i, gname in enumerate(gold_names):
            gold = idx_map[gname]
            logits = lin_batch[i]
            if proto_batch is not None:
                logits = [logits[c] + pw * proto_batch[i][c] for c in range(k)]
            probs = softmax(logits, temp)
            pred = max(range(k), key=lambda c: probs[c])
            if pred == gold:
                correct += 1
                tp[gold] += 1
            else:
                fp[pred] += 1
                fn[gold] += 1
        per_class = {}
        f1_sum = 0.0
        for c, lbl in enumerate(labels):
            p = tp[c] / max(1, tp[c] + fp[c])
            r = tp[c] / max(1, tp[c] + fn[c])
            f1 = 2 * tp[c] / max(1, 2 * tp[c] + fp[c] + fn[c])
            f1_sum += f1
            per_class[lbl] = {'precision': round(p, 4), 'recall': round(r, 4), 'f1': round(f1, 4), 'support': tp[c] + fn[c]}
        return {
            'accuracy': round(correct / max(1, len(gold_names)), 4),
            'macro_f1': round(f1_sum / k, 4),
            'per_class': per_class,
        }

    intent_res = eval_multiclass(
        [r['intent'] for r in rows], INTENTS,
        intent_cfg['linear'], intent_cfg['biases'],
        proto=intent_cfg['prototypes'],
        pw=intent_cfg['calibration']['proto_weight'],
        temp=intent_cfg['calibration']['temperature'],
    )
    pace_res = eval_multiclass([r.get('pace', 'unspecified') for r in rows], PACES, pace_cfg['linear'], pace_cfg['biases'])
    edit_res = eval_multiclass([r.get('edit_action', 'NEW_OR_ADD') for r in rows], EDIT_ACTIONS, edit_cfg['linear'], edit_cfg['biases'])

    k_int = len(INTERESTS)
    int_batch = score_batch(vecs, interest_cfg['linear'], interest_cfg['biases'])
    tp, fp, fn = [0] * k_int, [0] * k_int, [0] * k_int
    for logits, row in zip(int_batch, rows):
        gold_set = set(row.get('interests', []))
        for c, tag in enumerate(INTERESTS):
            prob = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, logits[c]))))
            pred = prob >= interest_cfg['thresholds'][c]
            gold = tag in gold_set
            if pred and gold:
                tp[c] += 1
            elif pred and not gold:
                fp[c] += 1
            elif not pred and gold:
                fn[c] += 1
    micro_f1 = 2 * sum(tp) / max(1, 2 * sum(tp) + sum(fp) + sum(fn))
    macro_f1 = sum(2 * tp[c] / max(1, 2 * tp[c] + fp[c] + fn[c]) for c in range(k_int)) / k_int
    return {
        'rows': len(rows),
        'intent': intent_res,
        'interests': {'micro_f1': round(micro_f1, 4), 'macro_f1': round(macro_f1, 4)},
        'pace': {'accuracy': pace_res['accuracy'], 'macro_f1': pace_res['macro_f1']},
        'edit_action': {'accuracy': edit_res['accuracy'], 'macro_f1': edit_res['macro_f1']},
    }


def main() -> None:
    t0 = time.perf_counter()
    train_rows = load_jsonl(DATA_DIR / 'train.jsonl')
    val_rows = load_jsonl(DATA_DIR / 'validation.jsonl')
    test_rows = load_jsonl(DATA_DIR / 'test.jsonl')
    adv_rows = load_jsonl(DATA_DIR / 'adversarial.jsonl')

    train_raw = [extract_dual_script_features(r['text']) for r in train_rows]
    val_raw = [extract_dual_script_features(r['text']) for r in val_rows]
    test_raw = [extract_dual_script_features(r['text']) for r in test_rows]
    adv_raw = [extract_dual_script_features(r['text']) for r in adv_rows]

    vocab, idf, vocab_idx = build_vocab_and_idf(train_rows, train_raw, max_features=6500)
    dim = len(vocab)

    train_vecs = vectorize_raw(train_raw, vocab_idx, idf)
    val_vecs = vectorize_raw(val_raw, vocab_idx, idf)
    test_vecs = vectorize_raw(test_raw, vocab_idx, idf)
    adv_vecs = vectorize_raw(adv_raw, vocab_idx, idf)

    try:
        X_dense = build_dense_tensor(train_vecs, dim)
        backend_name = 'PyTorch CPU BLAS'
    except ImportError:
        X_dense = None
        backend_name = 'Pure-Python SGD'

    intent_map = {l: i for i, l in enumerate(INTENTS)}
    pace_map = {l: i for i, l in enumerate(PACES)}
    edit_map = {l: i for i, l in enumerate(EDIT_ACTIONS)}

    train_y_intent = [intent_map[r['intent']] for r in train_rows]
    val_y_intent = [intent_map[r['intent']] for r in val_rows]
    train_Y_int = [[1 if tag in r.get('interests', []) else 0 for tag in INTERESTS] for r in train_rows]
    val_Y_int = [[1 if tag in r.get('interests', []) else 0 for tag in INTERESTS] for r in val_rows]
    train_y_pace = [pace_map[r.get('pace', 'unspecified')] for r in train_rows]
    train_y_edit = [edit_map[r.get('edit_action', 'NEW_OR_ADD')] for r in train_rows]

    print(f'Training wanderline-nlu-v1 ({backend_name}) on {len(train_rows)} rows, vocab={dim}...')
    W_intent, b_intent = train_multiclass_head(X_dense, train_vecs, train_y_intent, len(INTENTS), dim, epochs=260, lr=0.08)
    protos_intent = compute_prototypes(train_vecs, train_y_intent, len(INTENTS), dim)
    q_intent = quantize_sparse_matrix(W_intent, prune_ratio=0.015)
    q_protos = quantize_sparse_matrix(protos_intent, prune_ratio=0.025)
    b_intent_r = [round(v, 5) for v in b_intent]
    intent_cal = calibrate_intent_head(val_vecs, val_y_intent, q_intent, b_intent_r, q_protos)

    W_int, b_int = train_multilabel_head(X_dense, train_vecs, train_Y_int, len(INTERESTS), dim, epochs=320, lr=0.10)
    q_int = quantize_sparse_matrix(W_int, prune_ratio=0.018)
    b_int_r = [round(v, 5) for v in b_int]
    int_thresholds = calibrate_interest_thresholds(val_vecs, val_Y_int, q_int, b_int_r)

    W_pace, b_pace = train_multiclass_head(X_dense, train_vecs, train_y_pace, len(PACES), dim, epochs=240, lr=0.08)
    q_pace = quantize_sparse_matrix(W_pace, prune_ratio=0.018)
    b_pace_r = [round(v, 5) for v in b_pace]

    W_edit, b_edit = train_multiclass_head(X_dense, train_vecs, train_y_edit, len(EDIT_ACTIONS), dim, epochs=240, lr=0.08)
    q_edit = quantize_sparse_matrix(W_edit, prune_ratio=0.018)
    b_edit_r = [round(v, 5) for v in b_edit]

    artifact: dict[str, Any] = {
        'model_version': 'wanderline-nlu-v1',
        'schema_version': 1,
        'vocab': vocab,
        'idf': idf,
        'intent': {
            'labels': INTENTS,
            'biases': b_intent_r,
            'linear': q_intent,
            'prototypes': q_protos,
            'calibration': intent_cal,
        },
        'interests': {
            'labels': INTERESTS,
            'biases': b_int_r,
            'linear': q_int,
            'thresholds': int_thresholds,
        },
        'pace': {
            'labels': PACES,
            'biases': b_pace_r,
            'linear': q_pace,
            'min_confidence': 0.55,
        },
        'edit_action': {
            'labels': EDIT_ACTIONS,
            'biases': b_edit_r,
            'linear': q_edit,
            'min_confidence': 0.55,
        },
    }

    raw_bytes = json.dumps(artifact, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    gz_bytes = gzip.compress(raw_bytes, compresslevel=9)
    MODEL_OUT.write_bytes(gz_bytes)

    report = {
        'model_version': artifact['model_version'],
        'train_seconds': round(time.perf_counter() - t0, 2),
        'vocab_size': dim,
        'artifact_raw_kb': round(len(raw_bytes) / 1024, 1),
        'artifact_gzip_kb': round(len(gz_bytes) / 1024, 1),
        'calibration': {'intent': intent_cal, 'interest_thresholds': dict(zip(INTERESTS, int_thresholds))},
        'validation': evaluate_split(val_rows, val_vecs, artifact),
        'test': evaluate_split(test_rows, test_vecs, artifact),
        'adversarial': evaluate_split(adv_rows, adv_vecs, artifact),
    }
    REPORT_OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')

    print(f'\nSaved model: {MODEL_OUT} ({report["artifact_gzip_kb"]} KB gzip / {report["artifact_raw_kb"]} KB raw)')
    print(f'Training time: {report["train_seconds"]}s')
    for name in ('validation', 'test', 'adversarial'):
        m = report[name]
        print(
            f'  {name:11s} ({m["rows"]:3d} rows) | '
            f'Intent acc={m["intent"]["accuracy"]:.4f} F1={m["intent"]["macro_f1"]:.4f} | '
            f'Interests microF1={m["interests"]["micro_f1"]:.4f} macroF1={m["interests"]["macro_f1"]:.4f} | '
            f'Pace F1={m["pace"]["macro_f1"]:.4f} | '
            f'Edit F1={m["edit_action"]["macro_f1"]:.4f}'
        )


if __name__ == '__main__':
    main()
