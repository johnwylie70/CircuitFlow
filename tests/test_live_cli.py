"""The real CLI agent: OpenCode, answering a question.

Skipped unless `CIRCUITFLOW_LIVE_CLI` is set:

    CIRCUITFLOW_LIVE_CLI=1 python -m pytest tests/test_live_cli.py

It proves the discovery path, the invocation and the output parsing against
the installed tool — the parts a fake process cannot prove.
"""

from __future__ import annotations

import os

import pytest

from circuitflow import models

pytestmark = pytest.mark.skipif(
    not os.environ.get("CIRCUITFLOW_LIVE_CLI"),
    reason="set CIRCUITFLOW_LIVE_CLI=1 to run the installed CLI agent",
)


def test_opencode_says_hello():
    model = models.make(
        "builder",
        {"models": {"builder": {"provider": "cli", "model": "opencode"}}},
        environ=os.environ,
    )
    reply = model.complete([{"role": "user", "content": "say hello, one short sentence"}])
    assert reply.text.strip()
    assert reply.text.strip().lower().startswith("hello") or "hello" in reply.text.lower()
