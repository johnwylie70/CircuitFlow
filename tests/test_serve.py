"""[serve] — flows as FastAPI webhook endpoints (§22.4)."""

from __future__ import annotations

import sys
import threading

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


def test_starlette_dialect():
    pytest.importorskip("starlette")
    from starlette.testclient import TestClient as StarletteClient

    app = serve.starlette_app({
        "/triage": lambda p: {"echo": p},
        "/made": lambda p: {"statusCode": 201, "body": {"id": p["id"]}},
    })
    client = StarletteClient(app, raise_server_exceptions=False)
    resp = client.post("/triage", json={"ticket": 7})
    assert resp.status_code == 200 and resp.json() == {"echo": {"ticket": 7}}
    resp = client.post("/made", json={"id": 3})
    assert resp.status_code == 201 and resp.json() == {"id": 3}
    assert client.get("/health").json() == {"ok": True}


def test_django_dialect(monkeypatch):
    pytest.importorskip("django")
    import types as _types

    import django
    from django.conf import settings
    if not settings.configured:
        from django.urls import path as django_path

        def bad(payload):
            raise ValueError("kaput")

        urlconf = _types.ModuleType("cf_test_urls")
        urlconf.urlpatterns = serve.django_urls({
            "/triage": lambda p: {"echo": p},
            "/made": lambda p: {"statusCode": 201, "body": {"id": p["id"]}},
        }) + [
            django_path("guarded", serve.django_view(bad, token="s3cret")),
        ]
        sys.modules["cf_test_urls"] = urlconf
        settings.configure(DEBUG=False, SECRET_KEY="test",
                           ROOT_URLCONF="cf_test_urls", ALLOWED_HOSTS=["*"])
        django.setup()
    monkeypatch.delenv("CIRCUITFLOW_WEBHOOK_TOKEN", raising=False)
    from django.test import Client

    client = Client()
    resp = client.post("/triage", data='{"ticket": 7}',
                       content_type="application/json")
    assert resp.status_code == 200
    assert resp.json() == {"echo": {"ticket": 7}}
    resp = client.post("/made", data='{"id": 3}', content_type="application/json")
    assert resp.status_code == 201 and resp.json() == {"id": 3}
    assert client.get("/triage").status_code == 405
    assert client.post("/guarded", data="{}", content_type="application/json").status_code == 401
    resp = client.post("/guarded", data="{}", content_type="application/json",
                       HTTP_X_CIRCUITFLOW_TOKEN="s3cret")
    assert resp.status_code == 500
    assert resp.json() == {"error": "ValueError: kaput"}


def test_stdlib_dialect(monkeypatch):
    import json as _json
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    monkeypatch.delenv("CIRCUITFLOW_WEBHOOK_TOKEN", raising=False)
    handler = serve.stdlib_handler(
        {"/triage": lambda p: {"echo": p}}, token="s3cret")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % httpd.server_address[1]
    try:
        # token gate first
        req = urllib.request.Request(base + "/triage", method="POST",
                                       data=b'{"ticket": 7}',
                                       headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=10)
        assert exc.value.code == 401

        req = urllib.request.Request(
            base + "/triage", method="POST", data=b'{"ticket": 7}',
            headers={"Content-Type": "application/json",
                     "X-CircuitFlow-Token": "s3cret"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            assert resp.status == 200
            assert _json.loads(resp.read()) == {"echo": {"ticket": 7}}

        with urllib.request.urlopen(base + "/health", timeout=10) as resp:
            assert _json.loads(resp.read()) == {"ok": True}
    finally:
        httpd.shutdown()


def test_missing_django_and_starlette_name_extras(monkeypatch):
    monkeypatch.setitem(sys.modules, "django", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[django\]"):
        serve.django_view(lambda p: p)
    monkeypatch.setitem(sys.modules, "django", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[django\]"):
        serve.django_urls({"/x": lambda p: p})
    monkeypatch.setitem(sys.modules, "starlette", None)
    monkeypatch.setitem(sys.modules, "starlette.applications", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[starlette\]"):
        serve.starlette_app({"/x": lambda p: p})


def test_missing_fastapi_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "fastapi", None)
    monkeypatch.setitem(sys.modules, "fastapi.responses", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[serve\]"):
        serve.build_app({"/x": lambda p: p})


def test_auth_hook_lambda_allow_and_deny():
    from circuitflow.serve import lambda_handler

    seen = {}

    def auth(info):
        seen.update(info)
        return info["headers"].get("authorization") == "Bearer good"

    handler = lambda_handler({"/triage": lambda payload: {"ok": True}}, auth=auth)
    denied = handler({"path": "/triage", "headers": {},
                      "body": '{"x": 1}'})
    assert denied["statusCode"] == 401
    allowed = handler({"path": "/triage",
                       "headers": {"Authorization": "Bearer good"},
                       "body": '{"x": 1}'})
    assert allowed["statusCode"] == 200
    assert seen["body"] == {"x": 1}
    assert seen["path"] == "/triage"


def test_auth_hook_lambda_raising_fails_closed():
    from circuitflow.serve import lambda_handler

    def auth(info):
        raise RuntimeError("idp unreachable")

    handler = lambda_handler({"/triage": lambda payload: {"ok": True}}, auth=auth)
    out = handler({"path": "/triage", "headers": {}, "body": "{}"})
    assert out["statusCode"] == 401


def test_auth_hook_fastapi():
    pytest = __import__("pytest")
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from circuitflow.serve import build_app

    app = build_app({"/triage": lambda payload: {"ok": True}},
                    auth=lambda info: info["headers"].get("x-role") == "ops")
    client = TestClient(app, raise_server_exceptions=False)
    assert client.post("/triage", json={}).status_code == 401
    assert client.post("/triage", json={}, headers={"x-role": "ops"}).status_code == 200


def _stream_module():
    import types

    module = types.ModuleType("stream_flow")
    module.__file__ = __file__

    def step(payload):
        return {"checked": payload.get("x")}

    def triage(payload):
        return step(payload)

    module.step = step
    module.triage = triage
    return module


def test_stream_fastapi_tuple_route_streams_node_events():
    pytest = __import__("pytest")
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from circuitflow.serve import build_app

    app = build_app({"/triage": (_stream_module(), "triage")}, stream=True)
    client = TestClient(app, raise_server_exceptions=False)
    with client.stream("POST", "/triage", json={"x": 7}) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert '"nodeId": "step"' in body
    assert '"status": "done"' in body
    assert '"checked": 7' in body


def test_stream_flask_plain_callable_streams_result():
    pytest = __import__("pytest")
    pytest.importorskip("flask")
    from circuitflow.serve import flask_app

    app = flask_app({"/echo": lambda payload: {"got": payload}}, stream=True)
    resp = app.test_client().post("/echo", json={"a": 1})
    assert resp.status_code == 200
    assert resp.mimetype == "text/event-stream"
    assert b'"got": {"a": 1}' in resp.data


def test_stream_stdlib_tuple_route():
    import http.client
    import threading
    from http.server import ThreadingHTTPServer

    from circuitflow.serve import stdlib_handler

    httpd = ThreadingHTTPServer(("127.0.0.1", 0),
                                stdlib_handler({"/triage": (_stream_module(), "triage")},
                                               stream=True))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        conn.request("POST", "/triage", body='{"x": 3}',
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        assert resp.status == 200
        assert '"nodeId": "triage"' in body
        assert '"checked": 3' in body
        conn.close()
    finally:
        httpd.shutdown()


def test_lambda_stream_is_refused_at_build():
    pytest = __import__("pytest")
    from circuitflow.models.base import CircuitFlowError
    from circuitflow.serve import lambda_handler

    with pytest.raises(CircuitFlowError, match="does not stream"):
        lambda_handler({"/triage": lambda p: p}, stream=True)


def test_tuple_route_without_stream_fails_at_build():
    pytest = __import__("pytest")
    pytest.importorskip("fastapi")
    from circuitflow.models.base import CircuitFlowError
    from circuitflow.serve import build_app

    with pytest.raises(CircuitFlowError, match="stream=True"):
        build_app({"/triage": (_stream_module(), "triage")})


# --- on_event / rate_limit (F5/F6) -----------------------------------------

def _recorder():
    events = []
    return events, events.append


def test_on_event_lifecycle_success():
    events, record = _recorder()
    client = TestClient(serve.webhook_app(lambda p: {"ok": True},
                                          path="/triage", on_event=record))
    resp = client.post("/triage", json={"a": 1})
    assert resp.status_code == 200
    assert events == [{"kind": "request", "path": "/triage"},
                      {"kind": "result", "path": "/triage", "status": 200}]


def test_on_event_error_on_flow_exception():
    events, record = _recorder()

    def bad(p):
        raise ValueError("boom")

    client = TestClient(serve.webhook_app(bad, path="/triage", on_event=record))
    resp = client.post("/triage", json={})
    assert resp.status_code == 500
    assert events[0]["kind"] == "request"
    assert events[-1] == {"kind": "error", "path": "/triage", "error": "ValueError: boom"}


def test_on_event_401_and_429_are_result_events():
    events, record = _recorder()
    # the rate cap counts every request, rejected-by-token included —
    # that is the point: the auth path is protected too
    app = serve.build_app({"/a": lambda p: p, "/b": lambda p: p},
                          token="s3cret", rate_limit=2, on_event=record)
    client = TestClient(app)
    assert client.post("/a", json={}).status_code == 401          # token gate
    assert client.post("/a", json={},
                       headers={"X-CircuitFlow-Token": "s3cret"}).status_code == 200
    assert client.post("/a", json={},
                       headers={"X-CircuitFlow-Token": "s3cret"}).status_code == 429
    kinds = [(e["kind"], e.get("status")) for e in events]
    assert ("result", 401) in kinds and ("result", 429) in kinds


def test_rate_limit_is_per_route():
    client = TestClient(serve.build_app({"/a": lambda p: p, "/b": lambda p: p},
                                        rate_limit=2))
    assert client.post("/a", json={}).status_code == 200
    assert client.post("/a", json={}).status_code == 200
    assert client.post("/a", json={}).status_code == 429
    assert client.post("/b", json={}).status_code == 200          # own window


def test_multi_route_events_carry_their_own_path():
    events, record = _recorder()
    client = TestClient(serve.build_app({"/a": lambda p: p, "/b": lambda p: p},
                                        on_event=record))
    client.post("/a", json={})
    client.post("/b", json={})
    paths = [e["path"] for e in events]
    assert paths == ["/a", "/a", "/b", "/b"]


def test_rate_limit_validated_at_build():
    pytest = __import__("pytest")
    from circuitflow.models.base import CircuitFlowError

    with pytest.raises(CircuitFlowError, match="positive integer"):
        serve.build_app({"/a": lambda p: p}, rate_limit=0)
    with pytest.raises(CircuitFlowError, match="positive integer"):
        serve.build_app({"/a": lambda p: p}, rate_limit="lots")


def test_on_event_hook_errors_never_break_the_endpoint():
    def bad_hook(event):
        raise RuntimeError("analytics down")

    client = TestClient(serve.webhook_app(lambda p: {"ok": True}, on_event=bad_hook))
    resp = client.post("/webhook", json={})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_streaming_emits_terminal_event():
    events, record = _recorder()
    client = TestClient(serve.build_app({"/triage": (_stream_module(), "triage")},
                                        stream=True, on_event=record))
    resp = client.post("/triage", json={"x": 3})
    assert resp.status_code == 200
    assert events[-1] == {"kind": "result", "path": "/triage", "status": 200}


def test_lambda_on_event_and_rate_limit():
    from circuitflow.serve import lambda_handler

    events, record = _recorder()
    handler = lambda_handler({"/triage": lambda p: {"ok": True}},
                             on_event=record, rate_limit=1)
    import json as _json

    def call():
        return handler({"path": "/triage", "httpMethod": "POST",
                        "body": _json.dumps({}), "headers": {}})

    assert call()["statusCode"] == 200
    assert call()["statusCode"] == 429
    assert events[0]["kind"] == "request"
    assert events[-1]["status"] == 429


def test_flask_on_event_and_rate_limit():
    pytest = __import__("pytest")
    pytest.importorskip("flask")
    from circuitflow.serve import flask_app

    events, record = _recorder()
    app = flask_app({"/triage": lambda p: {"ok": True}}, on_event=record, rate_limit=1)
    client = app.test_client()
    assert client.post("/triage", json={}).status_code == 200
    assert client.post("/triage", json={}).status_code == 429
    assert [e["kind"] for e in events] == ["request", "result", "request", "result"]


# --- service signature hooks + slack route (F7) ------------------------------

def _slack_sig(secret: str, body: bytes, ts: str) -> str:
    import hashlib
    import hmac as _hmac
    return "v0=" + _hmac.new(secret.encode(), b"v0:" + ts.encode() + b":" + body,
                             hashlib.sha256).hexdigest()


def test_slack_auth_verifies_and_rejects():
    import time as _time
    secret = "s3cret"
    body = b'{"type": "event_callback"}'
    ts = str(int(_time.time()))
    good = {"headers": {"x-slack-signature": _slack_sig(secret, body, ts),
                        "x-slack-request-timestamp": ts}, "raw": body}
    verify = serve.slack_auth(secret)
    assert verify(good) is True
    assert verify({**good, "headers": {**good["headers"], "x-slack-signature": "v0=deadbeef"}}) is False
    old = str(int(_time.time()) - 3600)
    assert verify({"headers": {"x-slack-signature": _slack_sig(secret, body, old),
                               "x-slack-request-timestamp": old}, "raw": body}) is False


def test_github_auth_verifies():
    import hashlib
    import hmac as _hmac
    secret = "ghsecret"
    body = b'{"action": "opened"}'
    sig = "sha256=" + _hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    verify = serve.github_auth(secret)
    assert verify({"headers": {"x-hub-signature-256": sig}, "raw": body}) is True
    assert verify({"headers": {"x-hub-signature-256": "sha256=nope"}, "raw": body}) is False


def test_stripe_auth_verifies_with_tolerance():
    import hashlib
    import hmac as _hmac
    import time as _time
    secret = "whsec_x"
    body = b'{"type": "charge.succeeded"}'
    ts = str(int(_time.time()))
    sig = _hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    verify = serve.stripe_auth(secret)
    header = "t=%s,v1=%s,v1=other" % (ts, sig)
    assert verify({"headers": {"stripe-signature": header}, "raw": body}) is True
    assert verify({"headers": {"stripe-signature": "t=%s,v1=bad" % ts}, "raw": body}) is False


def test_slack_route_answers_challenge_and_enqueues():
    class FakeQueue:
        name = "slack-events"

        def __init__(self):
            self.items = []

        def put(self, payload, key=None, priority=None, delay=None):
            self.items.append(payload)
            return "item-%d" % len(self.items)

    q = FakeQueue()
    route = serve.slack_route(q)
    challenge = route({"type": "url_verification", "challenge": "abc123"})
    assert challenge == {"statusCode": 200, "body": {"challenge": "abc123"}}
    event = route({"type": "event_callback", "event": {"text": "hi"}})
    assert event["statusCode"] == 202
    assert q.items == [{"type": "event_callback", "event": {"text": "hi"}}]


def test_auth_hook_receives_raw_body():
    seen = {}

    def spy(info):
        seen["raw"] = info["raw"]
        return True

    body = b'{"ticket": 42}'
    client = TestClient(serve.webhook_app(lambda p: p, on_event=None,
                                          auth=spy))
    resp = client.post("/webhook", content=body,
                       headers={"Content-Type": "application/json"})
    assert resp.status_code == 200
    assert seen["raw"] == body


def test_lambda_auth_hook_receives_raw_body():
    seen = {}

    def spy(info):
        seen["raw"] = info["raw"]
        return True

    handler = serve.lambda_handler({"/wh": lambda p: p}, auth=spy)
    import json as _json
    body = _json.dumps({"a": 1}).encode()
    handler({"path": "/wh", "httpMethod": "POST", "headers": {},
             "body": body.decode(), "isBase64Encoded": False})
    assert seen["raw"] == body
