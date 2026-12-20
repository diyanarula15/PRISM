#!/usr/bin/env python3
"""Train and score the Ditto sightseeing matcher on the labelled pairs in `prism_eval_match_examples`.

Needs the optional ML libraries: pip install -r backend/requirements-ml.txt

    python scripts/ditto_matcher.py train --db backend/app.db --out backend/models/ditto-sightseeing
    python scripts/ditto_matcher.py eval  --db backend/app.db --model backend/models/ditto-sightseeing

`train` fine-tunes a pre-trained language model as a 3-class pair classifier on the train split, picks the
epoch with the best validation macro-F1, and reports test and held-out-destination scores next to the
rule-based matcher (`matching.evaluate_experience_pair`) on the same pairs.
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.prism import ditto  # noqa: E402
from app.prism.matching import evaluate_experience_pair  # noqa: E402

CLASSES = list(ditto.CLASSES)


def load_pairs(db: str) -> dict[str, list[tuple[dict, dict, int]]]:
    conn = sqlite3.connect(db)
    offers = {row[0]: json.loads(row[1]) for row in
              conn.execute("SELECT offer_id, normalized_json FROM prism_offers WHERE kind = 'experience'")}
    splits: dict[str, list] = {}
    rows = conn.execute(
        "SELECT left_record_id, right_record_id, expected_class, dataset_split FROM prism_eval_match_examples "
        "WHERE entity_type = 'experience' ORDER BY example_id")
    for left, right, expected, split in rows:
        if expected in CLASSES and left in offers and right in offers:
            splits.setdefault(split, []).append((offers[left], offers[right], CLASSES.index(expected)))
    return splits


def scores(gold: list[int], predicted: list[int]) -> dict:
    per_class, f1s = {}, []
    for index, name in enumerate(CLASSES):
        tp = sum(g == index and p == index for g, p in zip(gold, predicted))
        fp = sum(g != index and p == index for g, p in zip(gold, predicted))
        fn = sum(g == index and p != index for g, p in zip(gold, predicted))
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[name] = {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4)}
        f1s.append(f1)
    accuracy = sum(g == p for g, p in zip(gold, predicted)) / max(1, len(gold))
    return {"pairs": len(gold), "accuracy": round(accuracy, 4), "macro_f1": round(sum(f1s) / len(f1s), 4),
            "per_class": per_class}


def rule_based(pairs) -> list[int]:
    """The existing matcher on the same pairs; anything outside the three classes counts as a miss."""
    out = []
    for left, right, _ in pairs:
        label = evaluate_experience_pair(left, right)["classification"]
        out.append(CLASSES.index(label) if label in CLASSES else -1)
    return out


def predict(model, tokenizer, pairs, device, batch_size=32) -> list[int]:
    import torch

    model.eval()
    out: list[int] = []
    with torch.no_grad():
        for start in range(0, len(pairs), batch_size):
            batch = pairs[start:start + batch_size]
            enc = tokenizer([ditto.serialize(a) for a, _, _ in batch], [ditto.serialize(b) for _, b, _ in batch],
                            truncation=True, max_length=256, padding=True, return_tensors="pt").to(device)
            out.extend(model(**enc).logits.argmax(-1).tolist())
    return out


def report(model, tokenizer, splits, device) -> dict:
    result = {}
    for split in ("test", "held_out_destination"):
        pairs = splits.get(split, [])
        if not pairs:
            continue
        gold = [label for _, _, label in pairs]
        result[split] = {"ditto": scores(gold, predict(model, tokenizer, pairs, device)),
                         "rule_based": scores(gold, rule_based(pairs))}
    return result


def train(args) -> int:
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    torch.set_num_threads(args.threads)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    splits = load_pairs(args.db)
    train_pairs, validation = splits.get("train", []), splits.get("validation", [])
    if not train_pairs:
        print("No labelled experience pairs in the train split. Seed a dataset first.", file=sys.stderr)
        return 1
    tokenizer = AutoTokenizer.from_pretrained(args.base)
    model = AutoModelForSequenceClassification.from_pretrained(args.base, num_labels=len(CLASSES)).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)
    rng = random.Random(args.seed)
    best, started = -1.0, time.time()
    for epoch in range(args.epochs):
        model.train()
        order = list(train_pairs)
        rng.shuffle(order)
        for start in range(0, len(order), args.batch):
            lefts, rights, labels = [], [], []
            for a, b, label in order[start:start + args.batch]:
                left, right = ditto.attributes(a), ditto.attributes(b)
                if rng.random() < args.augment:
                    left, right = ditto.augment(left, right, rng)
                lefts.append(ditto.serialize_attributes(left))
                rights.append(ditto.serialize_attributes(right))
                labels.append(label)
            enc = tokenizer(lefts, rights, truncation=True, max_length=256, padding=True, return_tensors="pt").to(device)
            loss = model(**enc, labels=torch.tensor(labels, device=device)).loss
            loss.backward()
            optimizer.step()
            optimizer.zero_grad()
        macro = scores([label for _, _, label in validation], predict(model, tokenizer, validation, device))["macro_f1"]
        print(f"epoch {epoch + 1}: validation macro-F1 {macro} ({time.time() - started:.0f}s)", flush=True)
        if macro > best:
            best = macro
            model.save_pretrained(args.out)
            tokenizer.save_pretrained(args.out)
    model = AutoModelForSequenceClassification.from_pretrained(args.out).to(device)
    result = {"input_version": ditto.DITTO_INPUT_VERSION, "base_model": args.base, "seed": args.seed,
              "train_pairs": len(train_pairs), "validation_macro_f1": best, **report(model, tokenizer, splits, device)}
    Path(args.out, "metrics.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0


def evaluate(args) -> int:
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    device = "cuda" if torch.cuda.is_available() else "cpu"
    tokenizer = AutoTokenizer.from_pretrained(args.model)
    model = AutoModelForSequenceClassification.from_pretrained(args.model).to(device)
    print(json.dumps(report(model, tokenizer, load_pairs(args.db), device), indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_train = sub.add_parser("train")
    p_train.add_argument("--db", default=str(ROOT / "backend" / "app.db"))
    p_train.add_argument("--out", default=str(ROOT / "backend" / "models" / "ditto-sightseeing"))
    p_train.add_argument("--base", default="distilroberta-base")
    p_train.add_argument("--epochs", type=int, default=4)
    p_train.add_argument("--batch", type=int, default=16)
    p_train.add_argument("--lr", type=float, default=3e-5)
    p_train.add_argument("--augment", type=float, default=0.5, help="share of training pairs that are augmented")
    p_train.add_argument("--seed", type=int, default=42)
    p_train.add_argument("--threads", type=int, default=4)
    p_train.set_defaults(func=train)
    p_eval = sub.add_parser("eval")
    p_eval.add_argument("--db", default=str(ROOT / "backend" / "app.db"))
    p_eval.add_argument("--model", default=str(ROOT / "backend" / "models" / "ditto-sightseeing"))
    p_eval.set_defaults(func=evaluate)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
