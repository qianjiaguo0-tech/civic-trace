"""Bounded LangGraph workflow for policy retrieval, duty matching and review."""

import os
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from . import llm
from .corpus import REGIONS, TOPICS, Ticket, detect, rewrite
from .evidence import LABELS, EvidenceRequest, Target, retrieve_evidence, role

MAX_ROUNDS = 3
NODES = {"parse": "诉求解析", "match": "职责匹配", "judge": "综合判责"}


class State(TypedDict, total=False):
    ticket: Ticket
    topics: list[str]
    issue: str
    query: str
    trace: list[dict]
    rounds: list[dict]
    request: EvidenceRequest | None
    ranking: list[dict]
    hits: list[dict]
    matched: list[dict]
    citations: list[dict]
    decision: dict


def step(s, name, detail, **extra):
    return [*s.get("trace", []), {"node": name, "detail": detail, **extra}]


def can_retry(s, caller):
    return len(s["rounds"]) < MAX_ROUNDS and not any(
        r["requester"] == caller for r in s["rounds"]
    )


def supplement(s, caller, targets: list[Target], reason: str):
    request: EvidenceRequest = {
        "requester": caller,
        "targets": targets,
        "reason": reason,
    }
    return {
        "request": request,
        "trace": step(s, NODES[caller], reason, action="request", targets=targets),
    }


def parse(s):
    t = s["ticket"]
    detected = detect(t.text)
    topics = detected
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
        "rounds": [],
        "hits": [],
        "request": None
        if issue
        else {
            "requester": "parse",
            "targets": [],
            "reason": "按诉求、辖区和受理日期检索，暂不限定部门。",
        },
        "issue": issue,
        "query": rewrite(t.text) if detected else (t.text + " " + names).strip(),
        "trace": step(s, "诉求解析", names or "事项待确认"),
    }


def match(s):
    """Only local, current policy and duty records can establish responsibility."""
    docs = [d for d in s["hits"] if d["topic"] == s["topics"][0]]
    mandates = [d for d in docs if role(d) == "mandate"]
    duties = [d for d in docs if role(d) == "duty"]
    departments = {d["department"] for d in mandates + duties}
    missing = []
    if not mandates:
        missing.append("mandate")
    if not duties:
        missing.append("duty")
    if len(departments) > 1:
        targets = ["mandate", "duty"]
        reason = "职责证据指向不同部门"
    elif missing:
        targets = missing
        reason = "缺少" + "、".join(LABELS[k] for k in targets)
    else:
        dept = mandates[0]["department"]
        return {
            "matched": [mandates[0], duties[0]],
            "trace": step(
                s, NODES["match"], f"主责条款与权责清单一致，牵头部门为{dept}。"
            ),
        }

    if can_retry(s, "match"):
        return supplement(
            s, "match", targets, reason + "，请求核查同一事项的适用依据。"
        )
    issue = f"补查后仍未能确认责任部门（{reason}），请人工核实。"
    return {"issue": issue, "trace": step(s, NODES["match"], issue)}


def conclusion(s, verdict, why, citations=None):
    citations = citations or []
    repeated = s["ticket"].returns >= 2
    if repeated:
        why += "已出现重复退单，建议主管复核后再流转。"
    return {
        "decision": {
            "verdict": verdict,
            "department": citations[0]["department"] if citations else None,
            "explanation": why,
            "manual": repeated or verdict == "人工复核",
            "repeated": repeated,
        },
        "citations": citations,
        "trace": step(s, NODES["judge"], verdict, action="finish"),
    }


def judge(s):
    """Check review-specific evidence without changing the matched department."""
    t = s["ticket"]
    if s["issue"]:
        return conclusion(s, "人工复核", s["issue"])

    matched = s["matched"]
    dept = matched[0]["department"]
    topic = s["topics"][0]
    name = TOPICS[topic]["title"]
    why = f"{t.district}的{name}事项由{dept}牵头，主责条款与权责清单相互印证。"
    if not (t.returns or t.reason):
        verdict = "建议派单"
        if t.department:
            verdict = "建议留办" if dept == t.department else "建议转派"
        return conclusion(s, verdict, why, matched)
    # Missing ticket facts cannot be repaired by searching a policy database.
    if not t.department or not t.reason:
        missing = "原承办部门" if not t.department else "退单理由"
        return conclusion(
            s, "人工复核", why + f"请补充{missing}后再审核退单。", matched
        )

    docs = [d for d in s["hits"] if d["topic"] == topic]
    procedures = [d for d in docs if role(d) == "procedure"]
    history = [d for d in docs if role(d) == "history" and d["department"] == dept]
    missing = []
    if not procedures:
        missing.append("procedure")
    if t.returns >= 2 and not history:
        missing.append("history")
    if missing and can_retry(s, "judge"):
        reason = "退单复核需要补查" + "、".join(LABELS[k] for k in missing) + "。"
        return supplement(s, "judge", missing, reason)

    if not procedures or any(d["department"] != dept for d in procedures):
        return conclusion(
            s, "人工复核", why + "缺少一致的处置条款，暂无法判断退单方向。", matched
        )

    citations = [*matched, procedures[0]]
    if t.returns >= 2:
        citations += history[:1]
        why += "已附同类案例供参考。" if history else "未查到同类案例。"
    if os.getenv("CIVIC_CHAT_URL"):
        try:
            reason = llm.review(t, matched)
        except llm.MODEL_ERRORS:
            reason = "unclear"
        if reason != "scope":
            return conclusion(
                s,
                "人工复核",
                why + "退单理由未能确认为职责范围争议，请核实退单事实。",
                citations,
            )
    if dept == t.department:
        return conclusion(
            s,
            "退单依据不足",
            why + "原承办部门与职责主体一致，建议核实退单理由及现场情况。",
            citations,
        )
    return conclusion(
        s,
        "退单方向合理",
        why + f"原承办部门为{t.department}，建议转派并核实退单理由。",
        citations,
    )


def build(index):
    def retrieve(s):
        request = s["request"]
        hits, ranking, record = retrieve_evidence(
            index,
            s["ticket"],
            s["topics"][0],
            request,
            s["hits"],
            initial_query=s["query"],
            department=s["matched"][0]["department"] if s.get("matched") else "",
        )
        number = len(s["rounds"]) + 1
        record["round"] = number
        added = len(hits) - len(s["hits"])
        detail = (
            f"第 {number} 轮 · {NODES[request['requester']]}发起，"
            f"新增 {added} 条，交给{NODES[record['return_to']]}。"
        )
        return {
            "request": None,
            "hits": hits,
            "ranking": ranking if number == 1 else s["ranking"],
            "rounds": [*s["rounds"], record],
            "trace": step(
                s, "证据检索" if number == 1 else "补充检索", detail, round=number
            ),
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
        "parse",
        lambda s: "retrieve" if s["request"] else "judge",
        ["retrieve", "judge"],
    )
    graph.add_conditional_edges(
        "retrieve", lambda s: s["rounds"][-1]["return_to"], ["match", "judge"]
    )
    graph.add_conditional_edges(
        "match",
        lambda s: "retrieve" if s["request"] else "judge",
        ["retrieve", "judge"],
    )
    graph.add_conditional_edges(
        "judge", lambda s: "retrieve" if s["request"] else END, ["retrieve", END]
    )
    return graph.compile()


def analyze(graph, ticket):
    state = graph.invoke({"ticket": ticket})
    return dict(
        **state["decision"],
        trace=state["trace"],
        query=state["query"],
        topics=[TOPICS[k]["title"] for k in state["topics"]],
        attempts=len(state["rounds"]),
        rounds=state["rounds"],
        citations=state["citations"],
        ranking=state.get("ranking", [])[:10],
    )
