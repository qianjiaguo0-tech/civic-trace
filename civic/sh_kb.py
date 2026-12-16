"""Shanghai register compiler. Sources and summaries are reviewed offline."""

import json
import re
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .corpus import ROOT, Ticket
from .search import HybridIndex, rrf, tokens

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
    valid_from: date | None = None
    valid_until: date | None = None
    department: str | None = None
    role: str | None = None


class Hit(Evidence):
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


def compile_register(folder=DATA):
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
    for obj in read("policies", folder):
        policy = Policy.model_validate(obj)
        if (
            policy.valid_from
            and policy.valid_until
            and policy.valid_from > policy.valid_until
        ):
            raise ValueError(policy.source)
        for clause in policy.clauses:
            docs.append(
                Evidence(
                    **policy.model_dump(exclude={"clauses"}),
                    **clause.model_dump(),
                    kind="procedure" if clause.id in PROCEDURE else "policy",
                )
            )
    for obj in read("school", folder):
        row = School.model_validate(obj)
        docs.append(
            Evidence(
                **row.model_dump(exclude={"district"}),
                scope=row.district,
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
            record = Evidence(
                id=f"ORG-{district.code}-{office.role}",
                kind="directory",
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


class ShanghaiIndex(HybridIndex):
    def __init__(self):
        self.register, self.issues, docs, self.offices = compile_register()
        self.by_id = {d.id: d for d in docs}
        indexed = [d for d in docs if d.kind != "directory"]
        texts = [f"{d.source} {d.locator} {d.summary}" for d in indexed]
        super().__init__(indexed, texts)

    def covered(self, day):
        return self.register.window_start <= day <= self.register.snapshot

    def detect(self, q):
        return [i for i in self.issues if i.matches(clean(q))]

    def eligible(self, d, region, day):
        return (
            self.covered(day)
            and d.scope in ("全国", "上海市", region)
            and (not d.valid_from or d.valid_from <= day)
            and (not d.valid_until or d.valid_until >= day)
        )

    def lookup(self, q, region, day, *, limit=10, only=None, procedure=False):
        if not self.covered(day) or not clean(q):
            return []
        pool = [
            i
            for i, d in enumerate(self.docs)
            if self.eligible(d, region, day)
            and (only is None or d.id in only)
            and (procedure or d.kind != "procedure")
        ]
        if not pool:
            return []
        a, b = self.routes(q, pool, max(24, limit))
        fusion = rrf([a, b])
        terms = {w for w in tokens(q) if len(w) == 2}
        result = []
        for i, value in fusion.items():
            d = self.docs[i]
            overlap = terms.intersection(
                tokens(d.source + " " + d.locator + " " + d.summary)
            )
            if not overlap:
                continue
            score = value + len(overlap) / max(len(terms), 1)
            result.append(
                Hit(
                    **d.model_dump(exclude_defaults=True),
                    bm25=a.index(i) + 1 if i in a else None,
                    dense=b.index(i) + 1 if i in b else None,
                    rrf=round(value, 6),
                    score=round(score, 6),
                )
            )
        return sorted(result, key=lambda h: (-h.score, h.id))[:limit]


if __name__ == "__main__":
    reg, issues, docs, names = compile_register()
    print(
        f"{reg.snapshot} · {len(reg.districts)} 区 · {len(names)} 条部门映射 · {len(docs) - len(names)} 条政策与文件索引 · {len(issues)} 类事项"
    )
