"""Compile the synthetic source register into versioned parent/child documents."""

import csv
import re
from dataclasses import dataclass
from datetime import date as Date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[1]
REGIONS = {"澄东区": "east", "澄西区": "west"}
with (ROOT / "data/topics.tsv").open(encoding="utf-8-sig") as f:
    TOPICS = {t["id"]: t for t in csv.DictReader(f, delimiter="\t")}
KINDS = {"P": "政策条款", "D": "权责清单", "H": "历史判责"}


class Ticket(BaseModel):
    """直接提交这六个字段中的必填项与所需选填项。样例标签 label 仅供界面使用。"""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    text: str = Field(min_length=2, max_length=800, description="市民的原始诉求")
    district: Literal["澄东区", "澄西区"] = Field(description="事发辖区")
    date: Date = Field(description="受理日期，同时用于筛选有效证据")
    department: str = Field(
        default="", max_length=40, description="原承办部门，首次派单留空"
    )
    reason: str = Field(
        default="",
        max_length=240,
        description="原部门提出的退单理由，填写后进入退单复核",
    )
    returns: int = Field(
        default=0, ge=0, le=99, description="退单次数，达到 2 次需主管复核"
    )


@dataclass(frozen=True)
class Chunk:
    id: str
    source: str
    kind: str
    topic: str
    district: str
    department: str
    start: str
    end: str
    quote: str
    parent: str

    def valid(self, region, day, dept=""):
        return (
            region == self.district
            and self.start <= day <= self.end
            and (not dept or self.department == dept)
        )


def split_articles(text):
    return [
        s.strip()
        for s in re.split(r"(?m)(?=^第[一二三四五六七八九十百零\d]+条\s)", text)
        if s.strip()
    ]


def documents():
    for region, key in REGIONS.items():
        for code, t in TOPICS.items():
            versions = [("2026-01-01", "2028-12-31", t[key])]
            if code == "01":
                versions.append(("2025-01-01", "2025-12-31", "道路管理所"))
            for start, end, dept in versions:
                texts = {
                    "P": f"第一条 {t['scope']}事项，由{dept}牵头受理。\n第二条 {dept}应当{t['action']}，并向来电人反馈处置进展。",
                    "D": f"{dept} · {t['title']}。职责范围为{t['scope']}，主要任务为{t['action']}。",
                    "H": f"{t['case']}。同类事项曾由{dept}承办。",
                }
                for kind, body in texts.items():
                    source = f"{region}{t['title']}{KINDS[kind]}（{start[:4]}年版）"
                    for n, quote in enumerate(split_articles(body), 1):
                        yield Chunk(
                            f"{key[0].upper()}-{code}-{start[:4]}-{kind}{n}",
                            source,
                            kind,
                            code,
                            region,
                            dept,
                            start,
                            end,
                            quote,
                            body,
                        )


def detect(text):
    result = []
    for k, t in TOPICS.items():
        if t["title"] in text or any(x in text for x in t["terms"].split("|")):
            result.append(k)
    if (
        "01" in result
        and any(x in text for x in ["小区内", "小区里", "小区的路灯", "小区路灯"])
        and "市政" not in text
    ):
        result = ["02" if k == "01" else k for k in result]
    return list(dict.fromkeys(result))


def rewrite(text):
    return " ".join([text] + [TOPICS[k]["title"] for k in detect(text)])
