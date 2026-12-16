"""Policy retrieval shared by the intake, duty matching and review nodes."""

from typing import Literal, TypedDict

from .corpus import TOPICS, Ticket
from .search import Index

Caller = Literal["parse", "match", "judge"]
Target = Literal["mandate", "duty", "procedure", "history"]
LABELS = {
    "mandate": "主责条款",
    "duty": "权责清单",
    "procedure": "处置条款",
    "history": "同类判责案例",
}
SOURCES = {"mandate": "P", "duty": "D", "procedure": "P", "history": "H"}
PROMPTS = {
    "mandate": "牵头受理 主管部门 职责范围",
    "duty": "权责清单 职责范围 主要任务",
    "procedure": "处置流程 核实 反馈处置进展",
    "history": "同类事项 历史判责 承办",
}


class EvidenceRequest(TypedDict):
    requester: Caller
    targets: list[Target]
    reason: str


def role(doc: dict) -> Target | None:
    """Map the demo corpus' article structure to the fact each record supports."""
    if doc["kind"] == "P":
        if doc["quote"].startswith("第一条 "):
            return "mandate"
        if doc["quote"].startswith("第二条 "):
            return "procedure"
    if doc["kind"] == "D":
        return "duty"
    if doc["kind"] == "H":
        return "history"
    return None


def retrieve_evidence(
    index: Index,
    ticket: Ticket,
    topic: str,
    request: EvidenceRequest,
    prior: list[dict],
    *,
    initial_query: str,
    department: str = "",
) -> tuple[list[dict], list[dict], dict]:
    """Keep the initial ranking separate from subsequent targeted lookups."""
    region, day = ticket.district, ticket.date.isoformat()
    caller = request["requester"]
    hits = {doc["id"]: doc for doc in prior}
    ranking = []
    queries = []

    def merge(text, candidates, target=None):
        new_ids = []
        for doc in candidates:
            if target and role(doc) != target:
                continue
            if doc["id"] not in hits:
                hits[doc["id"]] = doc
                new_ids.append(doc["id"])
        queries.append(
            {
                "target": target or "initial",
                "label": LABELS[target] if target else "初次检索",
                "query": text,
                "added_ids": new_ids,
            }
        )

    if caller == "parse":
        # No candidate department or return reason is allowed to bias the first pass.
        ranking = index.search(initial_query, region, day, expand_query=False)
        merge(initial_query, ranking[:5])
    else:
        for target in request["targets"]:
            parts = [TOPICS[topic]["title"], PROMPTS[target]]
            # Use the matched department as a query term, never as a hard filter.
            if caller == "judge":
                parts.extend([department, ticket.reason])
            text = " ".join(part for part in parts if part)
            candidates = index.search(
                text,
                region,
                day,
                kind=SOURCES[target],
                topic=topic,
                limit=8,
                expand_query=False,
            )
            merge(text, candidates, target)

    record = {
        **request,
        "return_to": "judge" if caller == "judge" else "match",
        "district": region,
        "date": day,
        "queries": queries,
    }
    return list(hits.values()), ranking, record
