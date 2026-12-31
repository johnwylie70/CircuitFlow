# Cogerra

[![PyPI version](https://img.shields.io/pypi/v/cogerra.svg?style=flat)](https://pypi.org/project/cogerra/)
[![CI](https://github.com/johnwylie70/Cogerra/actions/workflows/ci.yml/badge.svg)](https://github.com/johnwylie70/Cogerra/actions/workflows/ci.yml)
[![MIT licence](https://img.shields.io/badge/licence-MIT-green)](https://github.com/johnwylie70/Cogerra/blob/main/LICENSE)

**Cogerra is the AI stack for Python — build agents and workflows as Python functions, prove them with built-in evals, fine-tune open models on your data, and run a ready-made software factory that turns tickets into reviewed PRs.**

**MLOps is built in, and nothing is locked in** — evals, fine-tuning, serving, telemetry and governance ship in the library, and every default is a hook for the system you already run.

- **Write functions, not graphs.** Start with `@flow` and `@agent` in a single script; prove them with evals and judges; fine-tune when prompts plateau; run locally, on servers, or in a browser.
- **Grow into a software factory.** Parallel lanes in git worktrees, loopbacks with findings and human approval gates — then a multi-team fleet with shared boards and centralized governance.
- **100% customizable Python.** Or design visually in **[Circuitry Studio](https://www.circuitry.dev)** — the same files, synced both ways.

```bash
pip install cogerra
```

> **Renamed from CircuitFlow.** New code should import from `cogerra`.
> Existing `from circuitflow import ...` imports and `CIRCUITFLOW_*` environment
> variables keep working through a compatibility shim for now.

> **[Cogerra product page](https://www.circuitry.dev/cogerra) · [Documentation](https://www.circuitry.dev/cogerra/docs) · [Tutorial](https://www.circuitry.dev/cogerra/tutorial) · [Examples](https://www.circuitry.dev/cogerra/examples) · [Fine-tuning a model](https://www.circuitry.dev/cogerra/fine-tuning)**

---

## Why Cogerra

- **Pure Python, zero graph boilerplate:** No `StateGraph` builders, state schemas, or `compile()` steps. `@flow` marks an entry function; calls are steps, `if` is a branch, `for` is a loop, and `return` ends the run.
- **Evals built in, and fine-tuned open models when prompts plateau:** Cases, judges, baseline diffs and CI gates are part of the library — and when a prompt tweak can't close the gap, the same evals become training data for a fine-tuned open model, with a held-out scorecard before you promote it ([Fine-tuning a model](https://www.circuitry.dev/cogerra/fine-tuning)).
- **MLOps built in, nothing locked in:** Model versions, promotions, eval history, automatic baselines and model pricing land in a zero-setup local SQLite ledger as a side effect of normal calls — pin or alias tuned models (`@prod`, `@2`), promote/rollback from the CLI, and swap the store, price source or hooks for your own tracker ([MLOps coverage](https://www.circuitry.dev/cogerra/mlops)).
- **Connect to everything, out of the box:** Hundreds of services — Google, Slack, GitHub, Stripe, Notion, HubSpot — as one-line `api(...)` calls from a catalogue you can PR to. The connector is Python code; adding a service is a spec file, not an integration project. See [Service connectors](https://www.circuitry.dev/cogerra/services) and [browse the catalogue](https://johnwylie70.github.io/circuitry-services/).
- **From local factory to automation platform:** Run a single factory locally on your laptop with a built-in SQLite board, or deploy connected factories across servers, containers, and Kubernetes with Postgres boards, Jira/GitHub sync, and Fleet Manager oversight.
- **Fully customizable—or visually designed:** Swap models, station prompts, sandboxes, or boards, and plug in the frameworks your team already runs—LangGraph, Google ADK, Microsoft Agent Framework, OpenAI Agents, IBM BeeAI, CrewAI, LlamaIndex Workflows, and Strands. Use Python directly, or design workflows and factories visually in Circuitry Studio with live two-way sync.

---

## 1. Plain-Python workflows

`@flow` adds no runtime ceremony—`python triage.py` executes the exact Python you see, and `cogerra run` adds live event streaming and durable run records:

```python
from cogerra import flow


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
cogerra run triage.py --input '{"ticket_id": 7}'   # traced, recorded
cogerra runs                                       # list recorded runs
cogerra inspect <run-id>                           # inspect every node event
python triage.py                                       # run directly without recording
```

Open the same file in [Circuitry Studio](https://www.circuitry.dev) to view and edit the diagram alongside the code—edits in either view update the other.

---

## 2. Evals first; fine-tune when a prompt isn't enough

Evals are Python too: cases, judges, reports and CI gates from `cogerra.evalkit` ([Evals](https://www.circuitry.dev/cogerra/evals)). They check whether a model gets it right; when a prompt tweak can't close the gap, the same eval cases become training data for a fine-tuned open model:

```python
from cogerra_finetune import fine_tune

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

Then use it like any other model binding: `@agent(model="support-triage")`. The tuned model is a portable artifact — run it on a server, in a container, or in the browser via WebAssembly. See [Fine-tuning a model](https://www.circuitry.dev/cogerra/fine-tuning), [Training data](https://www.circuitry.dev/cogerra/training-data) and [Portable models](https://www.circuitry.dev/cogerra/portable-models).

---

## 3. Deployable AI factories

A **factory** turns a ticket queue into an automated engineering pipeline (`plan → build → validate → review`), isolates parallel work in git worktrees, loops failed checks back with findings, and pauses at a human approval gate before integrating or deploying:

```python
from cogerra import factory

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

![The factory board served by serve()](https://raw.githubusercontent.com/johnwylie70/Cogerra/main/docs/assets/served-board.png)

Or design the pipeline visually on Circuitry Studio's factory canvas and export the same Python file:

![The release factory designed in Circuitry Studio](https://raw.githubusercontent.com/johnwylie70/Cogerra/main/docs/assets/release-factory.png)

Customize any station with `@station(role=...)` (`plan`, `build`, `validate`, `review`, `security`, `visualqa`, `integrate`, `retro`, `deploy`, `release-pr`), swap in your own hooks, or plug a third-party graph into any lane.

---

## 4. Scale into an automation platform

When you outgrow a single machine or team, the same code scales into a multi-factory platform without rewriting your workflows:

- **Fleet Manager:** Coordinate multiple factories (across services, platforms, or dedicated QA labs) from one control plane for health, cross-factory routing, peer reviews, and release approvals. See [Fleet design & SDLC](https://www.circuitry.dev/cogerra/fleet-design) and [Fleet Manager](https://www.circuitry.dev/cogerra/fleet).
- **Shared boards & issue trackers:** Switch from local SQLite to Postgres (`pip install cogerra[postgres]`) for multi-replica atomic claims, and mirror Jira or GitHub issues directly into factory lanes ([Issues](https://www.circuitry.dev/cogerra/issues)).
- **Production runtime built in:** Run records, human pause/resume, `@schedule` cron jobs, named durable queues with workers, retries/timeouts, OpenTelemetry spans, sandboxed shells, and webhook serving (FastAPI, Flask, Django, Starlette, Lambda, stdlib) switch on at launch without cluttering your flow code ([In production](https://www.circuitry.dev/cogerra/enterprise)).

---

## The core building blocks

| Building block | Purpose |
|---|---|
| `@flow` | Plain-Python workflow orchestration: functions are steps, `if` branches, `for` loops. |
| `@agent` | Single model call with docstring prompt, tools, knowledge stores, and typed output—using API models, local Ollama, or CLI coding agents. |
| `@harness` | Headless coding-agent step scoped to a project folder with file/shell tools, a standing brief, and named exit operations. Cloud/local models run on Cogerra's managed turn loop with context compaction (the same agent harness as Circuitry Studio); CLI coding agents delegate to the CLI's own loop. |
| `factory` / `@factory` | Continuous plant over a ticket board with parallel lanes, worktrees, loopbacks, human gates, and release steps. |
| `@station` / `@manager` | Customizable station roles and lane-allocation policies inside a factory. |
| `@proc` / `@tool` | Expose any workflow or Python function as an agent-callable tool. |
| `FleetManager` | Multi-factory coordination, peer handoffs, review gates, and cross-team release tracking. |
| `fine_tune` | Turn evals, conversations or a corpus into a tuned open model — with a held-out scorecard — and deploy it anywhere. |

The factory is built from reusable mechanics — `Worktree`, `Gate`, `Budget`, `Board`, `Station` and the deterministic allocation helpers — usable directly in any flow or script. See [Building your own pipeline](https://www.circuitry.dev/cogerra/custom-pipelines).

---

## Framework interoperability

Cogerra stands on its own (standard-library core only), and also bridges cleanly with frameworks your team already runs:

- **LangGraph** — `StateGraph` nodes and conditional edges
- **Google ADK** — `Workflow` nodes over `ctx.state`
- **Microsoft Agent Framework** — `Executor` messages in a `WorkflowBuilder`
- **OpenAI Agents SDK** — code-orchestrated SDK agents with station tools
- **IBM BeeAI** — workflows routing by returned step name
- **CrewAI** — router methods on a `Flow[State]`
- **LlamaIndex Workflows** — `@step` methods routing by event type
- **Strands** — executors on a `GraphBuilder`

Embed an existing framework graph inside a Cogerra flow or factory lane, wrap Cogerra stations inside your existing graph, or export Studio designs into any of those dialects.

---

## Install

Requires **Python 3.9 or newer**. The core install covers flows, agents, harnesses, and factories with zero external dependencies:

```bash
pip install cogerra
```

Add optional extras only for what you use:

- **Frameworks:** `[langgraph]` `[adk]` `[maf]` `[openai]` `[beeai]` (Python ≥3.11,<3.14) `[crewai]` (≥3.10,<3.14) `[llama]` `[strands]`
- **Fine-tuning:** `[finetune]` — the light layer; trainer deps are installed per target (`[finetune-mlx]` on Apple Silicon, `[finetune-cuda]` on NVIDIA/ROCm, or inside the pinned cluster image)
- **Serving:** `[serve]` (FastAPI) `[flask]` `[django]` `[starlette]` (Lambda and stdlib need no extra)
- **Backends & tools:** `[postgres]` `[images]` `[db]` `[docs]` `[vision]` `[tovec]` `[stores]` `[qdrant]` `[pgvector]` `[otel]` `[voice-local]`

From source: clone this repository and run `pip install -e .` (with extras as needed).

---

## Documentation

**Full documentation: [circuitry.dev/cogerra/docs](https://www.circuitry.dev/cogerra/docs)** — or browse by topic:

- [Tutorial](https://www.circuitry.dev/cogerra/tutorial) — build and run your first `@flow`, `@agent`, and `@harness` · [Taking an agent to production](https://www.circuitry.dev/cogerra/agent-lifecycle) — the team playbook
- **Software factory:** [Factory](https://www.circuitry.dev/cogerra/factory) · [Board](https://www.circuitry.dev/cogerra/board) · [The ticket's journey](https://www.circuitry.dev/cogerra/journey) · [Recipes](https://www.circuitry.dev/cogerra/recipes) · [Issues](https://www.circuitry.dev/cogerra/issues) · [Fleet design & SDLC](https://www.circuitry.dev/cogerra/fleet-design) · [Fleet Manager](https://www.circuitry.dev/cogerra/fleet)
- **Agents & workflows:** [Agents](https://www.circuitry.dev/cogerra/agents) · [Harness](https://www.circuitry.dev/cogerra/harness) · [Voice](https://www.circuitry.dev/cogerra/voice) · [Flows](https://www.circuitry.dev/cogerra/flows) · [Worktrees](https://www.circuitry.dev/cogerra/worktrees) · [Framework dialects](https://www.circuitry.dev/cogerra/dialects) · [Procedures](https://www.circuitry.dev/cogerra/procedures) · [Node functions](https://www.circuitry.dev/cogerra/nodes) · [Service connectors](https://www.circuitry.dev/cogerra/services) · [Building your own pipeline](https://www.circuitry.dev/cogerra/custom-pipelines)
- **Models & knowledge:** [Models](https://www.circuitry.dev/cogerra/models) · [Knowledge](https://www.circuitry.dev/cogerra/knowledge)
- **Fine-tuning:** [Fine-tuning a model](https://www.circuitry.dev/cogerra/fine-tuning) · [Training data](https://www.circuitry.dev/cogerra/training-data) · [Portable models](https://www.circuitry.dev/cogerra/portable-models)
- **In production:** [In production](https://www.circuitry.dev/cogerra/enterprise) · [Durable runs](https://www.circuitry.dev/cogerra/runs) · [Schedules & jobs](https://www.circuitry.dev/cogerra/scheduling) · [Queues & workers](https://www.circuitry.dev/cogerra/queues) · [Gates](https://www.circuitry.dev/cogerra/gates) · [Budgets](https://www.circuitry.dev/cogerra/budget) · [Serving APIs & workers](https://www.circuitry.dev/cogerra/serving) · [Deploying](https://www.circuitry.dev/cogerra/deploy) · [Logging](https://www.circuitry.dev/cogerra/logging) · [Debugging](https://www.circuitry.dev/cogerra/debugging)
- **Evaluation & observability:** [Evaluating your agent](https://www.circuitry.dev/cogerra/evaluating-agents) · [Judges](https://www.circuitry.dev/cogerra/judges) · [Evals](https://www.circuitry.dev/cogerra/evals) · [Checking your agent is safe](https://www.circuitry.dev/cogerra/checking-agent-safety) · [Safety Evals](https://www.circuitry.dev/cogerra/safety-evals) · [Monitoring your first agent](https://www.circuitry.dev/cogerra/monitoring-agents) · [Observability](https://www.circuitry.dev/cogerra/observability) · [Integrations](https://www.circuitry.dev/cogerra/integrations) · [MLOps coverage](https://www.circuitry.dev/cogerra/mlops)
- **Safety & governance:** [Guardrails](https://www.circuitry.dev/cogerra/guardrails) · [Safety](https://www.circuitry.dev/cogerra/safety) · [Sandboxing](https://www.circuitry.dev/cogerra/sandbox)
- **Reference:** [API Reference](https://www.circuitry.dev/cogerra/api) · [CLI reference](https://www.circuitry.dev/cogerra/cli) · [Coming from other frameworks](https://www.circuitry.dev/cogerra/migration) · [Examples](https://www.circuitry.dev/cogerra/examples)

---

## Author

Cogerra and [Circuitry Studio](https://www.circuitry.dev) are created by John Wylie. For commercial discussions or help applying them to a project, connect on [LinkedIn](https://www.linkedin.com/in/jowylie/).

## Licence

MIT.
