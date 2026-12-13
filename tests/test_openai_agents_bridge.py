"""The OpenAI Agents SDK bridge: stations as agents' tools, sequenced by
code. Real openai-agents when installed (the `openai` extra); the agent
loop runs on a fake SDK model that calls the station tool then replies —
no API key, no network."""

from __future__ import annotations

import sys

import pytest

from circuitflow import factory
from circuitflow.board import MemoryBoard


def fake(name, fn):
    fn.__name__ = name
    return fn


_FAKE_MODEL_CLS = None


def FakeModel():
    """An SDK Model subclass instance: calls the agent's first tool once,
    then replies. Built lazily so collecting this file needs no SDK."""
    global _FAKE_MODEL_CLS
    if _FAKE_MODEL_CLS is None:
        from agents import Model, ModelResponse, ModelSettings, Usage
        from openai.types.responses import (
            ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText)

        class _FakeModel(Model):
            async def get_response(self, system_instructions, input, model_settings, tools,
                                   output_schema, handoffs, tracing, *,
                                   previous_response_id=None, conversation_id=None, prompt=None):
                items = input if isinstance(input, list) else []
                called = any(
                    (it.get("type") if isinstance(it, dict) else getattr(it, "type", "")) == "function_call_output"
                    for it in items)
                usage = Usage(requests=1, input_tokens=1, output_tokens=1, total_tokens=2)
                if not called and tools:
                    tool_name = getattr(tools[0], "name", None) or "run_station"
                    call = ResponseFunctionToolCall(
                        arguments="{}", call_id="call_1", name=tool_name, type="function_call", id=None)
                    return ModelResponse(output=[call], usage=usage, response_id="resp_1")
                msg = ResponseOutputMessage(
                    id="msg_1", role="assistant", status="completed", type="message",
                    content=[ResponseOutputText(annotations=[], text="{}", type="output_text")])
                return ModelResponse(output=[msg], usage=usage, response_id="resp_2")

            async def stream_response(self, *args, **kwargs):  # pragma: no cover - unused
                raise NotImplementedError

            def get_default_model_settings(self, *, agent_name=None):
                return ModelSettings()

        _FAKE_MODEL_CLS = _FakeModel
    return _FAKE_MODEL_CLS()


@pytest.fixture(autouse=True)
def _fake_model():
    pytest.importorskip("agents")
    import circuitflow.openai_agents as oa

    oa.set_default_model(FakeModel())
    yield
    oa.set_default_model(None)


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


def test_stash_result_records_and_returns_json():
    """The longform tool-body helper: result rides the context for the
    bridge runner and returns as the tool's JSON text."""
    import json

    from circuitflow.openai_agents import stash_result

    class Ctx:
        context = {"work": {"id": "T1"}}

    ctx = Ctx()
    out = stash_result(ctx, {"exit": "complete", "summary": "ok"})
    assert json.loads(out) == {"exit": "complete", "summary": "ok"}
    assert ctx.context["last_result"] == {"exit": "complete", "summary": "ok"}
    out2 = stash_result(ctx, 42)
    assert json.loads(out2) == {"exit": "complete", "result": 42}


def test_missing_framework_names_the_extra(monkeypatch):
    from circuitflow.models.base import CircuitFlowError
    from circuitflow.openai_agents import station_agent

    monkeypatch.setitem(sys.modules, "agents", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[openai\]"):
        station_agent("build")


def test_build_lane_agents_loops_back():
    from circuitflow.openai_agents import build_lane_agents, run_lane_agents

    order: list = []
    steps = _lane_fakes(order, [{"exit": "send_back", "findings": "again"},
                                {"exit": "complete", "passed": True}])
    agents = build_lane_agents(steps)
    final = run_lane_agents(agents, {"id": "T1"}, loopbacks={"validate": ("build", 3)})
    assert order == ["build", "validate", "build", "validate"]
    assert final["exit"] == "complete"
    assert final["passed"] is True
    assert final["attempts"]["validate->build"] == 1
    assert final["artifacts"]["validate"]["status"] == "complete"


def test_exhaustion_ends_with_send_back_exit():
    from circuitflow.openai_agents import build_lane_agents, run_lane_agents

    order: list = []
    steps = _lane_fakes(order, [{"exit": "send_back", "findings": "always"}])
    agents = build_lane_agents(steps)
    final = run_lane_agents(agents, {"id": "T1"}, loopbacks={"validate": ("build", 2)})
    assert order == ["build", "validate"] * 3
    assert final["exit"] == "send_back"
    assert final["attempts"]["validate->build"] == 3


def test_give_up_stops_the_walk():
    from circuitflow.openai_agents import build_lane_agents, run_lane_agents

    order: list = []
    steps = _lane_fakes(order, [{"exit": "complete"}])

    def build(work):
        order.append("build")
        return {"exit": "give_up", "reason": "blocked"}

    steps[0] = fake("build", build)
    agents = build_lane_agents(steps)
    final = run_lane_agents(agents, {"id": "T1"}, loopbacks={"validate": ("build", 3)})
    assert order == ["build"]
    assert final["exit"] == "give_up"


def test_lane_agents_as_factory_body_use_the_stations_proxy():
    from circuitflow.openai_agents import build_lane_agents, run_lane_agents

    board = MemoryBoard([{"id": "T1", "title": "Ticket", "status": "Ready",
                          "labels": ["factory-ready"]}])
    order: list = []
    steps = _lane_fakes(order, [{"exit": "send_back", "findings": "again"},
                                {"exit": "complete", "passed": True}])
    agents = build_lane_agents(["build", "validate"])

    @factory(board=board, project=".", queue={"status": "Ready", "label": "factory-ready"},
             lanes=1, gate="human",
             gate_handler=lambda tickets: {t["id"]: "done" for t in tickets},
             stations=steps)
    def release(ticket):
        return run_lane_agents(agents, ticket, loopbacks={"validate": ("build", 3)})

    report = release.once()
    assert order == ["build", "validate", "build", "validate"]
    assert report["tickets"] == {"T1": "done"}


def test_handwritten_agents_with_custom_instructions():
    """The long form: the user's own Agent definitions (instructions are
    the customization point), sequenced by run_lane_agents."""
    from agents import Agent

    from circuitflow.openai_agents import run_lane_agents, station_tool

    order: list = []
    steps = _lane_fakes(order, [{"exit": "complete", "passed": True}])
    agents = [
        Agent(name="build",
              instructions="You run the build station tool once and reply with only its JSON.",
              tools=[station_tool(steps[0])]),
        Agent(name="validate",
              instructions="Be strict. Call run_validate once, reply with only its JSON.",
              tools=[station_tool(steps[1])]),
    ]
    final = run_lane_agents(agents, {"id": "T1"})
    assert order == ["build", "validate"]
    assert final["exit"] == "complete"
