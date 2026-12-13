"""The Google ADK bridge: CircuitFlow stations as ADK workflow nodes, an
ADK workflow as a factory lane body. Real google-adk when installed (the
`adk` extra); the routing helper is tested without it."""

from __future__ import annotations

import sys

import pytest

from circuitflow import factory
from circuitflow.adk import END_ROUTE, route_for_exit
from circuitflow.board import MemoryBoard


def fake(name, fn):
    fn.__name__ = name
    return fn


def test_route_for_exit_shares_the_loopback_semantics():
    assert route_for_exit("complete") != END_ROUTE
    assert route_for_exit("send_back", loopback_target="build") == "build"
    assert route_for_exit("send_back", loopback_target="build", within_bound=False) == END_ROUTE
    assert route_for_exit("send_back") == END_ROUTE
    assert route_for_exit("give_up", loopback_target="build") == END_ROUTE
    assert route_for_exit("error") == END_ROUTE


def test_missing_adk_names_the_extra(monkeypatch):
    from circuitflow.adk import build_lane_workflow
    from circuitflow.models.base import CircuitFlowError

    monkeypatch.setitem(sys.modules, "google.adk.workflow", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[adk\]"):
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


def test_build_lane_workflow_loops_back_through_routed_edges():
    pytest.importorskip("google.adk")
    from circuitflow.adk import build_lane_workflow, run_lane_workflow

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
    pytest.importorskip("google.adk")
    from circuitflow.adk import build_lane_workflow, run_lane_workflow

    order: list = []
    steps = _lane_fakes(order, [{"exit": "send_back", "findings": "always"}])
    workflow = build_lane_workflow(steps, loopbacks={"validate": ("build", 2)})
    final = run_lane_workflow(workflow, {"id": "T1"})
    assert order == ["build", "validate"] * 3
    assert final["exit"] == "send_back"
    assert final["attempts"]["validate->build"] == 3


def test_build_lane_workflow_give_up_stops_the_walk():
    pytest.importorskip("google.adk")
    from circuitflow.adk import build_lane_workflow, run_lane_workflow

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
    pytest.importorskip("google.adk")
    from circuitflow.adk import build_lane_workflow, run_lane_workflow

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


def test_handwritten_workflow_with_editable_node_functions():
    """The docs' hand-written form: the user's own @node functions using
    `station_event`, custom logic mixed in, routes declared as Edges."""
    pytest.importorskip("google.adk")
    from google.adk.workflow import START, Edge, Workflow, node

    from circuitflow.adk import END_ROUTE, end_node, run_lane_workflow, station_event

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

    @node(name="build")
    async def step_build(ctx):
        from circuitflow import stations

        return station_event(ctx, stations.build(ctx.state["work"]), "build")

    @node(name="risk")
    async def score_risk(ctx):  # the user's own node, mixed in freely
        ctx.state["work"] = {**ctx.state["work"], "risk": "high"}
        return {"exit": "complete"}

    @node(name="validate")
    async def step_validate(ctx):
        from circuitflow import stations

        result = stations.validate(ctx.state["work"])
        return station_event(ctx, result, "validate", loopback=("build", 3))

    end = end_node()
    workflow = Workflow(name="release", edges=[
        (START, step_build),
        (step_build, score_risk),
        Edge(from_node=score_risk, to_node=step_validate, route="__DEFAULT__"),
        Edge(from_node=step_build, to_node=end, route=END_ROUTE),
        Edge(from_node=step_validate, to_node=step_build, route="build"),
        Edge(from_node=step_validate, to_node=end, route=END_ROUTE),
    ])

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


def test_dynamic_driver_node_loops_with_run_node():
    """ADK's dynamic form: one driver node imperatively running step nodes
    — the longform lane body wearing ADK syntax."""
    pytest.importorskip("google.adk")
    from google.adk.workflow import START, Workflow, node

    from circuitflow.adk import run_lane_workflow, station_event

    order: list = []
    validate_calls = {"n": 0}

    def build(work):
        order.append("build")
        return {"exit": "complete", "summary": "built"}

    def validate(work):
        order.append("validate")
        validate_calls["n"] += 1
        if validate_calls["n"] == 1:
            return {"exit": "send_back", "findings": "again"}
        return {"exit": "complete", "passed": True}

    @node(name="build")
    async def step_build(ctx):
        return station_event(ctx, build(ctx.state["work"]), "build")

    @node(name="validate")
    async def step_validate(ctx):
        return station_event(ctx, validate(ctx.state["work"]), "validate",
                             loopback=("build", 3))

    @node(name="lane", rerun_on_resume=True)
    async def lane_driver(ctx):
        attempts = dict(ctx.state.get("attempts") or {})
        while True:
            await ctx.run_node(step_build)
            await ctx.run_node(step_validate)
            exit_name = ctx.state.get("exit", "complete")
            if exit_name == "send_back":
                edge = "validate->build"
                attempts[edge] = attempts.get(edge, 0) + 1
                ctx.state["attempts"] = attempts
                if attempts[edge] > 3:
                    break
                continue
            break
        return {"exit": ctx.state.get("exit", "complete")}

    workflow = Workflow(name="dyn", edges=[(START, lane_driver)])
    final = run_lane_workflow(workflow, {"id": "T1"})
    assert order == ["build", "validate", "build", "validate"]
    assert final["exit"] == "complete"
    assert final["attempts"]["validate->build"] == 1
