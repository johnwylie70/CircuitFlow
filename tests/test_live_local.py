"""The real thing: a call to the model server on the LAN.

Skipped unless `CIRCUITFLOW_LIVE_URL` is set, e.g.

    CIRCUITFLOW_LIVE_URL=http://localhost:8080/v1 \\
    CIRCUITFLOW_LIVE_MODEL=qwen4-35b-a3b-ud-q4_k_xl \\
    python -m pytest tests/test_live_local.py

`CIRCUITFLOW_LIVE_PROVIDER` chooses the wire — `openai` for a Strata /
LM Studio / vLLM server (the default when the URL ends in `/v1`), `ollama`
for a native Ollama host. The free local model proves the wire, the agent
loop and tool calls without spending anything or making CI depend on the
machine being awake.
"""

from __future__ import annotations

import os

import pytest

from circuitflow import agent, models

URL = os.environ.get("CIRCUITFLOW_LIVE_URL", "")
MODEL = os.environ.get("CIRCUITFLOW_LIVE_MODEL", "qwen4")
PROVIDER = os.environ.get(
    "CIRCUITFLOW_LIVE_PROVIDER", "openai" if URL.rstrip("/").endswith("/v1") else "ollama"
)

pytestmark = pytest.mark.skipif(
    not URL, reason="set CIRCUITFLOW_LIVE_URL=host:port to run the live model test"
)


def binding():
    return models.make(
        "live",
        {
            "models": {
                "live": {"provider": PROVIDER, "base_url": URL, "model": MODEL}
            }
        },
        environ=os.environ,
    )


def test_the_bound_model_answers():
    model = binding()
    reply = model.complete(
        [{"role": "user", "content": "Reply with the single word: ready"}],
        temperature=0,
    )
    assert reply.text.strip(), "the model returned nothing"


def test_an_agent_step_runs_against_the_local_model():
    @agent(model=binding(), max_steps=3)
    def classify(ticket: dict) -> str:
        "Answer with exactly one word: urgent, normal or spam."

    answer = classify({"subject": "The server is down", "body": "Everything is offline"})
    assert answer.strip()
