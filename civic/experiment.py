"""Train a pairwise ranker and run the frozen query split. No network needed."""

import argparse
import csv
import json
from itertools import product

import numpy as np

from .corpus import REGIONS, ROOT, rewrite
from .search import Index, features, pair_text, query_text

DAY = "2026-10-16"


def samples(split):
    with (ROOT / "data/queries.tsv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            for region, key in REGIONS.items():
                code = row["topic"]
                target = f"{key[0].upper()}-{code}-2026-P1"
                yield row[split], region, target


def mine(index, split):
    """Mine from the unfiltered pool so cross-border and stale matches survive."""
    docs = index.docs
    for q, region, target in samples(split):
        pos = next(d for d in docs if d.id == target)
        sparse, dense = index.routes(rewrite(q), range(len(docs)), len(docs))
        seen = set()
        for i in sparse + dense:
            d = docs[i]
            if d.id == target or d.kind != "P" or not d.id.endswith("P1"):
                continue
            if d.district != region:
                if d.topic != pos.topic:
                    continue
                category = "jurisdiction"
            elif not d.start <= DAY <= d.end:
                category = "expired"
            elif d.department == pos.department:
                category = "same_department"
            else:
                category = "other_duty"
            if category not in seen:
                seen.add(category)
                yield q, region, pos, d, category


def train():
    index = Index(model=np.zeros(8))
    x = []
    records = []
    for q, region, p, n, kind in mine(index, "train"):
        x.append(
            features(rewrite(q), p, region, DAY) - features(rewrite(q), n, region, DAY)
        )
        records.append(
            {
                "query": query_text(q, region, DAY),
                "positive": pair_text(p),
                "negative": pair_text(n),
                "kind": kind,
            }
        )
    # Calibrate evidence types separately. Secondary clauses can support a
    # decision, but are not the primary jurisdiction clause used as the label.
    for q, region, target in samples("train"):
        p = next(d for d in index.docs if d.id == target)
        for d in index.docs:
            if d.valid(region, DAY) and d.topic == p.topic and d != p:
                x.append(
                    features(rewrite(q), p, region, DAY)
                    - features(rewrite(q), d, region, DAY)
                )
    x = np.asarray(x)
    best = None
    for lr, reg in product([0.1, 0.4, 1.0], [0.001, 0.01, 0.05]):
        w = np.zeros(x.shape[1])
        for _ in range(180):
            w += lr * ((1 / (1 + np.exp(x @ w))) @ x / len(x) - reg * w)
        index.weights = w
        metric = evaluate(index, "dev", "rank")["MRR"]
        if best is None or metric > best[0]:
            best = metric, lr, reg, w.tolist()
    (ROOT / "data/ranker.json").write_text(json.dumps(best[3]) + "\n", encoding="utf8")
    path = ROOT / "artifacts"
    path.mkdir(exist_ok=True)
    (path / "pairs.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf8",
    )
    print(f"{len(records)} mined pairs; dev MRR={best[0]}, lr={best[1]}, L2={best[2]}")


def evaluate(index, split, mode):
    ranks = []
    for q, region, target in samples(split):
        ids = [r["id"] for r in index.search(q, region, DAY, mode=mode)]
        ranks.append(ids.index(target) + 1 if target in ids else float("inf"))
    r = np.array(ranks)
    return {
        key: round(float(np.mean(v)), 4)
        for key, v in [
            ("Recall@1", r <= 1),
            ("Recall@5", r <= 5),
            ("Recall@10", r <= 10),
            ("MRR", 1 / r),
        ]
    }


def report():
    index = Index()
    result = {
        mode: evaluate(index, "test", mode)
        for mode in ["bm25", "dense", "rrf", "rewrite", "rank"]
    }
    report = {
        "queries": len(list(samples("test"))),
        "candidate_cutoff": 24,
        "encoder": "external" if index.encoder else "LSA",
        "ranker": "external" if index.cross else "pairwise",
        "scores": result,
    }
    print(json.dumps(report, indent=2))
    path = ROOT / "artifacts" if index.cross or index.encoder else ROOT / "data"
    path.mkdir(exist_ok=True)
    (path / "metrics.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["train", "eval"])
    args = parser.parse_args()
    if args.action == "train":
        train()
    else:
        report()
