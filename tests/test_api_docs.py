"""Keep the published examples aligned with the running API and graph."""

import json

import pytest
from fastapi.testclient import TestClient

from civic.api import app, engine
from civic.api_docs import ANALYSIS_EXAMPLES, AnalysisResult, DemoResult, Evidence
from civic.corpus import ROOT, Ticket
from civic.graph import State

client = TestClient(app)
docs = ROOT / "docs"


def fixture_json(name):
    return json.loads((docs / "examples" / (name + ".json")).read_text(encoding="utf8"))


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("CIVIC_ENCODER", "CIVIC_CROSS", "CIVIC_CHAT_URL"):
        monkeypatch.delenv(name, raising=False)


def test_openapi_defines_success_schemas():
    actual = client.get("/openapi.json").json()
    published = json.loads((docs / "openapi.json").read_text(encoding="utf8"))
    assert actual["paths"].keys() == published["paths"].keys()
    for path, method, model in [
        ("/api/analyze", "post", "AnalysisResult"),
        ("/api/search", "get", "Evidence"),
        ("/api/demo", "get", "DemoResult"),
    ]:
        for spec in (published, actual):
            operation = spec["paths"][path][method]
            schema = operation["responses"]["200"]["content"]["application/json"][
                "schema"
            ]
            assert (
                schema.get("items", schema)["$ref"] == f"#/components/schemas/{model}"
            )
    for name in [
        "Ticket",
        "Evidence",
        "AnalysisResult",
        "RetrievalRound",
        "TraceEntry",
        "DemoResult",
    ]:
        fields = actual["components"]["schemas"][name]["properties"]
        assert (
            fields.keys()
            == published["components"]["schemas"][name]["properties"].keys()
        )


@pytest.mark.parametrize("name", list(ANALYSIS_EXAMPLES))
def test_published_analysis_examples(name):
    case = fixture_json(name)
    assert case["request"] == ANALYSIS_EXAMPLES[name]["value"]
    body = client.post("/api/analyze", json=case["request"]).raise_for_status().json()
    AnalysisResult.model_validate(case["response"])
    assert AnalysisResult.model_validate(body).model_dump(mode="json") == body
    for key in ["verdict", "manual", "department", "repeated", "topics", "attempts"]:
        assert body[key] == case["response"][key]
    assert body["attempts"] == len(body["rounds"])


def test_search_demo_and_invalid_ticket():
    demo = client.get("/api/demo").raise_for_status().json()
    assert (
        DemoResult.model_validate(demo).model_dump(by_alias=True, mode="json") == demo
    )
    assert demo == fixture_json("demo")
    params = fixture_json("search")["params"]
    result = client.get("/api/search", params=params).raise_for_status().json()
    assert len(result) == 1 and Evidence.model_validate(result[0]).topic == "01"
    assert (
        client.get("/api/search", params={**params, "day": "2030-01-01"}).json() == []
    )
    bad = client.post(
        "/api/analyze",
        json={**ANALYSIS_EXAMPLES["dispatch"]["value"], "ticket_id": "X-1"},
    )
    assert bad.status_code == 422
    assert bad.json()["detail"][0]["loc"] == ["body", "ticket_id"]


def test_agent_state_guide():
    guide = (docs / "agent-state.md").read_text(encoding="utf8")
    fields = State.__annotations__.keys()
    assert len(fields) == 12
    assert all(f"| `{key}` |" in guide for key in fields)
    case = fixture_json("state-steps")
    steps = list(
        engine()[1].stream(
            {"ticket": Ticket.model_validate(case["ticket"])}, stream_mode="updates"
        )
    )
    assert len(steps) == len(case["steps"]) == 8
    for event, doc in zip(steps, case["steps"], strict=True):
        delta = event[doc["node"]]
        assert delta.keys() == doc["update"].keys()
        assert delta.get("request") == doc["update"].get("request")
        assert delta["trace"][-1] == doc["update"]["trace"][-1]
