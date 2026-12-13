"""The CrewAI bridge: CircuitFlow stations as CrewAI Flow router methods,
a CrewAI flow as a factory lane body. Real crewai when installed (the
`crewai` extra, Python >=3.10,<3.14); the routing helper is tested
without it."""

from __future__ import annotations

import sys

import pytest

from circuitflow import factory
from circuitflow.board import MemoryBoard
from circuitflow.crewai import END_LABEL, route_for_exit


def fake(name, fn):
    fn.__name__ = name
    return fn


def test_route_for_exit_shares_the_loopback_semantics():
    assert route_for_exit("complete", next_name="validate") == "to_validate"
    assert route_for_exit("complete") == END_LABEL
    assert route_for_exit("send_back", loopback_target="build") == "to_build"
    assert route_for_exit("send_back", loopback_target="build", within_bound=False) == END_LABEL
    assert route_for_exit("send_back") == END_LABEL
    assert route_for_exit("give_up", loopback_target="build") == END_LABEL
    assert route_for_exit("error") == END_LABEL


def test_missing_crewai_names_the_extra(monkeypatch):
    from circuitflow.crewai import build_lane_workflow
    from circuitflow.models.base import CircuitFlowError

    monkeypatch.setitem(sys.modules, "crewai.flow.flow", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[crewai\]"):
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


def test_build_lane_workflow_loops_back_by_label():
    pytest.importorskip("crewai")
    from circuitflow.crewai import build_lane_workflow, run_lane_workflow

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
    pytest.importorskip("crewai")
    from circuitflow.crewai import build_lane_workflow, run_lane_workflow

    order: list = []
    steps = _lane_fakes(order, [{"exit": "send_back", "findings": "always"}])
    workflow = build_lane_workflow(steps, loopbacks={"validate": ("build", 2)})
    final = run_lane_workflow(workflow, {"id": "T1"})
    assert order == ["build", "validate"] * 3
    assert final["exit"] == "send_back"
    assert final["attempts"]["validate->build"] == 3


def test_build_lane_workflow_give_up_stops_the_walk():
    pytest.importorskip("crewai")
    from circuitflow.crewai import build_lane_workflow, run_lane_workflow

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
    pytest.importorskip("crewai")
    from circuitflow.crewai import build_lane_workflow, run_lane_workflow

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


def test_handwritten_flow_with_editable_methods():
    """The docs' hand-written form: the user's own @router methods using
    `apply_station_result`, custom logic mixed in, labels returned."""
    pytest.importorskip("crewai")
    from crewai.flow.flow import Flow, router, start

    from circuitflow import stations
    from circuitflow.crewai import LaneState, apply_station_result, run_lane_workflow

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

    class ReleaseFlow(Flow[LaneState]):
        @start()
        @router("to_build")
        def build(self):
            return apply_station_result(self.state, stations.build(self.state.work),
                                        "build", next_name="risk")

        @router("to_risk")
        def risk(self):  # the user's own method, mixed in freely
            self.state.work = {**self.state.work, "risk": "high"}
            return "to_validate"

        @router("to_validate")
        def validate(self):
            result = stations.validate(self.state.work)
            return apply_station_result(self.state, result, "validate",
                                        loopback=("build", 3))

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets},
             stations=[fake("build", build), fake("validate", validate)])
    def release(ticket):
        return run_lane_workflow(ReleaseFlow(), ticket)

    report = release.once()
    assert report["tickets"] == {"T1": "done"}
    assert order == ["build", "validate", "build", "validate"]
    assert validate_calls["n"] == 2
