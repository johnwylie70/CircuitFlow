"""Run records (DESIGN §75 P0): stores, runner sink, CLI runs/inspect."""

from __future__ import annotations

import importlib.util
import json
import sys

import pytest

from circuitflow.__main__ import main
from circuitflow.core.runner import run
from circuitflow.runstore import MemoryRunStore, SqliteRunStore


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

@flow
def triage(v):
    return classify(v) + 1

@flow
def failing(v):
    raise ValueError("nope")
'''


def test_memory_store_roundtrip():
    store = MemoryRunStore()
    run_id = store.start_run("triage", ({"ticket": 7},))
    store.record_event(run_id, {"nodeId": "triage", "status": "running",
                                "output": None, "startedAt": 1.0})
    store.finish_run(run_id, "done", result={"ok": True})
    record = store.get_run(run_id)
    assert record["entry"] == "triage" and record["status"] == "done"
    assert record["result"] == {"ok": True}
    assert record["args"] == [{"ticket": 7}]
    assert [e["status"] for e in record["events"]] == ["running"]
    assert store.list_runs()[0]["runId"] == run_id
    assert "events" not in store.list_runs()[0]
    assert store.get_run("missing") is None


def test_sqlite_store_persists_across_instances(tmp_path):
    db = str(tmp_path / "runs.db")
    store = SqliteRunStore(db)
    run_id = store.start_run("triage", (20,))
    store.record_event(run_id, {"nodeId": "classify", "status": "done",
                                "output": 40, "startedAt": 2.0})
    store.finish_run(run_id, "done", result=41)
    store.close()

    reopened = SqliteRunStore(db)
    record = reopened.get_run(run_id)
    assert record["status"] == "done" and record["result"] == 41
    assert record["events"][0]["nodeId"] == "classify"
    assert record["events"][0]["output"] == 40
    assert reopened.list_runs(limit=1)[0]["runId"] == run_id
    reopened.close()


def test_non_json_values_fall_back_to_repr():
    store = MemoryRunStore()
    run_id = store.start_run("triage", (object(),))
    store.finish_run(run_id, "done", result={1, 2})
    record = store.get_run(run_id)
    assert isinstance(record["args"][0], str)  # repr text, not a crash
    assert isinstance(record["result"], str)


def test_runner_records_events_and_finish(tmp_path):
    module = _module(tmp_path, FLOW_SOURCE)
    store = MemoryRunStore()
    result = run(module, "triage", (20,), run_store=store)
    record = store.list_runs()[0]
    assert record["status"] == "done" and record["result"] == 41
    full = store.get_run(record["runId"])
    statuses = [(e["nodeId"], e["status"]) for e in full["events"]]
    assert ("classify", "done") in statuses
    assert result == 41


def test_runner_records_error_without_masking_it(tmp_path):
    module = _module(tmp_path, FLOW_SOURCE)
    store = MemoryRunStore()
    with pytest.raises(ValueError, match="nope"):
        run(module, "failing", (1,), run_store=store)
    record = store.list_runs()[0]
    assert record["status"] == "error"
    assert record["error"].startswith("ValueError:")


def test_broken_store_never_breaks_the_flow(tmp_path):
    module = _module(tmp_path, FLOW_SOURCE)

    class BrokenStore(MemoryRunStore):
        def record_event(self, run_id, event):
            raise RuntimeError("disk full")

    result = run(module, "triage", (20,), run_store=BrokenStore())
    assert result == 41


def test_cli_run_records_and_inspect_reads_back(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "triage.py"
    target.write_text(FLOW_SOURCE)
    assert main(["run", str(target), "--input", "20"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines[-1]["status"] == "flow_done"
    run_id = lines[-1]["runId"]
    assert (tmp_path / ".circuitflow" / "runs.db").exists()

    assert main(["runs"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed[0]["runId"] == run_id and listed[0]["status"] == "done"

    assert main(["inspect", run_id]) == 0
    record = json.loads(capsys.readouterr().out)
    assert record["result"] == 41
    assert any(e["nodeId"] == "classify" and e["status"] == "done"
               for e in record["events"])

    assert main(["inspect", "no-such-run"]) == 1
    assert "no run" in json.loads(capsys.readouterr().out)["error"]


def test_cli_no_record_opts_out(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "triage.py"
    target.write_text(FLOW_SOURCE)
    assert main(["run", str(target), "--input", "20", "--no-record"]) == 0
    last = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert last["status"] == "flow_done" and "runId" not in last
    assert not (tmp_path / ".circuitflow").exists()
