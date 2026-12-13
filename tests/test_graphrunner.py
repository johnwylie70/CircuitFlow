"""The generic graph runner: any framework's graph as a factory lane body.

Fake graphs cover the shapes the dialects arrive in — sync `invoke`, async
`ainvoke`, zero-arg `run`, object state, custom `invoke=` callables, sync
and async streams — plus the two boundary crossings that matter: lane
context (stations proxy) surviving into the graph's event loop, and
`run_graph` called from a thread that already runs a loop. No framework
package is imported; the runner duck-types.
"""

from __future__ import annotations

import asyncio

import pytest

from circuitflow import arun_graph, async_station_node, factory, run_graph
from circuitflow.board import MemoryBoard
from circuitflow.factory import merge_station_result


def fake(name, fn):
    fn.__name__ = name
    return fn


class SyncGraph:
    """invoke(state) -> state, the LangGraph-compiled shape."""

    def invoke(self, state):
        work = {**state["work"], "summary": "built"}
        return {"work": work, "exit": "complete", "findings": "", "attempts": {"build->validate": 1}}


class AsyncGraph:
    """ainvoke only — the async-first shape (ADK/MAF/OpenAI runners)."""

    async def ainvoke(self, state):
        work = await self._step(state)
        return {"work": work, "exit": "send_back", "findings": "again", "attempts": {"validate->build": 2}}

    async def _step(self, state):
        await asyncio.sleep(0)
        return {**state["work"], "ran_async": True}


class RunGraph:
    def run(self):
        return {"work": {"id": "T1", "summary": "ran"}, "exit": "complete"}


class StreamingAsyncGraph:
    async def astream(self, state):
        yield {"build": {"work": {**state["work"], "summary": "built"}, "exit": "complete"}}
        yield {"validate": {"work": {**state["work"], "summary": "built", "passed": True},
                            "exit": "complete", "attempts": {}}}


class StreamingSyncGraph:
    def stream(self, state):
        yield {**state, "exit": "complete"}


def test_sync_invoke_graph_restores_exit_and_attempts():
    final = run_graph(SyncGraph(), {"id": "T1", "title": "Ticket"})
    assert final["exit"] == "complete"
    assert final["summary"] == "built"
    assert final["attempts"] == {"build->validate": 1}


def test_async_ainvoke_graph_runs_on_a_lane_thread():
    final = run_graph(AsyncGraph(), {"id": "T1"})
    assert final["ran_async"] is True
    assert final["exit"] == "send_back"
    assert final["findings"] == "again"
    assert final["attempts"] == {"validate->build": 2}


def test_zero_arg_run_graph_gets_no_state_argument():
    final = run_graph(RunGraph(), {"id": "T1"})
    assert final["exit"] == "complete"
    assert final["summary"] == "ran"


def test_object_state_with_custom_mappers():
    class State:
        def __init__(self, ticket):
            self.ticket = ticket
            self.verdict = ""

    def to_state(ticket):
        return State(ticket)

    def from_state(state):
        return {**state.ticket, "exit": state.verdict or "complete", "checked": True}

    class ObjGraph:
        def invoke(self, state):
            state.verdict = "complete"
            return state

    final = run_graph(ObjGraph(), {"id": "T1"}, to_state=to_state, from_state=from_state)
    assert final["exit"] == "complete"
    assert final["checked"] is True


def test_object_state_default_envelope_attribute_extraction():
    class State:
        def __init__(self, work):
            self.work = work
            self.exit = "give_up"
            self.attempts = {}

    class ObjGraph:
        def invoke(self, state):
            return state

    final = run_graph(ObjGraph(), {"id": "T1"},
                      to_state=lambda ticket: State(ticket))
    assert final["exit"] == "give_up"


def test_custom_invoke_callable_for_foreign_signatures():
    """The ADK-shaped escape hatch: the runner's entry point is not
    state-in/state-out, so the caller supplies the call."""
    def call(state):
        return {"work": {**state["work"], "via": "custom"}, "exit": "complete"}

    final = run_graph(object(), {"id": "T1"}, invoke=call)
    assert final["via"] == "custom"
    assert final["exit"] == "complete"


def test_arun_graph_awaits_in_the_callers_loop():
    async def main():
        return await arun_graph(AsyncGraph(), {"id": "T1"})

    final = asyncio.run(main())
    assert final["ran_async"] is True
    assert final["exit"] == "send_back"


def test_run_graph_from_a_thread_with_a_running_loop():
    """Lane bodies are sync, but a caller may already run a loop (an async
    lane body, a notebook): the runner hops threads instead of dying on
    `asyncio.run()` inside a running loop."""
    async def main():
        return run_graph(AsyncGraph(), {"id": "T1"})

    final = asyncio.run(main())
    assert final["ran_async"] is True


def test_streaming_graph_reports_events_and_uses_the_last_state():
    seen = []
    final = run_graph(StreamingAsyncGraph(), {"id": "T1"}, stream=True,
                      on_event=lambda e: seen.append(e))
    assert [e["node"] for e in seen] == ["build", "validate"]
    assert final["passed"] is True
    assert final["exit"] == "complete"
    graph_entries = [t for t in final["trail"] if t.get("event") == "graph"]
    assert [t["node"] for t in graph_entries] == ["build", "validate"]


def test_sync_stream_graph():
    seen = []
    final = run_graph(StreamingSyncGraph(), {"id": "T1"}, stream=True,
                      on_event=seen.append)
    assert final["exit"] == "complete"
    assert seen and seen[0]["keys"]


def test_async_station_node_threads_the_envelope():
    async def node_run():
        node = async_station_node(fake("build", lambda work: {"exit": "complete", "summary": "built"}))
        return await node({"work": {"id": "T1", "trail": []}})

    updates = asyncio.run(node_run())
    assert updates["exit"] == "complete"
    assert updates["work"]["artifacts"]["build"]["status"] == "complete"
    assert updates["work"]["trail"][0]["station"] == "build"


def test_missing_entry_point_names_the_fix():
    from circuitflow.models.base import CircuitFlowError

    with pytest.raises(CircuitFlowError, match="invoke="):
        run_graph(object(), {"id": "T1"})


def test_async_graph_as_lane_body_sees_the_stations_proxy():
    """The boundary crossing that matters: inside @factory the lane binding
    (a ContextVar) must survive asyncio.run into the graph's nodes, so
    `stations.*` calls route through the plant (worktrees, connection
    cycle) exactly as in a sync lane body."""
    board = MemoryBoard([{"id": "T1", "title": "Ticket", "status": "Ready",
                          "labels": ["factory-ready"]}])
    order = []

    def build(work):
        order.append("build")
        return {"exit": "complete", "summary": "built"}

    validate_calls = {"n": 0}

    def validate(work):
        order.append("validate")
        validate_calls["n"] += 1
        if validate_calls["n"] == 1:
            return {"exit": "send_back", "findings": "again"}
        return {"exit": "complete", "passed": True}

    class LaneGraph:
        async def ainvoke(self, state):
            from circuitflow import stations

            work = state["work"]
            attempt = 0
            while True:
                for key in ("build", "validate"):
                    result = stations[key](work)
                    if key == "validate" and result.get("exit") == "send_back" and attempt == 0:
                        break
                    work = merge_station_result(work, result, key)
                    if key == "validate":
                        return {"work": work, "exit": result.get("exit", "complete"),
                                "findings": result.get("findings", ""), "attempts": {}}
                attempt += 1

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets},
             stations=[fake("build", build), fake("validate", validate)])
    def release(ticket):
        return run_graph(LaneGraph(), ticket)

    report = release.once()
    assert order == ["build", "validate", "build", "validate"]
    assert report["tickets"] == {"T1": "done"}


def test_give_up_from_an_async_graph_triages_through_the_plant():
    board = MemoryBoard([{"id": "T1", "title": "Ticket", "status": "Ready",
                          "labels": ["factory-ready"]}])

    class GivingUp:
        async def ainvoke(self, state):
            return {"work": state["work"], "exit": "give_up", "findings": "", "attempts": {}}

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets})
    def release(ticket):
        return run_graph(GivingUp(), ticket)

    report = release.once()
    assert report["tickets"] == {"T1": "triage"}


def test_streaming_inside_a_lane_writes_board_trail_live():
    board = MemoryBoard([{"id": "T1", "title": "Ticket", "status": "Ready",
                          "labels": ["factory-ready"]}])

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets})
    def release(ticket):
        return run_graph(StreamingAsyncGraph(), ticket, stream=True)

    report = release.once()
    assert report["tickets"] == {"T1": "done"}
    ticket = board.get("T1")
    graph_entries = [t for t in (ticket.get("trail") or []) if isinstance(t, dict) and t.get("event") == "graph"]
    assert [t["node"] for t in graph_entries] == ["build", "validate"]
