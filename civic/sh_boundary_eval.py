"""Re-evaluate Shanghai rerankers using the same two synthetic suites and pgvector snapshot."""

import json
import os
from unittest.mock import patch

from civic.sh_boundary import sha
from civic.sh_boundary_train import CACHE
from civic.sh_eval import retrieve, score
from civic.sh_kb import DISTRICTS, ShanghaiIndex, read
from civic.shanghai import build


def compare():
    out = {}
    for name in ("base", "boundary"):
        with patch.dict(
            os.environ,
            CIVIC_SH_RANK="semantic" if name == "base" else "boundary",
            CIVIC_SH_CROSS="",
        ):
            idx = ShanghaiIndex("pg-bge")
            graph = build(idx)
            status = idx.status()
            rows = [
                dict(row, **retrieve(row, graph))
                for suite in ["benchmark", "challenge"]
                for row in read(suite)
            ]
        out[name] = {
            "runtime": status,
            "weights": sha(
                read("semantic_ranker" if name == "base" else "boundary_ranker")
            ),
        }
        n = 0
        for task in ["benchmark", "challenge"]:
            data = read(task)
            part = rows[n : n + len(data)]
            n += len(data)

            pos = [r for r in part if r["topic"] != "out"]
            for r in pos:
                code = DISTRICTS[r["district"]].code
                r["gold"] = [k.format(code=code) for k in r["gold"]]
                r["main"] = r["main"].format(code=code)
            out[name][task] = {
                **score(pos, "Agent首轮"),
                "supplement": sum(r["rounds"] > 1 for r in pos),
                "all_hits": sum(set(r["gold"]) <= set(r["graph_hits"]) for r in pos),
                "suggested": sum(bool(r["department"]) for r in pos),
                "out": len(part) - len(pos),
                "out_suggested": sum(
                    bool(r["department"]) for r in part if r["topic"] == "out"
                ),
            }
        if name == "base":
            before = rows
    out["differences"] = [
        {
            "text": r["text"],
            "main": r["main"],
            "old": p["rankings"]["Agent首轮"][:5],
            "new": r["rankings"]["Agent首轮"][:5],
        }
        for p, r in zip(before, rows, strict=True)
        if r["topic"] != "out"
        and (
            p["rankings"]["Agent首轮"][:1] != r["rankings"]["Agent首轮"][:1]
            or set(p["gold"]).intersection(p["rankings"]["Agent首轮"][:5])
            != set(r["gold"]).intersection(r["rankings"]["Agent首轮"][:5])
        )
    ]
    out["department_changes"] = sum(
        p["department"] != r["department"] for p, r in zip(before, rows, strict=True)
    )
    if (
        out["base"]["runtime"]["snapshot_id"]
        != out["boundary"]["runtime"]["snapshot_id"]
    ):
        raise RuntimeError("Index snapshot changed during comparison")
    CACHE.mkdir(exist_ok=True, parents=True)
    (CACHE / "workbench.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    print(CACHE / "workbench.json")


if __name__ == "__main__":
    compare()
