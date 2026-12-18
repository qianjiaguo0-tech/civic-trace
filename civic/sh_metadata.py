"""Typed policy tags, explicit search restrictions and bounded soft preferences."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

Role = Literal[
    "environment",
    "construction",
    "market",
    "urban_management",
    "housing",
    "township",
    "transport",
    "water",
    "sanitation",
    "civil",
    "labor",
    "education",
]
Category = Literal[
    "餐饮大气",
    "施工噪声",
    "生活垃圾",
    "养老备案",
    "住宅物业",
    "退单程序",
    "劳动监察",
    "消费维权",
    "小学招生",
]
Level = Literal[
    "行政法规",
    "地方性法规",
    "部门规章",
    "地方政府规章",
    "市级部门文件",
    "办理规范",
    "区级招生资料",
]

TOPICS = {
    "fumes": "餐饮大气",
    "site": "餐饮大气",
    "night": "施工噪声",
    "noise": "施工噪声",
    "collection": "生活垃圾",
    "street": "生活垃圾",
    "care": "养老备案",
    "zone": "住宅物业",
    "supervision": "住宅物业",
    "wage": "劳动监察",
    "shop": "消费维权",
    "school": "小学招生",
}


class Tags(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: tuple[Role, ...]
    business_category: Category
    policy_level: Level


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    roles: tuple[Role, ...] = ()
    categories: tuple[Category, ...] = ()
    levels: tuple[Level, ...] = ()

    def matches(self, doc):
        return (
            (not self.roles or not set(self.roles).isdisjoint(doc.roles))
            and (not self.categories or doc.business_category in self.categories)
            and (not self.levels or doc.policy_level in self.levels)
        )

    def sql(self):
        # Column paths are fixed; values are passed separately to psycopg.
        parts, params = [], []
        for values, predicate in (
            (self.roles, "(payload->'roles') ?| %s::text[]"),
            (self.categories, "payload->>'business_category' = ANY(%s::text[])"),
            (self.levels, "payload->>'policy_level' = ANY(%s::text[])"),
        ):
            if values:
                parts.append(" AND " + predicate)
                params.append(list(values))
        return "".join(parts), params

    def boost(self, doc):
        # Local retrieval heuristics only. No legal hierarchy or authority is inferred.
        match = doc.business_category in self.categories
        role = not set(self.roles).isdisjoint(doc.roles)
        bonus = {
            "行政法规": 0.018,
            "地方性法规": 0.018,
            "部门规章": 0.012,
            "地方政府规章": 0.012,
        }
        return round(
            0.08 * match
            + 0.04 * role
            + (bonus.get(doc.policy_level, 0) if match else 0),
            4,
        )


def preferences(issues):
    return Filters(
        roles=tuple(sorted({i.role for i in issues if i.role})),
        categories=tuple(sorted({TOPICS[i.id] for i in issues if i.id in TOPICS})),
    )


UNFILTERED = Filters()
