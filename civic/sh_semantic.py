"""Train a small neural reranker on frozen BGE-M3 + jurisdiction and text features."""

import json
from datetime import timedelta

import numpy as np

from .corpus import ROOT
from .search import unit
from .sh_rank import features, rewrite
from .sh_store import PgBGE, read_articles

PATH = ROOT / "data/shanghai/semantic_ranker.json"


def inputs(query, doc, region, day, similarity):
    return np.append(features(query, doc, region, day), (similarity - 0.5) * 3)


def score(x, model):
    hidden = np.tanh(x @ np.asarray(model["kernel"]) + np.asarray(model["bias"]))
    return hidden @ np.asarray(model["head"])


def train(matrix):
    # Pairwise logistic loss over a shared one-hidden-layer scorer.
    rng = np.random.default_rng(42)
    kernel = rng.normal(0, 0.25, (matrix.shape[2], 12))
    bias = np.zeros(12)
    head = rng.normal(0, 0.25, 12)
    x = matrix.reshape(-1, matrix.shape[2])
    for _ in range(360):
        h = np.tanh(x @ kernel + bias)
        delta = (h[::2] - h[1::2]) @ head
        grad = -1 / (1 + np.exp(delta)) / len(delta)
        back = np.column_stack((grad, -grad)).reshape(-1, 1)
        derivative = back * head * (1 - h * h)
        reg = 0.01
        head -= 0.25 * ((h.T @ back).ravel() + reg * head)
        kernel -= 0.25 * (x.T @ derivative + reg * kernel)
        bias -= 0.25 * derivative.sum(0)
    return {"kernel": kernel.tolist(), "bias": bias.tolist(), "head": head.tolist()}


def fit():
    from .sh_kb import compile_register

    reg, issues, docs, _ = compile_register()
    store = PgBGE(reg, issues, docs, read_articles(docs))
    by_id = {d.id: d for d in docs}
    names = {d.code: d.district for d in reg.districts}
    queries = {i.id: rewrite(i.title) for i in issues}
    data = json.loads((ROOT / "artifacts/sh_pairs.json").read_text(encoding="utf8"))
    representations = {}
    texts = list(queries.values()) + [
        p.text for p in store.parts if p.id.endswith(":0")
    ]
    for i in range(0, len(texts), 16):
        batch = texts[i : i + 16]
        representations.update(zip(batch, unit(store.embed(batch)), strict=True))
    vectors = {
        p.eid: representations[p.text] for p in store.parts if p.id.endswith(":0")
    }
    day = reg.snapshot
    rows = []
    for code, topic, pos, neg, kind in data:
        q = queries[topic]
        items = []
        for n, key in enumerate((pos, neg)):
            doc = by_id[key]
            if n and kind == "synthetic_expired":
                doc = doc.model_copy(update={"valid_until": day - timedelta(days=1)})
            items.append(
                inputs(
                    q, doc, names[code], day, float(representations[q] @ vectors[key])
                )
            )
        rows.append(items)
    x = np.array(rows)
    model = train(x)
    pred = score(x, model)
    print(
        "training pairs",
        len(rows),
        "pair agreement",
        float(np.mean(pred[:, 0] > pred[:, 1])),
    )
    PATH.write_text(
        json.dumps({**model, "count": len(rows), "encoder": "bge-m3:latest"}, indent=2)
        + "\n",
        encoding="utf8",
    )


if __name__ == "__main__":
    fit()
