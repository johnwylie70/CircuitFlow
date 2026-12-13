"""plugin — OpenAPI manifest operations as callables and Tools."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from circuitflow.models.base import CircuitFlowError
from circuitflow.plugin import load_plugin


class Handler(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *args):
        pass

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        type(self).seen.append({
            "method": self.command, "path": self.path,
            "body": body.decode("utf-8"),
            "auth": self.headers.get("Authorization"),
        })
        if self.path.startswith("/issues/404"):
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"no such issue")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": True, "method": self.command}).encode())

    do_GET = _handle
    do_POST = _handle


@pytest.fixture()
def api():
    Handler.seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % httpd.server_address[1]
    httpd.shutdown()


MANIFEST = {
    "openapi": "3.0.0",
    "info": {"title": "Issues", "version": "1"},
    "paths": {
        "/issues/{issue_number}": {
            "get": {
                "operationId": "get_issue",
                "summary": "Fetch one issue",
                "parameters": [
                    {"name": "issue_number", "in": "path", "required": True,
                     "schema": {"type": "integer"}},
                    {"name": "verbose", "in": "query",
                     "schema": {"type": "boolean"}},
                ],
            }
        },
        "/issues": {
            "post": {
                "operationId": "create_issue",
                "parameters": [
                    {"$ref": "#/components/parameters/Label"},
                ],
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {
                        "schema": {"$ref": "#/components/schemas/IssueInput"}}},
                },
            }
        },
    },
    "components": {
        "parameters": {
            "Label": {"name": "label", "in": "query", "schema": {"type": "string"}},
        },
        "schemas": {
            "IssueInput": {
                "type": "object",
                "properties": {"title": {"type": "string"}},
                "required": ["title"],
            }
        },
    },
}


def test_operations_call_by_attribute(api, monkeypatch):
    monkeypatch.setenv("ISSUES_TOKEN", "tok123")
    plugin = load_plugin(MANIFEST, base_url=api, token_env="ISSUES_TOKEN")
    out = plugin.get_issue(issue_number=7, verbose=True)
    assert out == {"ok": True, "method": "GET"}
    seen = Handler.seen[-1]
    assert seen["path"] == "/issues/7?verbose=True"
    assert seen["auth"] == "Bearer tok123"

    created = plugin.create_issue(label="bug", body={"title": "Broken"})
    assert created["method"] == "POST"
    seen = Handler.seen[-1]
    assert seen["path"] == "/issues?label=bug"
    assert json.loads(seen["body"]) == {"title": "Broken"}


def test_tools_carry_schemas(api):
    plugin = load_plugin(MANIFEST, base_url=api)
    by_name = {t.tool_name: t for t in plugin.tools}
    assert set(by_name) == {"get_issue", "create_issue"}
    get_issue = by_name["get_issue"]
    assert get_issue.description == "Fetch one issue"
    assert get_issue.parameters["required"] == ["issue_number"]
    assert get_issue.parameters["properties"]["issue_number"] == {"type": "integer"}
    create = by_name["create_issue"]
    assert create.parameters["properties"]["body"]["required"] == ["title"]
    assert "body" in create.parameters["required"]
    # tools are the same callables
    assert get_issue.fn(issue_number=1)["ok"] is True


def test_missing_path_param_and_http_error(api):
    plugin = load_plugin(MANIFEST, base_url=api)
    with pytest.raises(CircuitFlowError, match="issue_number"):
        plugin.get_issue()
    with pytest.raises(CircuitFlowError, match="HTTP 404"):
        plugin.get_issue(issue_number=404)
    with pytest.raises(AttributeError, match="no operation"):
        plugin.nope


def test_manifest_sources_and_errors(tmp_path):
    path = tmp_path / "api.json"
    path.write_text(json.dumps(MANIFEST))
    plugin = load_plugin(str(path), base_url="http://127.0.0.1:1")
    assert "get_issue" in plugin.operations
    with pytest.raises(CircuitFlowError, match="no paths"):
        load_plugin({"openapi": "3.0.0"}, base_url="http://x")
    with pytest.raises(CircuitFlowError, match="no servers"):
        load_plugin(MANIFEST)
    with pytest.raises(CircuitFlowError, match="not JSON"):
        load_plugin("definitely not json")
