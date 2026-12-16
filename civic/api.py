import json
from datetime import date
from functools import lru_cache
from typing import Annotated

from fastapi import Body, FastAPI, Query
from fastapi.staticfiles import StaticFiles

from .api_docs import ANALYSIS_EXAMPLES, AnalysisResult, DemoResult, Evidence
from .corpus import REGIONS, ROOT, Ticket
from .graph import analyze, build
from .search import Index
from .shanghai import router

app = FastAPI(
    title="Civic Trace",
    version="1.3.0",
    description="上海公开资料试点使用 /api/shanghai，原 /api 为虚构对照组，禁止提交个人信息。",
)


@lru_cache
def engine():
    idx = Index()
    return idx, build(idx)


@app.get(
    "/api/demo",
    summary="获取示例工单与检索配置",
    responses={200: {"model": DemoResult}},
)
def demo():
    """返回样例、下拉选项、当前检索器和离线基准。提交工单前移除样例的 label。"""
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


@app.post(
    "/api/analyze",
    summary="运行单张工单研判",
    responses={200: {"model": AnalysisResult}},
)
def route(ticket: Annotated[Ticket, Body(openapi_examples=ANALYSIS_EXAMPLES)]):
    """同步执行 LangGraph。建议仅供坐席核实，人工复核也返回 200。先检查 manual，再读取 verdict 和 citations。"""
    return analyze(engine()[1], ticket)


@app.get(
    "/api/search",
    summary="按辖区与有效日期检索证据",
    responses={200: {"model": list[Evidence]}},
)
def search(
    day: Annotated[date, Query(description="证据适用日，格式 YYYY-MM-DD")],
    q: str = Query(min_length=1, max_length=800),
    district: str = Query(pattern="^(澄东区|澄西区)$"),
    department: str = Query(
        "", max_length=40, description="按部门全名精确过滤，留空则不限部门"
    ),
    limit: int = Query(10, ge=1, le=24, description="各路召回与最终返回条数上限"),
):
    """只执行一次混合检索，无 Agent 回调。无匹配时返回空数组。"""
    return engine()[0].search(
        q, district, day.isoformat(), dept=department, limit=limit
    )


app.include_router(router)
app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
