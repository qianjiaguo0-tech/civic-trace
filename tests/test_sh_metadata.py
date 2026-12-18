from datetime import date

from fastapi.testclient import TestClient

from civic import sh_kb
from civic.api import app
from civic.sh_kb import ShanghaiTicket
from civic.sh_metadata import Filters, preferences
from civic.shanghai import analyze, engine

DAY = date(2026, 12, 10)
client = TestClient(app)
URL = "/api/shanghai/search"


def test_api_filter_combinations():
    p = {
        "q": "劳动工资保障监察",
        "district": "杨浦区",
        "day": str(DAY),
        "role": ["environment", "labor"],
        "policy_level": "行政法规",
        "business_category": "劳动监察",
    }
    hits = client.get(URL, params=p).raise_for_status().json()
    assert hits and {h["id"] for h in hits} <= {"PAY11", "PAY13"}
    for k in ["role", "policy_level", "business_category", "department"]:
        assert client.get(URL, params={**p, k: "unknown"}).status_code == 422
    assert (
        not client.get(URL, params={**p, "role": "housing"}).raise_for_status().json()
    )
    assert (
        not client.get(URL, params={**p, "department": "杨浦区教育局"})
        .raise_for_status()
        .json()
    )
    p = {
        "q": "餐饮项目选址咨询",
        "district": "杨浦区",
        "day": str(DAY),
        "department": "杨浦区市场监督管理局",
        "business_category": "餐饮大气",
    }
    r = client.get(URL, params=p).raise_for_status().json()
    assert r and all("market" in d["roles"] and d["id"] in {"AIR4", "AIR7"} for d in r)
    assert all("第九条" not in d["context"] for d in r)


def test_roles_prefer_but_do_not_exclude():
    idx, _ = engine()
    pref = preferences(idx.detect("餐饮油烟排放投诉，实体店买衣服不给退货"))
    assert set(pref.roles) == {"environment", "market"}
    hits = idx.lookup(
        "餐饮油烟排放投诉及实体店商品退货纠纷", "徐汇区", DAY, limit=30, prefer=pref
    )
    assert {"AIR9", "SHOP13"} <= {h.id for h in hits if h.metadata_boost > 0}
    assert any(h.metadata_boost == 0 for h in hits)
    assert not idx.by_id["NIGHT13"].roles


def test_sql_filters_and_related():
    idx, _ = engine()
    opts = Filters(
        roles=("construction",), categories=("施工噪声",), levels=("市级部门文件",)
    )
    hits = idx.lookup(
        "夜间施工证明",
        "徐汇区",
        DAY,
        filters=opts,
        related=[sh_kb.parent(idx.by_id["NIGHT12"])],
    )
    assert [h.id for h in hits] == ["NIGHT12"]
    assert "第十三条" not in hits[0].context
    if idx.store:
        scores = idx.store.nearest(["夜间施工证明"], "徐汇区", DAY, False, opts)[0]
        assert set(scores) == {"NIGHT12:0"}


def test_date_switch_and_reference(monkeypatch):
    monkeypatch.setattr(sh_kb, "today", lambda: date(2026, 12, 18))

    def run(day):
        return analyze(
            ShanghaiTicket(text="小区物业管理区域怎么划分", district="徐汇区", date=day)
        )

    before, after = run("2026-10-31"), run("2026-11-01")
    assert not before.manual and not after.manual
    assert {d.id for d in before.citations if d.kind == "policy"} == {
        "HOME4-2023",
        "HOME9-2023",
        "HOME10-2023",
    }
    assert {d.locator for d in after.citations if d.kind == "policy"} == {
        "第六条",
        "第十二条",
        "第十三条",
    }
    assert not any(
        h.id.endswith("-2023") or (h.id.startswith("HOME") and h.original)
        for h in after.ranking
    )
    late = run("2026-12-18")
    assert late.manual and not late.department and late.ranking and late.citations
    assert all(h.reference_only for h in late.ranking + late.citations)
    assert not run("2026-12-19").ranking


def test_role_recheck_is_scoped(monkeypatch):
    idx, graph = engine()
    original = idx.lookup

    def drop_initial(*a, **kw):
        hits = original(*a, **kw)
        return hits if "filters" in kw else [h for h in hits if h.id != "AIR4"]

    monkeypatch.setattr(idx, "lookup", drop_initial)
    result = graph.invoke(
        {"ticket": ShanghaiTicket(text="投诉餐馆排油烟", district="徐汇区", date=DAY)}
    )["result"]
    first, second = result.rounds
    assert not first.queries[0].filters.roles
    assert second.queries[0].filters.roles == ("environment",)
    assert second.queries[-1].filters == Filters()
    assert not result.manual


def test_cached_engine_refreshes_after_local_change(tmp_path, monkeypatch):
    from shutil import copyfile

    from civic import shanghai

    for src in sh_kb.DATA.glob("*.json"):
        copyfile(src, tmp_path / src.name)
    monkeypatch.setattr(shanghai, "DATA", tmp_path)
    monkeypatch.setattr(shanghai, "RAW", tmp_path / "articles.json")
    monkeypatch.setattr(
        shanghai, "ShanghaiIndex", lambda: sh_kb.ShanghaiIndex("offline")
    )
    shanghai._load.cache_clear()
    try:
        initial = engine()
        assert engine() is initial
        tags = tmp_path / "metadata.json"
        tags.write_text(tags.read_text(encoding="utf8") + " ", encoding="utf8")
        updated = engine()
        assert updated is not initial
        assert engine() is updated
    finally:
        shanghai._load.cache_clear()
