import json
from datetime import date
from functools import lru_cache

from fastapi import FastAPI, Query
from fastapi.staticfiles import StaticFiles

from .corpus import REGIONS, ROOT, Ticket
from .graph import analyze, build
from .search import Index

app = FastAPI(
    title="Civic Trace",
    version="1.1.0",
    description="虚构工单实验环境，禁止提交个人信息。",
)


@lru_cache
def engine():
    idx = Index()
    return idx, build(idx)


@app.get("/api/demo")
def demo():
    idx, _ = engine()
    return {
        "examples": json.loads(
            (ROOT / "data/examples.json").read_text(encoding="utf-8-sig")
        ),
        "departments": sorted({d.department for d in idx.docs}),
        "regions": list(REGIONS),
        "count": len(idx.docs),
        "encoder": "Transformer" if idx.encoder else "LSA",
        "ranker": "Cross-Encoder" if idx.cross else "Pairwise",
        "benchmark": json.loads(
            (ROOT / "data/metrics.json").read_text(encoding="utf8")
        ),
    }


@app.post("/api/analyze")
def route(ticket: Ticket):
    return analyze(engine()[1], ticket)


@app.get("/api/search")
def search(
    day: date,
    q: str = Query(min_length=1, max_length=800),
    district: str = Query(pattern="^(澄东区|澄西区)$"),
    department: str = Query("", max_length=40),
    limit: int = Query(10, ge=1, le=24),
):
    return engine()[0].search(
        q, district, day.isoformat(), dept=department, limit=limit
    )


app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
