"""Evaluate the actual graph on fixed synthetic tickets, with retries isolated."""

import json
from datetime import date
from statistics import mean

from .corpus import ROOT
from .sh_kb import DATA, DISTRICTS, ShanghaiTicket
from .shanghai import engine

DAY = date(2026, 12, 10)


def retrieve(row, graph):
    q, district = row["text"], row["district"]
    basis = {
        "wage": "用工地或单位住所",
        "care": "服务场所",
        "shop": "经营地或经营者住所",
        "school": "拟入学区",
    }.get(row["topic"], "事发地")
    ticket = ShanghaiTicket(text=q, district=district, date=DAY, basis=basis)
    state = graph.invoke({"ticket": ticket})
    result = state["result"]
    return {
        "intent": result.intent.model_dump(),
        "rounds": result.attempts,
        "graph_hits": list(state["hits"]),
        "manual": result.manual,
        "department": result.department,
        "detected": [i.id for i in state["issues"]],
        "rankings": {"Agent首轮": [h.id for h in result.ranking]},
    }


def score(records, mode):
    ranks = []
    recall5 = []
    recall10 = []
    for record in records:
        found = record["rankings"][mode]
        gold = set(record["gold"])
        key = record["main"]
        ranks.append(found.index(key) + 1 if key in found else 0)
        recall5.append(len(gold.intersection(found[:5])) / len(gold))
        recall10.append(len(gold.intersection(found[:10])) / len(gold))
    return {
        "n": len(records),
        "main_hits@1": ranks.count(1),
        "main_hits@10": sum(bool(r) for r in ranks),
        "main_MRR@10": mean(1 / r if r else 0 for r in ranks),
        "macro_recall@5": mean(recall5),
        "macro_recall@10": mean(recall10),
        "complete@5": recall5.count(1),
        "complete@10": recall10.count(1),
    }


def evaluate():
    idx, graph = engine()
    out = ROOT / "artifacts" / idx.profile
    out.mkdir(parents=True, exist_ok=True)
    records = []
    for item in json.loads((DATA / "benchmark.json").read_text(encoding="utf8")):
        row = {**item, **retrieve(item, graph)}
        if row["topic"] != "out":
            code = DISTRICTS[row["district"]].code
            row["gold"] = [k.format(code=code) for k in row["gold"]]
            row["main"] = row["main"].format(code=code)
            assert row["main"] in row["gold"]
            assert all(key in idx.by_id for key in row["gold"])
        records.append(row)
    positive = [r for r in records if r["topic"] != "out"]
    negative = [r for r in records if r["topic"] == "out"]
    summary = {"runtime": idx.status()}
    for style in ["首批", "直述", "口语", "追加", "全部正例"]:
        group = [
            r
            for r in positive
            if style == "全部正例"
            or (style == "首批" and r["style"] != "追加")
            or r["style"] == style
        ]
        summary[style] = {k: score(group, k) for k in records[0]["rankings"]}
        summary[style]["图执行"] = {
            "仅首轮前5条集齐": sum(
                set(r["gold"]) <= set(r["rankings"]["Agent首轮"][:5]) for r in group
            ),
            "含语义补查集齐": sum(
                set(r["gold"]) <= set(r["graph_hits"]) for r in group
            ),
            "发起补查": sum(r["rounds"] > 1 for r in group),
            "唯一事项识别正确": sum(r["detected"] == [r["topic"]] for r in group),
            "提供部门方向": sum(bool(r["department"]) for r in group),
        }
    summary["范围外提供部门方向"] = sum(bool(r["department"]) for r in negative)
    summary["范围外有候选数"] = {
        k: sum(bool(r["rankings"][k]) for r in negative) for k in records[0]["rankings"]
    }
    summary["正确识别唯一事项"] = {
        style: sum(
            r["detected"] == [r["topic"]] for r in positive if r["style"] == style
        )
        for style in ("直述", "口语", "追加")
    }
    summary["范围外触发事项识别"] = sum(bool(r["detected"]) for r in negative)
    for name, data in [("details", records), ("metrics", summary)]:
        (out / f"{name}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )

    print(
        idx.status(),
        summary["全部正例"],
        summary["范围外提供部门方向"],
        summary["追加"]["Agent首轮"],
    )
    print(
        "misses",
        [r["text"] for r in positive if r["main"] not in r["rankings"]["Agent首轮"]],
    )


if __name__ == "__main__":
    evaluate()
