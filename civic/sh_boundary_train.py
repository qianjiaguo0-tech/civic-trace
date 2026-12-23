"""Fine-tune the Shanghai MLP on the frozen synthetic boundary split only."""

import argparse
import json
from datetime import date
from itertools import product
from pathlib import Path

import numpy as np

from . import sh_boundary as b
from . import sh_semantic as mlp
from .corpus import ROOT
from .sh_kb import Evidence, compile_register, read
from .sh_rank import rewrite
from .sh_store import chunks

RUN = ROOT / "docs/results/boundary-v1"
CACHE = ROOT / "artifacts/boundary-training"
DAY = date.fromisoformat(b.DAY)


def lines(path):
    return [json.loads(s) for s in path.read_text(encoding="utf8").splitlines()]


def load_split(run=RUN):
    """Only the checked-in synthetic experiment; retain the separate release gate."""
    report = read("report", run)
    data = b.load_data()
    b.check(
        report["status"] == "synthetic_unreviewed"
        and not report["cross_split_similarity_alerts"]
        and b.sha(list(data)) == report["inputs_sha256"],
        "stale boundary inputs",
    )
    cases, docs, _, _ = data
    by_id = {c["qid"]: c for c in cases}
    groups = {}
    for split in b.SPLITS:
        rows = lines(run / f"{split}.candidates.jsonl")
        for row in rows:
            q = by_id[row["qid"]]
            p, n = row["positive_id"], row["negative_id"]
            b.check(
                row["split"] == q["split"] == split
                and row["kind"] in {"cross_role", "same_role"}
                and q["target"] == p
                and q["query"] == row["query"]
                and n in docs[p]["contrast"]
                and p not in docs[n]["protect"]
                and n not in docs[p]["protect"]
                and row["positive"] == docs[p]["passage"]
                and row["negative"] == docs[n]["passage"]
                and row["pair_id"]
                == b.sha({k: v for k, v in row.items() if k != "pair_id"}),
                "invalid or misassigned boundary pair",
            )
        groups[split] = rows
    b.check(
        b.sha([r for rows in groups.values() for r in rows]) == report["pairs_sha256"],
        "changed pairs",
    )
    return cases, docs, groups, report


def documents(docs):
    sources = read("rules", b.ROOT)["sources"]
    _, _, base, _ = compile_register(historical=True)
    historical = {d.id: d for d in base}
    out = {}
    for k, item in docs.items():
        if item["role"] == "背景":
            out[k] = historical[k]
        else:
            title, url, *_ = sources[item["source"]]
            out[k] = Evidence(
                id=k,
                scope="上海市",
                kind="policy",
                source=title,
                url=url,
                locator=item["locator"],
                summary=item["summary"],
            )
    return out


def similarities(cases, docs, encoder_digest, refresh=False, cache=CACHE):
    # Use the same expanded query and summary representation as ShanghaiIndex.
    passages = [c.text for c in chunks(docs.values(), {})]
    queries = [rewrite(c["text"]) for c in cases]
    fingerprint = b.sha([passages, queries, encoder_digest])
    if refresh:
        cache.mkdir(exist_ok=True, parents=True)
        x, model = b.embeddings(passages + queries, cache)
        b.check(model == encoder_digest, "different BGE-M3 version")
        scores = (x[len(passages) :] @ x[: len(passages)].T).clip(0, 1).round(6)
        return {
            "fingerprint": fingerprint,
            "cosine": scores.astype(float).round(6).tolist(),
        }
    frozen = read("boundary_cosine", RUN)
    b.check(frozen["fingerprint"] == fingerprint, "stale boundary cosine cache")
    return frozen


def examples(cases, docs, groups, sims, run=RUN):
    # Include all ten candidates for ranking metrics, including protected clauses.
    tops = {q["qid"]: q["top"] for q in lines(run / "queries.jsonl")}
    b.check(
        sims.shape == (len(cases), len(docs)) and np.all((sims >= 0) & (sims <= 1)),
        "bad cosine cache",
    )
    offsets = {k: i for i, k in enumerate(docs)}
    features = {}
    for c, cos in zip(cases, sims, strict=True):
        q = rewrite(c["text"])
        qid = c["qid"]
        ids = tops[qid]
        b.check(
            len(set(ids)) == len(ids) == 10 and c["target"] in ids, "invalid top ten"
        )
        features[qid] = {
            k: mlp.inputs(q, docs[k], c["district"], DAY, cos[offsets[k]]) for k in ids
        }
    parts = {}
    for split, rows in groups.items():
        queries = [c for c in cases if c["split"] == split]
        pairs = np.array(
            [
                [features[r["qid"]][r[key]] for key in ("positive_id", "negative_id")]
                for r in rows
            ]
        )
        ranking = np.array([list(features[c["qid"]].values()) for c in queries])
        target = np.array([tops[c["qid"]].index(c["target"]) for c in queries])
        cross = np.array([r["kind"] == "cross_role" for r in rows])
        parts[split] = (pairs, ranking, target, cross)
    return parts


def metrics(part, model):
    pairs, ranking, target, cross = part
    pos, neg = mlp.score(pairs, model).T
    scores = mlp.score(ranking, model)
    order = np.argsort(-scores, axis=1, kind="stable")
    ranks = (order == target[:, None]).argmax(axis=1) + 1
    return {
        "pairs": len(pairs),
        "correct": int((pos > neg).sum()),
        "cross_correct": int((pos[cross] > neg[cross]).sum()),
        "cross_pairs": int(cross.sum()),
        "loss": round(float(np.logaddexp(0, neg - pos).mean()), 7),
        "queries": len(ranks),
        "top1": int((ranks == 1).sum()),
        "mrr@10": round(float((1 / ranks).mean()), 7),
    }


def tune(train_pairs, initial, lr, anchor, steps):
    # L2 regularization toward the original MLP to limit forgetting.
    w0, b0, h0 = [np.asarray(initial[k]) for k in ("kernel", "bias", "head")]
    w, bias, h = w0.copy(), b0.copy(), h0.copy()
    x = train_pairs.reshape(-1, len(w))
    for _ in range(steps):
        hidden = np.tanh(x @ w + bias)
        delta = (hidden[::2] - hidden[1::2]) @ h
        grad = -np.exp(-np.logaddexp(0, delta)) / len(delta)
        back = np.column_stack((grad, -grad)).reshape(-1, 1)
        derivative = back * h * (1 - hidden**2)
        h -= lr * ((hidden.T @ back).ravel() + anchor * (h - h0))
        w -= lr * (x.T @ derivative + anchor * (w - w0))
        bias -= lr * (derivative.sum(0) + anchor * (bias - b0))
    return {"kernel": w.tolist(), "bias": bias.tolist(), "head": h.tolist()}


def select(train_pairs, dev, initial):
    trials = []
    best = None
    for lr, anchor, steps in product(
        (0.02, 0.1, 0.25), (0.001, 0.01, 0.1), (20, 100, 300)
    ):
        model = tune(train_pairs, initial, lr, anchor, steps)
        val = metrics(dev, model)
        config = {"lr": lr, "anchor": anchor, "steps": steps}
        trials.append({**config, "dev": val})
        key = (val["mrr@10"], val["correct"], -val["loss"])
        if best is None or key > best[0]:
            best = key, model, config
    return best[1], best[2], trials


def fit(output=CACHE, *, refresh=False):
    cases, source, groups, report = load_split()
    docs = documents(source)
    frozen = similarities(cases, docs, report["digest"], refresh, output)
    if refresh:
        (output / "boundary_cosine.json").write_text(
            json.dumps(frozen) + "\n", encoding="utf8"
        )
    parts = examples(cases, docs, groups, np.array(frozen["cosine"]))
    initial = read("semantic_ranker")
    model, config, trials = select(parts["train"][0], parts["dev"], initial)
    model.update(
        {
            "status": "synthetic_unreviewed",
            "encoder": report["encoder"],
            "base_sha256": b.sha(initial),
            "base_pairs": initial["count"],
            "train_pairs": len(groups["train"]),
            "train_pairs_sha256": b.sha(groups["train"]),
            "feature_cache_sha256": b.sha(frozen),
            "selection": config,
        }
    )
    result = {
        "model_sha256": b.sha(model),
        "status": model["status"],
        "selection": config,
        "splits": {
            split: {
                "baseline": metrics(part, initial),
                "boundary": metrics(part, model),
            }
            for split, part in parts.items()
        },
        "trials": trials,
    }
    output.mkdir(exist_ok=True, parents=True)
    for name, obj in [("boundary_ranker", model), ("comparison", result)]:
        (output / f"{name}.json").write_text(
            json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
    print(config, result["splits"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=CACHE)
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Recompute cosine features with local Ollama in a fresh output directory",
    )
    args = parser.parse_args()
    fit(args.output, refresh=args.refresh)
