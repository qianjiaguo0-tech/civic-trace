"""Optional local-only single-logit Cross-Encoder training and inference."""

import argparse
import json
import random
from pathlib import Path

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from .corpus import ROOT


class CrossScorer:
    def __init__(self, path):
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
        self.model = AutoModelForSequenceClassification.from_pretrained(
            path, local_files_only=True
        ).to(self.device)
        if self.model.config.num_labels != 1:
            raise ValueError("A single-logit sequence classification model is required")
        self.model.eval()

    def logits(self, pairs):
        a, b = zip(*pairs)
        inputs = self.tokenizer(
            list(a),
            list(b),
            padding=True,
            truncation=True,
            max_length=256,
            return_tensors="pt",
        )
        return self.model(**inputs.to(self.device)).logits[:, 0]

    @torch.inference_mode()
    def __call__(self, pairs):
        return self.logits(pairs).cpu().tolist()


def tune(path, output, epochs, lr, batch, pairs=None):
    random.seed(42)
    torch.manual_seed(42)
    data = [
        json.loads(s)
        for s in (pairs or ROOT / "artifacts/pairs.jsonl")
        .read_text(encoding="utf8")
        .splitlines()
    ]
    from .sh_boundary import verify_training

    verify_training(data)
    scorer = CrossScorer(path)
    scorer.model.train()
    opt = torch.optim.AdamW(scorer.model.parameters(), lr=lr)
    for epoch in range(epochs):
        random.shuffle(data)
        total = 0
        for i in range(0, len(data), batch):
            rows = data[i : i + batch]
            pos, neg = scorer.logits(
                [(r["query"], r[key]) for key in ("positive", "negative") for r in rows]
            ).chunk(2)
            loss = torch.nn.functional.softplus(neg - pos).mean()
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(scorer.model.parameters(), 1)
            opt.step()
            total += loss.item() * len(rows)
        print(f"epoch {epoch + 1}: pairwise loss {total / len(data):.5f}")
    scorer.model.save_pretrained(output, safe_serialization=True)
    scorer.tokenizer.save_pretrained(output)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("base", type=Path)
    p.add_argument("--output", type=Path, default=ROOT / "artifacts/cross")
    p.add_argument("--pairs", type=Path, default=None)
    p.add_argument("--lr", type=float, default=2e-5)
    p.add_argument("--epochs", type=int, default=2)
    p.add_argument("--batch", type=int, default=4)
    args = p.parse_args()
    if args.output.exists() or min(args.epochs, args.batch, args.lr) <= 0:
        p.error("Choose a new output directory and positive parameters.")
    tune(args.base, args.output, args.epochs, args.lr, args.batch, args.pairs)
