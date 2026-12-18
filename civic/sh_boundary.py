"""Mine Shanghai responsibility contrasts offline. Never update the serving index."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import httpx
import numpy as np

from .search import HybridIndex, unit
from .sh_kb import DATA, DISTRICTS, Source, compile_register, read
from .sh_store import MODEL, OLLAMA

ROOT = DATA / "boundary"
OUT = DATA.parents[1] / "artifacts/boundary-v1"
DAY = "2026-12-16"
ROLES = {"环境", "城管", "住建", "市监"}
SPLITS = ("train", "dev", "test")
K = 10


def sha(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def normalized(text):
    for area in DISTRICTS:
        text = text.replace(area, "")
    return re.sub(r"\W", "", text)


def overlap(a, b):
    def grams(s):
        return set(zip(s, s[1:], s[2:]))

    x, y = grams(a), grams(b)
    return len(x & y) / max(1, len(x | y))


def validate(rules, groups, excluded, districts):
    docs = rules["clauses"]
    for title, *urls in rules["sources"].values():
        check(urls, title)
        for url in urls:
            Source(source=title, url=url)
    for k, d in docs.items():
        neg, protect = set(d["contrast"]), set(d["protect"])
        check(d["source"] in rules["sources"] and d["summary"] and d["locator"], k)
        check(
            (neg | protect) <= docs.keys()
            and not (neg & protect)
            and k not in neg | protect,
            k,
        )
        check(
            len(neg) == len(d["contrast"])
            and (d["role"] in ROLES if neg else d["role"] == "协同"),
            k,
        )
        check(
            all(docs[n]["role"] in ROLES and k not in docs[n]["protect"] for n in neg),
            k,
        )
    seen = set()
    for item in excluded:
        check(set(item) == {"text", "reason"} and item["reason"], "invalid abstention")
        seen.add(normalized(item["text"]))
    check(len(seen) == len(excluded), "duplicate abstention")
    check(
        Counter(g["district"] for g in groups) == Counter(districts), "district split"
    )
    check(len({g["scene"] for g in groups}) == len(groups), "scene overlap")
    cases = []
    for g in groups:
        split = g["split"]
        check(split in SPLITS, split)
        for item in g["cases"]:
            check(set(item) == {"target", "cue", "text"}, "unexpected field")
            target, cue, text = item["target"], item["cue"], item["text"]
            check(
                target in docs and docs[target]["contrast"] and cue and cue in text,
                text,
            )
            n = normalized(text)
            check(n and n not in seen, "duplicate " + text)
            seen.add(n)
            cases.append(
                {
                    **item,
                    "split": split,
                    "district": g["district"],
                    "scene": g["scene"],
                    "qid": sha([g["district"], text])[:16],
                    "query": f"{g['district']} {DAY} {text}",
                }
            )
    for a, b in combinations(cases, 2):
        if a["split"] != b["split"]:
            check(
                overlap(normalized(a["text"]), normalized(b["text"])) < 0.5,
                "near duplicate " + a["text"],
            )
    for split in SPLITS:
        check(
            {docs[c["target"]]["role"] for c in cases if c["split"] == split} == ROLES,
            split,
        )
    check(
        {c["target"] for c in cases} == {k for k, d in docs.items() if d["contrast"]},
        "uncovered task",
    )
    return cases


def load_data():
    register, _, base, names = compile_register(historical=True)
    check(str(register.snapshot) == DAY, "review policy window after snapshot change")
    rules = read("rules", ROOT)
    excluded = read("abstain", ROOT)
    cases = validate(
        rules, read("scenes", ROOT), excluded, [d.district for d in register.districts]
    )
    docs = {}
    for k, d in rules["clauses"].items():
        title, *urls = rules["sources"][d["source"]]
        docs[k] = {
            **d,
            "urls": urls,
            "passage": f"上海市 {title} {d['locator']} {d['summary']}",
        }
    # Keep unrelated policies as distractors; no closed-world assumption on relevance.
    for row in base:
        if (
            row.kind == "policy"
            and not row.id.startswith(("AIR", "NIGHT"))
            and (not row.valid_from or row.valid_from <= register.snapshot)
            and (not row.valid_until or row.valid_until >= register.snapshot)
        ):
            docs[row.id] = {
                "passage": f"{row.scope} {row.source} {row.locator} {row.summary}",
                "urls": [row.url],
                "role": "背景",
            }
    offices = {
        d.id: {"passage": d.locator, "role": role, "scope": area, "urls": [d.url]}
        for (area, role), d in names.items()
        if role in ("environment", "market")
    }
    return cases, docs, excluded, offices


def embeddings(texts, folder):
    path = folder / "vectors.npz"
    fingerprint = sha(texts)
    if path.exists():
        with np.load(path, allow_pickle=False) as cache:
            check(
                str(cache["inputs"]) == fingerprint,
                "inputs changed, choose a fresh output directory",
            )
            x, model = cache["x"], str(cache["model"])
    else:
        with httpx.Client(
            base_url=OLLAMA + "/", trust_env=False, timeout=100
        ) as client:

            def digest():
                return next(
                    m["digest"]
                    for m in client.get("tags").raise_for_status().json()["models"]
                    if m["name"] == MODEL
                )

            model = digest()
            rows = []
            for i in range(0, len(texts), 16):
                result = client.post(
                    "embed",
                    json={
                        "model": MODEL,
                        "input": texts[i : i + 16],
                        "truncate": False,
                    },
                )
                rows.extend(result.raise_for_status().json()["embeddings"])
            check(model == digest(), "encoder changed")
            x = np.asarray(rows, dtype=np.float32)
    check(
        x.shape == (len(texts), 1024)
        and np.isfinite(x).all()
        and np.min(np.linalg.norm(x, axis=1)) > 0,
        "invalid vectors",
    )
    if not path.exists():
        np.savez_compressed(path, x=x, inputs=fingerprint, model=model)
    return unit(x), model


def encode(folder):
    folder.mkdir(exist_ok=True, parents=True)
    cases, docs, excluded, offices = load_data()
    texts = [v["passage"] for v in [*docs.values(), *offices.values()]] + [
        c["query"] for c in cases
    ]
    x, model = embeddings(texts, folder)
    return cases, docs, excluded, offices, x, model


def rankings(cases, docs, emb, qemb):
    keys = list(docs)
    idx = HybridIndex(keys, [d["passage"] for d in docs.values()], sparse_only=True)

    def positions(vals):
        return {
            keys[i]: rank
            for rank, i in enumerate(
                sorted(
                    range(len(keys)), key=lambda i: (-round(float(vals[i]), 7), keys[i])
                ),
                1,
            )
            if vals[i] > 0
        }

    for c, v in zip(cases, qemb, strict=True):
        bm = idx.bm @ (idx.vector(c["query"]) > 0)
        dense = emb @ v
        b, d = positions(bm), positions(dense)
        rr = [
            (1 / (24 + b[k]) if k in b else 0) + (1.2 / (24 + d[k]) if k in d else 0)
            for k in keys
        ]
        order = positions(rr)
        yield {
            k: {
                "bm25": b.get(k),
                "dense": d.get(k),
                "rrf": order.get(k, len(keys) + 1),
                "cos": round(float(dense[i]), 6),
            }
            for i, k in enumerate(keys)
        }


def pair(c, p, n, docs, ranks, kind, reason):
    a, b = docs[p], docs[n]
    result = {
        **c,
        "kind": kind,
        "positive_id": p,
        "negative_id": n,
        "positive": a["passage"],
        "negative": b["passage"],
        "sources": [a["urls"], b["urls"]],
        "roles": [a["role"], b["role"]],
        "positive_rank": ranks[p],
        "negative_rank": ranks[n],
        "reason": reason,
        "outranks": ranks[n]["rrf"] < ranks[p]["rrf"],
    }
    return {"pair_id": sha(result), **result}


def mine(c, docs, ranks):
    p = c["target"]
    a = docs[p]
    allowed = set(a["contrast"]) - set(a["protect"]) - {p}
    pairs = []
    for n in sorted(allowed, key=lambda k: (ranks[k]["rrf"], k)):
        b = docs[n]
        if ranks[n]["rrf"] > K or b["role"] not in ROLES or p in b["protect"]:
            continue
        kind = "cross_role" if a["role"] != b["role"] else "same_role"
        reason = f"原话「{c['cue']}」对应{a['task']}。候选针对{b['task']}，不能单独回答本问。"
        pairs.append(pair(c, p, n, docs, ranks, kind, reason))
    return pairs


def district_checks(c, offices, ranks):
    # Separate pre-filter diagnostic. Directory entries do not prove legal authority.
    if c["target"] not in ("A7", "N1", "F17", "F7", "F9", "F5"):
        return []
    role = "environment" if c["target"] in ("A7", "N1") else "market"
    same = [k for k, o in offices.items() if o["role"] == role]
    p = next(k for k in same if offices[k]["scope"] == c["district"])
    return [
        pair(
            c,
            p,
            n,
            offices,
            ranks,
            "area_probe",
            f"仅核机构名称。{offices[n]['scope']}与给定业务地{c['district']}不同。",
        )
        for n in sorted(same, key=lambda k: ranks[k]["rrf"])
        if n != p and ranks[n]["rrf"] <= K
    ][:2]


def linefile(path, rows):
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf8"
    )


def tier(row):
    if row["kind"] == "area_probe":
        return "区划诊断"
    if row["outranks"]:
        return "负例领先"
    if row["negative_rank"]["rrf"] <= 3:
        return "前三竞争"
    return "前十候选"


def build(folder):
    template = folder / "review.csv"
    if template.exists():
        with template.open(encoding="utf-8-sig", newline="") as f:
            check(
                not any(
                    any(row[key].strip() for key in ("reviewer", "decision", "note"))
                    for row in csv.DictReader(f)
                ),
                "review.csv contains annotations, choose a fresh --folder",
            )
    cases, docs, excluded, offices, x, model = encode(folder)
    i, j = len(docs), len(docs) + len(offices)
    qt = x[j:]
    policies = rankings(cases, docs, x[:i], qt)
    orgs = rankings(cases, offices, x[i:j], qt)
    rows, areas, trace = [], [], []
    for c, r, o in zip(cases, policies, orgs, strict=True):
        picks = mine(c, docs, r)
        rows.extend(picks)
        areas.extend(district_checks(c, offices, o))
        trace.append(
            {
                **c,
                "rank": r[c["target"]],
                "selected": [p["negative_id"] for p in picks],
                "top": [k for k in sorted(r, key=lambda k: r[k]["rrf"])[:K]],
            }
        )
    check(len({r["pair_id"] for r in rows}) == len(rows), "duplicate pairs")
    summary = {}
    for s in SPLITS:
        subset = [r for r in rows if r["split"] == s]
        q = [t for t in trace if t["split"] == s]
        summary[s] = {
            "queries": len(q),
            "queries_with_candidates": sum(bool(t["selected"]) for t in q),
            "top1": sum(t["rank"]["rrf"] == 1 for t in q),
            "top10": sum(t["rank"]["rrf"] <= K for t in q),
            "pairs": len(subset),
            "cross_role": sum(r["kind"] == "cross_role" for r in subset),
            "inversions": sum(r["outranks"] for r in subset),
            "queries_with_inversions": len({r["qid"] for r in subset if r["outranks"]}),
        }
        linefile(folder / f"{s}.candidates.jsonl", subset)
    # Link near neighbours for review. Fixed thresholds are alarms, not semantic labels.
    neighbors = []
    for a, b in combinations(range(len(cases)), 2):
        ca, cb = cases[a], cases[b]
        if ca["split"] != cb["split"]:
            cos = float(qt[a] @ qt[b])
            if cos >= 0.90:
                neighbors.append([ca["qid"], cb["qid"], round(cos, 5)])
    rows.sort(key=lambda r: SPLITS.index(r["split"]))
    report = {
        "snapshot": DAY,
        "status": "synthetic_unreviewed",
        "encoder": MODEL,
        "digest": model,
        "inputs_sha256": sha([cases, docs, excluded, offices]),
        "pairs_sha256": sha(rows),
        "policy_pool": len(docs),
        "scenarios": len({c["scene"] for c in cases}),
        "tasks": len({c["target"] for c in cases}),
        "splits": summary,
        "matrix": dict(sorted(Counter("→".join(r["roles"]) for r in rows).items())),
        "withheld": len(excluded),
        "tiers": dict(Counter(tier(r) for r in rows)),
        "area_probe_pairs": len(areas),
        "cross_split_similarity_alerts": neighbors,
    }
    linefile(folder / "area.probes.jsonl", areas)
    linefile(folder / "queries.jsonl", trace)
    linefile(folder / "withheld.jsonl", excluded)
    (folder / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    for name, items in (
        ("review", [r for r in rows if r["split"] == "train"]),
        ("inspect", rows + areas),
    ):
        with (folder / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "pair_id",
                    "reviewer",
                    "decision",
                    "note",
                    "难度",
                    "分组",
                    "场景",
                    "工单",
                    "关键原话",
                    "正例",
                    "负例",
                    "方向",
                    "原因",
                    "正例排名",
                    "负例排名",
                    "负例在前",
                    "正例来源",
                    "负例来源",
                ]
            )
            for r in sorted(
                items,
                key=lambda r: (
                    r["kind"] == "area_probe",
                    not r["outranks"],
                    r["negative_rank"]["rrf"],
                    r["pair_id"],
                ),
            ):
                writer.writerow(
                    [
                        r["pair_id"],
                        "",
                        "",
                        "",
                        tier(r),
                        r["split"],
                        r["scene"],
                        r["query"],
                        r["cue"],
                        r["positive"],
                        r["negative"],
                        "→".join(r["roles"]),
                        r["reason"],
                        r["positive_rank"]["rrf"],
                        r["negative_rank"]["rrf"],
                        int(r["outranks"]),
                        " ".join(r["sources"][0]),
                        " ".join(r["sources"][1]),
                    ]
                )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def approve(folder, reviews, destination):
    report = json.loads((folder / "report.json").read_text(encoding="utf8"))
    check(
        not report["cross_split_similarity_alerts"],
        "resolve similarity alerts before release",
    )
    rows = [
        json.loads(l)
        for s in SPLITS
        for l in (folder / f"{s}.candidates.jsonl")
        .read_text(encoding="utf8")
        .splitlines()
    ]
    check(sha(rows) == report["pairs_sha256"], "candidate digest mismatch")
    check(sha(list(load_data())) == report["inputs_sha256"], "source changed")
    allowed = {r["pair_id"]: r for r in rows if r["split"] == "train"}
    votes = defaultdict(dict)
    for path in reviews:
        with path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if not row["decision"].strip():
                    continue
                key = row["pair_id"]
                user = row["reviewer"].strip().casefold()
                vote = row["decision"].strip()
                check(
                    key in allowed
                    and user
                    and user not in votes[key]
                    and vote in ("accept", "reject", "unsure")
                    and row["note"].strip(),
                    "invalid review",
                )
                item = allowed[key]
                check(
                    [row[k] for k in ("工单", "正例", "负例")]
                    == [item[k] for k in ("query", "positive", "negative")],
                    "edited sample",
                )
                votes[key][user] = vote
    approved = [
        {**r, "reviewers": sorted(votes[k]), "inputs_sha256": report["inputs_sha256"]}
        for k, r in allowed.items()
        if len(votes[k]) >= 2 and set(votes[k].values()) == {"accept"}
    ]
    check(approved, "no double-reviewed training pairs")
    verify_training(approved)
    with destination.open("x", encoding="utf8") as f:
        for r in approved:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def verify_training(data):
    """Block accidental inclusion of unreviewed candidates, probes or evaluation rows."""
    check(data, "empty training file")
    current = None
    for row in data:
        if "pair_id" not in row and "split" not in row and "qid" not in row:
            continue  # Legacy three-field examples.
        if current is None:
            current = sha(list(load_data()))
        raw = dict(row)
        digest = raw.pop("pair_id", None)
        reviewers = raw.pop("reviewers", [])
        fingerprint = raw.pop("inputs_sha256", None)
        check(
            raw.get("split") == "train"
            and raw.get("kind") in {"cross_role", "same_role"}
            and len({r.strip().casefold() for r in reviewers if r.strip()}) >= 2
            and digest == sha(raw)
            and fingerprint == current,
            "unreviewed, stale or non-training pair",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=OUT)
    parser.add_argument("--reviews", type=Path, nargs="+")
    parser.add_argument("--release", type=Path)
    args = parser.parse_args()
    if bool(args.reviews) != bool(args.release):
        parser.error("both --reviews and --release required")
    if args.reviews:
        approve(args.folder, args.reviews, args.release)
    else:
        build(args.folder)
