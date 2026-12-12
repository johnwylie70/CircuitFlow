"""The session loop: tools, exits, nudges, limits and compaction wiring."""

from __future__ import annotations

import pytest

from circuitflow.harness import Session, MissingExit
from circuitflow.harness.exit import resolve_definitions
from circuitflow.harness.tools import Workspace, build_tools
from circuitflow.models.base import (
    ContextOverflow,
    Reply,
    StepLimit,
    ToolCall,
    Usage,
)
from support import ScriptedModel


def workspace(tmp_path):
    (tmp_path / "hello.txt").write_text("the file body")
    return Workspace(tmp_path)


def call(name, arguments, call_id="c1"):
    return Reply(text="", tool_calls=[ToolCall(id=call_id, name=name, arguments=arguments)])


def test_a_session_reads_and_finishes(tmp_path):
    ws = workspace(tmp_path)
    model = ScriptedModel(
        call("read", {"path": "hello.txt"}, "c1"),
        call("complete", {"summary": "read it"}, "c2"),
    )
    session = Session(
        model,
        "Build the thing.",
        tools=build_tools(ws, ["files"]),
        workspace=ws,
        exits=resolve_definitions(),
    )
    result = session.run({"ticket": 7})
    assert result.exit.name == "complete"
    assert result.exit.payload["summary"] == "read it"
    assert result.steps == 2
    assert [event["type"] for event in result.trace] == ["tool", "exit", "finished"]
    tool_message = next(m for m in model.calls[1]["messages"] if m.get("role") == "tool")
    assert "the file body" in tool_message["content"]


def test_a_session_explains_the_exits_in_the_brief(tmp_path):
    model = ScriptedModel(call("complete", {"summary": "ok"}))
    session = Session(model, "Build it.", exits=resolve_definitions())
    session.run("ticket")
    system = model.calls[0]["messages"][0]["content"]
    assert "## Finishing" in system
    assert "complete(" in system
    assert "send_back(" in system


def test_prose_is_nudged_and_then_refused(tmp_path):
    model = ScriptedModel(Reply(text="I am done."), Reply(text="Really done."), Reply(text="Done!"))
    session = Session(model, "Build it.", exits=resolve_definitions(), max_nudges=2)
    with pytest.raises(MissingExit, match="prose"):
        session.run("ticket")


def test_one_nudge_is_enough_to_get_an_exit():
    model = ScriptedModel(Reply(text="I am done."), call("complete", {"summary": "ok"}))
    session = Session(model, "Build it.", exits=resolve_definitions())
    assert session.run("ticket").exit.name == "complete"


def test_an_invalid_exit_is_reported_and_can_be_retried():
    model = ScriptedModel(
        call("complete", {"summary": ""}, "c1"),
        call("complete", {"summary": "fixed"}, "c2"),
    )
    session = Session(model, "Build it.", exits=resolve_definitions())
    result = session.run("ticket")
    assert result.exit.payload["summary"] == "fixed"
    assert any(event["type"] == "exit-invalid" for event in result.trace)


def test_an_unknown_tool_is_reported_to_the_model(tmp_path):
    ws = workspace(tmp_path)
    model = ScriptedModel(
        call("teleport", {"to": "mars"}, "c1"),
        call("complete", {"summary": "no tool, no problem"}, "c2"),
    )
    session = Session(
        model, "Build it.", tools=build_tools(ws, ["files"]), workspace=ws, exits=resolve_definitions()
    )
    assert session.run("ticket").exit.name == "complete"
    tool_message = next(m for m in model.calls[1]["messages"] if m.get("role") == "tool")
    assert "no tool named 'teleport'" in tool_message["content"]


def test_a_tool_failure_is_reported_not_raised(tmp_path):
    ws = workspace(tmp_path)
    model = ScriptedModel(
        call("read", {"path": "missing.txt"}, "c1"),
        call("complete", {"summary": "handled"}, "c2"),
    )
    session = Session(
        model, "Build it.", tools=build_tools(ws, ["files"]), workspace=ws, exits=resolve_definitions()
    )
    session.run("ticket")
    tool_message = next(m for m in model.calls[1]["messages"] if m.get("role") == "tool")
    assert tool_message["content"].startswith("error: read failed")


def test_the_step_limit_stops_a_loop():
    model = ScriptedModel(
        *[Reply(text="", tool_calls=[ToolCall("c%d" % i, "read", {"path": "x"})]) for i in range(5)]
    )
    session = Session(model, "Build it.", exits=resolve_definitions(), max_steps=3)
    with pytest.raises(StepLimit, match="3 steps"):
        session.run("ticket")


def test_a_delegated_model_answers_in_text():
    class CliLike:
        name = "cli"
        window = None
        supports_tools = False

        def __init__(self):
            self.calls = []

        def complete(self, messages, tools=None, **kwargs):
            self.calls.append({"messages": list(messages), "tools": tools})
            return Reply(text="all done", usage=Usage(1, 1, 2))

    model = CliLike()
    session = Session(model, "Build it.", exits=resolve_definitions())
    result = session.run("ticket")
    assert result.exit.name == "complete"
    assert result.exit.payload["summary"] == "all done"
    assert model.calls[0]["tools"] is None


def test_a_compaction_replaces_the_older_turns_with_one_snapshot(tmp_path):
    ws = workspace(tmp_path)
    big = "x" * 8_000
    summary = (
        "## Objective\n- Build the thing.\n\n## Requirements\n- (none)\n\n## Decisions\n- (none)\n\n"
        "## Work State\n### Completed\n- (none)\n### Active\n- building\n### Blocked\n- (none)\n\n"
        "## Next Move\n1. finish\n"
    )
    model = ScriptedModel(Reply(text=summary))
    session = Session(
        model, "Build it.", tools=build_tools(ws, ["files"]), workspace=ws, exits=resolve_definitions()
    )
    session.history = [
        {"role": "user" if index % 2 == 0 else "assistant", "content": big}
        for index in range(20)
    ]
    assert session.compact(force=True) is True
    assert session.compacted == 1
    assert session.history[0]["role"] == "system"
    assert session.trace[-1]["type"] == "compaction"
    assert len(session.history) < 20


def test_a_bad_summary_never_replaces_live_history():
    model = ScriptedModel(Reply(text="I have decided to carry on."))
    session = Session(model, "Build it.", exits=resolve_definitions())
    session.history = [
        {"role": "user" if index % 2 == 0 else "assistant", "content": "x" * 8_000}
        for index in range(20)
    ]
    before = list(session.history)
    assert session.compact(force=True) is False
    assert session.history == before
    assert session.failures == 1


def test_an_overflow_with_nothing_to_compact_is_raised():
    class AlwaysFull:
        name = "full"
        window = None
        supports_tools = True

        def complete(self, messages, tools=None, **kwargs):
            raise ContextOverflow("full")

    session = Session(AlwaysFull(), "Build it.", exits=resolve_definitions())
    with pytest.raises(ContextOverflow):
        session.run("ticket")
