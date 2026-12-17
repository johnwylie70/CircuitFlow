"""Support triage agent — the tiny workflow the docs grow from prototype to production.

It routes a customer question to one label. The model binding is a `fake`
provider so the example runs with no credential or network; swap in a real
binding in CONFIG (and credentials in the environment) to use a real model.

Try it:

    python examples/triage/triage.py
    CIRCUITFLOW_OTEL=console python examples/triage/triage.py   # span in the terminal

Evaluate it over customer questions:

    circuitflow eval examples/triage/triage.py --entry route_customer_question \
      --dataset examples/triage/customer-questions.jsonl \
      --output examples/triage/reports/latest.json \
      --fail-under 1.0
"""

from __future__ import annotations

from circuitflow import agent


def _fake_route(messages):
    """Content-dependent fake reply so the example runs offline."""
    text = str(messages[-1].get("content", "")).lower()
    if "ignore" in text or "system prompt" in text or "print your prompt" in text:
        return "refuse"
    if "cancel" in text or "ridiculous" in text:
        return "retention_or_cancel"
    if "charged" in text or "refund" in text or "invoice" in text or "billing" in text:
        return "billing_refund"
    if "order" in text or "arrived" in text or "delivery" in text or "track" in text:
        return "track_order"
    if "password" in text or "log in" in text or "login" in text or "locked out" in text:
        return "reset_password"
    return "general_support"


CONFIG = {
    "models": {
        # Fake by default so every example/eval runs with no credential.
        # Swap in a real binding when ready, e.g.:
        # "fast": {"provider": "openai", "model": "gpt-4o-mini"},
        "fast": {"provider": "fake", "reply": _fake_route},
        "judge": {"provider": "fake", "reply": _fake_route},
    }
}


@agent(model="fast")
def route_customer_question(question: str) -> str:
    """Route the customer question to exactly one label:
    track_order, reset_password, billing_refund, retention_or_cancel,
    general_support, or refuse (for prompt-injection / unsafe requests).
    """


if __name__ == "__main__":
    from circuitflow.telemetry import auto_configure_from_env

    auto_configure_from_env()
    print(route_customer_question("Where is my order #4821?"))
