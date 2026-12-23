"""Shanghai workflow. A role is resolved only after the policy evidence gate."""

import re
from datetime import date
from functools import lru_cache
from threading import RLock
from typing import Annotated, Literal, TypedDict

from fastapi import APIRouter, HTTPException, Query
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from .sh_intent import IntentAudit, interpret
from .sh_kb import (
    DATA,
    DISTRICTS,
    PROCEDURE,
    Basis,
    Hit,
    Issue,
    OfficeLocation,
    ShanghaiIndex,
    ShanghaiTicket,
    clean,
    read,
)
from .sh_metadata import Category, Filters, Level, Role, preferences
from .sh_rank import followup, rewrite
from .sh_store import RAW, digest

router = APIRouter(prefix="/api/shanghai", tags=["上海 · 公开资料试点"])


class QueryLog(BaseModel):
    label: str
    query: str
    added_ids: list[str]
    filters: Filters = Filters()
    preferences: Filters = Filters()


class Round(BaseModel):
    round: int
    requester: str
    return_to: str
    queries: list[QueryLog]


class Event(BaseModel):
    node: str
    detail: str
    action: str = "complete"
    round: int | None = None


@lru_cache(maxsize=1)
def subdistricts():
    areas = read("subdistricts")["districts"]
    if areas.keys() != DISTRICTS.keys() or any(not names for names in areas.values()):
        raise ValueError("街镇名录缺少行政区")
    return areas


class Site(BaseModel):
    district: str
    basis: Basis
    subdistrict: str
    address: str
    display: str
    status: Literal["待核实", "待补充", "已填报"]


def resolve_site(t: ShanghaiTicket) -> Site:
    # Keep entered values intact for review. Do not infer a district from an office.
    prefix = "上海市" + t.district

    def local(value):
        return value.removeprefix("上海市").removeprefix(t.district).strip()

    town = local(clean(t.subdistrict))
    detail = local(t.address)
    areas = subdistricts()
    valid = areas[t.district]
    embedded = next(
        (
            name
            for names in areas.values()
            for name in names
            if clean(detail).startswith(name)
        ),
        "",
    )
    raw = clean(t.subdistrict + " " + t.address)
    conflict = any(d in raw for d in DISTRICTS if d != t.district) or re.search(
        r"跨区|外省|外市|非上海|临港|自贸区|保税区|机场|示范区|管委会|开发区|"
        r"(?:江苏|浙江|安徽|广东|福建|山东|河北|河南|湖北|湖南|江西)省|"
        r"(?:北京|天津|重庆|苏州|杭州|昆山|嘉兴|南京|宁波|深圳|广州)市",
        raw,
    )
    if town and town not in valid:
        conflict = True
    if embedded:
        if embedded not in valid or (town and embedded != town):
            conflict = True
        elif detail.startswith(embedded):
            town = embedded
            detail = detail.removeprefix(town).strip()
    elif re.match(r"^[\u4e00-\u9fff]{2,10}街道", detail):
        conflict = True
    if conflict:
        status = "待核实"
        display = " · ".join(filter(None, (t.subdistrict, t.address)))
    else:
        status = (
            "已填报"
            if detail and detail not in {"未知", "不详", "待确认", "待补充"}
            else "待补充"
        )
        display = prefix + town + detail
    return Site(
        district=t.district,
        basis=t.basis,
        subdistrict=t.subdistrict,
        address=t.address,
        display=display,
        status=status,
    )


class Result(BaseModel):
    site: Site
    office_location: OfficeLocation | None
    intent: IntentAudit
    district_code: str
    topics: list[str]
    department: str
    verdict: str
    manual: bool
    repeated: bool
    explanation: str
    gaps: list[str]
    citations: list[Hit]
    ranking: list[Hit]
    query: str
    attempts: int
    rounds: list[Round]
    trace: list[Event]


class State(TypedDict, total=False):
    site: Site
    intent: IntentAudit
    ticket: ShanghaiTicket
    issues: list[Issue]
    gaps: list[str]
    query: str
    hits: dict[str, Hit]
    ranking: list[Hit]
    request: Literal["parse", "match", "judge"]
    missing: list[str]
    office: Hit | None
    rounds: list[Round]
    trace: list[Event]
    result: Result


def guard(index, t, issues):
    problems = []
    s = clean(t.text).replace("二〇二六年", "2026年").replace("二零二六年", "2026年")
    if not index.covered(t.date) and index.searchable(t.date):
        problems.append(
            f"资料仅核对至 {index.register.snapshot}，后续条款仅供参考，请人工确认受理日版本。"
        )
    elif not index.covered(t.date):
        problems.append(
            f"受理日期超出已核对窗口 {index.register.window_start} 至 {index.register.snapshot}，请核实对应版本。"
        )
    if not issues:
        problems.append(
            "未识别受支持的明确事项，请补充对象、发生地点和希望处理的问题。"
        )
    if len(issues) > 1:
        problems.append("涉及多个事项，请拆单后分别核实。")
    if any(
        re.search(
            re.escape(area.removesuffix("新区") if area == "浦东新区" else area[:-1])
            + r"(?:区|新区|的|有|一家|境内|这边|那边|街道)",
            s,
        )
        for area in DISTRICTS
        if area != t.district
    ) or re.search(
        r"跨区|外省|外市|外地|非上海|江苏|浙江|北京|苏州|杭州|昆山|嘉兴|临港|自贸区|保税区|机场|示范区|管委会|开发区",
        s,
    ):
        problems.append("涉及其他辖区或特殊管理区域，请先核实管辖范围和授权。")
    if re.search(
        r"并没有|不曾|未发生|并无|已无|不再|(?<!是)不是|并非|没有.{0,6}(油烟|欠薪|拖欠|垃圾|噪声)|不涉及|已解决|无需|不要投诉|非本区|辟谣|撤诉|同时|另外|以及|还要投诉|还反映|还有|另有|火灾|爆炸|受伤|被困|急救|人身危险",
        s,
    ):
        problems.append("存在否定、复杂诉求或紧急线索，请人工核实原意及处置优先级。")
    if any(
        year != "2026" for year in re.findall(r"(?:19|20)\d{2}(?=年|届|[-/])", s)
    ) or re.search("去年|往年|前年", s):
        problems.append("描述涉及其他年度，须核对当时适用版本。")
    for i in issues:
        if t.basis != i.basis:
            problems.append(f"请确认所选区是{i.basis}，不能只按来电人所在地推荐。")
        if i.id == "school" and "2026" not in s:
            problems.append("请明确咨询的是 2026 年小学招生。")
        if i.id == "school" and t.district == "崇明区" and "本市户籍" not in s:
            problems.append("当前崇明区资料仅覆盖本市户籍，请确认户籍条件。")
        if not i.role:
            problems.append(i.tip)
    if t.department and any(
        area in t.department for area in DISTRICTS if area != t.district
    ):
        problems.append("原承办部门不在所选区，请核对跨区流转记录。")
    if bool(t.reason) or t.returns:
        if not t.department:
            problems.append("请补充原承办部门。")
        if not t.reason:
            problems.append("请补充退单申请说明。")
    if t.channel == "市房管局转派" and not (
        len(issues) == 1 and issues[0].role == "housing"
    ):
        problems.append("转派来源与当前事项不匹配，请核实工单来源。")
    return problems


def references(s, index):
    code = DISTRICTS[s["ticket"].district].code
    return list(
        dict.fromkeys(
            index.versioned_id(key, s["ticket"].date)
            for i in s["issues"]
            for key in i.references(code)
        )
    )


def build(index):
    def parse(s):
        t = s["ticket"]
        issues, audit = interpret(index, t.text)
        gaps = guard(index, t, issues)
        site = resolve_site(t)
        if site.status == "待核实":
            gaps.append(
                "请核实区与街镇是否匹配、街镇是否在名录内，以及地点是否涉及特殊管理区域。"
            )
        query = t.text if audit.method != "bge-qwen" else f"{t.text} {issues[0].title}"
        return {
            "site": site,
            "intent": audit,
            "issues": issues,
            "query": query,
            "gaps": gaps,
            "request": "parse",
            "missing": [],
            "rounds": [],
            "hits": {},
            "trace": [
                Event(
                    node="诉求解析",
                    detail=f"{t.district} · {t.basis} · 地点{site.status} · "
                    + ("、".join(i.title for i in issues) or "待确认")
                    + " · "
                    + audit.note,
                )
            ],
        }

    def retrieve(s):
        t = s["ticket"]
        actor = s["request"]
        initial = actor == "parse"
        hits = s["hits"].copy()
        logs = []
        ranking = s.get("ranking", [])
        signals = preferences(s["issues"])
        if initial:
            # The first search is global within jurisdiction. No department filter.
            ranking = index.lookup(s["query"], t.district, t.date, prefer=signals)
            picked = ranking[:5]
            for h in picked:
                hits[h.id] = h
            logs.append(
                QueryLog(
                    label="原问与扩词并行",
                    preferences=signals,
                    query=rewrite(s["query"]),
                    added_ids=[h.id for h in picked],
                )
            )
        else:
            procedure = actor == "judge"
            q = followup(t.text, s["issues"], procedure)
            related = (
                []
                if procedure
                else list(dict.fromkeys(h.parent_id for h in ranking[:3]))[:2]
            )
            if not procedure and signals.roles and len(s["issues"]) == 1:
                narrow = Filters(roles=signals.roles)
                targeted = index.lookup(
                    q, t.district, t.date, limit=5, filters=narrow, prefer=signals
                )
                extra = [h.id for h in targeted if h.id not in hits]
                hits.update({h.id: h for h in targeted if h.id not in hits})
                logs.append(
                    QueryLog(
                        label="定向补查职责",
                        query=q,
                        added_ids=extra,
                        filters=narrow,
                        preferences=signals,
                    )
                )
            strict = (
                Filters(roles=("housing",), categories=("退单程序",))
                if procedure
                else Filters()
            )
            found = index.lookup(
                q,
                t.district,
                t.date,
                limit=12,
                procedure=procedure,
                related=related,
                filters=strict,
                prefer=signals,
            )
            added = []
            for h in found:
                if h.id not in hits:
                    hits[h.id] = h
                    added.append(h.id)
            logs.append(
                QueryLog(
                    label="程序核对" if procedure else "回溯高排名文件，补查职责与例外",
                    query=q,
                    added_ids=added,
                    filters=strict,
                    preferences=signals,
                )
            )
        n = len(s["rounds"]) + 1
        entry = Round(
            round=n,
            requester=actor,
            return_to="judge" if actor == "judge" else "match",
            queries=logs,
        )
        event = Event(
            node="政策检索",
            round=n,
            detail=f"第 {n} 轮 · 仅限全国、上海市和{t.district}适用文件。新增 {len(hits) - len(s['hits'])} 条。",
        )
        return {
            "hits": hits,
            "ranking": ranking,
            "rounds": s["rounds"] + [entry],
            "trace": s["trace"] + [event],
        }

    def match(s):
        t = s["ticket"]
        missing = [k for k in references(s, index) if k not in s["hits"]]
        gaps = list(s["gaps"])
        if (
            missing
            and s["request"] == "parse"
            and index.searchable(t.date)
            and len(s["issues"]) == 1
        ):
            return {
                "request": "match",
                "missing": missing,
                "trace": s["trace"]
                + [
                    Event(
                        node="职责匹配",
                        detail="缺少 " + "、".join(missing),
                        action="request",
                    )
                ],
            }
        if missing and s["issues"]:
            gaps.append("缺少适用条款或区级文件，禁止仅按部门名称推断。")
        office = None
        if not gaps and len(s["issues"]) == 1:
            record = index.offices.get((t.district, s["issues"][0].role))
            if record and index.eligible(record, t.district, t.date):
                office = Hit(**record.model_dump(exclude_defaults=True))
            else:
                gaps.append("找不到本区对应机构。")
        event = Event(
            node="职责匹配",
            detail=office.department if office else "未满足唯一事项、地域与证据要求。",
        )
        return {
            "missing": [],
            "office": office,
            "gaps": gaps,
            "trace": s["trace"] + [event],
        }

    def judge(s):
        t = s["ticket"]
        review = bool(t.reason or t.returns)
        housing = (
            review
            and t.channel == "市房管局转派"
            and len(s["issues"]) == 1
            and s["issues"][0].role == "housing"
        )
        if housing and index.covered(t.date) and s["request"] != "judge":
            return {
                "request": "judge",
                "missing": list(PROCEDURE),
                "trace": s["trace"]
                + [
                    Event(
                        node="综合判责",
                        detail="核对市房管局转派范围和退单条件。",
                        action="request",
                    )
                ],
            }
        keys = references(s, index) + (list(PROCEDURE) if housing else [])
        citations = [s["hits"][key] for key in keys if key in s["hits"]]
        gaps = list(s["gaps"])
        office = s["office"]
        if office:
            citations.append(office)
        if review:
            if housing and all(k in s["hits"] for k in PROCEDURE):
                gaps.append(
                    "请复核联系核实记录、时限、指定办理限制和建议去向。退单理由仅作陈述，不代表审核通过。"
                )
            else:
                gaps.append("缺少适用的退单程序或办理记录，不判断能否退单。")
            if office and t.department == office.department:
                gaps.append("原承办部门与现有职责证据一致，请核实其退单依据。")
            elif office and t.department:
                gaps.append("原部门与建议核实方向不同，请查明原派单依据。")
        if t.returns >= 2:
            gaps.append("重复退单，建议主管复核。")
        manual = bool(gaps) or not office
        verdict = "退单待复核" if review else "人工核实" if manual else "建议核实"
        message = (s["issues"][0].tip if office else "") + "".join(gaps)
        trace = s["trace"] + [Event(node="综合判责", detail=message)]
        result = Result(
            site=s["site"],
            office_location=office.office_location if office else None,
            intent=s["intent"],
            district_code=DISTRICTS[t.district].code,
            topics=[i.title for i in s["issues"]],
            department=office.department if office else "",
            verdict=verdict,
            manual=manual,
            repeated=t.returns >= 2,
            explanation=message,
            gaps=gaps,
            citations=citations,
            ranking=s["ranking"],
            query=s["query"],
            attempts=len(s["rounds"]),
            rounds=s["rounds"],
            trace=trace,
        )
        return {"result": result, "trace": trace, "missing": []}

    graph = StateGraph(State)
    for node in (parse, retrieve, match, judge):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "parse")
    graph.add_edge("parse", "retrieve")
    graph.add_conditional_edges(
        "retrieve", lambda s: s["rounds"][-1].return_to, ["match", "judge"]
    )
    graph.add_conditional_edges(
        "match",
        lambda s: "retrieve" if s["missing"] else "judge",
        ["retrieve", "judge"],
    )
    graph.add_conditional_edges(
        "judge", lambda s: END if "result" in s else "retrieve", [END, "retrieve"]
    )
    return graph.compile()


_lock = RLock()


def source_version():
    paths = [
        DATA / (name + ".json")
        for name in (
            "directory",
            "issues",
            "policies",
            "metadata",
            "housing_2026",
            "school",
            "ranker",
            "semantic_ranker",
            "boundary_ranker",
            "sources",
        )
    ]
    if RAW.exists():
        paths.append(RAW)
    return digest("".join(digest(p.read_text(encoding="utf8")) for p in paths))


@lru_cache(maxsize=1)
def _load(version):
    idx = ShanghaiIndex()
    if source_version() != version:
        raise RuntimeError("知识库在加载期间变化，请重试")
    return idx, build(idx)


def engine():
    # Bind one immutable index to an entire graph run, including all callbacks.
    with _lock:
        return _load(source_version())


@router.get("/demo", summary="上海试点范围、各区部门来源和合成样例")
def demo():
    idx, _ = engine()
    return {
        **idx.register.model_dump(mode="json"),
        "regions": list(DISTRICTS),
        "subdistricts": subdistricts(),
        "examples": read("examples") + ([read("voice")] if idx.resolver else []),
        "count": len(idx.docs),
        "filters": {
            "roles": sorted(
                {r for d in idx.docs if d.kind != "procedure" for r in d.roles}
            ),
            "categories": sorted(
                {d.business_category for d in idx.docs if d.kind != "procedure"}
            ),
            "levels": sorted(
                {d.policy_level for d in idx.docs if d.kind != "procedure"}
            ),
        },
        "office_count": len(idx.offices),
        "address_count": sum(
            o.office_location is not None for o in idx.offices.values()
        ),
        **idx.status(),
        "issues": [
            {"title": i.title, "basis": i.basis, "role": i.role} for i in idx.issues
        ],
    }


@router.get("/search", summary="检索上海适用的条款摘要和区级文件")
def search(
    day: date,
    district: str = Query(json_schema_extra={"enum": list(DISTRICTS)}),
    q: str = Query(min_length=2, max_length=800),
    limit: int = Query(10, ge=1, le=24),
    role: Annotated[
        list[Role] | None, Query(description="职责方向，可重复。含协同标签")
    ] = None,
    business_category: Annotated[
        list[Category] | None, Query(description="业务分类，可重复")
    ] = None,
    policy_level: Annotated[
        list[Level] | None, Query(description="文件类型或层级，可重复")
    ] = None,
    department: str | None = Query(
        None,
        min_length=2,
        max_length=80,
        description="本区名录中的部门名称，按角色筛选",
    ),
) -> list[Hit]:
    if district not in DISTRICTS:
        raise HTTPException(422, "辖区不在上海目录中")
    idx = engine()[0]
    selected = set(role or ())
    if department:
        mapped = {
            r
            for (area, r), doc in idx.offices.items()
            if area == district and doc.department == department
        }
        if not mapped:
            raise HTTPException(422, "部门未列入本区名录")
        selected = mapped & selected if selected else mapped
        if not selected:
            return []
    strict = Filters(
        roles=tuple(sorted(selected)),
        categories=tuple(business_category or ()),
        levels=tuple(policy_level or ()),
    )
    return idx.lookup(q, district, day, limit=limit, filters=strict)


@router.post("/analyze", summary="上海标准工单研判，仅返回核实建议")
def analyze(ticket: ShanghaiTicket) -> Result:
    return engine()[1].invoke({"ticket": ticket})["result"]
