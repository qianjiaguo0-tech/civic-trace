"""Shanghai register compiler. Sources and summaries are reviewed offline."""

import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import sh_rank, sh_semantic
from .corpus import ROOT, Ticket
from .search import HybridIndex
from .sh_intent import IntentResolver
from .sh_metadata import UNFILTERED, Category, Level, Role, Tags, preferences
from .sh_store import PgBGE, chunks, parent, read_articles

DATA = ROOT / "data/shanghai"


def read(name: str, folder: Path = DATA):
    return json.loads((folder / f"{name}.json").read_text(encoding="utf8"))


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, str_min_length=1
    )


class Source(Strict):
    source: str
    url: str

    @field_validator("url")
    @classmethod
    def official(cls, value):
        parsed = urlparse(value)
        if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".gov.cn"):
            raise ValueError("仅接受 HTTPS 政府域名来源")
        return value


class OfficeLocation(Source):
    """部门公开地址。联系地址不代表实际受理窗口。"""

    kind: Literal["办公地址", "联系地址", "信息公开地址"]
    address: str = Field(max_length=120)


class Clause(Strict):
    id: str
    locator: str
    summary: str


class Policy(Source):
    scope: Literal["上海市", "全国"]
    valid_from: date | None
    valid_until: date | None
    clauses: list[Clause] = Field(min_length=1)


class School(Source, Clause):
    district: str


class Evidence(Source, Clause):
    scope: str
    kind: Literal["policy", "district", "directory", "procedure"]
    pdf_url: str | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    office_location: OfficeLocation | None = None
    department: str | None = None
    role: str | None = None

    roles: tuple[Role, ...] = ()
    business_category: Category | None = None
    policy_level: Level | None = None
    previous_id: str | None = None


class Hit(Evidence):
    metadata_boost: float = 0
    reference_only: bool = False
    snapshot: date | None = None
    parent_id: str | None = None
    child_id: str | None = None
    passage: str | None = None
    context: str | None = None
    original: bool = False
    bm25: int | None = None
    dense: int | None = None
    rrf: float | None = None
    score: float | None = None


Basis = Literal[
    "事发地", "服务场所", "用工地或单位住所", "经营地或经营者住所", "拟入学区", "待确认"
]


class ShanghaiTicket(Ticket):
    """district 对应 basis 指定的业务地点。退单理由只用于人工复核。"""

    district: str = Field(description="上海市区名全称，须与 basis 对应", max_length=8)
    basis: Basis = "事发地"
    subdistrict: str = Field(
        default="", max_length=40, description="事发或业务地点所属街道、镇或乡"
    )
    address: str = Field(
        default="",
        max_length=160,
        description="与辖区依据对应的路名门牌、交叉口或地标，不填来电人联系方式",
    )
    channel: Literal["普通", "市房管局转派"] = "普通"

    @field_validator("district")
    @classmethod
    def known(cls, value):
        if value not in DISTRICTS:
            raise ValueError("请选择上海市下辖的区")
        return value

    @field_validator("date", mode="before")
    @classmethod
    def iso_date(cls, value):
        if not isinstance(value, date) and not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}", str(value)
        ):
            raise ValueError("请使用 YYYY-MM-DD")
        return value


class Issue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    title: str
    role: str
    groups: list[list[str]]
    exclude: list[str]
    required: list[str]
    basis: Basis
    tip: str

    def matches(self, text):
        return all(any(w in text for w in group) for group in self.groups) and not any(
            w in text for w in self.exclude
        )

    def references(self, code):
        return [key.format(code=code) for key in self.required]


class Office(Strict):
    office_location: OfficeLocation | None = None
    role: str
    name: str
    source: str | None = None
    url: str | None = None


class District(Source):
    district: str
    code: str = Field(pattern=r"^3101\d{2}$")
    offices: list[Office]


class Register(Strict):
    snapshot: date
    window_start: date
    code_source: str
    districts: list[District]


REGISTER = Register.model_validate(read("directory"))
DISTRICTS = {d.district: d for d in REGISTER.districts}
CODES = [
    "310101",
    "310104",
    "310105",
    "310106",
    "310107",
    "310109",
    "310110",
    "310112",
    "310113",
    "310114",
    "310115",
    "310116",
    "310117",
    "310118",
    "310120",
    "310151",
]
PROCEDURE = ("HOT2", "HOT7")


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def compile_register(folder=DATA, *, historical=False):
    register = Register.model_validate(read("directory", folder))
    if (
        register.window_start > register.snapshot
        or [d.code for d in register.districts] != CODES
        or len({d.district for d in register.districts}) != 16
    ):
        raise ValueError("区划或快照窗口不完整")
    Source(source="区划代码", url=register.code_source)
    issues = [Issue.model_validate(item) for item in read("issues", folder)]
    docs = []
    policies = read("policies", folder)
    tags = {k: Tags.model_validate(v) for k, v in read("metadata", folder).items()}
    if set(tags) != {c["id"] for p in policies for c in p["clauses"]} | {"district"}:
        raise ValueError("条款元数据缺失或存在多余标签")
    if not historical:
        amendment = Policy.model_validate(read("housing_2026", folder))
        old = next(p for p in policies if p["clauses"][0]["id"] == "HOME4")
        if {c.id for c in amendment.clauses} != {
            c["id"] for c in old["clauses"]
        } or not amendment.valid_from:
            raise ValueError("修订条款映射不完整")
        old["valid_until"] = amendment.valid_from - timedelta(days=1)
        for c in old["clauses"]:
            c["id"] += "-2023"
        policies.append(amendment.model_dump())
    for obj in policies:
        policy = Policy.model_validate(obj)
        if (
            policy.valid_from
            and policy.valid_until
            and policy.valid_from > policy.valid_until
        ):
            raise ValueError(policy.source)
        if policy.clauses[0].id == "EDU1":
            policy.valid_until = date(2026, 12, 31)
        for clause in policy.clauses:
            docs.append(
                Evidence(
                    **policy.model_dump(exclude={"clauses"}),
                    **clause.model_dump(),
                    **tags[clause.id.removesuffix("-2023")].model_dump(),
                    previous_id=(
                        clause.id + "-2023"
                        if not historical and policy.source == amendment.source
                        else None
                    ),
                    kind="procedure" if clause.id in PROCEDURE else "policy",
                )
            )
    for obj in read("school", folder):
        row = School.model_validate(obj)
        docs.append(
            Evidence(
                **row.model_dump(exclude={"district"}),
                scope=row.district,
                **tags["district"].model_dump(),
                valid_until=date(2026, 12, 31),
                kind="district",
            )
        )
    names = {}
    for district in register.districts:
        for office in district.offices:
            if not office.name.startswith(district.district) or bool(
                office.source
            ) != bool(office.url):
                raise ValueError(office.name)
            location = office.office_location
            if location and not location.address.startswith(
                "上海市" + district.district
            ):
                raise ValueError(f"{office.name}地址与区划不一致")
            record = Evidence(
                office_location=location,
                id=f"ORG-{district.code}-{office.role}",
                kind="directory",
                roles=(office.role,),
                source=office.source or district.source,
                url=office.url or district.url,
                locator=office.name,
                scope=district.district,
                department=office.name,
                role=office.role,
                summary=f"公开资料列有{office.name}。此项仅用于核对机构名称，不证明派单权限。",
            )
            names[(district.district, office.role)] = record
            docs.append(record)
    by_id = {d.id: d for d in docs}
    if len(by_id) != len(docs) or len({i.id for i in issues}) != len(issues):
        raise ValueError("重复的证据或事项编号")
    for key in PROCEDURE:
        if key not in by_id:
            raise ValueError("缺少房管转派程序依据")
    for d in register.districts:
        if by_id[f"EDU-{d.code}"].scope != d.district:
            raise ValueError("招生文件错区")
        for issue in issues:
            if (
                not issue.required
                or not issue.groups
                or (issue.role and (d.district, issue.role) not in names)
            ):
                raise ValueError(issue.id)
            for key in issue.references(d.code):
                ref = by_id[key]
                if ref.kind not in ("policy", "district") or ref.scope not in (
                    "全国",
                    "上海市",
                    d.district,
                ):
                    raise ValueError(f"{issue.id} 引用错误 {key}")
    return register, issues, docs, names


def clean(text):
    return re.sub(r"\s+", "", text)


class ShanghaiIndex:
    def __init__(self, profile=None):
        self.register, self.issues, docs, self.offices = compile_register()
        self.profile = profile or os.getenv("CIVIC_SH_PROFILE", "offline")
        if self.profile not in ("offline", "pg-bge"):
            raise ValueError("Use offline or pg-bge")
        self.store = None
        self.articles = {}
        if self.profile == "pg-bge":
            self.store = PgBGE(self.register, self.issues, docs, read_articles(docs))
            self.register = Register.model_validate(self.store.catalog["register"])
            self.issues = [
                Issue.model_validate(i) for i in self.store.catalog["issues"]
            ]
            docs = self.store.docs
            self.articles = self.store.articles
            self.offices = {(d.scope, d.role): d for d in docs if d.kind == "directory"}
        self.resolver = (
            IntentResolver(self.store, self.issues)
            if self.store and os.getenv("CIVIC_SH_INTENT", "auto") != "rules"
            else None
        )
        self.by_id = {d.id: d for d in docs}
        self.docs = [d for d in docs if d.kind != "directory"]
        self.parts = self.store.parts if self.store else chunks(docs, {})
        self.cids = {c.id: c for c in self.parts}
        self.local = HybridIndex(
            self.parts, [c.text for c in self.parts], sparse_only=bool(self.store)
        )
        self.encoder = (
            "Ollama · BGE-M3"
            if self.store
            else ("Transformer" if self.local.encoder else "LSA")
        )
        self.weights = np.asarray(read("ranker")["weights"])
        self.semantic = None
        rank = os.getenv("CIVIC_SH_RANK", "boundary")
        if self.store and rank not in {"boundary", "semantic", "pairwise"}:
            raise ValueError("CIVIC_SH_RANK must be boundary, semantic or pairwise")
        if self.store and rank in ("semantic", "boundary"):
            self.semantic = read(f"{rank}_ranker")
        self.cross = None
        if model := os.getenv("CIVIC_SH_CROSS"):
            from .neural import CrossScorer

            self.cross = CrossScorer(model)

    def status(self):
        ranker = "Shanghai Pairwise"
        if self.semantic:
            ranker = "BGE + MLP"
            if self.semantic.get("train_pairs"):
                ranker += " · 职责边界实验（合成未双审）"
        if self.cross:
            ranker = "Cross-Encoder"
        return {
            "retrieval_through": max(self.register.snapshot, today()).isoformat(),
            "storage": "PostgreSQL + pgvector" if self.store else "JSON + RAM",
            "encoder": self.encoder,
            "intent_parser": "规则 + BGE-M3 + Qwen3" if self.resolver else "规则",
            "ranker": ranker,
            "boundary_training_pairs": self.semantic.get("train_pairs", 0)
            if self.semantic and not self.cross
            else 0,
            "snapshot_id": self.store.version if self.store else "offline",
            "chunks": len(self.parts),
            "embedded_on_load": self.store.embedded if self.store else 0,
            "reused_on_load": self.store.reused if self.store else 0,
            "originals": len(self.articles),
            "parents": len({parent(d) for d in self.docs}),
        }

    def covered(self, day):
        return self.register.window_start <= day <= self.register.snapshot

    def detect(self, q):
        text = clean(q)
        expanded = text + " " + sh_rank.normalize(text)
        return [i for i in self.issues if i.matches(expanded)]

    def searchable(self, day):
        return self.register.window_start <= day <= max(today(), self.register.snapshot)

    def versioned_id(self, key, day):
        doc = self.by_id[key]
        if doc.previous_id and day < doc.valid_from:
            return doc.previous_id
        return key

    def eligible(self, d, region, day):
        return (
            self.searchable(day)
            and d.scope in ("全国", "上海市", region)
            and (not d.valid_from or d.valid_from <= day)
            and (not d.valid_until or d.valid_until >= day)
        )

    def context(self, d, region, day, filters=UNFILTERED):
        if d.id in self.articles:
            return self.articles[d.id]
        siblings = [
            x
            for x in self.docs
            if x.url == d.url
            and x.kind == d.kind
            and x.scope == d.scope
            and self.eligible(x, region, day)
            and filters.matches(x)
        ]
        return "\n".join(x.locator + "　" + x.summary for x in siblings)

    def lookup(
        self,
        q,
        region,
        day,
        *,
        limit=10,
        procedure=False,
        related=(),
        filters=UNFILTERED,
        prefer=None,
    ):
        if not self.searchable(day) or not clean(q) or region not in DISTRICTS:
            return []
        if prefer is None:
            prefer = preferences(self.detect(q))
        docs = {
            d.id: d
            for d in self.docs
            if self.eligible(d, region, day)
            and filters.matches(d)
            and (d.kind == "procedure") == procedure
        }
        pool = [i for i, c in enumerate(self.parts) if c.eid in docs]
        if not pool:
            return []
        # Retain the user's wording as a separate retrieval route.
        rewritten = sh_rank.rewrite(q)
        texts = list(dict.fromkeys((q, rewritten)))
        dense = (
            self.store.nearest(texts, region, day, procedure, filters)
            if self.store
            else None
        )
        sparse_routes = []
        dense_routes = []
        for n, query in enumerate(texts):
            if self.store:
                values = self.local.bm @ (self.local.vector(query) > 0)
                a = [
                    i
                    for i in sorted(pool, key=lambda i: (-values[i], self.parts[i].id))
                    if values[i] > 0
                ]
                b_ids = dense[n]
            else:
                a, b = self.local.routes(query, pool, len(pool))
                b_ids = [self.parts[i].id for i in b]
            factor = 1.0 if n == 0 else 1.35
            sparse_routes.append(([self.parts[i].id for i in a], factor))
            dense_routes.append((b_ids, factor))

        def collapse(routes):
            # Count a long article once per route even if many spans match.
            return [
                (
                    list(
                        dict.fromkeys(
                            self.cids[c].eid for c in ids if self.cids[c].eid in docs
                        )
                    )[: max(24, limit)],
                    w,
                )
                for ids, w in routes
            ]

        sparse = collapse(sparse_routes)
        semantic = collapse(dense_routes)
        sm = sh_rank.weighted(sparse)
        dm = sh_rank.weighted(semantic)
        hybrid = sh_rank.weighted(sparse + [(r, w * 1.2) for r, w in semantic])
        child_scores = sh_rank.weighted(sparse_routes + dense_routes)
        best = {}
        for cid in sorted(child_scores, key=lambda key: (-child_scores[key], key)):
            best.setdefault(self.cids[cid].eid, cid)
        if not hybrid:
            return []

        def positions(scores):
            return {
                k: r
                for r, k in enumerate(
                    sorted(scores, key=lambda key: (-scores[key], key)), 1
                )
            }

        bm25, vec = positions(sm), positions(dm)
        keys = sorted(hybrid, key=lambda k: (-hybrid[k], k))[: max(24, limit)]
        rerank = [
            float(sh_rank.features(rewritten, docs[k], region, day) @ self.weights)
            for k in keys
        ]
        if self.semantic:
            # Same summary embedding used by training. Long raw spans affect recall only.
            x = np.asarray(
                [
                    sh_semantic.inputs(
                        rewritten, docs[k], region, day, dense[-1].get(k + ":0", 0)
                    )
                    for k in keys
                ]
            )
            rerank = sh_semantic.score(x, self.semantic)
        if self.cross:
            rerank = self.cross(
                [
                    (f"{region} {day} {rewritten}", sh_rank.pair_text(docs[k]))
                    for k in keys
                ]
            )
        result = []
        for key, rel in zip(keys, rerank, strict=True):
            d = docs[key]
            child = self.cids[best[key]]
            result.append(
                Hit(
                    **d.model_dump(),
                    parent_id=parent(d),
                    child_id=child.id,
                    passage=child.text,
                    context=self.context(d, region, day, filters),
                    snapshot=self.register.snapshot,
                    reference_only=not self.covered(day),
                    original=key in self.articles,
                    bm25=bm25.get(key),
                    dense=vec.get(key),
                    rrf=round(hybrid[key], 6),
                    metadata_boost=prefer.boost(d),
                    score=round(float(rel) + 6.0 * hybrid[key] + prefer.boost(d), 6),
                )
            )
        ordered = sorted(result, key=lambda h: (-h.score, h.id))
        if related:
            # Follow-up can also recover siblings of previously ranked sources.
            # Use the filtered pool, not the list of IDs expected by the matcher.
            ranked = {h.id: h for h in ordered}
            for d in docs.values():
                if parent(d) in related and d.id not in ranked:
                    ordered.append(
                        Hit(
                            **d.model_dump(),
                            parent_id=parent(d),
                            context=self.context(d, region, day, filters),
                            snapshot=self.register.snapshot,
                            reference_only=not self.covered(day),
                            original=d.id in self.articles,
                        )
                    )
            ordered.sort(key=lambda h: h.parent_id not in related)
        return ordered[:limit]


if __name__ == "__main__":
    idx = ShanghaiIndex()
    print(idx.status(), len(idx.docs), len(idx.offices))
