"""Hybrid retrieval. Never widen the jurisdiction or the time window on retry."""

import json
import os
import re
from collections import Counter
from dataclasses import asdict

import numpy as np

from .corpus import ROOT, TOPICS, detect, documents, rewrite


def tokens(s):
    for part in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", s):
        for n in (1, 2):
            for i in range(len(part) - n + 1):
                yield part[i : i + n]


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-10)


def rrf(routes, k=60):
    scores = Counter()
    for route in routes:
        for rank, i in enumerate(route, 1):
            scores[i] += 1 / (k + rank)
    return scores


def pair_text(d):
    return f"{d.district} {d.start}至{d.end} {d.source} {d.quote}"


def query_text(q, region, day):
    return f"{region} {day} {q}"


def features(q, d, region, day):
    qset = set(tokens(q))
    title = TOPICS[d.topic]["title"]
    return np.array(
        [
            len(qset.intersection(tokens(d.quote))) / max(len(qset), 1),
            len(qset.intersection(tokens(title))) / len(set(tokens(title))),
            float(d.topic in detect(q)),
            float(region == d.district),
            float(d.start <= day <= d.end),
            float(d.kind == "P"),
            float(d.quote.startswith("第一条")),
            float(d.kind == "D"),
        ]
    )


class HybridIndex:
    """Shared candidate generation only. Each corpus owns its ranking policy."""

    def __init__(self, docs, texts, *, sparse_only=False):
        self.docs = docs
        self.lex = {}
        for t in texts:
            for word in tokens(t):
                self.lex.setdefault(word, len(self.lex))
        tf = np.array([self.vector(t) for t in texts])
        df = (tf > 0).sum(0)
        self.idf = np.log(1 + (len(tf) - df + 0.5) / (df + 0.5))
        length = tf.sum(1, keepdims=True)
        self.bm = (
            self.idf * tf * 2.5 / (tf + 1.5 * (0.25 + 0.75 * length / length.mean()))
        )
        self.encoder = None
        if sparse_only:
            return
        if path := os.getenv("CIVIC_ENCODER"):
            from sentence_transformers import SentenceTransformer

            self.encoder = SentenceTransformer(path, local_files_only=True)
            self.emb = self.encoder.encode(texts, normalize_embeddings=True)
        else:
            x = unit(tf * self.idf)
            # Eigenvectors of the smaller Gram matrix recover right singular vectors.
            val, u = np.linalg.eigh(x @ x.T)
            mask = np.flatnonzero(val > 1e-8)[-32:]
            self.projection = (x.T @ u[:, mask]) / np.sqrt(val[mask])
            self.emb = unit(x @ self.projection)

    def vector(self, s):
        x = np.zeros(len(self.lex))
        for w, f in Counter(tokens(s)).items():
            if w in self.lex:
                x[self.lex[w]] = f
        return x

    def routes(self, q, ids, limit):
        v = self.vector(q)
        nq = (
            self.encoder.encode([q], normalize_embeddings=True)[0]
            if self.encoder
            else unit((v * self.idf) @ self.projection)
        )
        sparse = self.bm @ (v > 0)
        dense = self.emb @ nq

        def best(scores):
            return sorted(
                (i for i in ids if scores[i] > 1e-7),
                key=lambda i: (-round(float(scores[i]), 8), self.docs[i].id),
            )[:limit]

        return best(sparse), best(dense)


class Index(HybridIndex):
    def __init__(self, docs=None, model=None):
        docs = list(documents() if docs is None else docs)
        super().__init__(docs, [TOPICS[d.topic]["title"] + " " + d.quote for d in docs])
        self.cross = None
        if path := os.getenv("CIVIC_CROSS"):
            from .neural import CrossScorer

            self.cross = CrossScorer(path)
        if model is None:
            model = json.loads((ROOT / "data/ranker.json").read_text(encoding="utf8"))
        self.weights = np.asarray(model)

    def search(
        self,
        text,
        region,
        day,
        *,
        dept="",
        mode="rank",
        limit=24,
        kind=None,
        topic=None,
        expand_query=True,
    ):
        ids = [
            i
            for i, d in enumerate(self.docs)
            if d.valid(region, day, dept)
            and (kind is None or d.kind == kind)
            and (topic is None or d.topic == topic)
        ]
        q = (
            rewrite(text)
            if expand_query and mode not in ("bm25", "dense", "rrf")
            else text
        )
        a, b = self.routes(q, ids, limit)
        routes = {"bm25": [a], "dense": [b]}.get(mode, [a, b])
        fusion = rrf(routes)
        final = dict(fusion)
        if mode == "rank" and final:
            if self.cross:
                scores = self.cross(
                    [
                        (query_text(text, region, day), pair_text(self.docs[i]))
                        for i in fusion
                    ]
                )
            else:
                scores = [
                    features(q, self.docs[i], region, day) @ self.weights
                    for i in fusion
                ]
            final = {i: float(s) + fusion[i] for i, s in zip(fusion, scores)}
        return [
            dict(
                **asdict(self.docs[i]),
                bm25=a.index(i) + 1 if i in a else None,
                dense=b.index(i) + 1 if i in b else None,
                rrf=round(fusion[i], 6),
                score=round(final[i], 5),
            )
            for i in sorted(final, key=lambda i: (-final[i], self.docs[i].id))[:limit]
        ]
