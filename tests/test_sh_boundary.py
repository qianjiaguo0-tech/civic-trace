"""Frozen retrieval run and release invariants, no network or Torch required."""

import csv
import json
from collections import Counter

import pytest

from civic import sh_boundary as b

RUN = b.DATA.parents[1] / "docs/results/boundary-v1"


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


def candidates(s):
    return lines(RUN / f"{s}.candidates.jsonl")


def test_snapshot_integrity():
    report = b.read("report", RUN)
    data = b.load_data()
    cases, docs, excluded, offices = data
    assert b.sha(list(data)) == report["inputs_sha256"]
    assert excluded == lines(RUN / "withheld.jsonl")
    assert len(cases) == 102 and len(excluded) == 16
    q = {r["qid"]: r for r in lines(RUN / "queries.jsonl")}
    assert set(q) == {c["qid"] for c in cases}
    rows = []
    for split in b.SPLITS:
        subset = candidates(split)
        rows.extend(subset)
        assert len(subset) == report["splits"][split]["pairs"]
        for r in subset:
            assert q[r["qid"]]["split"] == r["split"] == split
            a, n = r["positive_id"], r["negative_id"]
            assert a == q[r["qid"]]["target"] != n and n in docs[a]["contrast"]
            assert (
                r["positive"] == docs[a]["passage"]
                and r["negative"] == docs[n]["passage"]
            )
            assert r["negative_rank"]["rrf"] <= 10
            assert q[r["qid"]]["top"][r["negative_rank"]["rrf"] - 1] == n
            assert r["outranks"] == (
                r["negative_rank"]["rrf"] < r["positive_rank"]["rrf"]
            )
            assert r["pair_id"] == b.sha({k: v for k, v in r.items() if k != "pair_id"})
    assert len(rows) == len({(r["qid"], r["negative_id"]) for r in rows})
    assert report["pairs_sha256"] == b.sha(rows)
    assert Counter(b.tier(r) for r in rows) == report["tiers"]
    assert Counter("→".join(r["roles"]) for r in rows) == report["matrix"]
    assert len(report["matrix"]) == 16
    probes = lines(RUN / "area.probes.jsonl")
    assert len(probes) == report["area_probe_pairs"]
    for p in probes:
        pos, neg = offices[p["positive_id"]], offices[p["negative_id"]]
        assert (
            pos["scope"] == p["district"] != neg["scope"] and pos["role"] == neg["role"]
        )


def test_protected_and_unlisted_never_become_negatives():
    cases, docs, _, _ = b.load_data()
    c = next(r for r in cases if r["target"] == "N1")
    rank = {k: {"rrf": 12} for k in docs}
    for i, key in enumerate(["N3", "N13", "N11", "N2", "N1", "F9"], 1):
        rank[key]["rrf"] = i
    selected = b.mine(c, docs, rank)
    assert [r["negative_id"] for r in selected] == ["N2"]
    assert selected[0]["outranks"]


@pytest.mark.parametrize(
    "error", ["duplicate", "cue", "protected", "invalid", "jurisdiction", "leak"]
)
def test_reject_bad_inputs(error):
    g, r, e = [b.read(k, b.ROOT) for k in ("scenes", "rules", "abstain")]
    c = g[0]["cases"][0]
    if error == "duplicate":
        g[-1]["cases"].append(c)
    if error == "cue":
        c["cue"] = "未出现的原话"
    if error == "protected":
        r["clauses"]["A9"]["contrast"].append("A4")
    if error == "invalid":
        r["clauses"]["A9"]["contrast"].append("MISSING")
    if error == "jurisdiction":
        g[-1]["district"] = g[0]["district"]
    if error == "leak":
        g[-1]["cases"].append({**c, "text": c["text"] + "请答复"})
    with pytest.raises(ValueError):
        b.validate(r, g, e, list(b.DISTRICTS))


def vote(path, user, decision="accept", row=None):
    x = row or candidates("train")[0]
    with path.open("w", encoding="utf8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["pair_id", "reviewer", "decision", "note", "工单", "正例", "负例"])
        w.writerow(
            [
                x["pair_id"],
                user,
                decision,
                "test only",
                x["query"],
                x["positive"],
                x["negative"],
            ]
        )
    return path


def test_dual_review(tmp_path):
    dest = tmp_path / "released.jsonl"
    a = vote(tmp_path / "a", "A")
    second = vote(tmp_path / "b", "B")
    for votes in (
        [a],
        [a, a],
        [a, vote(tmp_path / "c", "C", "unsure")],
        [a, second, vote(tmp_path / "d", "D", "reject")],
        [vote(tmp_path / "e", "E", row=candidates("test")[0])],
    ):
        with pytest.raises(ValueError):
            b.approve(RUN, votes, dest)
        assert not dest.exists()
    b.approve(RUN, [a, second], dest)
    released = lines(dest)
    assert len(released) == 1
    b.verify_training(released)
    for row in [
        candidates("train")[0],
        candidates("test")[0],
        lines(RUN / "area.probes.jsonl")[0],
        {**released[0], "negative": "tampered"},
    ]:
        with pytest.raises(ValueError):
            b.verify_training([row])
    b.verify_training([{"query": "a", "positive": "b", "negative": "c"}])
    with pytest.raises(FileExistsError):
        b.approve(RUN, [a, second], dest)
