"""Run python -m docs.export from the checkout to refresh the offline examples."""

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from civic.api import app, engine
from civic.api_docs import ANALYSIS_EXAMPLES, AnalysisResult, DemoResult, Evidence
from civic.corpus import Ticket

ROOT = Path(__file__).resolve().parent


def save(name, value):
    path = ROOT / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


def summarize(delta):
    """Keep the latest trace and round, and use IDs instead of repeating document text."""
    result = {}
    for key, value in delta.items():
        if key in {"hits", "ranking", "matched", "citations"}:
            result[key] = [d["id"] for d in value]
        elif key in {"trace", "rounds"}:
            result[key] = value[-1:]
        else:
            result[key] = value
    return result


def export():
    if any(
        os.getenv(key) for key in ("CIVIC_CHAT_URL", "CIVIC_ENCODER", "CIVIC_CROSS")
    ):
        raise SystemExit(
            "Use the default offline configuration to regenerate these examples."
        )
    with TestClient(app) as client:
        save("openapi.json", client.get("/openapi.json").raise_for_status().json())
        demo = client.get("/api/demo").raise_for_status().json()
        DemoResult.model_validate(demo)
        save("examples/demo.json", demo)
        params = {"day": "2026-10-16", "district": "澄东区", "q": "路灯", "limit": 1}
        docs = client.get("/api/search", params=params).raise_for_status().json()
        for doc in docs:
            Evidence.model_validate(doc)
        save("examples/search.json", {"params": params, "response": docs})
        for name, example in ANALYSIS_EXAMPLES.items():
            ticket = example["value"]
            body = client.post("/api/analyze", json=ticket).raise_for_status().json()
            AnalysisResult.model_validate(body)
            save(f"examples/{name}.json", {"request": ticket, "response": body})
        repeated = ANALYSIS_EXAMPLES["repeat"]["value"]
        graph = engine()[1]
        events = graph.stream(
            {"ticket": Ticket.model_validate(repeated)}, stream_mode="updates"
        )
        steps = [
            {"node": node, "update": summarize(delta)}
            for event in events
            for node, delta in event.items()
        ]
        save("examples/state-steps.json", {"ticket": repeated, "steps": steps})


if __name__ == "__main__":
    export()
