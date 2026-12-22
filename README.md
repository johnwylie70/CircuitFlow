# CircuitFlow

[![PyPI version](https://img.shields.io/pypi/v/circuitflow.svg)](https://pypi.org/project/circuitflow/)
[![CI](https://github.com/johnwylie70/CircuitFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/johnwylie70/CircuitFlow/actions/workflows/ci.yml)
[![MIT licence](https://img.shields.io/badge/licence-MIT-green)](https://github.com/johnwylie70/CircuitFlow/blob/main/LICENSE)

**CircuitFlow** is an agentic workflow library and a **ready-made AI harness automation platform** — plain Python functions you own, with no graph boilerplate.

Start small with `@flow` and `@agent` functions in a single script, spin up a **deployable software factory** on your own machine to turn tickets into reviewed PRs, or scale to a multi-team fleet with shared boards, human approval gates, and centralized governance. Everything is **100% customizable Python** you own—and if you prefer visual design, **[Circuitry Studio](https://www.circuitry.dev)** is an editor that supports visual modeling and generates CircuitFlow code, syncing both ways with the same files.

```bash
pip install circuitflow
```

> **[Documentation](docs/index.html) · [Tutorial](docs/tutorial.html) · [Examples](docs/examples.html) · [Queues & workers](docs/queues.html)**

---

## Why CircuitFlow

- **Plain Python, zero graph boilerplate:** No `StateGraph` builders, state schemas, or `compile()` steps. `@flow` marks an entry function; calls are steps, `if` is a branch, `for` is a loop, and `return` ends the run.
- **Connect to everything, out of the box:** Hundreds of services — Google, Slack, GitHub, Stripe, Notion, HubSpot — as one-line `api(...)` calls from a catalogue you can PR to. The connector is plain Python you own; adding a service is a spec file, not an integration project. See [Service connectors](docs/services.html) and [browse the catalogue](https://johnwylie70.github.io/circuitry-services/).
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

- **Fleet Manager:** Coordinate multiple factories (across services, platforms, or dedicated QA labs) from one control plane for health, cross-factory routing, peer reviews, and release approvals. See [Fleet design & SDLC](docs/fleet-design.html) and [Fleet Manager](docs/fleet.html).
- **Shared boards & issue trackers:** Switch from local SQLite to Postgres (`pip install circuitflow[postgres]`) for multi-replica atomic claims, and mirror Jira or GitHub issues directly into factory lanes ([Issues](docs/issues.html)).
- **Production runtime built in:** Run records, human pause/resume, `@schedule` cron jobs, named durable queues with workers, retries/timeouts, OpenTelemetry spans, sandboxed shells, and webhook serving (FastAPI, Flask, Django, Starlette, Lambda, stdlib) switch on at launch without cluttering your flow code ([In production](docs/enterprise.html)).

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

The factory is built from reusable mechanics — `Worktree`, `Gate`, `Budget`, `Board`, `Station` and the deterministic allocation helpers — usable directly in any flow or script. See [Building your own pipeline](docs/custom-pipelines.html).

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

**Full documentation: [docs/index.html](docs/index.html)** — or browse by topic:

- [Tutorial](docs/tutorial.html) — build and run your first `@flow`, `@agent`, and `@harness` · [Taking an agent to production](docs/agent-lifecycle.html) — the team playbook
- **Software factory:** [Factory](docs/factory.html) · [Board](docs/board.html) · [The ticket's journey](docs/journey.html) · [Recipes](docs/recipes.html) · [Issues](docs/issues.html) · [Fleet design & SDLC](docs/fleet-design.html) · [Fleet Manager](docs/fleet.html)
- **Agents & workflows:** [Agents](docs/agents.html) · [Harness](docs/harness.html) · [Voice](docs/voice.html) · [Flows](docs/flows.html) · [Worktrees](docs/worktrees.html) · [Framework dialects](docs/dialects.html) · [Procedures](docs/procedures.html) · [Node functions](docs/nodes.html) · [Service connectors](docs/services.html) · [Building your own pipeline](docs/custom-pipelines.html)
- **Models & knowledge:** [Models](docs/models.html) · [Knowledge](docs/knowledge.html)
- **In production:** [In production](docs/enterprise.html) · [Durable runs](docs/runs.html) · [Schedules & jobs](docs/scheduling.html) · [Queues & workers](docs/queues.html) · [Gates](docs/gates.html) · [Budgets](docs/budget.html) · [Serving APIs & workers](docs/serving.html) · [Deploying](docs/deploy.html) · [Logging](docs/logging.html) · [Debugging](docs/debugging.html)
- **Evaluation & observability:** [Evaluating your agent](docs/evaluating-agents.html) · [Judges](docs/judges.html) · [Evals](docs/evals.html) · [Checking your agent is safe](docs/checking-agent-safety.html) · [Safety Evals](docs/safety-evals.html) · [Monitoring your first agent](docs/monitoring-agents.html) · [Observability](docs/observability.html) · [Integrations](docs/integrations.html)
- **Safety & governance:** [Guardrails](docs/guardrails.html) · [Safety](docs/safety.html) · [Sandboxing](docs/sandbox.html)
- **Reference:** [API Reference](docs/api.html) · [CLI reference](docs/cli.html) · [Coming from other frameworks](docs/migration.html) · [Examples](docs/examples.html)

---

## Author

CircuitFlow and [Circuitry Studio](https://www.circuitry.dev) are created by John Wylie. For commercial discussions or help applying them to a project, connect on [LinkedIn](https://www.linkedin.com/in/jowylie/).

## Licence

MIT.
