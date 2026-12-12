"""A station gets what an agent gets: knowledge, procs, explicit tools."""

from __future__ import annotations

import pytest

from circuitflow import harness
from circuitflow.harness import Session
from circuitflow.harness.exit import resolve_definitions
from circuitflow.knowledge import Chunk
from circuitflow.models.base import Reply, ToolCall
from circuitflow.tools import Tool
from support import ScriptedModel


class FakeStore:
    name = "FAQ"
    description = "Returns and delivery."

    def __init__(self):
        self.queries = []

    def search(self, query, top_k=5):
        self.queries.append((query, top_k))
        return [Chunk("Returns within 30 days.", "faq#1")]


def call(name, arguments, call_id="c1"):
    return Reply(text="", tool_calls=[ToolCall(id=call_id, name=name, arguments=arguments)])


def module(tmp_path, source, model):
    namespace = {"__name__": "flow_module", "__file__": str(tmp_path / "flow.py"), "MODEL": model}
    exec(source, namespace)
    return namespace


def test_a_harness_is_told_about_its_store_and_gets_the_tool(tmp_path):
    store = FakeStore()
    model = ScriptedModel(call("search_faq", {"query": "returns"}), call("complete", {"summary": "30 days"}))
    namespace = module(
        tmp_path,
        "from circuitflow import harness\n"
        "@harness(model=MODEL, brief='Answer from the shop knowledge.', knowledge=['FAQ'], "
        "tools=[], exits=['complete'])\n"
        "def build(ticket: dict) -> dict:\n"
        "    pass\n",
        model,
    )
    namespace["CONFIG"] = {"stores": {"FAQ": {"store": store}}}
    result = namespace["build"]({"question": "return window?"})
    assert result["exit"] == "complete"
    assert store.queries == [("returns", 5)]
    system = model.calls[0]["messages"][0]["content"]
    assert "Available knowledge" in system
    names = [schema["function"]["name"] for schema in model.calls[0]["tools"]]
    assert "search_faq" in names


def test_a_delegated_harness_gets_passages_instead_of_tools(tmp_path):
    store = FakeStore()

    class CliLike:
        name = "cli"
        window = None
        supports_tools = False

        def __init__(self):
            self.calls = []

        def complete(self, messages, tools=None, **kwargs):
            self.calls.append({"messages": list(messages), "tools": tools})
            return Reply(text="30 days")

    model = CliLike()
    namespace = module(
        tmp_path,
        "from circuitflow import harness\n"
        "@harness(model=MODEL, brief='Answer from knowledge.', knowledge=['FAQ'], tools=[])\n"
        "def build(ticket: dict) -> dict:\n"
        "    pass\n",
        model,
    )
    namespace["CONFIG"] = {"stores": {"FAQ": {"store": store}}}
    result = namespace["build"]({"question": "return window?"})
    assert result["exit"] == "complete"
    user = model.calls[0]["messages"][1]["content"]
    assert "From FAQ" in user and "30 days" in user
    assert model.calls[0]["tools"] is None


def test_a_harness_exposes_the_procs_in_its_module(tmp_path):
    seen = []
    model = ScriptedModel(
        call("proc_lookup_order", {"orderId": "A1"}),
        call("complete", {"summary": "shipped"}, "c2"),
    )
    namespace = module(
        tmp_path,
        "SEEN = []\n"
        "from circuitflow import harness, proc\n"
        "@proc(description='Look up an order.')\n"
        "def lookup_order(orderId: str) -> dict:\n"
        "    SEEN.append(orderId)\n"
        "    return {'orderId': orderId, 'status': 'shipped'}\n"
        "@harness(model=MODEL, brief='Look orders up.', tools=[], exits=['complete'])\n"
        "def build(ticket: dict) -> dict:\n"
        "    pass\n",
        model,
    )
    result = namespace["build"]({"question": "A1?"})
    assert result["exit"] == "complete"
    assert namespace["SEEN"] == ["A1"]
    names = [schema["function"]["name"] for schema in model.calls[0]["tools"]]
    assert "proc_lookup_order" in names


def test_a_harness_takes_an_explicit_tool_schema(tmp_path):
    def lookup(**arguments):
        return {"id": arguments["id"], "ok": True}

    tool = Tool(
        fn=lookup,
        name="lookup",
        description="Look something up.",
        parameters={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    )
    model = ScriptedModel(call("lookup", {"id": "A1"}), call("complete", {"summary": "done"}, "c2"))
    namespace = {
        "__name__": "flow_module",
        "__file__": str(tmp_path / "flow.py"),
        "MODEL": model,
        "TOOL": tool,
    }
    exec(
        "from circuitflow import harness\n"
        "@harness(model=MODEL, brief='Use the tool.', tools=[TOOL], exits=['complete'])\n"
        "def build(ticket: dict) -> dict:\n"
        "    pass\n",
        namespace,
    )
    result = namespace["build"]({})
    assert result["exit"] == "complete"
    schema = next(
        schema for schema in model.calls[0]["tools"] if schema["function"]["name"] == "lookup"
    )
    assert schema["function"]["parameters"]["required"] == ["id"]


def test_a_session_compacts_between_rounds_and_keeps_its_request():
    summary = (
        "## Objective\n- Build it.\n\n## Requirements\n- (none)\n\n## Decisions\n- (none)\n\n"
        "## Work State\n### Completed\n- (none)\n### Active\n- building\n### Blocked\n- (none)\n\n"
        "## Next Move\n1. finish\n"
    )
    model = ScriptedModel(Reply(text=summary))
    session = Session(model, "Build it.", exits=resolve_definitions())

    def round(index):
        return [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c%d" % index, "type": "function", "function": {"name": "read", "arguments": "{}"}}
                ],
            },
            {"role": "tool", "tool_call_id": "c%d" % index, "content": "x" * 8_000},
        ]

    session.history = [{"role": "user", "content": "the original request"}] + [
        message for index in range(10) for message in round(index)
    ]
    assert session.compact(force=True) is True
    assert session.history[0]["role"] == "system"
    assert session.history[1] == {"role": "user", "content": "the original request"}
    assert len(session.history) < 21
