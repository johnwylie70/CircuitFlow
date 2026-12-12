"""A real harness session against the local model: read a file, then finish.

Skipped unless `CIRCUITFLOW_LIVE_URL` is set (see tests/test_live_local.py for
the environment). It proves the loop end to end — the tool schema is offered,
the model calls the tool, the result returns to the model, and the session ends
on an exit operation.
"""

from __future__ import annotations

import os

import pytest

from circuitflow import models
from circuitflow.harness import Session, Workspace, build_tools
from circuitflow.harness.exit import resolve_definitions

URL = os.environ.get("CIRCUITFLOW_LIVE_URL", "")
MODEL = os.environ.get("CIRCUITFLOW_LIVE_MODEL", "qwen4")
PROVIDER = os.environ.get(
    "CIRCUITFLOW_LIVE_PROVIDER", "openai" if URL.rstrip("/").endswith("/v1") else "ollama"
)

pytestmark = pytest.mark.skipif(
    not URL, reason="set CIRCUITFLOW_LIVE_URL=host:port to run the live session"
)


def test_a_session_reads_a_file_and_finishes(tmp_path):
    (tmp_path / "greet.txt").write_text("hello\n")
    model = models.make(
        "live",
        {"models": {"live": {"provider": PROVIDER, "base_url": URL, "model": MODEL}}},
        environ=os.environ,
    )
    workspace = Workspace(tmp_path)
    session = Session(
        model,
        "You are a build station. Use the tools to inspect the project, then finish "
        "by calling complete.",
        tools=build_tools(workspace, ["files"]),
        workspace=workspace,
        exits=resolve_definitions(),
        max_steps=4,
    )
    result = session.run("Read greet.txt and report its exact contents.")
    assert result.exit.name == "complete"
    tool_messages = [m for m in result.messages if m.get("role") == "tool"]
    assert any("hello" in m["content"] for m in tool_messages)
    assert any(event["type"] == "tool" and event["name"] == "read" for event in result.trace)


def test_a_session_compacts_with_the_live_model(tmp_path):
    from circuitflow.harness import Session
    from circuitflow.harness.exit import resolve_definitions

    model = models.make(
        "live",
        {"models": {"live": {"provider": PROVIDER, "base_url": URL, "model": MODEL}}},
        environ=os.environ,
    )
    # A deliberately small window so the trigger is reachable in a test.
    model.window = 4096
    session = Session(model, "You are a build station.", exits=resolve_definitions())
    messages = [{"role": "user", "content": "Build the feature described in the spec."}]
    for index in range(10):
        messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c%d" % index, "type": "function", "function": {"name": "read", "arguments": "{}"}}
                ],
            }
        )
        messages.append({"role": "tool", "tool_call_id": "c%d" % index, "content": "x" * 8_000})
    session.history = messages

    assert session.compact(force=True) is True, session.trace
    assert session.history[0]["role"] == "system"
    assert session.history[1]["role"] == "user"
    assert len(session.history) < len(messages)
