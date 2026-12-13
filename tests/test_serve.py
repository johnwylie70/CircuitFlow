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


def test_flask_dialect():
    flask = pytest.importorskip("flask")
    app = serve.flask_app({
        "/triage": lambda p: {"echo": p},
        "/created": lambda p: {"statusCode": 201, "body": {"id": p["id"]}},
    })
    client = app.test_client()
    resp = client.post("/triage", json={"ticket": 7})
    assert resp.status_code == 200 and resp.get_json() == {"echo": {"ticket": 7}}
    resp = client.post("/created", json={"id": 3})
    assert resp.status_code == 201 and resp.get_json() == {"id": 3}
    assert client.get("/health").get_json() == {"ok": True}


def test_flask_token_and_error(monkeypatch):
    pytest.importorskip("flask")
    monkeypatch.delenv("CIRCUITFLOW_WEBHOOK_TOKEN", raising=False)

    def bad(p):
        raise ValueError("kaput")

    client = serve.flask_app({"/x": bad}, token="s3cret").test_client()
    assert client.post("/x", json={}).status_code == 401
    resp = client.post("/x", json={}, headers={"X-CircuitFlow-Token": "s3cret"})
    assert resp.status_code == 500
    assert resp.get_json() == {"error": "ValueError: kaput"}


def test_lambda_dialect():
    import base64
    import json as _json

    handler = serve.lambda_handler({
        "/triage": lambda p: {"echo": p},
        "/made": lambda p: {"statusCode": 202, "body": {"ok": True}},
    })
    out = handler({"path": "/triage", "body": _json.dumps({"ticket": 1}),
                   "headers": {}}, None)
    assert out["statusCode"] == 200
    assert _json.loads(out["body"]) == {"echo": {"ticket": 1}}

    out = handler({"path": "/prod/made", "body": "{}", "headers": {}}, None)
    assert out["statusCode"] == 202  # stage-prefixed path still routes

    out = handler({"path": "/nope", "body": "{}", "headers": {}}, None)
    assert out["statusCode"] == 404

    # base64 bodies (API Gateway does this for binary-ish payloads)
    encoded = base64.b64encode(_json.dumps({"ticket": 9}).encode()).decode()
    out = handler({"path": "/triage", "body": encoded,
                   "isBase64Encoded": True, "headers": {}}, None)
    assert _json.loads(out["body"]) == {"echo": {"ticket": 9}}


def test_lambda_token_and_error(monkeypatch):
    monkeypatch.delenv("CIRCUITFLOW_WEBHOOK_TOKEN", raising=False)

    def bad(p):
        raise RuntimeError("boom")

    handler = serve.lambda_handler(bad, token="s3cret")
    denied = handler({"path": "/webhook", "body": "{}", "headers": {}}, None)
    assert denied["statusCode"] == 401
    allowed = handler({"path": "/webhook", "body": "{}",
                       "headers": {"X-CircuitFlow-Token": "s3cret"}}, None)
    assert allowed["statusCode"] == 500
    assert "RuntimeError: boom" in allowed["body"]


def test_missing_flask_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "flask", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[flask\]"):
        serve.flask_app({"/x": lambda p: p})


def test_missing_fastapi_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "fastapi", None)
    monkeypatch.setitem(sys.modules, "fastapi.responses", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[serve\]"):
        serve.build_app({"/x": lambda p: p})
