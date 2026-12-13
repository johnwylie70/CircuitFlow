"""The Microsoft Agent Framework bridge: CircuitFlow stations as MAF
executors, a MAF workflow as a factory lane body. Real agent-framework
when installed (the `maf` extra); the pure routing helpers are tested
without it."""

from __future__ import annotations

import sys

import pytest

from circuitflow import factory
from circuitflow.board import MemoryBoard
from circuitflow.maf import station_should_send


def fake(name, fn):
    fn.__name__ = name
    return fn


def test_station_should_send_shares_the_loopback_semantics():
    msg = lambda exit_, attempts=None: {"exit": exit_, "attempts": attempts or {}}
    assert station_should_send(msg("complete")) is True
    assert station_should_send(msg("complete"), terminal=True) is False
    assert station_should_send(msg("give_up"), loopback=("build", 3)) is False
    assert station_should_send(msg("error")) is False
    assert station_should_send(msg("send_back")) is False
    within = msg("send_back", {"validate->build": 2})
    assert station_should_send(within, loopback=("build", 3)) is True
    over = msg("send_back", {"validate->build": 4})
    assert station_should_send(over, loopback=("build", 3)) is False


def test_missing_framework_names_the_extra(monkeypatch):
    from circuitflow.maf import build_lane_workflow
    from circuitflow.models.base import CircuitFlowError

    monkeypatch.setitem(sys.modules, "agent_framework", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[maf\]"):
        build_lane_workflow(["build"])


def _lane_fakes(order, validate_results):
    calls = {"validate": 0}

    def build(work):
        order.append("build")
        return {"exit": "complete", "summary": "built"}

    def validate(work):
        order.append("validate")
        idx = min(calls["validate"], len(validate_results) - 1)
        calls["validate"] += 1
        return validate_results[idx]

    return [fake("build", build), fake("validate", validate)]


def test_build_lane_workflow_loops_back_through_the_switch():
    pytest.importorskip("agent_framework")
    from circuitflow.maf import build_lane_workflow, run_lane_workflow

    order: list = []
    steps = _lane_fakes(order, [{"exit": "send_back", "findings": "again"},
                                {"exit": "complete", "passed": True}])
    workflow = build_lane_workflow(steps, loopbacks={"validate": ("build", 3)})
    final = run_lane_workflow(workflow, {"id": "T1"})
    assert order == ["build", "validate", "build", "validate"]
    assert final["exit"] == "complete"
    assert final["passed"] is True
    assert final["attempts"]["validate->build"] == 1
    assert final["artifacts"]["validate"]["status"] == "complete"


def test_build_lane_workflow_exhaustion_ends_with_send_back_exit():
    pytest.importorskip("agent_framework")
    from circuitflow.maf import build_lane_workflow, run_lane_workflow

    order: list = []
    steps = _lane_fakes(order, [{"exit": "send_back", "findings": "always"}])
    workflow = build_lane_workflow(steps, loopbacks={"validate": ("build", 2)})
    final = run_lane_workflow(workflow, {"id": "T1"})
    assert order == ["build", "validate"] * 3
    assert final["exit"] == "send_back"
    assert final["attempts"]["validate->build"] == 3


def test_build_lane_workflow_give_up_stops_the_walk():
    pytest.importorskip("agent_framework")
    from circuitflow.maf import build_lane_workflow, run_lane_workflow

    order: list = []
    steps = _lane_fakes(order, [{"exit": "complete"}])

    def build(work):
        order.append("build")
        return {"exit": "give_up", "reason": "blocked"}

    steps[0] = fake("build", build)
    workflow = build_lane_workflow(steps, loopbacks={"validate": ("build", 3)})
    final = run_lane_workflow(workflow, {"id": "T1"})
    assert order == ["build"]
    assert final["exit"] == "give_up"


def test_lane_workflow_as_factory_body_uses_the_stations_proxy():
    pytest.importorskip("agent_framework")
    from circuitflow.maf import build_lane_workflow, run_lane_workflow

    board = MemoryBoard([{"id": "T1", "title": "Ticket", "status": "Ready",
                          "labels": ["factory-ready"]}])
    order: list = []
    steps = _lane_fakes(order, [{"exit": "send_back", "findings": "again"},
                                {"exit": "complete", "passed": True}])
    workflow = build_lane_workflow(["build", "validate"],
                                   loopbacks={"validate": ("build", 3)})

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets},
             stations=steps)
    def release(ticket):
        return run_lane_workflow(workflow, ticket)

    report = release.once()
    assert order == ["build", "validate", "build", "validate"]
    assert report["tickets"] == {"T1": "done"}


def test_handwritten_executors_with_station_message():
    """The docs' hand-written form: the user's own Executor subclasses,
    station_message for merge/attempts, station_should_send for the
    send/yield decision, switch-case wiring in the builder."""
    pytest.importorskip("agent_framework")
    from agent_framework import Case, Default, Executor, WorkflowBuilder, WorkflowContext, handler

    from circuitflow.maf import LaneMessage, run_lane_workflow, station_message, station_should_send

    globals()["LaneMessage"] = LaneMessage  # MAF resolves handler hints in module globals
    globals()["WorkflowContext"] = WorkflowContext

    board = MemoryBoard([{"id": "T1", "title": "Ticket", "status": "Ready",
                          "labels": ["factory-ready"]}])
    order: list = []
    validate_calls = {"n": 0}

    def build(work):
        order.append("build")
        return {"exit": "complete", "summary": "built"}

    def validate(work):
        order.append("validate")
        assert work.get("risk") == "high"
        validate_calls["n"] += 1
        if validate_calls["n"] == 1:
            return {"exit": "send_back", "findings": "again"}
        return {"exit": "complete", "passed": True}

    class BuildExecutor(Executor):
        @handler
        async def build(self, msg: LaneMessage, ctx: WorkflowContext[LaneMessage, LaneMessage]) -> None:
            from circuitflow import stations

            out = station_message(msg, stations.build(msg.work), "build")
            if station_should_send(out):
                await ctx.send_message(out)
            else:
                await ctx.yield_output(out)

    class RiskExecutor(Executor):
        @handler
        async def score_risk(self, msg: LaneMessage, ctx: WorkflowContext[LaneMessage, LaneMessage]) -> None:
            msg.work = {**msg.work, "risk": "high"}
            await ctx.send_message(msg)

    class ValidateExecutor(Executor):
        @handler
        async def validate(self, msg: LaneMessage, ctx: WorkflowContext[LaneMessage, LaneMessage]) -> None:
            from circuitflow import stations

            out = station_message(msg, stations.validate(msg.work), "validate",
                                  loopback=("build", 3))
            if station_should_send(out, loopback=("build", 3), terminal=True):
                await ctx.send_message(out)
            else:
                await ctx.yield_output(out)

    build_ex = BuildExecutor(id="build")
    risk_ex = RiskExecutor(id="risk")
    validate_ex = ValidateExecutor(id="validate")
    workflow = (WorkflowBuilder(start_executor=build_ex)
                .add_edge(build_ex, risk_ex)
                .add_edge(risk_ex, validate_ex)
                .add_edge(validate_ex, build_ex,
                          condition=lambda m: m.exit == "send_back"
                          and m.attempts.get("validate->build", 0) <= 3)
                .build())

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets},
             stations=[fake("build", build), fake("validate", validate)])
    def release(ticket):
        return run_lane_workflow(workflow, ticket)

    report = release.once()
    assert report["tickets"] == {"T1": "done"}
    assert order == ["build", "validate", "build", "validate"]
    assert validate_calls["n"] == 2


def test_concurrent_lane_threads_clone_the_workflow():
    """A MAF Workflow instance serves one run at a time and factory lanes
    are parallel threads: run_lane_workflow clones per ticket (the serve
    matrix caught T2 triaging on 'concurrent runs are not allowed')."""
    pytest.importorskip("agent_framework")
    import threading

    from circuitflow.maf import build_lane_workflow, run_lane_workflow

    order: list = []
    steps = _lane_fakes(order, [{"exit": "complete", "passed": True}])
    workflow = build_lane_workflow(steps, loopbacks={"validate": ("build", 3)})
    results: dict = {}

    def run(tid):
        try:
            results[tid] = run_lane_workflow(workflow, {"id": tid})["exit"]
        except BaseException as exc:  # noqa: BLE001 - asserted below
            results[tid] = "ERR %s" % exc

    threads = [threading.Thread(target=run, args=("T%d" % i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == {f"T{i}": "complete" for i in range(4)}


def test_streamed_run_reports_executor_events():
    pytest.importorskip("agent_framework")
    from circuitflow.maf import build_lane_workflow, run_lane_workflow

    order: list = []
    steps = _lane_fakes(order, [{"exit": "complete", "passed": True}])
    workflow = build_lane_workflow(steps, loopbacks={"validate": ("build", 3)})
    seen: list = []
    final = run_lane_workflow(workflow, {"id": "T1"}, on_event=seen.append)
    assert final["exit"] == "complete"
    assert final["passed"] is True
    nodes = [e["node"] for e in seen if e.get("type") == "executor_completed"]
    assert nodes == ["build", "validate"]
