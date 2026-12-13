"""The LlamaIndex bridge: CircuitFlow stations as LlamaIndex workflow steps, a
LlamaIndex workflow as a factory lane body. Real llama-framework when installed
(the `llama` extra, Python >=3.11,<3.14); the routing helper is tested
without it."""

from __future__ import annotations

import sys

import pytest

from circuitflow import factory
from circuitflow.llama import END, route_for_exit
from circuitflow.board import MemoryBoard


def fake(name, fn):
    fn.__name__ = name
    return fn


def test_route_for_exit_shares_the_loopback_semantics():
    assert route_for_exit("complete", next_name="validate") == "validate"
    assert route_for_exit("complete") == END
    assert route_for_exit("send_back", loopback_target="build") == "build"
    assert route_for_exit("send_back", loopback_target="build", within_bound=False) == END
    assert route_for_exit("send_back") == END
    assert route_for_exit("give_up", loopback_target="build") == END
    assert route_for_exit("error") == END


def test_missing_llama_names_the_extra(monkeypatch):
    from circuitflow.llama import build_lane_workflow
    from circuitflow.models.base import CircuitFlowError

    monkeypatch.setitem(sys.modules, "workflows", None)
    monkeypatch.setitem(sys.modules, "llama_index.core.workflow", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[llama\]"):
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


def test_build_lane_workflow_loops_back_by_step_name():
    pytest.importorskip("workflows")
    from circuitflow.llama import build_lane_workflow, run_lane_workflow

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
    pytest.importorskip("workflows")
    from circuitflow.llama import build_lane_workflow, run_lane_workflow

    order: list = []
    steps = _lane_fakes(order, [{"exit": "send_back", "findings": "always"}])
    workflow = build_lane_workflow(steps, loopbacks={"validate": ("build", 2)})
    final = run_lane_workflow(workflow, {"id": "T1"})
    assert order == ["build", "validate"] * 3
    assert final["exit"] == "send_back"
    assert final["attempts"]["validate->build"] == 3


def test_build_lane_workflow_give_up_stops_the_walk():
    pytest.importorskip("workflows")
    from circuitflow.llama import build_lane_workflow, run_lane_workflow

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
    pytest.importorskip("workflows")
    from circuitflow.llama import build_lane_workflow, run_lane_workflow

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


def test_handwritten_workflow_with_editable_step_functions():
    """The docs' hand-written form: the user's own @step methods using
    `apply_station_result`, custom logic mixed in, events returned."""
    pytest.importorskip("workflows")
    from workflows import Workflow, step
    from workflows.events import StartEvent, StopEvent

    from circuitflow import stations
    from circuitflow.llama import apply_station_result, lane_event_cls, run_lane_workflow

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

    BuildEvent = lane_event_cls("build")
    RiskEvent = lane_event_cls("risk")
    ValidateEvent = lane_event_cls("validate")
    EVENTS = {"build": BuildEvent, "risk": RiskEvent, "validate": ValidateEvent}

    class ReleaseWorkflow(Workflow):
        @step
        async def step_build(self, ev: StartEvent | BuildEvent) -> RiskEvent:
            result = stations.build(ev.get("work") or {})
            return apply_station_result(ev, result, "build", events=EVENTS,
                                        next_name="risk")

        @step
        async def step_risk(self, ev: RiskEvent) -> ValidateEvent:
            return ValidateEvent(work={**ev.work, "risk": "high"}, exit=ev.exit,
                                 findings=ev.findings, attempts=ev.attempts)

        @step
        async def step_validate(self, ev: ValidateEvent) -> BuildEvent | StopEvent:
            result = stations.validate(ev.work)
            return apply_station_result(ev, result, "validate", events=EVENTS,
                                        loopback=("build", 3))

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets},
             stations=[fake("build", build), fake("validate", validate)])
    def release(ticket):
        return run_lane_workflow(ReleaseWorkflow(), ticket)

    report = release.once()
    assert report["tickets"] == {"T1": "done"}
    assert order == ["build", "validate", "build", "validate"]
    assert validate_calls["n"] == 2
