"""The Tier-1 node families — the exact call shapes the workflow writer
emits (`from circuitflow import http, gather, wait, file, files, save,
ui, vectorstore, mcp`), so a generated file actually runs standalone.
"""

from __future__ import annotations

import builtins
import datetime
import io
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import circuitflow
from circuitflow import file, files, gather, http, save, ui, vectorstore, wait
from circuitflow.knowledge import StoreNotFound
from circuitflow.models.base import CircuitFlowError


# ── http ────────────────────────────────────────────────────────────────────

class _Handler(BaseHTTPRequestHandler):
    flaky_hits = 0
    def log_message(self, *args):  # keep the test output clean
        pass

    def _reply(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if self.path == "/missing":
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"nope")
            return
        if self.path == "/flaky":
            type(self).flaky_hits += 1
            if type(self).flaky_hits < 3:
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b"try again")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(
                {"attempts": type(self).flaky_hits,
                 "idempotency_key": self.headers.get("Idempotency-Key")}).encode())
            return
        if self.path == "/json":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(
                {"method": self.command, "got": body.decode("utf-8")}).encode())
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"plain")

    do_GET = _reply
    do_POST = _reply


@pytest.fixture()
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:%d" % httpd.server_address[1]
    httpd.shutdown()


def test_http_post_writer_shape(server):
    # exactly what the writer emits: http.post(url, method="GET", body=…)
    out = http.post(server + "/json", method="GET")
    assert out == {"method": "GET", "got": ""}


def test_http_body_text_and_404_shape(server):
    out = http.post(server + "/json", method="POST", body="hello")
    assert out["got"] == "hello"
    missing = http.get(server + "/missing")
    assert missing["status"] == 404 and "404" in missing["error"]


def test_http_retries_on_5xx_with_idempotency_key(server):
    _Handler.flaky_hits = 0
    out = http.post(server + "/flaky", method="POST", body={"x": 1},
                    retries=3, retry_backoff=0, idempotency_key="key-7")
    assert out == {"attempts": 3, "idempotency_key": "key-7"}


def test_http_no_retry_by_default(server):
    _Handler.flaky_hits = 0
    out = http.get(server + "/flaky")
    assert out["status"] == 503
    assert _Handler.flaky_hits == 1


def test_http_configure_defaults(server):
    _Handler.flaky_hits = 0
    try:
        http.configure({"http": {"retries": 3, "retry_backoff": 0}})
        out = http.get(server + "/flaky")
        assert out["attempts"] == 3
    finally:
        http.configure({})


def test_http_plain_text(server):
    assert http.get(server + "/") == "plain"


# ── gather / wait / env ─────────────────────────────────────────────────────

def test_gather_collects_in_order():
    assert gather("a", [1], {"k": 1}) == ["a", [1], {"k": 1}]
    assert gather() == []


def test_gather_rejects_coroutines():
    async def branch():
        return 1
    coro = branch()
    with pytest.raises(CircuitFlowError, match="coroutine"):
        gather(coro)
    coro.close()


def test_wait_seconds_and_value_passthrough(monkeypatch):
    slept = []
    monkeypatch.setattr(circuitflow.nodefns.time, "sleep", slept.append)
    assert wait.seconds(2.5) == 2.5
    assert wait.seconds(1, "kept") == "kept"
    assert slept == [2.5, 1]


def test_wait_until_past_returns_immediately():
    assert wait.until("2000-01-01T00:00:00", value="done") == "done"


def test_env_helper(monkeypatch):
    monkeypatch.setenv("CF_TEST_VAR", "v1")
    assert circuitflow.env("CF_TEST_VAR") == "v1"
    assert circuitflow.env("CF_TEST_MISSING_X") is None
    assert circuitflow.env("CF_TEST_MISSING_X", "d") == "d"


# ── file / files / save ─────────────────────────────────────────────────────

def test_file_read_write_roundtrip(tmp_path):
    target = tmp_path / "sub" / "note.txt"
    assert file.write(str(target), "hello") == "hello"
    assert file.read(str(target)) == "hello"
    blob = b"\x00\x01"
    file.write(str(target) + ".bin", blob)
    assert (tmp_path / "sub" / "note.txt.bin").read_bytes() == blob


def test_files_iterate_descriptors(tmp_path):
    (tmp_path / "b.txt").write_text("bb")
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "nested").mkdir()
    found = files.iterate(str(tmp_path))
    assert [d["name"] for d in found] == ["a.txt", "b.txt"]
    assert found[0]["size"] == 1 and found[0]["path"].endswith("a.txt")


def test_save_mirrors_names_and_reports(tmp_path):
    out = save.files(str(tmp_path / "out"), [
        {"path": "/elsewhere/photo.jpg"},  # no content, no source -> error entry
        {"name": "ready.txt", "content": "yes"},
        "bare string",
    ])
    assert out["type"] == "save" and out["success"] is False
    assert out["written"] == 2 and out["skipped"] == 1
    assert (tmp_path / "out" / "ready.txt").read_text() == "yes"
    assert (tmp_path / "out" / "item_003.txt").read_text() == "bare string"


def test_save_tabular_is_one_dataset(tmp_path):
    out = save.files(str(tmp_path / "data"), [
        ["name", "n"], ["alpha", "1"], ["beta", "2"]])
    assert out["written"] == 1
    assert (tmp_path / "data" / "dataset.csv").read_text().splitlines() == [
        "name,n", "alpha,1", "beta,2"]


def test_files_collect(tmp_path):
    out = files.collect(str(tmp_path / "c"), [{"name": "x.json", "value": {"a": 1}}])
    assert out["type"] == "files" and out["written"] == 1
    assert json.loads((tmp_path / "c" / "x.json").read_text()) == {"a": 1}


# ── ui ──────────────────────────────────────────────────────────────────────

class _Stdin(io.StringIO):
    def __init__(self, tty):
        super().__init__()
        self._tty = tty

    def isatty(self):
        return self._tty


def test_ui_headless_auto_decides(monkeypatch):
    monkeypatch.setattr(sys, "stdin", _Stdin(False))
    assert ui.confirm() is True
    assert ui.choice(["a", "b"]) == "a"
    assert ui.form(["name", "city"]) == {"name": "", "city": ""}
    assert ui.file() is None
    assert ui.message("hi") is None


def test_ui_interactive(monkeypatch):
    monkeypatch.setattr(sys, "stdin", _Stdin(True))
    answers = iter(["y", "2", "Ada", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))
    assert ui.confirm() is True
    assert ui.choice(["a", "b"]) == "b"
    assert ui.form([{"name": "who", "label": "Who", "default": "n/a"}]) == {"who": "Ada"}
    assert ui.file() is None


def test_ui_choice_needs_options():
    with pytest.raises(CircuitFlowError, match="at least one"):
        ui.choice([])


# ── vectorstore ─────────────────────────────────────────────────────────────

def test_vectorstore_register_search_and_unknown():
    vectorstore.register("animals", ["the cat sat down", "dogs bark loudly"])
    out = vectorstore.search("animals", query="cat", top_k=1)
    assert out["storeName"] == "animals"
    assert "cat" in out["context"]
    assert out["chunks"][0]["text"] == "the cat sat down"
    with pytest.raises(StoreNotFound, match="nowhere"):
        vectorstore.search("nowhere", query="x")


# ── mcp ─────────────────────────────────────────────────────────────────────

_FAKE_MCP = r'''
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize":
        reply = {"protocolVersion": "2024-11-05", "capabilities": {},
                 "serverInfo": {"name": "fake", "version": "0"}}
    elif method == "tools/list":
        reply = {"tools": [
            {"name": "echo", "description": "Echo text back",
             "inputSchema": {"type": "object",
                             "properties": {"text": {"type": "string"}},
                             "required": ["text"]}},
            {"name": "add", "description": "Add numbers",
             "inputSchema": {"type": "object",
                             "properties": {"a": {"type": "integer"},
                                            "b": {"type": "integer"}},
                             "required": ["a", "b"]}},
        ]}
    elif method == "tools/call":
        args = msg["params"]["arguments"]
        if msg["params"]["name"] == "echo":
            reply = {"content": [{"type": "text", "text": args["text"]}]}
        else:
            reply = {"content": [{"type": "text",
                                   "text": str(args["a"] + args["b"])}]}
    else:
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": reply}), flush=True)
'''


def test_mcp_tools_over_stdio(tmp_path):
    script = tmp_path / "fake_mcp.py"
    script.write_text(_FAKE_MCP)
    circuitflow.mcp.register_server("fake", [sys.executable, str(script)])
    try:
        tools = circuitflow.mcp.tools("fake")
        by_name = {t.tool_name: t for t in tools}
        assert set(by_name) == {"echo", "add"}
        assert by_name["echo"].fn(text="hello") == "hello"
        assert by_name["add"].fn(a=2, b=3) == "5"
        assert by_name["echo"].description == "Echo text back"

        only = circuitflow.mcp.tools("fake", filter=["echo"])
        assert [t.tool_name for t in only] == ["echo"]
    finally:
        circuitflow.mcp.close_all()


def test_mcp_unknown_server_names_itself():
    with pytest.raises(CircuitFlowError, match="nope-server"):
        circuitflow.mcp.tools("nope-server")


# ── schedule ────────────────────────────────────────────────────────────────

def test_schedule_decorator_and_next_run():
    @circuitflow.schedule(cron="30 9 * * 1-5")
    def weekday_job():
        pass
    assert weekday_job.__circuitflow_schedule__ == {"cron": "30 9 * * 1-5"}
    # 2026-01-01 is a Thursday; next weekday 09:30 after Thu 10:00 is Friday.
    nxt = circuitflow.next_run(weekday_job, after=datetime.datetime(2026, 1, 1, 10, 0))
    assert (nxt.weekday(), nxt.hour, nxt.minute) == (4, 9, 30)

    daily = circuitflow.schedule(daily="09:30")
    assert circuitflow.next_run(daily, after=datetime.datetime(2026, 1, 1, 10, 0)) \
        == datetime.datetime(2026, 1, 2, 9, 30)
    every = circuitflow.schedule(every=90)
    assert circuitflow.next_run(every, after=datetime.datetime(2026, 1, 1)) \
        == datetime.datetime(2026, 1, 1, 0, 1, 30)


def test_schedule_needs_exactly_one_trigger():
    with pytest.raises(ValueError, match="exactly one"):
        circuitflow.schedule()


# ── end to end: a generated-style file, run standalone ─────────────────────

def test_generated_style_flow_runs(server, tmp_path):
    vectorstore.register("e2e-animals", ["the cat sat down", "dogs bark loudly"])
    source = '''
from circuitflow import flow, agent, http, gather, wait, file, files, save, ui, vectorstore

CONFIG = {"db": {"engine": "sqlite", "file": ""}}

@agent(model="stub")
def unused_agent_fn(input):
    """An agent-shaped definition: decoration must work; the flow below
    calls a plain stub instead of spending a model call in a test."""
    return "ok"

def classify_fn(input):
    return "ok"

def branch_a_fn(input):
    return "A:" + str(input["n"])

def branch_b_fn(input):
    return "B:" + str(input["n"] + 1)

@flow
def e2e_flow(input):
    # node: Classify
    verdict = classify_fn(input)
    # node: Fetch
    fetched = http.post("%s/json", method="GET")
    # node: Both
    both = gather(
        branch_a_fn(input),
        branch_b_fn(input),
    )
    # node: Pause
    waited = wait.seconds(0.01, verdict)
    # node: Lookup
    hits = vectorstore.search("e2e-animals", query="cat", top_k=1)
    # node: Note
    file.write("%s/note.txt", hits["context"])
    # node: Persist
    saved = save.files("%s/out", [{"name": "summary.txt", "content": verdict + "|" + fetched["method"]}])
    return {"verdict": verdict, "both": both, "waited": waited,
            "hits": hits["storeName"], "saved": saved["written"]}
''' % (server, str(tmp_path), str(tmp_path))

    namespace: dict = {}
    exec(source, namespace)
    result = namespace["e2e_flow"]({"n": 41})
    assert result == {"verdict": "ok", "both": ["A:41", "B:42"], "waited": "ok",
                      "hits": "e2e-animals", "saved": 1}
    assert (tmp_path / "note.txt").read_text().find("cat") >= 0
    assert (tmp_path / "out" / "summary.txt").read_text() == "ok|GET"


def test_mcp_serve_stdio_roundtrip():
    import io
    import json as _json

    from circuitflow import mcp

    def lookup(orderId: str) -> dict:
        """Look up an order."""
        return {"orderId": orderId, "status": "shipped"}

    requests = "\n".join([
        _json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2024-11-05"}}),
        _json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        _json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        _json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "lookup", "arguments": {"orderId": "42"}}}),
        _json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                     "params": {"name": "nope", "arguments": {}}}),
    ]) + "\n"
    out = io.StringIO()
    mcp.serve_stdio([lookup], stdin=io.StringIO(requests), stdout=out)
    replies = [_json.loads(l) for l in out.getvalue().splitlines() if l.strip()]
    by_id = {r["id"]: r for r in replies}
    assert by_id[1]["result"]["serverInfo"]["name"] == "circuitflow"
    assert by_id[2]["result"]["tools"][0]["name"] == "lookup"
    assert "inputSchema" in by_id[2]["result"]["tools"][0]
    assert by_id[3]["result"]["structuredContent"] == {"orderId": "42", "status": "shipped"}
    assert by_id[4]["error"]["code"] == -32602


def test_mcp_remote_http_tools():
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = {"session": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            payload = _json.loads(self.rfile.read(length) or b"{}")
            method = payload.get("method")
            if method == "initialize":
                body = _json.dumps({"jsonrpc": "2.0", "id": payload["id"],
                                    "result": {"protocolVersion": "2024-11-05",
                                               "capabilities": {"tools": {}}}}).encode()
                self.send_response(200)
                self.send_header("Mcp-Session-Id", "sess-1")
            elif method == "tools/list":
                seen["session"] = self.headers.get("Mcp-Session-Id")
                body = _json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": {
                    "tools": [{"name": "lookup", "description": "Lookup",
                               "inputSchema": {"type": "object", "properties": {}}}]}}).encode()
                self.send_response(200)
            elif method == "tools/call":
                body = _json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": {
                    "structuredContent": {"orderId": "42", "status": "shipped"}}}).encode()
                self.send_response(200)
            else:
                body = b""
                self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        from circuitflow import mcp as mcp_mod

        url = "http://127.0.0.1:%d/mcp" % httpd.server_address[1]
        mcp_mod.register_server("remote", url=url)
        tools = mcp_mod.tools("remote")
        assert [t.tool_name for t in tools] == ["lookup"]
        assert seen["session"] == "sess-1"
        assert tools[0].fn(orderId="42") == {"orderId": "42", "status": "shipped"}
    finally:
        httpd.shutdown()
        mcp_mod.close_all()
