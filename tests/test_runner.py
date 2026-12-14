"""Phase-4 runner + agentctx + the standalone CLI (§20 outside modes)."""

from __future__ import annotations

import importlib.util
import json
import sys

import pytest

import circuitflow
from circuitflow.__main__ import main
from circuitflow.core.agentctx import attached_context
from circuitflow.core.runner import FlowCancelled, run
from circuitflow.knowledge import MemoryStore


def _module(tmp_path, source: str, name="target"):
    path = tmp_path / (name + ".py")
    path.write_text(source)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


FLOW_SOURCE = '''
from circuitflow import flow

def classify(v):
    return v * 2

def boom(v):
    raise ValueError("nope")

@flow
def triage(v):
    doubled = classify(v)
    return doubled + 1

@flow
def failing(v):
    return boom(v)
'''


def test_runner_emits_node_events(tmp_path):
    module = _module(tmp_path, FLOW_SOURCE)
    events = []
    result = run(module, "triage", (20,), on_event=events.append)
    assert result == 41
    by_node = [(e["nodeId"], e["status"]) for e in events]
    assert by_node[0] == ("triage", "running")
    assert ("classify", "running") in by_node
    assert ("classify", "done") in by_node
    assert by_node[-1] == ("triage", "done")
    classify_done = next(e for e in events if e["nodeId"] == "classify" and e["status"] == "done")
    assert classify_done["output"] == 40
    assert all("startedAt" in e for e in events)


def test_runner_error_event_and_propagation(tmp_path):
    module = _module(tmp_path, FLOW_SOURCE)
    events = []
    with pytest.raises(ValueError, match="nope"):
        run(module, "failing", (1,), on_event=events.append)
    errors = [e for e in events if e["status"] == "error"]
    assert errors and errors[0]["nodeId"] == "boom"
    assert errors[0]["output"].startswith("ValueError:")


def test_runner_should_stop_cancels(tmp_path):
    module = _module(tmp_path, '''
def spin(v):
    total = 0
    while True:
        total += 1
    return total

def main_flow(v):
    return spin(v)
''')
    calls = {"n": 0}

    def should_stop():
        calls["n"] += 1
        return calls["n"] > 50

    with pytest.raises(FlowCancelled):
        run(module, "main_flow", (1,), should_stop=should_stop)


def test_attached_context_prefetches_and_names_missing():
    store = MemoryStore("docs", ["the cat sat", "unrelated dogs"])
    text = attached_context({"knowledge": [store]}, {"question": "cat"})
    assert "cat sat" in text
    assert attached_context({}, {"question": "cat"}) == ""
    with pytest.raises(Exception, match="missing-store"):
        attached_context({"knowledge": ["missing-store"], "stores": {}}, {"question": "x"})


def test_cli_run_and_graph(tmp_path, capsys):
    target = tmp_path / "triage.py"
    target.write_text(FLOW_SOURCE)
    assert main(["run", str(target), "--input", "20"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines[-1]["status"] == "flow_done" and lines[-1]["result"] == "41"
    assert lines[-1]["runId"]  # CLI records by default (DESIGN §75 P0)
    assert any(e.get("nodeId") == "classify" and e.get("status") == "done" for e in lines)

    assert main(["graph", str(target)]) == 0
    inventory = json.loads(capsys.readouterr().out)
    assert inventory["flow"] == "triage"
    assert {"name": "triage", "kind": "flow"} in inventory["nodes"]
    assert {"name": "failing", "kind": "flow"} in inventory["nodes"]


def test_cli_run_flow_error_exit_code(tmp_path, capsys):
    target = tmp_path / "bad.py"
    target.write_text(FLOW_SOURCE + "\n\n@flow\ndef bad(v):\n    raise RuntimeError('kaput')\n")
    assert main(["run", str(target), "--entry", "bad"]) == 1
    last = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert last["status"] == "flow_error" and "kaput" in last["error"]


def test_cli_new_scaffolds_runnable_flow(tmp_path, capsys):
    import subprocess

    assert main(["new", "demo", "--dir", str(tmp_path)]) == 0
    created = tmp_path / "demo"
    assert (created / "flow.py").exists()
    assert "demo" in (created / "README.md").read_text()
    out = capsys.readouterr().out
    assert "created" in out

    # the scaffold runs standalone, zero config
    proc = subprocess.run(
        [sys.executable, str(created / "flow.py")],
        capture_output=True, text=True, timeout=60,
        env={"PYTHONPATH": str(__import__("pathlib").Path(circuitflow.__file__).parent.parent),
             "PATH": "/usr/bin:/bin"})
    assert proc.returncode == 0, proc.stderr
    assert "paged" in proc.stdout


def test_cli_new_refuses_overwrite_and_bad_names(tmp_path, capsys):
    assert main(["new", "demo", "--dir", str(tmp_path)]) == 0
    capsys.readouterr()
    assert main(["new", "demo", "--dir", str(tmp_path)]) == 1
    assert "already exists" in capsys.readouterr().out
    assert main(["new", "../escape", "--dir", str(tmp_path)]) == 1
    assert "invalid name" in capsys.readouterr().out


def test_cli_missing_file(tmp_path, capsys):
    assert main(["run", str(tmp_path / "nope.py")]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "flow_error" and "load:" in out["error"]
