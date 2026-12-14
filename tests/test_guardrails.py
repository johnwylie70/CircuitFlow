"""Guardrail hooks: agent input/output seams + harness tool outputs."""

from __future__ import annotations

import pytest

from circuitflow import agent, models
from circuitflow.guardrails import GuardBlocked, run_guards


def test_run_guards_verdicts():
    assert run_guards([lambda v: None], "x") == "x"
    assert run_guards([lambda v: True], "x") == "x"
    with pytest.raises(GuardBlocked, match="too long"):
        run_guards([lambda v: "too long"], "x", step="s", phase="input")
    with pytest.raises(GuardBlocked, match="rejected"):
        run_guards([lambda v: False], "x")


def test_agent_input_guard_blocks_before_model():
    called = []

    def reply(messages):
        called.append(messages)
        return "urgent"

    @agent(model="fast", input_guards=[lambda m: "ticket too long" if len(str(m)) > 5 else None])
    def classify(ticket: str) -> str:
        """Classify."""

    models.configure({"models": {"fast": {"provider": "fake", "reply": reply}}})
    try:
        with pytest.raises(GuardBlocked, match="ticket too long"):
            classify("a very long ticket indeed")
        assert called == []  # the model was never called
        assert classify("down") == "urgent"
    finally:
        models.configure({})


def test_agent_output_guard_blocks_result():
    @agent(model="fast", output_guards=[lambda r: "contains secret" if "secret" in str(r) else None])
    def draft(ticket: str) -> str:
        """Draft."""

    models.configure({"models": {"fast": {"provider": "fake",
                                          "replies": ["here is the secret"]}}})
    try:
        with pytest.raises(GuardBlocked, match="contains secret"):
            draft("hi")
    finally:
        models.configure({})


def test_harness_tool_guards_wrap_results(tmp_path):
    from circuitflow.harness.tools import Workspace, build_tools

    def no_secrets(result):
        if isinstance(result, dict) and "password" in str(result).lower():
            return "tool output mentions password"
        return None

    (tmp_path / "notes.txt").write_text("the password is hunter2", encoding="utf-8")
    tools = build_tools(Workspace(tmp_path), ["files"], tool_guards=[no_secrets])
    with pytest.raises(GuardBlocked, match="password"):
        tools["read"]("notes.txt")
    assert tools["read"].__name__ == "read"  # schema name survived wrapping
