"""OpenAPI response contracts. The graph still returns the original dictionaries."""

from datetime import date
from typing import Literal

import typing_extensions
from pydantic import BaseModel, ConfigDict, Field
from typing_extensions import TypedDict

from .corpus import Ticket
from .evidence import Caller, Target
from .graph import MAX_ROUNDS


class Evidence(BaseModel):
    """一个带来源、有效期和原始检索分数的片段。"""

    id: str = Field(description="片段 ID，用于关联 queries[].added_ids")
    source: str = Field(description="来源文件标题（含示例版本）")
    kind: Literal["P", "D", "H"] = Field(description="P 政策、D 权责清单、H 历史案例")
    topic: str = Field(description="事项编号，保留前导零")
    district: str
    department: str = Field(description="证据所指部门")
    start: date = Field(description="有效期起日，含当日")
    end: date = Field(description="有效期止日，含当日")
    quote: str = Field(description="命中片段原文")
    parent: str = Field(description="所属父文档全文")
    bm25: int | None = Field(description="关键词名次，从 1 开始，未入榜为 null")
    dense: int | None = Field(description="向量名次，从 1 开始，未入榜为 null")
    rrf: float = Field(description="两路排名融合分数")
    score: float = Field(description="精排与融合得分之和，仅在本次查询内比较")


class QueryRecord(BaseModel):
    target: Literal["initial"] | Target
    label: str = Field(description="本次查询目的的中文名称")
    query: str = Field(description="实际传入检索器的查询文本")
    added_ids: list[str] = Field(
        description="本次新纳入证据池的 ID，按 ID 去重后可为空"
    )


class RetrievalRound(BaseModel):
    round: int = Field(ge=1, le=MAX_ROUNDS)
    requester: Caller = Field(description="发起本轮检索的节点")
    targets: list[Target] = Field(description="需要补查的目标，首轮为空数组")
    reason: str = Field(description="发起检索的原因")
    return_to: Literal["match", "judge"] = Field(description="检索完成后执行的节点")
    district: str
    date: date
    queries: list[QueryRecord] = Field(description="一轮可包含多个查询")


class TraceEntry(TypedDict):
    """按执行顺序记录。仅部分节点写入 round、action、targets。"""

    node: str
    detail: str
    round: typing_extensions.NotRequired[int]
    action: typing_extensions.NotRequired[Literal["request", "finish"]]
    targets: typing_extensions.NotRequired[list[Target]]


class AnalysisResult(BaseModel):
    verdict: Literal[
        "建议派单", "建议留办", "建议转派", "退单依据不足", "退单方向合理", "人工复核"
    ]
    department: str | None = Field(description="建议承办部门，无法匹配时为 null")
    explanation: str = Field(description="判责依据或需要人工补充的事实")
    manual: bool = Field(description="是否需要人工复核。请优先读取此字段")
    repeated: bool = Field(description="退单次数是否至少为 2")
    topics: list[str] = Field(description="事项名称，内部 State 使用事项编号")
    query: str = Field(description="初始查询文本，实际是否执行请查 attempts")
    attempts: int = Field(ge=0, le=MAX_ROUNDS, description="检索轮数，等于 rounds 长度")
    rounds: list[RetrievalRound]
    trace: list[TraceEntry]
    citations: list[Evidence] = Field(description="最终引用，可能包含补查证据")
    ranking: list[Evidence] = Field(max_length=10, description="仅首轮前十条候选")


class DemoTicket(Ticket):
    label: str = Field(description="界面样例名，提交研判前请移除")


class Metrics(BaseModel):
    r1: float = Field(alias="Recall@1")
    r5: float = Field(alias="Recall@5")
    r10: float = Field(alias="Recall@10")
    mrr: float = Field(alias="MRR")


class Benchmark(BaseModel):
    queries: int
    candidate_cutoff: int
    encoder: str
    ranker: str
    scores: dict[str, Metrics]


class DemoResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    examples: list[DemoTicket]
    departments: list[str]
    regions: list[str]
    count: int = Field(description="知识库中的片段总数")
    encoder: Literal["LSA", "Transformer"]
    ranker: Literal["Pairwise", "Cross-Encoder"]
    benchmark: Benchmark = Field(
        description="随项目发布的默认离线评测，不随模型配置切换"
    )


ANALYSIS_EXAMPLES = {
    "dispatch": {
        "summary": "首次派单",
        "value": {
            "text": "云杉路的路灯不亮了。",
            "district": "澄东区",
            "date": "2026-10-16",
        },
    },
    "repeat": {
        "summary": "重复退单与两次补查",
        "value": {
            "text": "新桥工地每天半夜打桩，声音很大，附近居民没法休息。",
            "district": "澄西区",
            "date": "2026-10-16",
            "department": "建设管理中心",
            "reason": "属于噪声，建议转其他部门。",
            "returns": 3,
        },
    },
    "unclear": {
        "summary": "信息不足，转人工",
        "value": {
            "text": "家门口太吵了，晚上睡不着，请帮忙。",
            "district": "澄东区",
            "date": "2026-10-16",
        },
    },
}
