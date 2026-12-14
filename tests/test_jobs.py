"""Job queue + worker: enqueue, claim once, run, stamp."""

from __future__ import annotations

import types

from circuitflow.jobs import SqliteJobQueue, process_one


def _loader(module):
    return lambda path: module


def test_enqueue_claim_complete():
    queue = SqliteJobQueue(":memory:")
    job_id = queue.enqueue("triage.py", "triage", {"ticket_id": 7})
    job = queue.claim()
    assert job["jobId"] == job_id
    assert job["input"] == {"ticket_id": 7}
    assert job["status"] == "running"
    assert queue.claim() is None  # claimed jobs are not handed out twice
    queue.complete(job_id, {"ok": True})
    assert queue.get(job_id)["status"] == "done"
    assert queue.get(job_id)["result"] == {"ok": True}
    queue.close()


def test_process_one_runs_and_stamps():
    module = types.ModuleType("job_flow")
    module.__file__ = __file__

    def triage(input: dict) -> dict:
        return {"ticket": input["ticket_id"]}

    module.triage = triage
    queue = SqliteJobQueue(":memory:")
    queue.enqueue("triage.py", "triage", {"ticket_id": 7})
    done = process_one(queue, _loader(module))
    assert done["status"] == "done"
    assert done["result"] == {"ticket": 7}
    assert process_one(queue, _loader(module)) is None
    queue.close()


def test_process_one_failure_stamps_failed_and_continues():
    module = types.ModuleType("job_flow2")
    module.__file__ = __file__

    def broken(input: dict) -> dict:
        raise ValueError("boom")

    module.broken = broken
    queue = SqliteJobQueue(":memory:")
    queue.enqueue("x.py", "broken", {})
    done = process_one(queue, _loader(module))
    assert done["status"] == "failed"
    assert done["error"] == "ValueError: boom"
    queue.close()


def test_cli_enqueue_and_worker_once(tmp_path, monkeypatch, capsys):
    from circuitflow.__main__ import main

    flow_file = tmp_path / "flow.py"
    flow_file.write_text(
        "from circuitflow import flow\n\n\n"
        "@flow\ndef triage(input):\n"
        "    return {'ticket': input.get('ticket_id')}\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    queue_db = str(tmp_path / "jobs.db")
    assert main(["enqueue", str(flow_file), "--input", '{"ticket_id": 7}',
                 "--queue-db", queue_db]) == 0
    assert '"jobId"' in capsys.readouterr().out

    assert main(["worker", "--once", "--queue-db", queue_db,
                 "--no-record"]) == 0
    out = capsys.readouterr().out
    assert '"status": "done"' in out

    queue = SqliteJobQueue(queue_db)
    jobs = queue.list_jobs()
    assert jobs[0]["status"] == "done"
    assert jobs[0]["result"] == {"ticket": 7}
    queue.close()
