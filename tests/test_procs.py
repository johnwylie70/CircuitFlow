"""Procedures and flexible tool definitions."""

from __future__ import annotations

import pytest

from circuitflow import agent, proc
from circuitflow.agent import schema_for_tool
from circuitflow.procs import discover
from circuitflow.tools import Tool, as_tools, define_tool
from circuitflow.models.base import Reply, ToolCall
from support import ScriptedModel


def execute(source, model):
    namespace = {"__name__": "flow_module", "MODEL": model}
    exec(source, namespace)
    return namespace


def test_a_proc_is_named_and_described_for_the_model():
    @proc(description="Look up an order by its ID. Use when the user mentions one.")
    def lookup_order(orderId: str) -> dict:
        return {"id": orderId, "status": "shipped"}

    spec = lookup_order.__circuitflow_proc__
    assert spec.name == "lookup_order"
    assert "Use when" in spec.description


def test_discover_turns_procs_into_prefixed_tools():
    @proc(description="Look up an order.")
    def lookup_order(orderId: str) -> dict:
        return {"id": orderId}

    tools = discover({"lookup_order": lookup_order})
    assert [tool.tool_name for tool in tools] == ["proc_lookup_order"]
    assert tools[0].description == "Look up an order."
    schema = schema_for_tool(tools[0])
    assert schema["function"]["name"] == "proc_lookup_order"
    assert schema["function"]["parameters"]["required"] == ["orderId"]


def test_a_proc_can_carry_an_explicit_json_schema():
    schema = {
        "type": "object",
        "properties": {"orderId": {"type": "string"}},
        "required": ["orderId"],
    }

    @proc(parameters=schema)
    def lookup(orderId: str) -> dict:
        return {"id": orderId}

    discovered = discover({"lookup": lookup})[0]
    assert schema_for_tool(discovered)["function"]["parameters"] == schema


def test_an_agent_exposes_the_procs_in_its_module():
    model = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="proc_lookup_order", arguments={"orderId": "A1"})]),
        Reply(text="It shipped."),
    )
    namespace = execute(
        "from circuitflow import agent, proc\n"
        "@proc(description='Look up an order.')\n"
        "def lookup_order(orderId: str) -> dict:\n"
        "    return {'orderId': orderId, 'status': 'shipped'}\n"
        "@agent(model=MODEL)\n"
        "def support(ticket: dict) -> str:\n"
        "    'Answer the customer. Use proc_lookup_order for order questions.'\n"
    , model)

    assert namespace["support"]({"question": "where is A1?"}) == "It shipped."
    names = [schema["function"]["name"] for schema in model.calls[0]["tools"]]
    assert "proc_lookup_order" in names
    tool_message = next(m for m in model.calls[1]["messages"] if m.get("role") == "tool")
    assert "shipped" in tool_message["content"]


def test_procs_can_be_turned_off_per_agent():
    @proc(description="Look up an order.")
    def lookup_order(orderId: str) -> dict:
        return {"id": orderId}

    model = ScriptedModel(Reply(text="ok"))

    @agent(model=model, procs=False)
    def support(ticket: dict) -> str:
        "Answer."

    support({})
    assert model.calls[0]["tools"] is None


def test_an_explicit_tool_schema_is_used_as_written():
    def impl(**arguments):
        return "ok"

    tool = define_tool(
        impl,
        name="lookup",
        description="Look something up.",
        parameters={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    )
    schema = schema_for_tool(tool)
    assert schema["function"]["name"] == "lookup"
    assert schema["function"]["description"] == "Look something up."
    assert schema["function"]["parameters"]["required"] == ["id"]


def test_a_toolset_object_is_flattened():
    class Toolset:
        def tools(self):
            return [Tool(fn=lambda: "a", name="one"), Tool(fn=lambda: "b", name="two")]

    tools = as_tools([Toolset()])
    assert [tool.tool_name for tool in tools] == ["one", "two"]


def test_model_supplied_json_arguments_reach_the_proc():
    model = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="proc_add", arguments={"a": 2, "b": 3})]),
        Reply(text="5"),
    )
    namespace = execute(
        "CALLS = []\n"
        "from circuitflow import agent, proc\n"
        "@proc(description='Add.')\n"
        "def add(a: int, b: int) -> dict:\n"
        "    CALLS.append((a, b))\n"
        "    return {'sum': a + b}\n"
        "@agent(model=MODEL)\n"
        "def step(question: str) -> str:\n"
        "    'Do arithmetic.'\n"
    , model)

    assert namespace["step"]("2+3") == "5"
    assert namespace["CALLS"] == [(2, 3)]
