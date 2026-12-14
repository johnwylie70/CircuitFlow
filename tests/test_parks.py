"""Parked human approvals: ui.* parks, answers replay, runs resume."""

from __future__ import annotations

import types

import pytest

from circuitflow.core.runner import run
from circuitflow.nodefns import ui
from circuitflow.parks import Parked, park_context
from circuitflow.runstore import MemoryRunStore, SqliteRunStore


def _module():
    module = types.ModuleType("park_flow")
    module.__file__ = __file__

    def triage(input: dict) -> dict:
        approved = ui.confirm("Approve?")
        level = ui.choice(["low", "high"], "Level")
        return {"approved": approved, "level": level}

    module.triage = triage
    return module


def test_ui_without_park_context_keeps_headless_behaviour(monkeypatch):
    monkeypatch.setenv("CIRCUITFLOW_HEADLESS", "1")
    assert ui.confirm("Approve?") is True
    assert ui.choice(["a", "b"]) == "a"


def test_ui_replays_answers_in_call_order():
    with park_context([False, "high"]):
        assert ui.confirm("Approve?") is False
        assert ui.choice(["low", "high"]) == "high"


def test_ui_parks_when_answers_spent():
    with pytest.raises(Parked) as caught:
        with park_context([]):
            ui.confirm("Approve?")
    assert caught.value.question["kind"] == "confirm"
    assert caught.value.question["prompt"] == "Approve?"


def test_run_parks_then_resumes_via_replay():
    store = MemoryRunStore()
    module = _module()
    with pytest.raises(Parked):
        run(module, "triage", ({},), run_store=store, park_at_ui=True)
    record = store.list_runs()[0]
    assert record["status"] == "parked"
    assert record["park"]["pending"]["kind"] == "confirm"
    assert record["park"]["answers"] == []

    run_id = record["runId"]
    # One answer: completes the confirm, parks again at the choice.
    with pytest.raises(Parked) as caught:
        run(module, "triage", ({},), run_store=store, run_id=run_id,
            park_answers=[True])
    assert caught.value.question["kind"] == "choice"
    record = store.get_run(run_id)
    assert record["park"]["answers"] == [True]

    result = run(module, "triage", ({},), run_store=store, run_id=run_id,
                 park_answers=[True, "high"])
    assert result == {"approved": True, "level": "high"}
    record = store.get_run(run_id)
    assert record["status"] == "done"
    assert record["park"] == {"pending": None, "answers": [True, "high"]}


def test_sqlite_store_persists_the_park(tmp_path):
    store = SqliteRunStore(str(tmp_path / "runs.db"))
    module = _module()
    try:
        with pytest.raises(Parked):
            run(module, "triage", ({},), run_store=store, park_at_ui=True)
        run_id = store.list_runs()[0]["runId"]
        result = run(module, "triage", ({},), run_store=store, run_id=run_id,
                     park_answers=[False, "low"])
        assert result == {"approved": False, "level": "low"}
        reopened = SqliteRunStore(str(tmp_path / "runs.db"))
        record = reopened.get_run(run_id)
        assert record["status"] == "done"
        assert record["park"]["answers"] == [False, "low"]
        reopened.close()
    finally:
        store.close()


def test_choice_replay_rejects_unknown_option():
    with pytest.raises(Exception, match="not one of"):
        with park_context(["middle"]):
            ui.choice(["low", "high"])


def test_cli_park_and_resume(tmp_path, monkeypatch, capsys):
    from circuitflow.__main__ import main

    flow_file = tmp_path / "flow.py"
    flow_file.write_text(
        "from circuitflow import flow, ui\n\n\n"
        "@flow\ndef triage(input):\n"
        "    approved = ui.confirm('Approve?')\n"
        "    return {'approved': approved}\n",
        encoding="utf-8",
    )
    db = str(tmp_path / "runs.db")
    monkeypatch.chdir(tmp_path)
    assert main(["run", str(flow_file), "--park", "--record-db", db]) == 0
    out = capsys.readouterr().out
    assert '"flow_parked"' in out
    run_id = [l for l in out.splitlines() if "flow_parked" in l][0]
    import json
    run_id = json.loads(run_id)["runId"]

    assert main(["resume", run_id, "--answer", "true", "--record-db", db,
                 "--file", str(flow_file)]) == 0
    out = capsys.readouterr().out
    assert '"flow_done"' in out
