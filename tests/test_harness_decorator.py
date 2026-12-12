"""`@harness`: brief resolution, project binding, and the dict it returns."""

from __future__ import annotations

import pytest

from circuitflow import harness
from circuitflow.models.base import CircuitFlowError, Reply, ToolCall
from support import ScriptedModel


def complete(summary="done", call_id="c9"):
    return Reply(text="", tool_calls=[ToolCall(id=call_id, name="complete", arguments={"summary": summary})])


def build_module(tmp_path, model, **options):
    """A flow file's namespace, so brief/project resolve relative to it."""
    parameters = ", ".join("%s=%r" % (key, value) for key, value in options.items())
    source = (
        "from circuitflow import harness\n\n"
        "@harness(model=MODEL%s)\n" % ((", " + parameters) if parameters else "")
        + "def build(ticket: dict) -> dict:\n"
        + "    'Build the ticket.'\n"
    )
    namespace = {
        "__name__": "flow_module",
        "__file__": str(tmp_path / "flow.py"),
        "MODEL": model,
    }
    exec(source, namespace)
    return namespace["build"]


def test_the_brief_file_is_the_prompt(tmp_path):
    (tmp_path / "briefs").mkdir()
    (tmp_path / "briefs" / "build.md").write_text("You are the build station.")
    model = ScriptedModel(complete())
    build = build_module(tmp_path, model, brief_file="briefs/build.md", exits=["complete"], tools=[])
    result = build({"id": 1})
    assert result["exit"] == "complete"
    assert model.calls[0]["messages"][0]["content"].startswith("You are the build station.")


def test_a_missing_brief_file_fails_and_names_the_path(tmp_path):
    model = ScriptedModel(complete())
    with pytest.raises(CircuitFlowError, match="briefs/nope.md"):
        build_module(tmp_path, model, brief_file="briefs/nope.md")


def test_the_docstring_can_be_the_brief(tmp_path):
    model = ScriptedModel(complete())
    build = build_module(tmp_path, model, exits=["complete"], tools=[])
    build({})
    assert "Build the ticket." in model.calls[0]["messages"][0]["content"]


def test_no_brief_at_all_is_refused():
    model = ScriptedModel(complete())
    with pytest.raises(CircuitFlowError, match="needs a brief"):

        @harness(model=model, tools=[])
        def build(ticket: dict) -> dict:
            pass


def test_the_project_folder_is_bound_and_scoped(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "hello.txt").write_text("project body")
    model = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="read", arguments={"path": "hello.txt"})]),
        complete(),
    )
    build = build_module(
        tmp_path, model, brief="Work in the project.", project="project", tools=["files"], exits=["complete"]
    )
    result = build({"id": 1})
    assert result["exit"] == "complete"
    tool_message = next(m for m in model.calls[1]["messages"] if m.get("role") == "tool")
    assert "project body" in tool_message["content"]


def test_the_result_carries_the_trace_for_whoever_formats_it(tmp_path):
    model = ScriptedModel(complete("built it"))
    build = build_module(tmp_path, model, brief="Build.", exits=["complete"], tools=[])
    result = build({"id": 1})
    assert result["summary"] == "built it"
    assert [event["type"] for event in result["trace"]] == ["exit", "finished"]
    assert result["usage"]["completion"] == 0


def test_the_decorator_records_what_was_granted(tmp_path):
    model = ScriptedModel(complete())
    build = build_module(
        tmp_path, model, brief="Build.", tools=["files"], exits=["complete", "send_back"]
    )
    recorded = build.__circuitflow_harness__
    assert recorded["tools"] == ["read", "write", "list", "search"]
    assert recorded["exits"] == ["complete", "send_back"]
    assert recorded["project"] == str(tmp_path)
