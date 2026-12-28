# CircuitFlow

[![PyPI version](https://img.shields.io/pypi/v/circuitflow.svg)](https://pypi.org/project/circuitflow/)
[![CI](https://github.com/johnwylie70/CircuitFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/johnwylie70/CircuitFlow/actions/workflows/ci.yml)
[![MIT licence](https://img.shields.io/badge/licence-MIT-green)](https://github.com/johnwylie70/CircuitFlow/blob/main/LICENSE)

**CircuitFlow is the AI stack for Python — build agents and workflows as Python functions, prove them with built-in evals, fine-tune open models on your data, and run a ready-made software factory that turns tickets into reviewed PRs.**

**MLOps is built in, and nothing is locked in** — evals, fine-tuning, serving, telemetry and governance ship in the library, and every default is a hook for the system you already run.

- **Write functions, not graphs.** Start with `@flow` and `@agent` in a single script; prove them with evals and judges; fine-tune when prompts plateau; run locally, on servers, or in a browser.
- **Grow into a software factory.** Parallel lanes in git worktrees, loopbacks with findings and human approval gates — then a multi-team fleet with shared boards and centralized governance.
- **100% customizable Python.** Or design visually in **[Circuitry Studio](https://www.circuitry.dev)** — the same files, synced both ways.

```bash
pip install circuitflow
```

> **[CircuitFlow product page](https://www.circuitry.dev/circuitflow) · [Documentation](https://www.circuitry.dev/circuitflow/docs) · [Tutorial](https://www.circuitry.dev/circuitflow/tutorial) · [Examples](https://www.circuitry.dev/circuitflow/examples) · [Fine-tuning a model](https://www.circuitry.dev/circuitflow/fine-tuning)**

---

## Why CircuitFlow

- **Pure Python, zero graph boilerplate:** No `StateGraph` builders, state schemas, or `compile()` steps. `@flow` marks an entry function; calls are steps, `if` is a branch, `for` is a loop, and `return` ends the run.
- **Evals built in, and fine-tuned open models when prompts plateau:** Cases, judges, baseline diffs and CI gates are part of the library — and when a prompt tweak can't close the gap, the same evals become training data for a fine-tuned open model, with a held-out scorecard before you promote it ([Fine-tuning a model](https://www.circuitry.dev/circuitflow/fine-tuning)).
- **MLOps built in, nothing locked in:** Model versions, promotions, eval history, automatic baselines and model pricing land in a zero-setup local SQLite ledger as a side effect of normal calls — pin or alias tuned models (`@prod`, `@2`), promote/rollback from the CLI, and swap the store, price source or hooks for your own tracker ([MLOps coverage](https://www.circuitry.dev/circuitflow/mlops)).
- **Connect to everything, out of the box:** Hundreds of services — Google, Slack, GitHub, Stripe, Notion, HubSpot — as one-line `api(...)` calls from a catalogue you can PR to. The connector is Python code; adding a service is a spec file, not an integration project. See [Service connectors](https://www.circuitry.dev/circuitflow/services) and [browse the catalogue](https://johnwylie70.github.io/circuitry-services/).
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

## 2. Evals first; fine-tune when a prompt isn't enough

Evals are Python too: cases, judges, reports and CI gates from `circuitflow.evalkit` ([Evals](https://www.circuitry.dev/circuitflow/evals)). They check whether a model gets it right; when a prompt tweak can't close the gap, the same eval cases become training data for a fine-tuned open model:

```python
from circuitflow_finetune import fine_tune

job = fine_tune(
    name="support-triage",
    base="auto",                  # picks an open model that fits your hardware
    data="evals/support.csv",     # evals, support threads, or a domain corpus
    recipe="sft",                 # sft · domain · dpo
    target="auto",                # local compute, Circuit Clusters, or self-hosted servers
)
job.plan()      # data check, model shortlist, time and cost — before anything trains
job.run()       # trains where the compute is
job.evaluate()  # base vs tuned on held-out cases: the scorecard
job.package()    # serve, or export to GGUF / WASM for any device
```

Then use it like any other model binding: `@agent(model="support-triage")`. The tuned model is a portable artifact — run it on a server, in a container, or in the browser via WebAssembly. See [Fine-tuning a model](https://www.circuitry.dev/circuitflow/fine-tuning), [Training data](https://www.circuitry.dev/circuitflow/training-data) and [Portable models](https://www.circuitry.dev/circuitflow/portable-models).

---

## 3. Deployable AI factories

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

## 4. Scale into an automation platform

When you outgrow a single machine or team, the same code scales into a multi-factory platform without rewriting your workflows:

- **Fleet Manager:** Coordinate multiple factories (across services, platforms, or dedicated QA labs) from one control plane for health, cross-factory routing, peer reviews, and release approvals. See [Fleet design & SDLC](https://www.circuitry.dev/circuitflow/fleet-design) and [Fleet Manager](https://www.circuitry.dev/circuitflow/fleet).
- **Shared boards & issue trackers:** Switch from local SQLite to Postgres (`pip install circuitflow[postgres]`) for multi-replica atomic claims, and mirror Jira or GitHub issues directly into factory lanes ([Issues](https://www.circuitry.dev/circuitflow/issues)).
- **Production runtime built in:** Run records, human pause/resume, `@schedule` cron jobs, named durable queues with workers, retries/timeouts, OpenTelemetry spans, sandboxed shells, and webhook serving (FastAPI, Flask, Django, Starlette, Lambda, stdlib) switch on at launch without cluttering your flow code ([In production](https://www.circuitry.dev/circuitflow/enterprise)).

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
| `fine_tune` | Turn evals, conversations or a corpus into a tuned open model — with a held-out scorecard — and deploy it anywhere. |

The factory is built from reusable mechanics — `Worktree`, `Gate`, `Budget`, `Board`, `Station` and the deterministic allocation helpers — usable directly in any flow or script. See [Building your own pipeline](https://www.circuitry.dev/circuitflow/custom-pipelines).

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
- **Fine-tuning:** `[finetune]` — the light layer; trainer deps are installed per target (`[finetune-mlx]` on Apple Silicon, `[finetune-cuda]` on NVIDIA/ROCm, or inside the pinned cluster image)
- **Serving:** `[serve]` (FastAPI) `[flask]` `[django]` `[starlette]` (Lambda and stdlib need no extra)
- **Backends & tools:** `[postgres]` `[images]` `[db]` `[docs]` `[vision]` `[tovec]` `[stores]` `[qdrant]` `[pgvector]` `[otel]` `[voice-local]`

From source: clone this repository and run `pip install -e .` (with extras as needed).

---

## Documentation

**Full documentation: [circuitry.dev/circuitflow/docs](https://www.circuitry.dev/circuitflow/docs)** — or browse by topic:

- [Tutorial](https://www.circuitry.dev/circuitflow/tutorial) — build and run your first `@flow`, `@agent`, and `@harness` · [Taking an agent to production](https://www.circuitry.dev/circuitflow/agent-lifecycle) — the team playbook
- **Software factory:** [Factory](https://www.circuitry.dev/circuitflow/factory) · [Board](https://www.circuitry.dev/circuitflow/board) · [The ticket's journey](https://www.circuitry.dev/circuitflow/journey) · [Recipes](https://www.circuitry.dev/circuitflow/recipes) · [Issues](https://www.circuitry.dev/circuitflow/issues) · [Fleet design & SDLC](https://www.circuitry.dev/circuitflow/fleet-design) · [Fleet Manager](https://www.circuitry.dev/circuitflow/fleet)
- **Agents & workflows:** [Agents](https://www.circuitry.dev/circuitflow/agents) · [Harness](https://www.circuitry.dev/circuitflow/harness) · [Voice](https://www.circuitry.dev/circuitflow/voice) · [Flows](https://www.circuitry.dev/circuitflow/flows) · [Worktrees](https://www.circuitry.dev/circuitflow/worktrees) · [Framework dialects](https://www.circuitry.dev/circuitflow/dialects) · [Procedures](https://www.circuitry.dev/circuitflow/procedures) · [Node functions](https://www.circuitry.dev/circuitflow/nodes) · [Service connectors](https://www.circuitry.dev/circuitflow/services) · [Building your own pipeline](https://www.circuitry.dev/circuitflow/custom-pipelines)
- **Models & knowledge:** [Models](https://www.circuitry.dev/circuitflow/models) · [Knowledge](https://www.circuitry.dev/circuitflow/knowledge)
- **Fine-tuning:** [Fine-tuning a model](https://www.circuitry.dev/circuitflow/fine-tuning) · [Training data](https://www.circuitry.dev/circuitflow/training-data) · [Portable models](https://www.circuitry.dev/circuitflow/portable-models)
- **In production:** [In production](https://www.circuitry.dev/circuitflow/enterprise) · [Durable runs](https://www.circuitry.dev/circuitflow/runs) · [Schedules & jobs](https://www.circuitry.dev/circuitflow/scheduling) · [Queues & workers](https://www.circuitry.dev/circuitflow/queues) · [Gates](https://www.circuitry.dev/circuitflow/gates) · [Budgets](https://www.circuitry.dev/circuitflow/budget) · [Serving APIs & workers](https://www.circuitry.dev/circuitflow/serving) · [Deploying](https://www.circuitry.dev/circuitflow/deploy) · [Logging](https://www.circuitry.dev/circuitflow/logging) · [Debugging](https://www.circuitry.dev/circuitflow/debugging)
- **Evaluation & observability:** [Evaluating your agent](https://www.circuitry.dev/circuitflow/evaluating-agents) · [Judges](https://www.circuitry.dev/circuitflow/judges) · [Evals](https://www.circuitry.dev/circuitflow/evals) · [Checking your agent is safe](https://www.circuitry.dev/circuitflow/checking-agent-safety) · [Safety Evals](https://www.circuitry.dev/circuitflow/safety-evals) · [Monitoring your first agent](https://www.circuitry.dev/circuitflow/monitoring-agents) · [Observability](https://www.circuitry.dev/circuitflow/observability) · [Integrations](https://www.circuitry.dev/circuitflow/integrations) · [MLOps coverage](https://www.circuitry.dev/circuitflow/mlops)
- **Safety & governance:** [Guardrails](https://www.circuitry.dev/circuitflow/guardrails) · [Safety](https://www.circuitry.dev/circuitflow/safety) · [Sandboxing](https://www.circuitry.dev/circuitflow/sandbox)
- **Reference:** [API Reference](https://www.circuitry.dev/circuitflow/api) · [CLI reference](https://www.circuitry.dev/circuitflow/cli) · [Coming from other frameworks](https://www.circuitry.dev/circuitflow/migration) · [Examples](https://www.circuitry.dev/circuitflow/examples)

---

## Author

CircuitFlow and [Circuitry Studio](https://www.circuitry.dev) are created by John Wylie. For commercial discussions or help applying them to a project, connect on [LinkedIn](https://www.linkedin.com/in/jowylie/).

## Licence

MIT.
