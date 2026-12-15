"""Bounded evidence loop for a single ticket. No autonomous dispatch."""

import os
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from . import llm
from .corpus import REGIONS, TOPICS, Ticket, detect, rewrite


class State(TypedDict, total=False):
    ticket: Ticket
    topics: list[str]
    query: str
    trace: list[dict]
    attempts: int
    ranking: list[dict]
    hits: list[dict]
    citations: list[dict]
    sufficient: bool
    decision: dict
    issue: str


def step(s, name, detail):
    return s.get("trace", []) + [{"node": name, "detail": detail}]


def parse(s):
    t = s["ticket"]
    topics = detect(t.text)
    issue = ""
    if os.getenv("CIVIC_CHAT_URL"):
        try:
            predicted = llm.classify(t.text)
            if topics and set(predicted) != set(topics):
                issue = "模型与词表判断不一致，请人工核实事项。"
            else:
                topics = predicted
        except llm.MODEL_ERRORS:
            issue = "模型未返回可验证结果，请人工核实。"
    names = "、".join(TOPICS[k]["title"] for k in topics)
    if not topics and not issue:
        issue = "无法确定具体事项，请补充地点、设施类型或干扰来源。"
    elif len(topics) > 1:
        issue = "涉及多个事项，请拆分工单后分别核实。"
    elif any(r in t.text and r != t.district for r in REGIONS):
        issue = "描述中的行政区与所选辖区冲突，请先核实事发地点。"
    elif any(w in t.text for w in ("不是", "并非", "不涉及", "不属于")):
        issue = "描述包含否定语义，请核实实际诉求后再分派。"
    return {
        "topics": topics,
        "attempts": 0,
        "issue": issue,
        "query": rewrite(t.text) if detect(t.text) else (t.text + " " + names).strip(),
        "trace": step(s, "诉求解析", names or "事项待确认"),
    }


def build(index):
    def retrieve(s):
        t = s["ticket"]
        args = (
            t.text if detect(t.text) else s["query"],
            t.district,
            t.date.isoformat(),
        )
        again = s["attempts"] > 0
        if not again:
            ranking = index.search(*args)
            hits = ranking[:5]
        else:
            ranking = s["ranking"]
            hits = s["hits"].copy()
            topic = s["topics"][0]
            # Fetch by missing evidence type, retaining the original filters.
            for kind in ("P", "D", "H"):
                more = index.search(*args, kind=kind, topic=topic, limit=3)
                seen = {x["id"] for x in hits}
                hits.extend(x for x in more if x["id"] not in seen)
        return {
            "hits": hits,
            "ranking": ranking,
            "attempts": s["attempts"] + 1,
            "trace": step(
                s,
                "补充检索" if again else "证据检索",
                f"{t.district} · {t.date} · {len(hits)} 条候选",
            ),
        }

    def match(s):
        topic = s["topics"][0] if len(s["topics"]) == 1 else None
        hits = [d for d in s["hits"] if d["topic"] == topic]
        policies = [
            d for d in hits if d["kind"] == "P" and d["quote"].startswith("第一条")
        ]
        duties = [d for d in hits if d["kind"] == "D"]
        valid = bool(
            policies
            and duties
            and len({d["department"] for d in policies + duties}) == 1
        )
        citations = []
        if valid:
            citations = [policies[0], duties[0]]
            history = [
                d
                for d in hits
                if d["kind"] == "H" and d["department"] == duties[0]["department"]
            ]
            citations += history[:1]
        return {
            "sufficient": valid,
            "citations": citations,
            "trace": step(
                s,
                "职责匹配",
                "政策与权责清单一致" if valid else "缺少一致的政策和权责证据",
            ),
        }

    def judge(s):
        t = s["ticket"]
        dept = None
        repeated = t.returns >= 2
        if s["issue"] or not s["sufficient"]:
            verdict = "人工复核"
            why = (
                s["issue"]
                or "没有找到在该区、该日同时有效且相互印证的政策和权责清单。请核实依据。"
            )
        else:
            dept = s["citations"][0]["department"]
            name = TOPICS[s["topics"][0]]["title"]
            why = (
                f"{t.district}的{name}事项由{dept}牵头，政策第一条与权责清单相互印证。"
            )
            if not t.department:
                verdict = "建议派单" if not (t.returns or t.reason) else "人工复核"
                if verdict == "人工复核":
                    why += "缺少原承办部门，无法核验退单。"
            elif not (t.returns or t.reason):
                verdict = "建议留办" if dept == t.department else "建议转派"
            elif not t.reason:
                verdict = "人工复核"
                why += "缺少退单理由，请补充后复核。"
            elif dept == t.department:
                verdict = "退单依据不足"
                why += "原承办部门与职责主体一致，建议核实退单理由及现场情况。"
            else:
                verdict = "退单方向合理"
                why += f"原承办部门为{t.department}，建议转派并核实退单理由。"
            if t.reason and t.department and os.getenv("CIVIC_CHAT_URL"):
                try:
                    reason = llm.review(t, s["citations"])
                except llm.MODEL_ERRORS:
                    reason = "unclear"
                if reason != "scope":
                    verdict = "人工复核"
                    why = f"权责证据指向{dept}，但退单理由未能确认为职责范围争议。请核实退单事实。"
        if repeated:
            why += "已出现重复退单，建议主管复核后再流转。"
        return {
            "decision": {
                "verdict": verdict,
                "department": dept,
                "explanation": why,
                "manual": repeated or verdict == "人工复核",
                "repeated": repeated,
            },
            "trace": step(s, "综合判责", verdict),
        }

    graph = StateGraph(State)
    for name, node in [
        ("parse", parse),
        ("retrieve", retrieve),
        ("match", match),
        ("judge", judge),
    ]:
        graph.add_node(name, node)
    graph.add_edge(START, "parse")
    graph.add_conditional_edges(
        "parse", lambda s: "judge" if s["issue"] else "retrieve", ["judge", "retrieve"]
    )
    graph.add_edge("retrieve", "match")
    graph.add_conditional_edges(
        "match",
        lambda s: "judge" if s["sufficient"] or s["attempts"] >= 2 else "retrieve",
        ["judge", "retrieve"],
    )
    graph.add_edge("judge", END)
    return graph.compile()


def analyze(graph, ticket):
    state = graph.invoke({"ticket": ticket})
    return dict(
        **state["decision"],
        trace=state["trace"],
        query=state["query"],
        topics=[TOPICS[k]["title"] for k in state["topics"]],
        attempts=state["attempts"],
        citations=state.get("citations", []),
        ranking=state.get("ranking", [])[:10],
    )
