# CircuitFlow

[![PyPI version](https://img.shields.io/pypi/v/circuitflow.svg)](https://pypi.org/project/circuitflow/)
[![CI](https://github.com/johnwylie70/CircuitFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/johnwylie70/CircuitFlow/actions/workflows/ci.yml)
[![MIT licence](https://img.shields.io/badge/licence-MIT-green)](https://github.com/johnwylie70/CircuitFlow/blob/main/LICENSE)

**CircuitFlow** is an agentic workflow library and a **ready-made AI harness automation platform** — plain Python functions you own, with no graph boilerplate.

Start small with `@flow` and `@agent` functions in a single script, spin up a **deployable software factory** on your own machine to turn tickets into reviewed PRs, or scale to a multi-team fleet with shared boards, human approval gates, and centralized governance. Everything is **100% customizable Python** you own—and if you prefer visual design, **[Circuitry Studio](https://www.circuitry.dev)** edits and generates the exact same files two-way.

```bash
pip install circuitflow
```

> **[Documentation](https://www.circuitry.dev/docs/circuitflow) · [Tutorial](https://www.circuitry.dev/docs/circuitflow/tutorial) · [Examples](https://www.circuitry.dev/docs/circuitflow/examples)**

---

## Why CircuitFlow

- **Plain Python, zero graph boilerplate:** No `StateGraph` builders, state schemas, or `compile()` steps. `@flow` marks an entry function; calls are steps, `if` is a branch, `for` is a loop, and `return` ends the run.
- **From local factory to automation platform:** Run a single factory locally on your laptop with a built-in SQLite board, or deploy connected factories across servers, containers, and Kubernetes with Postgres boards, Jira/GitHub sync, and Fleet Manager oversight.
- **Fully customizable—or visually designed:** Swap models, station prompts, sandboxes, or boards, and plug in the frameworks your team already runs—LangGraph, Google ADK, Microsoft Agent Framework, OpenAI Agents, IBM BeeAI, CrewAI, LlamaIndex Workflows, and Strands. Use Python directly, or design workflows and factories visually in Circuitry Studio with live two-way sync.

---

## 1. Plain-Python workflows

`@flow` adds no runtime ceremony—`python triage.py` executes the exact Python you see, and `circuitflow run` adds live event streaming and durable run records:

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

```bash
circuitflow run triage.py --input '{"ticket_id": 7}'   # traced, recorded
circuitflow runs                                       # list recorded runs
circuitflow inspect <run-id>                           # inspect every node event
python triage.py                                       # run directly without recording
```

Open the same file in [Circuitry Studio](https://www.circuitry.dev) to view and edit the diagram alongside the code—edits in either view update the other.

---

## 2. Deployable AI factories

A **factory** turns a ticket queue into an automated engineering pipeline (`plan → build → validate → review`), isolates parallel work in git worktrees, loops failed checks back with findings, and pauses at a human approval gate before integrating or deploying:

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

A single developer can run `release_factory.serve()` locally—the process hosts the ticket board directly in your browser (matching Circuitry's board). For CI, call `release_factory.once()` to run one batch and exit.

![The factory board served by serve()](https://raw.githubusercontent.com/johnwylie70/CircuitFlow/main/docs/assets/served-board.png)

Or design the pipeline visually on Circuitry Studio's factory canvas and export the same Python file:

![The release factory designed in Circuitry Studio](https://raw.githubusercontent.com/johnwylie70/CircuitFlow/main/docs/assets/release-factory.png)

Customize any station with `@station(role=...)` (`plan`, `build`, `validate`, `review`, `security`, `visualqa`, `integrate`, `retro`, `deploy`, `release-pr`), swap in your own hooks, or plug a third-party graph into any lane.

---

## 3. Scale into an automation platform

When you outgrow a single machine or team, the same code scales into a multi-factory platform without rewriting your workflows:

- **Fleet Manager:** Coordinate multiple factories (across services, platforms, or dedicated QA labs) from one control plane for health, cross-factory routing, peer reviews, and release approvals. See [Fleet design & SDLC](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/fleet-design.md) and [Fleet Manager](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/fleet.md).
- **Shared boards & issue trackers:** Switch from local SQLite to Postgres (`pip install circuitflow[postgres]`) for multi-replica atomic claims, and mirror Jira or GitHub issues directly into factory lanes ([Issues](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/issues.md)).
- **Production runtime built in:** Run records, human pause/resume, `@schedule` cron jobs, named durable queues with workers, retries/timeouts, OpenTelemetry spans, sandboxed shells, and webhook serving (FastAPI, Flask, Django, Starlette, Lambda, stdlib) switch on at launch without cluttering your flow code ([In production](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/enterprise.md)).

---

## The core building blocks

| Building block | Purpose |
|---|---|
| `@flow` | Plain-Python workflow orchestration: functions are steps, `if` branches, `for` loops. |
| `@agent` | Single model call with docstring prompt, tools, knowledge stores, and typed output—using API models, local Ollama, or CLI coding agents. |
| `@harness` | Headless coding-agent step scoped to a project folder with file/shell tools, a standing brief, and named exit operations. Cloud/local models run on CircuitFlow's managed turn loop with context compaction (the same agent harness as Circuitry Studio); CLI coding agents delegate to the CLI's own loop. |
| `factory` / `@factory` | Continuous plant over a ticket board with parallel lanes, worktrees, loopbacks, human gates, and release steps. |
| `@station` / `@manager` | Customizable station roles and lane-allocation policies inside a factory. |
| `@proc` / `@tool` | Expose any workflow or Python function as an agent-callable tool. |
| `FleetManager` | Multi-factory coordination, peer handoffs, review gates, and cross-team release tracking. |

---

## Framework interoperability

CircuitFlow stands on its own (standard-library core only), and also bridges cleanly with frameworks your team already runs:

- **LangGraph** — `StateGraph` nodes and conditional edges
- **Google ADK** — `Workflow` nodes over `ctx.state`
- **Microsoft Agent Framework** — `Executor` messages in a `WorkflowBuilder`
- **OpenAI Agents SDK** — code-orchestrated SDK agents with station tools
- **IBM BeeAI** — workflows routing by returned step name
- **CrewAI** — router methods on a `Flow[State]`
- **LlamaIndex Workflows** — `@step` methods routing by event type
- **Strands** — executors on a `GraphBuilder`

Embed an existing framework graph inside a CircuitFlow flow or factory lane, wrap CircuitFlow stations inside your existing graph, or export Studio designs into any of those dialects.

---

## Install

Requires **Python 3.9 or newer**. The core install covers flows, agents, harnesses, and factories with zero external dependencies:

```bash
pip install circuitflow
```

Add optional extras only for what you use:

- **Frameworks:** `[langgraph]` `[adk]` `[maf]` `[openai]` `[beeai]` (Python ≥3.11,<3.14) `[crewai]` (≥3.10,<3.14) `[llama]` `[strands]`
- **Serving:** `[serve]` (FastAPI) `[flask]` `[django]` `[starlette]` (Lambda and stdlib need no extra)
- **Backends & tools:** `[postgres]` `[images]` `[db]` `[docs]` `[vision]` `[tovec]` `[stores]` `[qdrant]` `[pgvector]` `[otel]` `[voice-local]`

From source: clone this repository and run `pip install -e .` (with extras as needed).

---

## Documentation

**Full documentation: [circuitry.dev/docs/circuitflow](https://www.circuitry.dev/docs/circuitflow)** — or browse by topic:

- [Tutorial](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/tutorial.md) — build and run your first `@flow`, `@agent`, and `@harness` · [Taking an agent to production](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/agent-lifecycle.md) — the team playbook
- **Software factory:** [Factory](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/factory.md) · [Board](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/board.md) · [The ticket's journey](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/journey.md) · [Recipes](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/recipes.md) · [Issues](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/issues.md) · [Fleet design & SDLC](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/fleet-design.md) · [Fleet Manager](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/fleet.md)
- **Agents & workflows:** [Agents](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/agents.md) · [Harness](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/harness.md) · [Voice](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/voice.md) · [Flows](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/flows.md) · [Framework dialects](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/dialects.md) · [Procedures](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/procedures.md) · [Node functions](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/nodes.md)
- **Models & knowledge:** [Models](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/models.md) · [Knowledge](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/knowledge.md)
- **In production:** [In production](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/enterprise.md) · [Durable runs](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/runs.md) · [Schedules & jobs](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/scheduling.md) · [Queues & workers](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/queues.md) · [Serving APIs & workers](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/serving.md) · [Deploying](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/deploy.md) · [Logging](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/logging.md) · [Debugging](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/debugging.md)
- **Evaluation & observability:** [Evaluating your agent](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/evaluating-agents.md) · [Judges](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/judges.md) · [Evals](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/evals.md) · [Checking your agent is safe](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/checking-agent-safety.md) · [Safety Evals](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/safety-evals.md) · [Monitoring your first agent](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/monitoring-agents.md) · [Observability](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/observability.md) · [Integrations](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/integrations.md)
- **Safety & governance:** [Guardrails](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/guardrails.md) · [Safety](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/safety.md) · [Sandboxing](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/sandbox.md)
- **Reference:** [API Reference](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/api.md) · [CLI reference](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/cli.md) · [Coming from other frameworks](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/migration.md) · [Examples](https://github.com/johnwylie70/CircuitFlow/blob/main/docs/examples.md)

---

## Author

CircuitFlow and [Circuitry Studio](https://www.circuitry.dev) are created by John Wylie. For commercial discussions or help applying them to a project, connect on [LinkedIn](https://www.linkedin.com/in/jowylie/).

## Licence

MIT.
