"""[serve] — flows as FastAPI webhook endpoints (§22.4)."""

from __future__ import annotations

import sys

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from circuitflow import serve  # noqa: E402
from circuitflow.models.base import CircuitFlowError  # noqa: E402


def test_post_dict_in_dict_out():
    def triage(payload):
        return {"echo": payload, "lane": "priority"}
    client = TestClient(serve.webhook_app(triage, path="/triage"))
    resp = client.post("/triage", json={"ticket": 7})
    assert resp.status_code == 200
    assert resp.json() == {"echo": {"ticket": 7}, "lane": "priority"}


def test_response_node_shape_honoured():
    def responder(payload):
        return {"statusCode": 201, "body": {"created": payload["id"]}}
    client = TestClient(serve.webhook_app(responder))
    resp = client.post("/webhook", json={"id": 3})
    assert resp.status_code == 201
    assert resp.json() == {"created": 3}


def test_scalar_and_list_results():
    client = TestClient(serve.build_app({
        "/scalar": lambda p: "done",
        "/list": lambda p: [1, 2],
    }))
    assert client.post("/scalar", json={}).json() == {"result": "done"}
    assert client.post("/list", json={}).json() == [1, 2]
    assert client.get("/health").json() == {"ok": True}


def test_non_object_payload_wraps_and_empty_body():
    seen = {}
    def flow(payload):
        seen.update(payload)
        return {"seen": payload}
    client = TestClient(serve.webhook_app(flow))
    client.post("/webhook", json=[1, 2])
    assert seen == {"value": [1, 2]}
    seen.clear()
    client.post("/webhook")  # no body at all
    assert seen == {}


def test_flow_exception_is_500_not_a_crash():
    def bad(payload):
        raise ValueError("kaput")
    client = TestClient(serve.webhook_app(bad), raise_server_exceptions=False)
    resp = client.post("/webhook", json={})
    assert resp.status_code == 500
    assert resp.json() == {"error": "ValueError: kaput"}


def test_token_gate(monkeypatch):
    monkeypatch.delenv("CIRCUITFLOW_WEBHOOK_TOKEN", raising=False)
    app = serve.webhook_app(lambda p: {"ok": True}, token="s3cret")
    client = TestClient(app)
    assert client.post("/webhook", json={}).status_code == 401
    resp = client.post("/webhook", json={},
                       headers={"X-CircuitFlow-Token": "s3cret"})
    assert resp.status_code == 200


def test_missing_fastapi_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "fastapi", None)
    monkeypatch.setitem(sys.modules, "fastapi.responses", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[serve\]"):
        serve.build_app({"/x": lambda p: p})
