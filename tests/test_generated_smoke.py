"""Smoke: a REAL writer-generated file, run standalone against the lib.

The source below is `workflowToPython` output for the Circuitry
full-cycle fixture (27 nodes: every Tier-1 family), generated
2026-12-13 from the graphmate-integration worktree and embedded
verbatim. Three substitutions are applied at exec time, each marking a
known boundary:

1. `store` added to the import line if missing — the writer emits
   `@store` over vectorstore fork heads but never imports it
   (writer-side bug; the lib now exports `store` so the fix is a
   one-word writer change).
2. The `@agent(...)` decorator line is dropped — agent bodies are
   user-authored black boxes; the plain body returns its input, which
   is the stub. This validates the @agent *definition* shape exists in
   real output without spending a model call.
3. `https://hooks.example/notify` → a local test server (the fixture's
   placeholder URL).

Everything else — sqlite CONFIG, gather branches, mcp.tools(obs),
wait/file/files/save/ui calls, dataset/params literals, retrieve via a
registered store — runs exactly as generated. Input is an AttrDict
because the writer translates canvas `input.priority` access verbatim;
a plain dict would AttributeError there (writer-side shape question,
noted in the commit that added this test).
"""

from __future__ import annotations

import io
import json
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import circuitflow
from circuitflow import vectorstore

GENERATED = 'import sqlite3\nfrom circuitflow import flow, agent, http, gather, vectorstore, mcp, wait, file, files, save, ui\n\nCONFIG = {\n    "db": {"engine": "sqlite", "file": "support_tickets"},\n}\n\n@agent(model="apple-intelligence")\ndef classify_ticket_fn(text):\n    """Classify the support ticket {{input}} into one of: billing, bug, question. Reply with the category word only."""\n    return text\n\ndef enrich_body_fn(input):\n    def enrich(row):\n        row[\'lane\'] = \'priority\'\n        return row\n    \n    return enrich(dict(input))\n\ndef enrich_fn(input):\n    # node: Enrich ->\n    enrich = enrich_body_fn(input)\n    return enrich\n\n@store\ndef knowledge_fn(input):\n    # node: Knowledge ->\n    knowledge = vectorstore.search("kb-store-1", query=input.title, top_k=3)\n    return knowledge\n\n@flow\ndef full_cycle_smoke(input):\n    # node: Fetch Tickets -> [db:sqlite]\n    with sqlite3.connect(CONFIG["db"]["file"]) as conn:\n        conn.row_factory = sqlite3.Row\n        fetch_tickets = [dict(r) for r in conn.execute("""SELECT id, title, priority FROM tickets WHERE status = \'open\' ORDER BY priority DESC""").fetchall()]\n\n    # node: Each Ticket ->\n    for item in input["tickets"]:\n        # node: Classify Ticket ->\n        classify_ticket = classify_ticket_fn(item)\n\n    # node: Priority? t:right f:right\n    if input.priority >= 3:\n        # node: Fan Out ->\n        fan_out = gather(\n\n            # node: Enrich\n            enrich_fn(input),\n\n            # node: Knowledge\n            knowledge_fn(input),\n        )\n    else:\n        # node: Runbook ->\n        runbook = """# Slow lane\\nCheck the queue every hour; escalate nothing."""\n    # @modelled: switch\n\n    # node: Route c0:right c1:right d:right-down\n    if "bug":\n        # node: Tools ->\n        tools = mcp.tools("support-tools", filter=["create_issue", "search_docs"])\n    elif "question":\n        # node: Hold ->\n        hold = wait.seconds(300)\n    else:\n        # node: Read Notes ->^\n        read_notes = file.read("notes/today.md")\n\n    # node: Inbox ->\n    inbox = files.iterate("inbox")\n\n    # node: Save Exports ->\n    save_exports = save.files("exports", inbox)\n\n    # node: Ledger ->\n    ledger = [\n        ["Ticket","Priority"],\n        ["A-101",3],\n        ["A-102",5],\n    ]\n\n    # node: Tuning ->\n    tuning = {"retries": 3, "timeout": 30}\n\n    # node: Approved? ->\n    approved = ui.confirm()\n\n    # node: Next Step ->\n    next_step = ui.choice(["Escalate", "Archive"])\n\n    # node: Details ->\n    details = ui.form(["email", "notes"])\n\n    # node: Summary ->\n    ui.message("All tickets routed and logged.")  # a CLI print here — the canvas PAUSES for the user\n\n    # node: Attach File ->\n    attach_file = ui.file()\n\n    # node: Set Flag ->\n    flag = input.done\n\n    # node: Notify ->\n    notify = http.post("https://hooks.example/notify", method="POST", body="flag={{flag}}")\n\n    # node: END\n    return notify\n\n# Warnings (4) — not silently dropped:\n# - ui node "Approved?" is a CLI prompt in Python v1 — the canvas pauses the run, this asks in the terminal\n# - ui node "Next Step" is a CLI prompt in Python v1 — the canvas pauses the run, this asks in the terminal\n# - ui node "Details" is a CLI prompt in Python v1 — the canvas pauses the run, this asks in the terminal\n# - ui node "Attach File" is a CLI prompt in Python v1 — the canvas pauses the run, this asks in the terminal'


class AttrDict(dict):
    """dict with attribute access — the generated code uses both."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


class _NotifyHandler(BaseHTTPRequestHandler):
    received = ""

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        type(self).received = self.rfile.read(length).decode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(
            {"ok": True, "echo": type(self).received}).encode())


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
            {"name": "create_issue", "description": "Create an issue",
             "inputSchema": {"type": "object", "properties": {},
                             "required": []}},
            {"name": "search_docs", "description": "Search docs",
             "inputSchema": {"type": "object",
                             "properties": {"q": {"type": "string"}},
                             "required": ["q"]}},
        ]}
    else:
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": reply}), flush=True)
'''


class _Stdin(io.StringIO):
    def isatty(self):
        return False


@pytest.fixture()
def notify_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _NotifyHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d/notify" % httpd.server_address[1]
    httpd.shutdown()


def test_generated_full_cycle_runs_standalone(tmp_path, monkeypatch, notify_server):
    # Environment the canvas assumed, recreated locally:
    # - sqlite db named by CONFIG["db"]["file"], seeded with open tickets
    db = sqlite3.connect(str(tmp_path / "support_tickets"))
    db.execute("CREATE TABLE tickets (id INTEGER, title TEXT, priority INTEGER, status TEXT)")
    db.execute("INSERT INTO tickets VALUES (1, 'Checkout broken', 5, 'open')")
    db.execute("INSERT INTO tickets VALUES (2, 'Old', 1, 'closed')")
    db.commit()
    db.close()
    # - inbox folder for files.iterate, exports written beside it
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "a.txt").write_text("alpha")
    (inbox / "b.txt").write_text("beta")
    # - the named store + MCP server the generated calls reference
    vectorstore.register("kb-store-1", ["checkout refunds policy", "password reset steps"])
    server_script = tmp_path / "fake_mcp.py"
    server_script.write_text(_FAKE_MCP)
    circuitflow.mcp.register_server("support-tools", [sys.executable, str(server_script)])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", _Stdin())  # ui.* auto-decide headless

    source = GENERATED
    # Substitution 1: writer emits @store but does not import it.
    import re
    if "@store" in source and not re.search(r"\bstore\b", source.split("\n")[1]):
        source = source.replace(
            "from circuitflow import flow, agent,",
            "from circuitflow import flow, agent, store,", 1)
    # Substitution 2: agent body stub (drop the decorator, keep the body).
    source = source.replace('@agent(model="apple-intelligence")\n', "", 1)
    # Substitution 3: placeholder webhook URL -> local server.
    source = source.replace("https://hooks.example/notify", notify_server)

    namespace: dict = {}
    try:
        exec(source, namespace)
        flow_input = AttrDict({
            "tickets": [{"id": 1, "title": "Checkout broken"}],
            "priority": 5,
            "done": True,
            "title": "Checkout broken",
        })
        result = namespace["full_cycle_smoke"](flow_input)
    finally:
        circuitflow.mcp.close_all()

    # The flow returned the HTTP action's parsed response; the body the
    # writer emitted carries the canvas template literally (its warning
    # is a writer-side matter — the call itself ran).
    assert result["ok"] is True
    assert result["echo"].startswith("flag=")
    # files.iterate + save.files ran for real: inbox mirrored to exports.
    assert (tmp_path / "exports" / "a.txt").read_text() == "alpha"
    assert (tmp_path / "exports" / "b.txt").read_text() == "beta"
