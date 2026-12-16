import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from civic import llm
from civic.api import app, engine
from civic.corpus import ROOT, TOPICS, Ticket, detect, documents
from civic.experiment import mine, samples
from civic.graph import analyze, build
from civic.search import Index, rrf

client = TestClient(app)
ticket = {"text": "路灯不亮了", "district": "澄东区", "date": "2026-10-16"}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for k in ("CIVIC_ENCODER", "CIVIC_CROSS", "CIVIC_CHAT_URL"):
        monkeypatch.delenv(k, raising=False)


def run(**kw):
    r = client.post("/api/analyze", json=ticket | kw)
    assert r.status_code == 200
    return r.json()


def test_index_integrity():
    docs = list(documents())
    assert len({d.id for d in docs}) == len(docs) == 136
    assert all(d.quote in d.parent for d in docs)
    assert len(next(d for d in docs if d.kind == "P").parent.splitlines()) == 2
    assert rrf([[0, 1], [1, 2]]).most_common(1)[0][0] == 1


@pytest.mark.parametrize(
    "region,day,department",
    [
        ("澄东区", "2025-12-31", "道路管理所"),
        ("澄东区", "2026-01-01", "市政养护中心"),
        ("澄西区", "2028-12-31", "街区设施中心"),
    ],
)
def test_scope(region, day, department):
    result = run(district=region, date=day)
    assert result["department"] == department
    assert {"P", "D"} <= {r["kind"] for r in result["citations"]}
    assert all(
        d["district"] == region and d["start"] <= day <= d["end"]
        for d in result["ranking"] + result["citations"]
    )


@pytest.mark.parametrize(
    "text", ["晚上外面太吵", "有路灯和工地问题", "澄西区路灯", "不是路灯"]
)
def test_abstain(text):
    r = run(text=text)
    assert (
        r["manual"] and not r["department"] and not r["citations"] and not r["attempts"]
    )


def test_no_evidence():
    r = run(date="2030-01-01")
    assert r["attempts"] == 2 and r["manual"] and not r["department"]


@pytest.mark.parametrize("conflict", [True, False])
def test_missing_or_conflicting_duty(conflict):
    docs = [
        replace(d, department="其他") if d.kind == "D" else d
        for d in documents()
        if conflict or d.kind != "D"
    ]
    result = analyze(build(Index(docs)), Ticket(**ticket))
    assert result["manual"] and result["attempts"] == 2 and not result["citations"]


def test_cases_and_trace():
    ex = client.get("/api/demo").json()["examples"]
    results = {
        t["label"]: run(**{k: v for k, v in t.items() if k != "label"}) for t in ex
    }
    assert results["首次派单"]["verdict"] == "建议派单"
    assert results["路灯报修"]["verdict"] == "退单方向合理"
    assert "补充检索" in [t["node"] for t in results["路灯报修"]["trace"]]
    assert (
        results["重复退单"]["verdict"] == "退单依据不足"
        and results["重复退单"]["manual"]
    )
    assert run(returns=2, department="物业服务中心")["manual"]
    assert run(text="小区里的路灯坏了")["department"] == "物业服务中心"


def test_department_constraint():
    r = client.get(
        "/api/search",
        params={
            "q": "路灯",
            "day": ticket["date"],
            "district": "澄东区",
            "department": "市政养护中心",
        },
    ).json()
    assert r and all(d["department"] == "市政养护中心" for d in r)


@pytest.mark.parametrize(
    "bad",
    [
        {"district": "未知区"},
        {"date": "2026-20-12"},
        {"returns": -1},
        {"text": "  "},
        {"text": "长" * 801},
    ],
)
def test_validation(bad):
    assert client.post("/api/analyze", json=ticket | bad).status_code == 422


def test_splits_and_pairs():
    train = {q for q, *_ in samples("train")}
    test = {q for q, *_ in samples("test")}
    assert not train.intersection(test)
    pairs = list(mine(engine()[0], "train"))
    assert all(p.id != n.id for _, _, p, n, _ in pairs)
    assert {"jurisdiction", "expired", "same_department", "other_duty"} == {
        r[-1] for r in pairs
    }
    assert len(json.loads((ROOT / "data/ranker.json").read_text())) == 8


def test_catalog():
    for code, t in TOPICS.items():
        assert code in detect(t["title"])


def test_model_fail_closed(monkeypatch):
    monkeypatch.setenv("CIVIC_CHAT_URL", "http://unused.invalid")
    monkeypatch.setattr(llm, "ask", lambda *args: llm.Interpretation(topics=["88"]))
    assert run()["manual"]
    monkeypatch.setattr(llm, "classify", lambda text: ["01"])
    monkeypatch.setattr(
        llm, "ask", lambda *args: llm.Review(reason="scope", citations=["invented"])
    )
    assert run(department="物业服务中心", reason="不归我管")["manual"]


def test_all_topics():
    for region in ["澄东区", "澄西区"]:
        for code, t in TOPICS.items():
            r = run(text=t["title"], district=region)
            assert r["department"] == t["east" if region == "澄东区" else "west"], code
