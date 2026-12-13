"""The LangGraph bridge: CircuitFlow stations as nodes, a compiled lane
graph as a factory longform body. Real langgraph when installed (the
`langgraph` extra); the node/router adapters are tested without it."""

from __future__ import annotations

import sys

import pytest

from circuitflow import factory
from circuitflow.board import MemoryBoard
from circuitflow.langgraph import route_loopback, station_node
from circuitflow.models.base import Reply, ToolCall
from support import ScriptedModel


def fake(name, fn):
    fn.__name__ = name
    return fn


# -- the node adapter (no langgraph needed) -----------------------------------

def test_station_node_merges_envelope_and_counts_the_loopback():
    def validate(work):
        return {"exit": "send_back", "findings": "nope", "summary": "bad"}

    node = station_node(validate, loopback=("build", 3))
    updates = node({"work": {"id": "T1", "trail": []}, "attempts": {}})
    assert updates["exit"] == "send_back"
    assert updates["findings"] == "nope"
    assert updates["attempts"] == {"validate->build": 1}
    work = updates["work"]
    assert work["findings"] == "nope"
    assert work["artifacts"]["validate"]["status"] == "send_back"
    assert work["trail"][0]["station"] == "validate"


def test_station_node_plain_callable_result_wraps_as_complete():
    node = station_node(fake("score", lambda work: 42))
    updates = node({"work": {"id": "T1"}})
    assert updates["exit"] == "complete"
    assert updates["work"]["result"] == 42


def test_station_node_runs_a_real_station_on_a_scripted_model(tmp_path):
    """A role station (a harness session — a CLI-backed model when the
    scripted one is swapped for a CliModel) as a LangGraph node."""
    scripted = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="complete",
                                            arguments={"summary": "built"})]))
    node = station_node("build", project=str(tmp_path), model=scripted)
    updates = node({"work": {"id": "T1", "title": "Do it"}})
    assert updates["exit"] == "complete"
    assert updates["work"]["artifacts"]["build"]["status"] == "complete"


def test_route_loopback_within_and_over_the_bound():
    from langgraph.graph import END

    route = route_loopback("validate", "build", retries=3, next_node="review")
    base = {"exit": "send_back", "attempts": {"validate->build": 3}}
    assert route(base) == "build"
    # Exhausted: END (the plant triages), not fall-through to the next station.
    over = {"exit": "send_back", "attempts": {"validate->build": 4}}
    assert route(over) == END
    assert route({"exit": "complete", "attempts": {}}) == "review"


def test_route_loopback_stops_on_give_up_and_exhaustion():
    from langgraph.graph import END

    route = route_loopback("validate", "build", retries=2, next_node="review")
    assert route({"exit": "give_up", "attempts": {}}) == END
    assert route({"exit": "error", "attempts": {}}) == END
    assert route({"exit": "send_back", "attempts": {"validate->build": 3}}) == END
    assert route({"exit": "send_back", "attempts": {"validate->build": 2}}) == "build"
    assert route({"exit": "complete", "attempts": {}}) == "review"


def test_missing_langgraph_names_the_extra(monkeypatch):
    from circuitflow.langgraph import build_lane_graph
    from circuitflow.models.base import CircuitFlowError

    monkeypatch.setitem(sys.modules, "langgraph.graph", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[langgraph\]"):
        build_lane_graph(["build"])


# -- a compiled lane graph (real langgraph) -----------------------------------

def test_build_lane_graph_loops_back_through_conditional_edges():
    pytest.importorskip("langgraph")
    from circuitflow.langgraph import build_lane_graph, run_lane_graph

    calls = {"build": 0, "validate": 0}

    def build(work):
        calls["build"] += 1
        return {"exit": "complete", "summary": "built %d" % calls["build"]}

    def validate(work):
        calls["validate"] += 1
        if calls["validate"] == 1:
            return {"exit": "send_back", "findings": "fix it"}
        return {"exit": "complete", "passed": True}

    graph = build_lane_graph([fake("build", build), fake("validate", validate)],
                             loopbacks={"validate": ("build", 3)})
    final = run_lane_graph(graph, {"id": "T1"})
    assert calls == {"build": 2, "validate": 2}
    assert final["artifacts"]["validate"]["status"] == "complete"
    assert final["attempts"]["validate->build"] == 1


def test_build_lane_graph_give_up_stops_the_walk_and_preserves_exit():
    pytest.importorskip("langgraph")
    from circuitflow.langgraph import build_lane_graph, run_lane_graph

    calls = []

    def build(work):
        calls.append("build")
        return {"exit": "give_up", "reason": "blocked"}

    def validate(work):
        calls.append("validate")
        return {"exit": "complete"}

    graph = build_lane_graph([fake("build", build), fake("validate", validate)],
                             loopbacks={"validate": ("build", 3)})
    final = run_lane_graph(graph, {"id": "T1"})
    assert calls == ["build"]  # give_up never reaches Validate
    assert final["exit"] == "give_up"


def test_handwritten_graph_mixes_custom_nodes_with_station_nodes():
    """The docs' hand-written form: a LangGraph user's own StateGraph, their
    own node function mixed in, our stations as nodes, run as a lane body."""
    pytest.importorskip("langgraph")
    from typing import TypedDict

    from langgraph.graph import END, START, StateGraph

    from circuitflow.langgraph import route_loopback, station_node

    class ReleaseState(TypedDict, total=False):
        work: dict
        exit: str
        findings: str
        attempts: dict

    seen = {}

    def score_risk(state):
        seen["risk_at"] = state["work"].get("id")
        return {"work": {**state["work"], "risk": "high"}}

    board = MemoryBoard([{"id": "T1", "title": "Ticket", "status": "Ready",
                          "labels": ["factory-ready"]}])
    order = []
    validate_calls = {"n": 0}

    def build(work):
        order.append("build")
        return {"exit": "complete", "summary": "built"}

    def validate(work):
        order.append("validate")
        assert work.get("risk") == "high"  # the custom node's write reached the station
        validate_calls["n"] += 1
        if validate_calls["n"] == 1:
            return {"exit": "send_back", "findings": "again"}
        return {"exit": "complete", "passed": True}

    builder = StateGraph(ReleaseState)
    builder.add_node("build", station_node("build"))
    builder.add_node("risk", score_risk)
    builder.add_node("validate", station_node("validate", loopback=("build", 3)))
    builder.add_edge(START, "build")
    builder.add_edge("build", "risk")
    builder.add_edge("risk", "validate")
    builder.add_conditional_edges(
        "validate",
        route_loopback("validate", "build", retries=3, next_node=END),
        ["build", END])
    lane_graph = builder.compile()

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets},
             stations=[fake("build", build), fake("validate", validate)])
    def release(ticket, stations):
        final = lane_graph.invoke({"work": ticket, "exit": "", "findings": "", "attempts": {}})
        return {**final["work"], "exit": final["exit"] or "complete"}

    report = release.once()
    assert order == ["build", "validate", "build", "validate"]  # send_back routes back to build (risk re-runs too)
    assert seen["risk_at"] == "T1"
    assert report["tickets"] == {"T1": "done"}


def test_lane_graph_as_factory_longform_body():
    """The same graph is a lane body: inside @factory the node adapters
    call through the plant's station proxy (fake stations here, roles in
    real life), so the plant semantics come with it."""
    pytest.importorskip("langgraph")
    from circuitflow.langgraph import build_lane_graph, run_lane_graph

    board = MemoryBoard([{"id": "T1", "title": "Ticket", "status": "Ready",
                          "labels": ["factory-ready"]}])
    order = []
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

    lane_graph = build_lane_graph(["build", "validate"],
                                  loopbacks={"validate": ("build", 3)})

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets},
             stations=[fake("build", build), fake("validate", validate)])
    def release(ticket, stations):
        return run_lane_graph(lane_graph, ticket)

    report = release.once()
    assert order == ["build", "validate", "build", "validate"]
    assert report["tickets"] == {"T1": "done"}
