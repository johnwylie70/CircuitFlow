# CircuitFlow docs

**CircuitFlow** is a plain-Python workflow library and a **ready-made AI harness automation platform**.

Start with plain-Python `@flow` and `@agent` functions, spin up a **deployable software factory** on your own machine to turn tickets into reviewed PRs, or scale to a multi-team fleet with shared boards, Jira/GitHub integration, human approval gates, and centralized governance. Every piece is **fully customizable Python** you own—and if you prefer visual design, **Circuitry Studio** edits and generates the same files two-way.

```bash
pip install circuitflow
```

---

## 1. Workflows are plain Python

There is no graph builder, state schema, or `compile()` step. `@flow` marks an entry function, and the Python body *is* the execution: function calls are steps, `if` is a branch, `for` is a loop, and `return` ends the flow.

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
```

Run it with live event streaming and durable run records ([In production](enterprise.md)):

```bash
circuitflow run triage.py --input '{"ticket_id": 7}'   # traced and recorded
circuitflow runs                                       # list recorded runs
circuitflow inspect <run-id>                           # inspect every node event
```

Open the same file in Circuitry Studio to edit the diagram and Python side by side—changes in either view update the other.

---

## 2. Deployable software factories

A **factory** turns a ticket board into an automated engineering pipeline (`plan → build → validate → review`), isolates parallel work in git worktrees, loops failed checks back with findings, and pauses at a human gate before running release steps:

```python
from circuitflow import factory

CONFIG = {
    "models": {
        "claude-code": {
            "provider": "cli",
            "cli": "claude-code",
            "model": "claude-opus-5-5",
            "effort": "high",
        },
        "opencode": {
            "provider": "cli",
            "cli": "opencode",
            "model": "opencode-go/kimi-k3.1-pro",
            "effort": "deep",
        },
    }
}

release_factory = factory(
    board="local",
    project="/path/to/your-project",
    model="claude-code",
    fallback_model="opencode",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=3,
    worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build", "review": "build"},
    gate="human",
    then=["integrate", "deploy", "release-pr"],
)

if __name__ == "__main__":
    release_factory.serve()
```

A single developer can run `release_factory.serve()` locally—the process hosts the ticket board directly in your browser (matching Circuitry's board) and syncs with Jira or GitHub when configured ([Issues](issues.md)):

![The factory board served by serve() in the browser](assets/served-board.png)

If you prefer visual design in Circuitry Studio, the factory canvas generates and syncs two-way with the exact same Python file:

![The release factory designed in Circuitry Studio](assets/release-factory.png)

---

## 3. Scale to a multi-factory platform

When multiple teams, repositories, or test labs need to coordinate, the **Fleet Manager** turns individual factories into one managed estate—giving engineering leads a single place for health, cross-factory boards, peer reviews, and release sign-off.

Each factory keeps its own board, logins, and posture:

- **Autonomous:** Agents claim **Queued** work and walk the pipeline continuously.
- **Manned:** Developers claim and work tickets; **Triage** serves as their assignment inbox.
- **Hybrid:** Agents handle **Queued** work while humans manage **Triage** and the gate.
- **QA-only:** Testers run validation protocols on their own board and return pass/fail verdicts.

Factories connect through declared **peers** (`review`, `handoff`, `notify`, `wait`) so completed work flows across teams with full audit trails—whether written in Python or designed on Studio's Fleet canvas.

![The Fleet Manager Design page: the fleet graph with the configured flow and the review relationships in amber](assets/fleet-design.png)

Start with [Fleet design & SDLC](fleet-design.md) and [Fleet Manager](fleet.md).

---

## Install

Requires **Python 3.9 or newer**. The core library uses the Python standard library only—no external dependencies are needed for flows, agents, harnesses, or factories:

```bash
pip install circuitflow
```

Install optional extras only for Postgres-backed boards or third-party framework dialects (CircuitFlow and Circuitry Studio can generate, run, or import workflows in the frameworks your team already runs):

```bash
pip install "circuitflow[langgraph]"   # LangGraph lane graphs
pip install "circuitflow[adk]"         # Google ADK workflows as lane bodies
pip install "circuitflow[maf]"         # Microsoft Agent Framework
pip install "circuitflow[openai]"      # OpenAI Agents SDK
pip install "circuitflow[beeai]"       # IBM BeeAI (Python >=3.11,<3.14)
pip install "circuitflow[crewai]"      # CrewAI (Python >=3.10,<3.14)
pip install "circuitflow[llama]"       # LlamaIndex Workflows
pip install "circuitflow[strands]"     # Strands Agents (graph)
pip install "circuitflow[postgres]"    # Postgres-backed boards
```

To install from source, clone the repository and run `pip install -e .` (or `pip install -e ".[langgraph,postgres]"` with your chosen extras).

---

## Documentation map

### Getting started

- [Tutorial](tutorial.md) — build and run your first `@flow`, `@agent`, and `@harness`
- [Examples](examples.md) — complete runnable programs

### Software factory

- [Factory](factory.md) — boards, stations, lanes, human gates, and framework lane bodies
- [Board](board.md) — ticket lifecycle (`queued → in progress → review → approved/shipped`) and Triage
- [Issues](issues.md) — connecting Jira and GitHub issue tracking
- [Fleet design & SDLC](fleet-design.md) — multi-team architecture, epics, release trains, and QA gates
- [Fleet Manager](fleet.md) — operator guide: keys, permissions, UI pages, and deployment

### Agents and workflows

- [Agents](agents.md) — `@agent`, prompts, tools, [delegation](agents.md#delegating-to-other-agents), [guardrails](agents.md#guardrails), and [sessions/memory](agents.md#sessions-and-memory)
- [Harness](harness.md) — `@harness`, briefs, project tools, exit ops, compaction, and [sandboxing](sandbox.md)
- [Voice](voice.md) — speech-to-speech agents, turn-taking, mic loop, and provider adapters
- [Flows](flows.md) — `@flow`, branching, loops, retries, and Studio sync
- [Framework dialects](dialects.md) — running LangGraph, ADK, Microsoft Agent Framework, OpenAI Agents, BeeAI, CrewAI, LlamaIndex, and Strands inside factory lanes
- [Procedures](procedures.md) — `@proc`, tool schemas, and when agents should call them
- [Node functions](nodes.md) — built-in functions behind workflow nodes (HTTP, files, pauses, OCR, images, docs)

### Models and knowledge

- [Models](models.md) — bindings, providers, env credentials, CLI agents, [costs/limits](models.md#costs-and-limits), and windows
- [Knowledge](knowledge.md) — stores, [vector engines](knowledge.md#vector-engines-you-can-plug-in), and RAG gateways

### In production

- [In production](enterprise.md) — run records, [approval pauses](enterprise.md#human-approval-pauses), [schedules](enterprise.md#schedule-runner), [retries](enterprise.md#reliability-kwargs), [streaming](enterprise.md#streaming), [evals](enterprise.md#testing-and-evaluating), [telemetry](enterprise.md#telemetry), and [serving/workers](enterprise.md#deploying-apis-and-workers)
- [Deploying](deploy.md) — Circuitry cloud machines and deploying to AWS, GCP, Azure, or Kubernetes
- [Logging](logging.md) — opt-in logging to console, files, JSON, databases, or cloud sinks
- [Debugging](debugging.md) — Studio breakpoints, run logs, and CLI event tracing

### Safety and governance

- [Safety and governance](safety.md) — secrets, board roles, OIDC, [guardrails and sandboxing](safety.md#guardrails-and-sandboxing), and audit
- [Sandboxing](sandbox.md) — containing shell execution with Docker, OS sandboxes, or remote services

### Reference

- [API](api.md) — every public symbol and the stability guarantee
- [CLI reference](cli.md) — `run`, `resume`, `schedule`, `runs`, `inspect`, `graph`, `new`, `deploy`
- [Coming from other frameworks](migration.md) — mapping LangGraph, CrewAI, and other frameworks to CircuitFlow
