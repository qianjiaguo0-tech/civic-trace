"""Cross-backend invariants and evidence boundaries for the Shanghai index."""

from datetime import date

import pytest

from civic.sh_import import parse
from civic.sh_kb import ShanghaiIndex
from civic.sh_rank import rewrite, weighted
from civic.sh_store import fragments
from civic.shanghai import engine

DAY = date(2026, 12, 10)


def test_slice_exact_parent_and_reject_bad_boundaries():
    text = "测试文件\n第一条 甲负责业务监管，乙负责回访。该项适用于本区。\n第二条 下一个条款。"
    policy = {
        "source": "测试文件",
        "url": "https://example.gov.cn",
        "clauses": [{"locator": "第一条", "id": "A"}],
    }
    body = parse(text, policy)["A"]["article"]
    assert "第二条" not in body and body.endswith("适用于本区。")
    assert "".join(fragments(body, 6)) == body
    assert max(map(len, fragments(body, 6))) <= 6
    with pytest.raises(ValueError):
        parse(text + text, policy)
    with pytest.raises(ValueError):
        parse(text.split("第二条")[0], policy)


def test_rank_query_and_deduplication():
    q = "公司一直拖着工钱，想投诉"
    assert rewrite(q).startswith(q) and "工资" in rewrite(q)
    assert (
        weighted([(["a", "b"], 1), (["b"], 2)])["b"] > weighted([(["a", "b"], 1)])["a"]
    )
    idx, _ = engine()
    hits = idx.lookup("住宅小区物业管理区域如何核定", "徐汇区", DAY)
    assert len({h.id for h in hits}) == len(hits)
    assert all(h.parent_id and h.child_id and h.passage and h.context for h in hits)
    assert any(h.id == "HOME9" for h in hits)
    assert not idx.lookup("上海住房", "未知区", DAY)
    assert not idx.lookup("", "嘉定区", DAY)


def test_parent_scope_and_workflow_scope():
    idx, _ = engine()
    hits = idx.lookup("人户一致公办小学入学", "嘉定区", DAY)
    school = next(h for h in hits if h.kind == "district")
    assert school.id == "EDU-310114"
    assert all(h.kind != "procedure" for h in hits)
    assert all("虹口区" not in h.context for h in hits)
    procedures = idx.lookup("市房管局转派退单", "浦东新区", DAY, procedure=True)
    assert {h.id for h in procedures} == {"HOT2", "HOT7"}
    wrong = idx.lookup(
        "市房管局退单", "浦东新区", DAY, related=[procedures[0].parent_id]
    )
    assert all(h.kind != "procedure" for h in wrong)


def test_profile_failure_is_explicit():
    with pytest.raises(ValueError):
        ShanghaiIndex("nonexistent")


def test_no_preselected_id_in_callback(monkeypatch):
    idx, graph = engine()
    from civic.sh_kb import ShanghaiTicket

    captured = []
    original = idx.lookup

    def logged(q, *a, **kw):
        captured.append((q, kw))
        return [h for h in original(q, *a, **kw) if h.id != "AIR18"]

    monkeypatch.setattr(idx, "lookup", logged)
    result = graph.invoke(
        {"ticket": ShanghaiTicket(text="投诉餐馆排油烟", district="徐汇区", date=DAY)}
    )["result"]
    assert result.manual and not result.department
    assert len(captured) == 3
    assert captured[1][1]["filters"].roles == ("environment",)
    assert not captured[2][1]["filters"].roles
    assert all(
        "only" not in kw and "AIR18" not in q and "第十八条" not in q
        for q, kw in captured
    )
    assert captured[2][1]["related"]


def test_store_restart_and_vector_dimension(monkeypatch):
    idx, _ = engine()
    if idx.store is None:
        assert idx.status()["storage"] == "JSON + RAM"
        return
    from civic.sh_store import PgBGE, connect

    def reject_rebuild(*args, **kwargs):
        raise AssertionError("unexpected embedding rebuild")

    monkeypatch.setattr(PgBGE, "insert", reject_rebuild)
    fresh = ShanghaiIndex("pg-bge")
    assert fresh.store.version == idx.store.version
    with connect() as db:
        n, low, high = db.execute(
            "SELECT count(*),min(vector_dims(embedding)),max(vector_dims(embedding)) FROM civic_chunks WHERE version=%s",
            (idx.store.version,),
        ).fetchone()
    assert n == len(idx.parts) and low == high == 1024
    if "HOME4-2023" in idx.articles:
        hit = next(
            h
            for h in idx.lookup(
                "区房屋行政管理部门 物业监督管理", "浦东新区", date(2026, 10, 31)
            )
            if h.id == "HOME4-2023"
        )
        assert hit.original and hit.context.startswith("第四条")
        assert len(hit.context) > len(hit.summary)
