"""Post-implementation smoke set. No tuning on these 32 questions."""

import json

from .corpus import ROOT
from .sh_eval import engine, retrieve, score
from .sh_kb import DATA, DISTRICTS


def check(name="challenge"):
    idx, graph = engine()
    cases = json.loads((DATA / f"{name}.json").read_text(encoding="utf8"))
    details = []
    for row in cases:
        code = DISTRICTS[row["district"]].code
        if row["topic"] != "out":
            row["gold"] = [k.format(code=code) for k in row["gold"]]
            row["main"] = row["main"].format(code=code)
        details.append({**row, **retrieve(row, graph)})
    valid = [d for d in details if d["topic"] != "out"]
    invalid = [d for d in details if d["topic"] == "out"]
    result = {
        "runtime": idx.status(),
        "retrieval": score(valid, "Agent首轮"),
        "correct_topic": sum(r["detected"] == [r["topic"]] for r in valid),
        "recommendations": sum(bool(r["department"]) for r in valid),
        "out": len(invalid),
        "out_recommended": sum(bool(r["department"]) for r in invalid),
    }
    print(result)
    folder = ROOT / "artifacts" / idx.profile
    folder.mkdir(exist_ok=True, parents=True)
    (folder / f"{name}.json").write_text(
        json.dumps(
            {"report": result, "records": details}, ensure_ascii=False, indent=2
        ),
        encoding="utf8",
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--set", choices=["challenge", "holdout"], default="challenge")
    check(parser.parse_args().set)
