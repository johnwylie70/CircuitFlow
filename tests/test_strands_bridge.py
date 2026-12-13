"""The Strands bridge: CircuitFlow stations as Strands workflow steps, a
Strands workflow as a factory lane body. Real strands-framework when installed
(the `strands` extra, Python >=3.11,<3.14); the routing helper is tested
without it."""

from __future__ import annotations

import sys

import pytest

from circuitflow import factory
from circuitflow.strands import END, route_for_exit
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


def test_missing_strands_names_the_extra(monkeypatch):
    from circuitflow.strands import build_lane_workflow
    from circuitflow.models.base import CircuitFlowError

    monkeypatch.setitem(sys.modules, "strands.multiagent.graph", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[strands\]"):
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
    pytest.importorskip("strands")
    from circuitflow.strands import build_lane_workflow, run_lane_workflow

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
    pytest.importorskip("strands")
    from circuitflow.strands import build_lane_workflow, run_lane_workflow

    order: list = []
    steps = _lane_fakes(order, [{"exit": "send_back", "findings": "always"}])
    workflow = build_lane_workflow(steps, loopbacks={"validate": ("build", 2)})
    final = run_lane_workflow(workflow, {"id": "T1"})
    assert order == ["build", "validate"] * 3
    assert final["exit"] == "send_back"
    assert final["attempts"]["validate->build"] == 3


def test_build_lane_workflow_give_up_stops_the_walk():
    pytest.importorskip("strands")
    from circuitflow.strands import build_lane_workflow, run_lane_workflow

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
    pytest.importorskip("strands")
    from circuitflow.strands import build_lane_workflow, run_lane_workflow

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


def test_handwritten_graph_with_editable_executors():
    """The docs' hand-written form: the user's own StationExecutor
    subclasses with a StationExecutor node mixed in, edges conditioned."""
    pytest.importorskip("strands")
    from strands.multiagent.graph import GraphBuilder

    from circuitflow import stations
    from circuitflow.strands import StationExecutor, run_lane_workflow, station_looped_back, station_proceeds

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

    class RiskNode(StationExecutor):
        def __init__(self):
            super().__init__("risk")

        def run_station(self, work):
            return {"exit": "complete", "risk": "high"}

    class ValidateNode(StationExecutor):
        def __init__(self):
            super().__init__("validate", loopback=("build", 3))

        def run_station(self, work):
            return stations.validate(work)

    builder = GraphBuilder()
    builder.add_node(StationExecutor("build"), node_id="build")
    builder.add_node(RiskNode(), node_id="risk")
    builder.add_node(ValidateNode(), node_id="validate")
    builder.set_entry_point("build")
    builder.set_max_node_executions(100)
    builder.add_edge("build", "risk", condition=station_proceeds("build"))
    builder.add_edge("risk", "validate", condition=station_proceeds("risk"))
    builder.add_edge("validate", "build", condition=station_looped_back("validate", "build", 3))
    # validate is the terminal node: a complete exit traverses no edge
    graph = builder.build()

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets},
             stations=[fake("build", build), fake("validate", validate)])
    def release(ticket):
        return run_lane_workflow(graph, ticket)

    report = release.once()
    assert report["tickets"] == {"T1": "done"}
    assert order == ["build", "validate", "build", "validate"]
    assert validate_calls["n"] == 2
