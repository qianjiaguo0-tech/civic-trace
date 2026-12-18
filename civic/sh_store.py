"""Immutable Shanghai snapshots and exact pgvector search. No work orders persisted."""

import hashlib
import json
import os
import re
from dataclasses import dataclass

import httpx
import numpy as np

from .corpus import ROOT
from .sh_metadata import UNFILTERED

RAW = ROOT / "artifacts" / "articles.json"
OLLAMA = "http://127.0.0.1:11434/api"
MODEL = "bge-m3:latest"
DDL = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS civic_snapshots(
 version text PRIMARY KEY, model text NOT NULL, catalog jsonb NOT NULL,
 created_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS civic_parents(
 version text REFERENCES civic_snapshots, pid text, title text NOT NULL, url text NOT NULL,
 PRIMARY KEY(version,pid));
CREATE TABLE IF NOT EXISTS civic_evidence(
 version text, eid text, pid text NOT NULL, scope text NOT NULL,
 starts date, ends date, kind text NOT NULL, payload jsonb NOT NULL, article text,
 PRIMARY KEY(version,eid), FOREIGN KEY(version,pid) REFERENCES civic_parents);
CREATE TABLE IF NOT EXISTS civic_chunks(
 version text, cid text, eid text NOT NULL, content text NOT NULL,
 embedding vector(1024) NOT NULL, PRIMARY KEY(version,cid),
 FOREIGN KEY(version,eid) REFERENCES civic_evidence);
CREATE INDEX IF NOT EXISTS civic_scope ON civic_evidence(version,scope,kind);
"""


@dataclass(frozen=True)
class Chunk:
    id: str
    eid: str
    text: str


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def parent(d):
    return digest(d.url + "|" + d.scope + "|" + d.source)[:20]


def fragments(text, size=112):
    """Respect sentence boundaries. Never let chunks span two articles."""
    current = ""
    for line in re.split(r"(?<=[。！？；])", text):
        if len(line) + len(current) > size and current:
            yield current
            current = ""
        while len(line) > size:
            yield line[:size]
            line = line[size:]
        current += line
    if current:
        yield current


def chunks(docs, articles):
    rows = []
    for doc in docs:
        if doc.kind == "directory":
            continue
        prefix = f"{doc.source} {doc.locator} "
        pieces = [doc.summary, *fragments(articles.get(doc.id, ""))]
        for n, piece in enumerate(pieces):
            rows.append(Chunk(f"{doc.id}:{n}", doc.id, prefix + piece))
    return rows


def read_articles(docs):
    if not RAW.exists():
        return {}
    by_id = {d.id: d for d in docs}
    manifest = json.loads(
        (ROOT / "data/shanghai/sources.json").read_text(encoding="utf8")
    )
    result = {}
    for key, row in json.loads(RAW.read_text(encoding="utf8")).items():
        d = by_id[key]
        if d.previous_id and row["url"] != d.url:
            d = by_id[d.previous_id]
        if (
            row["url"] != d.url
            or row["locator"] != d.locator
            or row["hash"] != digest(row["article"])
        ):
            raise ValueError(f"原文版本与目录不匹配 {key}")
        source = manifest.get(row.get("anchor"))
        if source and row.get("file_sha256") == source["sha256"]:
            d.pdf_url = source["url"]
        result[d.id] = row["article"]
    return result


def connect():
    import psycopg

    if url := os.getenv("CIVIC_DATABASE_URL"):
        return psycopg.connect(url, connect_timeout=6)
    password = os.getenv("CIVIC_DB_PASSWORD")
    if not password:
        password = next(
            (
                s.split("=", 1)[1]
                for s in (ROOT / ".env").read_text(encoding="utf8").splitlines()
                if s.startswith("CIVIC_DB_PASSWORD=")
            ),
            None,
        )
    if not password:
        raise ValueError("CIVIC_DB_PASSWORD is missing")
    return psycopg.connect(
        host="127.0.0.1",
        port=55436,
        user="civic",
        dbname="civic",
        password=password,
        connect_timeout=6,
    )


def vector(v):
    return json.dumps(v.tolist(), allow_nan=False, separators=(",", ":"))


class PgBGE:
    def __init__(self, register, issues, docs, articles):
        self.client = httpx.Client(base_url=OLLAMA + "/", trust_env=False, timeout=90)
        models = self.client.get("tags").raise_for_status().json()["models"]
        model = next((m["digest"] for m in models if m["name"] == MODEL), None)
        if not model:
            raise RuntimeError("ollama pull bge-m3")
        parts = chunks(docs, articles)
        catalog = {
            "register": register.model_dump(mode="json"),
            "issues": [i.model_dump() for i in issues],
        }
        encoded = json.dumps(catalog, sort_keys=True, ensure_ascii=False)
        self.version = digest(
            encoded
            + model
            + "".join(d.model_dump_json() for d in docs)
            + json.dumps(articles, sort_keys=True)
            + "".join(p.id + p.text for p in parts)
        )
        self.embedded = 0
        self.reused = 0
        with connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(30751601)")
            conn.execute(DDL)
            if not conn.execute(
                "SELECT 1 FROM civic_snapshots WHERE version=%s", (self.version,)
            ).fetchone():
                self.insert(conn, model, encoded, docs, articles, parts)
            self.catalog = conn.execute(
                "SELECT catalog FROM civic_snapshots WHERE version=%s", (self.version,)
            ).fetchone()[0]
            rows = conn.execute(
                """SELECT e.payload,e.article FROM civic_evidence e
                JOIN civic_parents p USING(version,pid) WHERE e.version=%s ORDER BY e.eid""",
                (self.version,),
            ).fetchall()
            self.docs = [type(docs[0]).model_validate(r[0]) for r in rows]
            self.articles = {r[0]["id"]: r[1] for r in rows if r[1]}
            self.parts = [
                Chunk(*r)
                for r in conn.execute(
                    "SELECT cid,eid,content FROM civic_chunks WHERE version=%s ORDER BY cid",
                    (self.version,),
                )
            ]
            if len(self.docs) != len(docs) or len(self.parts) != len(parts):
                raise RuntimeError("Incomplete database snapshot")

    def embed(self, texts):
        response = self.client.post(
            "embed", json={"model": MODEL, "input": texts, "truncate": False}
        )
        matrix = np.asarray(
            response.raise_for_status().json()["embeddings"], dtype=np.float32
        )
        if (
            matrix.shape != (len(texts), 1024)
            or not np.isfinite(matrix).all()
            or np.any(np.linalg.norm(matrix, axis=1) == 0)
        ):
            raise RuntimeError("Invalid bge-m3 vectors")
        return matrix

    def insert(self, conn, model, encoded, docs, articles, parts):
        v = self.version
        conn.execute(
            "INSERT INTO civic_snapshots(version,model,catalog) VALUES(%s,%s,%s)",
            (v, model, encoded),
        )
        cur = conn.cursor()
        cur.executemany(
            "INSERT INTO civic_parents VALUES (%s,%s,%s,%s)",
            list(dict.fromkeys((v, parent(d), d.source, d.url) for d in docs)),
        )
        cur.executemany(
            "INSERT INTO civic_evidence VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            [
                (
                    v,
                    d.id,
                    parent(d),
                    d.scope,
                    d.valid_from,
                    d.valid_until,
                    d.kind,
                    d.model_dump_json(),
                    articles.get(d.id),
                )
                for d in docs
            ],
        )
        # Snapshot rows stay immutable. Reuse by exact encoder digest and text,
        # even if a revision changes the evidence ID or the metadata.
        copied = conn.execute(
            """
            INSERT INTO civic_chunks(version,cid,eid,content,embedding)
            SELECT %s,p.cid,p.eid,p.content,prior.embedding
            FROM unnest(%s::text[],%s::text[],%s::text[]) p(cid,eid,content)
            JOIN LATERAL (
                SELECT c.embedding FROM civic_chunks c JOIN civic_snapshots s USING(version)
                WHERE s.model=%s AND c.content=p.content AND c.version<>%s
                ORDER BY s.created_at DESC,c.version,c.cid LIMIT 1
            ) prior ON true RETURNING cid""",
            (
                v,
                [p.id for p in parts],
                [p.eid for p in parts],
                [p.text for p in parts],
                model,
                v,
            ),
        ).fetchall()
        reused = {r[0] for r in copied}
        parts = [p for p in parts if p.id not in reused]
        self.reused, self.embedded = len(reused), len(parts)
        for i in range(0, len(parts), 16):
            block = parts[i : i + 16]
            matrix = self.embed([p.text for p in block])
            cur.executemany(
                "INSERT INTO civic_chunks VALUES (%s,%s,%s,%s,%s::vector)",
                [
                    (v, p.id, p.eid, p.text, vector(x))
                    for p, x in zip(block, matrix, strict=True)
                ],
            )

    def nearest(self, texts, region, day, procedure, filters=UNFILTERED):
        clause, values = filters.sql()
        # Exact scan is appropriate for the small filtered pool. Enforce scope in SQL too.
        batches = []
        vectors = self.embed(texts)
        with connect() as conn:
            for x in vectors:
                rows = conn.execute(
                    """
                    SELECT cid, 1-(embedding <=> %s::vector) AS similarity
                    FROM civic_chunks JOIN civic_evidence USING(version,eid)
                    WHERE version=%s AND scope IN ('全国','上海市',%s)
                    AND (starts IS NULL OR starts<=%s) AND (ends IS NULL OR ends>=%s)
                    AND (kind='procedure')=%s
                    """
                    + clause
                    + " ORDER BY similarity DESC,cid",
                    (vector(x), self.version, region, day, day, procedure, *values),
                )
                batches.append({r[0]: float(r[1]) for r in rows if r[1] > 0})
        return batches
