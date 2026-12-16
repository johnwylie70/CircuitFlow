# Tutorial: getting started

CircuitFlow lets you start with plain Python functions and progressively add AI agents, coding harnesses, and full automated factories as your needs grow.

By the end of this guide, you will:

1. Build and trace a plain-Python `@flow`
2. Add an `@agent` step with a Python tool
3. Understand when to step up to a `@harness` or a `factory`

---

## 1. Install CircuitFlow

Requires **Python 3.9 or newer**. The core library uses the Python standard library only:

```bash
pip install circuitflow
```

---

## 2. Your first `@flow`

A flow is an ordinary Python function marked with `@flow`. Calls are steps, `if` statements are branches, `for` loops iterate, and `return` ends execution.

Create `triage.py`:

```python
from circuitflow import flow


def load_ticket(ticket_id: int) -> dict:
    return {"id": ticket_id, "title": "Checkout is down", "priority": 3}


def page_oncall(ticket: dict) -> dict:
    return {**ticket, "action": "paged-oncall", "severity": "urgent"}


def queue(ticket: dict) -> dict:
    return {**ticket, "action": "queued", "severity": "normal"}


@flow
def triage(input: dict) -> dict:
    ticket = load_ticket(input["ticket_id"])
    if ticket["priority"] >= 3:
        return page_oncall(ticket)
    return queue(ticket)


if __name__ == "__main__":
    print(triage({"ticket_id": 7}))
```

You can run it directly as Python, or launch it with the CLI to stream live events and record the run:

```bash
python triage.py
circuitflow run triage.py --input '{"ticket_id": 7}'
```

Inspect recorded runs afterward:

```bash
circuitflow runs                 # list recorded runs
circuitflow inspect <run-id>     # inspect every step event and output
```

> **Visual editing:** Open `triage.py` in **Circuitry Studio** to see the flow as a diagram beside your code. Edits in either view sync automatically.

---

## 3. Add an `@agent` step and a tool

Use `@agent` when a step needs an LLM to classify, summarize, or decide what tool to call.

- The **docstring** is the system prompt.
- **Function arguments** are passed as the input payload.
- The **return type annotation** (`str`, `dict`, `list`, `int`, `bool`) parses and validates the output.
- **Tools** are plain Python functions whose schemas come from their type hints and docstrings.

Update `triage.py` with a `CONFIG` binding and an `@agent` step:

```python
from circuitflow import agent, flow

CONFIG = {
    "models": {
        "fast": {"provider": "openai", "model": "gpt-4o-mini"},
        # Offline? Swap in a local model or a fake test provider:
        # "fast": {"provider": "ollama", "base_url": "localhost:11434", "model": "qwen4"},
        # "fast": {"provider": "fake", "replies": ["urgent"]},
    }
}


def lookup_customer(email: str) -> dict:
    """Look up a customer's plan tier by email address.

    email: customer email address
    """
    return {"email": email, "plan": "enterprise"}


@agent(model="fast", tools=[lookup_customer])
def classify_ticket(ticket: dict) -> str:
    """Classify the ticket priority as exactly one word: urgent or normal.
    Use lookup_customer if an email is included; enterprise outages are urgent.
    """


@flow
def triage(ticket: dict) -> dict:
    severity = classify_ticket(ticket)
    return {**ticket, "severity": severity}
```

API credentials are read from environment variables automatically (such as `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`)—never stored in `CONFIG`. Run it with:

```bash
export OPENAI_API_KEY=sk-...
circuitflow run triage.py --input '{"title": "Cannot export", "email": "ops@example.com"}'
```

To configure CLI coding agents (`claude-code`, `opencode`, `codex`, `gemini`, `antigravity`), local LAN servers, budgets, or fallbacks, see [Models](models.md).

---

## 4. When to use `@harness`

An `@agent` runs one stateless prompt/tool loop and returns an answer. When you need an agent to work inside a **project directory**—reading files, editing code, running shell commands, and reporting a structured verdict—use `@harness`:

```python
from circuitflow import harness


@harness(
    brief="Inspect the repo, fix the failing test, and summarize what changed.",
    tools=["files", "shell"],
    project="/path/to/your-project",
)
def fix_bug(ticket: dict) -> dict:
    pass
```

With a cloud or local model, `@harness` runs on CircuitFlow's built-in harness, which manages the turn loop and handles context compaction—the same agent harness used in Circuitry Studio. Bind a CLI coding agent as the model and the harness delegates to that CLI instead.

Unlike `@agent`, a `@harness`:
- Scopes all file operations strictly inside `project`
- Supports OS or Docker shell sandboxing (`sandbox="auto"` or `"docker"`)
- Finishes by calling a named exit operation (`complete`, `send_back`, or `give_up`) rather than returning plain prose

Learn more in [Harness](harness.md) and [Sandboxing](sandbox.md).

---

## 5. Where to go next

Once you know `@flow`, `@agent`, and `@harness`, pick the path that fits what you are building:

- **Explore runnable recipes:** Check [Examples](examples.md) for knowledge search, human approval pauses, and local factories.
- **Automate coding pipelines on a board:** Step up to a `factory()`—with ticket lanes, parallel git worktrees, validation loopbacks, and a human review gate—in [Factory](factory.md) and [The board](board.md).
- **Ship workflows to production:** Add scheduled jobs, webhook endpoints, OpenTelemetry, and evals in [In production](enterprise.md).
- **Coordinate multiple factories across teams:** See [Fleet design & SDLC](fleet-design.md) and [Fleet Manager](fleet.md).
