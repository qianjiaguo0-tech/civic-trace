"""Contract tests for the two independent LangGraph callbacks."""

from dataclasses import asdict, replace

import pytest

from civic.corpus import Ticket, documents
from civic.graph import MAX_ROUNDS, analyze, build
from civic.search import Index

BASE = {"text": "沿街路灯不亮", "district": "澄东区", "date": "2026-10-16"}
REVIEW = {
    "department": "物业服务中心",
    "reason": "公共道路设施不在本中心管理范围内。",
    "returns": 1,
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("CIVIC_ENCODER", "CIVIC_CROSS", "CIVIC_CHAT_URL"):
        monkeypatch.delenv(name, raising=False)


class PartialIndex(Index):
    """Simulate low first-pass recall while keeping real targeted searches."""

    def __init__(self, first, docs=None):
        super().__init__(docs)
        self.first = first
        self.calls = []

    def search(self, text, region, day, **kw):
        self.calls.append((text, region, day, kw))
        if kw.get("kind") is None:
            return [
                asdict(d)
                for d in self.docs
                if d.valid(region, day)
                and d.topic == "01"
                and d.id.split("-")[-1] in self.first
            ]
        return super().search(text, region, day, **kw)


def run(index, **kw):
    return analyze(build(index), Ticket(**(BASE | kw)))


def nodes(result):
    return [item["node"] for item in result["trace"]]


def test_initial_order_without_unnecessary_retrieval():
    idx = PartialIndex(["P1", "D1"])
    result = run(idx)
    assert nodes(result) == ["诉求解析", "证据检索", "职责匹配", "综合判责"]
    assert result["verdict"] == "建议派单" and len(idx.calls) == 1
    assert result["rounds"][0]["queries"][0]["query"] == idx.calls[0][0]


@pytest.mark.parametrize(
    ("first", "target", "kind"), [(["P1"], "duty", "D"), (["D1", "P2"], "mandate", "P")]
)
def test_match_only_requests_the_missing_source(first, target, kind):
    idx = PartialIndex(first)
    result = run(idx)
    assert [r["requester"] for r in result["rounds"]] == ["parse", "match"]
    assert result["rounds"][1]["targets"] == [target]
    assert idx.calls[1][-1]["kind"] == kind
    assert nodes(result)[-3:] == ["补充检索", "职责匹配", "综合判责"]
    assert result["department"] == "市政养护中心"
    assert [d["id"] for d in result["ranking"]] == result["rounds"][0]["queries"][0][
        "added_ids"
    ]


def test_judge_returns_directly_after_procedure_check():
    idx = PartialIndex(["P1", "D1"])
    result = run(idx, **REVIEW)
    assert nodes(result) == [
        "诉求解析",
        "证据检索",
        "职责匹配",
        "综合判责",
        "补充检索",
        "综合判责",
    ]
    assert result["rounds"][1]["requester"] == "judge"
    assert result["rounds"][1]["targets"] == ["procedure"]
    assert result["rounds"][1]["queries"][0]["added_ids"] == ["E-01-2026-P2"]
    assert REVIEW["reason"] in idx.calls[1][0]
    assert result["verdict"] == "退单方向合理"


def test_two_callbacks_share_evidence_and_keep_filters():
    idx = PartialIndex(["P1"])
    result = run(idx, **(REVIEW | {"returns": 3}))
    rounds = result["rounds"]
    assert [(r["requester"], r["return_to"]) for r in rounds] == [
        ("parse", "match"),
        ("match", "match"),
        ("judge", "judge"),
    ]
    assert rounds[-1]["targets"] == ["procedure", "history"]
    assert result["manual"] and result["attempts"] == MAX_ROUNDS
    assert REVIEW["department"] not in idx.calls[0][0]
    assert REVIEW["reason"] not in idx.calls[0][0]
    for n, (text, region, day, kw) in enumerate(idx.calls):
        assert region == BASE["district"] and day == BASE["date"]
        assert not kw.get("dept")
        if n:
            assert kw["topic"] == "01"
    queries = [q for r in rounds for q in r["queries"]]
    assert [q["query"] for q in queries] == [c[0] for c in idx.calls]
    added = [i for q in queries for i in q["added_ids"]]
    assert len(added) == len(set(added)) == 4
    assert [d["id"] for d in result["citations"]] == added


@pytest.mark.parametrize("conflict", [True, False])
def test_unresolved_procedure_does_not_loop(conflict):
    docs = [
        replace(d, department="其他") if d.id.endswith("P2") else d
        for d in documents()
        if conflict or not d.id.endswith("P2")
    ]
    result = run(PartialIndex(["P1", "D1"], docs), **REVIEW)
    assert result["attempts"] == 2
    assert result["verdict"] == "人工复核"
    assert "处置条款" in result["explanation"]
    assert len(result["citations"]) == 2


def test_history_is_optional_and_cannot_replace_policy():
    docs = [d for d in documents() if d.kind != "H"]
    result = run(PartialIndex(["P1", "D1", "P2"], docs), **(REVIEW | {"returns": 3}))
    assert result["manual"] and "未查到同类案例" in result["explanation"]
    assert result["rounds"][-1]["queries"][0]["added_ids"] == []
    docs = [d for d in documents() if d.kind != "P"]
    result = run(PartialIndex(["H1", "D1"], docs), **REVIEW)
    assert result["manual"] and result["department"] is None
    assert result["attempts"] == 2


def test_missing_ticket_facts_cannot_be_retrieved():
    result = run(PartialIndex(["P1", "D1"]), department="物业服务中心", returns=1)
    assert result["manual"] and result["attempts"] == 1
    assert "退单理由" in result["explanation"]
    result = run(PartialIndex(["P1", "D1"]), text="外面太吵了")
    assert result["rounds"] == [] and result["manual"]


def test_demo_repeated_returns_and_new_case_do_not_share_state():
    graph = build(Index())
    repeated = analyze(
        graph,
        Ticket(
            text="新桥工地每天半夜打桩，声音很大，附近居民没法休息。",
            district="澄西区",
            date="2026-10-16",
            department="建设管理中心",
            reason="属于噪声，建议转其他部门。",
            returns=3,
        ),
    )
    assert [r["requester"] for r in repeated["rounds"]] == ["parse", "match", "judge"]
    assert repeated["rounds"][-1]["targets"] == ["history"]
    new = analyze(graph, Ticket(**BASE))
    assert new["verdict"] == "建议派单"
    assert all(d["district"] == "澄东区" for d in new["citations"])
    assert all(r["requester"] != "judge" for r in new["rounds"])
