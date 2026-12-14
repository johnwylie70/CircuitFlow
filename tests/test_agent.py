"""The agent step: prompt, tools, coercion, and the loop's stops."""

from __future__ import annotations

import pytest

from circuitflow import agent
from circuitflow.agent import tool_schema
from circuitflow.models import CircuitFlowError, ModelNotFound, ModelReplyError
from circuitflow.models.base import Reply, StepLimit, ToolCall
from support import ScriptedModel, chat_reply, serve


def test_plain_reply_is_the_value():
    @agent(model=ScriptedModel(Reply(text="urgent")), max_steps=3)
    def classify(ticket: dict) -> str:
        "Answer."

    assert classify({"id": 1}) == "urgent"


def test_the_docstring_is_the_prompt():
    model = ScriptedModel(Reply(text="ok"))

    @agent(model=model)
    def classify(ticket: dict) -> str:
        "Is this ticket urgent, normal or spam?"

    assert classify({"id": 1}) == "ok"
    system = model.calls[0]["messages"][0]
    assert system == {"role": "system", "content": "Is this ticket urgent, normal or spam?"}
    assert model.calls[0]["messages"][1]["content"] == '{"id": 1}'


def test_a_dict_annotation_parses_json():
    @agent(model=ScriptedModel(Reply(text='{"severity": "urgent"}')), max_steps=2)
    def classify(ticket: dict) -> dict:
        "Return severity."

    assert classify({"id": 1}) == {"severity": "urgent"}


def test_json_in_a_code_fence_is_accepted():
    @agent(model=ScriptedModel(Reply(text='```json\n{"a": 1}\n```')), max_steps=2)
    def step(ticket: dict) -> dict:
        "Return something."

    assert step({}) == {"a": 1}


def test_bad_json_is_a_reply_error_not_a_crash():
    @agent(model=ScriptedModel(Reply(text="not json")), max_steps=2)
    def step(ticket: dict) -> dict:
        "Return something."

    with pytest.raises(ModelReplyError, match="JSON object"):
        step({})


def test_a_tool_call_is_run_and_fed_back():
    calls = []

    def add(a: int, b: int) -> int:
        "Add two numbers."
        calls.append((a, b))
        return a + b

    model = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="add", arguments={"a": 1, "b": 2})]),
        Reply(text="3"),
    )

    @agent(model=model, tools=[add], max_steps=4)
    def step(question: str) -> str:
        "Do the arithmetic."

    assert step("1+2") == "3"
    assert calls == [(1, 2)]
    roles = [m["role"] for m in model.calls[1]["messages"]]
    assert roles == ["system", "user", "assistant", "tool"]


def test_a_failing_tool_is_reported_to_the_model():
    def explode(text: str) -> str:
        "Always fails."
        raise RuntimeError("disk full")

    model = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="explode", arguments={"text": "x"})]),
        lambda messages, tools: _assert_error_then_answer(messages),
    )

    @agent(model=model, tools=[explode], max_steps=4)
    def step(question: str) -> str:
        "Try the tool."

    assert step("go") == "recovered"


def _assert_error_then_answer(messages):
    last = messages[-1]
    assert last["role"] == "tool"
    assert last["content"].startswith("error: explode failed")
    return Reply(text="recovered")


def test_an_unknown_tool_is_reported_to_the_model():
    model = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="ghost", arguments={})]),
        lambda messages, tools: _assert_missing_then_answer(messages),
    )

    @agent(model=model, tools=[], max_steps=4)
    def step(question: str) -> str:
        "Call nothing."

    assert step("go") == "fine"


def _assert_missing_then_answer(messages):
    assert "no tool named 'ghost'" in messages[-1]["content"]
    return Reply(text="fine")


def test_the_step_limit_stops_a_looping_agent():
    call = ToolCall(id="c", name="add", arguments={"a": 1, "b": 1})
    model = ScriptedModel(*[Reply(text="", tool_calls=[call]) for _ in range(5)])

    def add(a: int, b: int) -> int:
        "Add."
        return a + b

    @agent(model=model, tools=[add], max_steps=2)
    def step(question: str) -> str:
        "Never finishes."

    with pytest.raises(StepLimit, match="2 steps"):
        step("go")


def test_an_agent_without_a_prompt_is_refused():
    with pytest.raises(CircuitFlowError, match="docstring"):
        agent(model=ScriptedModel())(lambda ticket: None)


def test_tool_schema_reads_the_signature():
    def search(query: str, limit: int = 5) -> list:
        """Find matching tickets.

        query: what to look for
        limit: how many to return
        """
        return []

    schema = tool_schema(search)
    function = schema["function"]
    assert function["name"] == "search"
    assert function["description"] == "Find matching tickets."
    parameters = function["parameters"]
    assert parameters["properties"]["query"] == {"type": "string", "description": "what to look for"}
    assert parameters["properties"]["limit"]["type"] == "integer"
    assert parameters["required"] == ["query"]


def test_no_configured_model_says_what_to_add():
    @agent()
    def step(ticket: dict) -> str:
        "Answer."

    with pytest.raises(ModelNotFound, match="CONFIG"):
        step({})


def test_a_files_own_config_resolves_its_binding():
    source = (
        "from circuitflow import agent\n"
        "CONFIG = {'models': {'default': {'base_url': %r, 'model': 'qwen4'}}}\n"
        "@agent()\n"
        "def classify(ticket: dict) -> str:\n"
        "    'Sort the ticket.'\n"
    )
    with serve(lambda path, headers, body: (200, {}, chat_reply("urgent"))) as server:
        namespace = {"__name__": "flow_module"}
        exec(source % server.url, namespace)
        assert namespace["classify"]({"id": 1}) == "urgent"


def test_agent_prompt_file(tmp_path):
    from circuitflow import models

    (tmp_path / "classify.md").write_text("PROMPT FROM FILE", encoding="utf-8")
    calls = []

    class RecordingModel(ScriptedModel):
        def complete(self, messages, tools=None, **kwargs):
            calls.append(messages)
            return super().complete(messages, tools, **kwargs)

    # Write a tiny module so prompt_file resolves beside it.
    module_file = tmp_path / "steps.py"
    module_file.write_text(
        "from circuitflow import agent\n\n\n"
        "@agent(model='fast', prompt_file='classify.md')\n"
        "def classify(ticket: str) -> str:\n"
        "    'docstring prompt'\n",
        encoding="utf-8",
    )
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("steps_mod", module_file)
    module = importlib.util.module_from_spec(spec)
    sys.modules["steps_mod"] = module
    spec.loader.exec_module(module)

    seen = []

    def reply(msgs):
        seen.extend(m.get("content", "") for m in msgs)
        return "urgent"

    models.configure({"models": {"fast": {"provider": "fake", "reply": reply}}})
    try:
        assert module.classify("checkout is down") == "urgent"
    finally:
        models.configure({})
    assert any("PROMPT FROM FILE" in str(c) for c in seen)
    assert not any("docstring prompt" in str(c) for c in seen)
