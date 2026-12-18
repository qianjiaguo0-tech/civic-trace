"""Synthetic, repeatable coverage checks. No production accuracy claim."""

from datetime import date
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from civic.api import app
from civic.sh_kb import DISTRICTS, ShanghaiTicket, read
from civic.shanghai import Result, analyze, engine

client = TestClient(app)


def sample(n, **changes):
    case = read("examples")[n]
    case.pop("label")
    if "district" in changes or "basis" in changes:
        case.pop("subdistrict")
        case.pop("address")
    case.update(changes)
    return case


@pytest.mark.parametrize("district", DISTRICTS)
@pytest.mark.parametrize(
    ("text", "role", "basis", "anchor"),
    [
        ("烧烤店油烟排到窗前", "environment", "事发地", "AIR4"),
        (
            "实体店购买的衣服有质量问题，想退换",
            "market",
            "经营地或经营者住所",
            "SHOP13",
        ),
        ("2026年本市户籍公办小学入学排序", "education", "拟入学区", "EDU1"),
        ("咨询敬老院备案流程", "civil", "服务场所", "CARE10"),
        ("单位欠薪该找谁投诉", "labor", "用工地或单位住所", "LAB4"),
        ("路边无主生活垃圾要找谁清走", "sanitation", "事发地", "WASTE21"),
        ("小区物业管理区域如何划分", "housing", "事发地", "HOME9"),
    ],
)
def test_matrix(district, text, role, basis, anchor):
    case = sample(0, text=text, basis=basis, district=district)
    r = analyze(ShanghaiTicket(**case))
    assert not r.manual and r.department.startswith(district), r.gaps
    assert r.citations[-1].role == role and r.citations[-1].scope == district
    assert anchor in {d.id for d in r.citations}
    if role == "education":
        assert [d.scope for d in r.citations if d.kind == "district"] == [district]
    assert 1 <= r.attempts <= 2
    assert [e.node for e in r.trace[:3]] == ["诉求解析", "政策检索", "职责匹配"]
    for doc in r.citations + r.ranking:
        assert doc.scope in {"全国", "上海市", district}
        assert urlparse(doc.url).hostname.endswith(".gov.cn")


@pytest.mark.parametrize(
    "change",
    [
        {"date": "2026-08-14"},
        {"date": "2099-12-17"},
        {"text": "餐馆没有油烟，是楼上空调太响"},
        {"text": "临港新片区餐馆油烟扰民"},
        {"text": "虹口区的饭店排放油烟"},
        {"text": "餐厅油烟扰民，路边无主生活垃圾也堆满了"},
        {"text": "楼下有油烟"},
        {"text": "工地夜间施工噪声扰民"},
        {"text": "网购衣服拿到实体店退货", "basis": "经营地或经营者住所"},
        {"text": "公司拖欠工资"},
        {"text": "工地施工单位欠薪", "basis": "用工地或单位住所"},
        {"text": "咨询2027年公办小学入学", "basis": "拟入学区"},
        {"text": "咨询2026年小学入学", "district": "崇明区", "basis": "拟入学区"},
        {"text": "咨询养老金发放"},
        {"text": "养老机构备案", "basis": "待确认"},
    ],
)
def test_abstain(change):
    r = analyze(ShanghaiTicket(**sample(0, **change)))
    assert r.manual and r.gaps and not r.department
    assert not any(h.kind == "directory" for h in r.citations)
    if "date" in change:
        assert not r.citations and not r.ranking


def test_apis():
    meta = client.get("/api/shanghai/demo").raise_for_status().json()
    assert len(meta["districts"]) == 16 and meta["office_count"] == 112
    for i in range(len(meta["examples"])):
        case = meta["examples"][i].copy()
        label = case.pop("label")
        body = client.post("/api/shanghai/analyze", json=case).raise_for_status().json()
        r = Result.model_validate(body)
        if label == "口语来电":
            assert r.intent.method in {"bge-qwen", "abstain"}
            assert r.manual or r.department == "杨浦区生态环境局"
        else:
            assert r.manual == (i >= 7)
        if i == 3:
            assert "生态环境局" in r.department and "绿化和市容管理局" in r.department
    for bad in (
        {"district": "澄东区"},
        {"returns": -1},
        {"basis": "某地"},
        {"label": "拒绝多余字段"},
    ):
        assert (
            client.post("/api/shanghai/analyze", json=sample(0, **bad)).status_code
            == 422
        )
    params = {"district": "杨浦区", "day": "2026-12-16", "q": "公办小学入学"}
    hits = client.get("/api/shanghai/search", params=params).raise_for_status().json()
    assert any(h["scope"] == "杨浦区" for h in hits)
    assert all(h["scope"] in {"上海市", "全国", "杨浦区"} for h in hits)
    assert (
        client.get(
            "/api/shanghai/search", params={**params, "day": "2099-01-01"}
        ).json()
        == []
    )
    assert (
        client.get(
            "/api/shanghai/search", params={**params, "district": "杭州市"}
        ).status_code
        == 422
    )


def test_returns_never_override_facts():
    a = analyze(ShanghaiTicket(**sample(8, reason="移送市场监管局，系油烟问题")))
    assert a.manual and a.repeated and "房屋管理局" in a.department
    assert a.rounds[-1].requester == "judge" and a.rounds[-1].return_to == "judge"
    assert {"HOT2", "HOT7"} <= {h.id for h in a.citations}
    b = analyze(ShanghaiTicket(**sample(8, channel="普通")))
    assert b.manual and all(h.kind != "procedure" for h in b.citations)
    c = analyze(ShanghaiTicket(**sample(0, department="浦东新区教育局")))
    assert not c.manual and c.department == "浦东新区生态环境局"


def test_callbacks_cannot_invent_missing_authority(monkeypatch):
    idx, _ = engine()
    original = idx.lookup

    def without_clause(*args, **kwargs):
        return [h for h in original(*args, **kwargs) if h.id != "HOME4"]

    monkeypatch.setattr(idx, "lookup", without_clause)
    r = analyze(ShanghaiTicket(**sample(8)))
    assert [x.requester for x in r.rounds] == ["parse", "match", "judge"]
    assert r.manual and not r.department and r.attempts == 3
    assert not any(h.id == "HOME4" for h in r.citations)


def test_policy_dates():
    index, _ = engine()
    doc = index.by_id["CARE4"].model_copy(update={"valid_until": date(2026, 10, 1)})
    assert index.eligible(doc, "青浦区", date(2026, 10, 1))
    assert not index.eligible(doc, "青浦区", date(2026, 10, 2))
