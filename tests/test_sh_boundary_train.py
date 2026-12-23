"""Reproduce the synthetic experiment with no model server or private data."""

import json
import shutil

import numpy as np
import pytest

from civic import sh_boundary as b
from civic import sh_boundary_train as train
from civic.sh_kb import ShanghaiIndex, read


def test_boundary_training_reproduces_shipped_model(tmp_path):
    report = train.fit(tmp_path)
    model = read("boundary_ranker", tmp_path)
    shipped = read("boundary_ranker")
    base = read("semantic_ranker")
    assert model["status"] == "synthetic_unreviewed"
    assert model["base_sha256"] == b.sha(base)
    assert model["feature_cache_sha256"] == b.sha(read("boundary_cosine", train.RUN))
    assert model["train_pairs_sha256"] == b.sha(
        train.lines(train.RUN / "train.candidates.jsonl")
    )
    assert [report["splits"][s]["boundary"]["pairs"] for s in b.SPLITS] == [228, 45, 50]
    assert model["train_pairs"] == 228 and model["base_pairs"] == 1696
    assert len(report["trials"]) == 27
    assert all("test" not in r for r in report["trials"])
    assert report["selection"] == shipped["selection"]
    assert report["splits"] == read("comparison", train.RUN)["splits"]
    for key in ("kernel", "bias", "head"):
        np.testing.assert_allclose(model[key], shipped[key], rtol=1e-6, atol=1e-8)
        assert not np.allclose(model[key], base[key])
    assert b.sha(shipped) == read("comparison", train.RUN)["model_sha256"]


def test_boundary_rejects_mixed_splits(tmp_path):
    shutil.copyfile(train.RUN / "report.json", tmp_path / "report.json")
    dev = train.lines(train.RUN / "dev.candidates.jsonl")
    (tmp_path / "train.candidates.jsonl").write_text(
        json.dumps(dev[0]), encoding="utf8"
    )
    with pytest.raises(ValueError, match="misassigned"):
        train.load_split(tmp_path)
    with pytest.raises(ValueError, match="unreviewed"):
        b.verify_training(train.lines(train.RUN / "train.candidates.jsonl"))


def test_active_boundary_ranker(monkeypatch):
    from civic import sh_kb

    class FakeStore:
        version = "test"
        embedded = reused = 0

        def __init__(self, reg, issues, docs, articles):
            self.catalog = {
                "register": reg.model_dump(),
                "issues": [x.model_dump() for x in issues],
            }
            self.docs = docs
            self.articles = {}
            self.parts = sh_kb.chunks(docs, {})

        def nearest(self, texts, *args):
            return [{p.id: 0.55 for p in self.parts} for _ in texts]

    monkeypatch.setattr(sh_kb, "PgBGE", FakeStore)
    monkeypatch.setattr(sh_kb, "read_articles", lambda docs: {})
    monkeypatch.setenv("CIVIC_SH_INTENT", "rules")
    monkeypatch.delenv("CIVIC_SH_CROSS", raising=False)
    monkeypatch.delenv("CIVIC_SH_RANK", raising=False)
    query = ("餐饮油烟", "黄浦区", train.DAY)
    boundary = ShanghaiIndex("pg-bge")
    assert boundary.status()["boundary_training_pairs"] == 228
    assert boundary.semantic == read("boundary_ranker")
    monkeypatch.setenv("CIVIC_SH_RANK", "semantic")
    baseline = ShanghaiIndex("pg-bge")
    assert baseline.status()["boundary_training_pairs"] == 0

    def scores(index):
        return {h.id: h.score for h in index.lookup(*query, limit=24)}

    a, b0 = scores(boundary), scores(baseline)
    assert a.keys() == b0.keys() and a != b0
