# CircuitFlow docs

**CircuitFlow is the AI stack for Python** — build agents and workflows as Python functions, prove them with built-in evals, fine-tune open models on your data, and run a ready-made software factory that turns tickets into reviewed PRs.

- **Write functions, not graphs.** Start with `@flow` and `@agent` in one script; prove them with evals; fine-tune when prompts plateau; run locally, on a server, or in a browser.
- **Grow into a software factory.** Parallel lanes in git worktrees, loopbacks and human approval gates — then a multi-team fleet with shared boards, Jira/GitHub integration, and centralized governance.
- **Fully customizable Python.** Or design visually in **Circuitry Studio** — the same files, synced both ways.

**MLOps is built in, and nothing is locked in** — evals, fine-tuning, serving, telemetry and governance ship in the library, and every default is a hook for the system you already run.

**Connect to everything:** hundreds of services — Google Sheets, Slack, GitHub, Stripe, Twilio — as one-line `api(...)` calls from an open catalogue that grows by PR. [Browse & search it](https://johnwylie70.github.io/circuitry-services/); see [Service connectors](services.md).

```bash
pip install circuitflow
```

---

## 1. Workflows are just Python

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

## Two ways to start: Circuitry Studio (optional) or code

```text
Circuitry Studio (optional)                 Code-first
draw / run / try models in editor           pip install circuitflow
             │                                       │
             └──── generate / export Python ─────────┘
                              │
                    CircuitFlow Python file  ← two-way editable in Studio
                              │
             evals → monitoring → safety → production rollout
```

- **In Circuitry Studio** you can model workflows and factories on the canvas,
  run them in the editor, try different models in the workflow editor and
  watch the outputs/Run Log. When ready, generate/export the Python file (or
  edit the code — the canvas and Python sync two-way).
- **The Python file is the release artifact** used by evals, monitoring, CI
  and deployment. See [Taking an agent to production](agent-lifecycle.md) for
  the team journey from prototype to production evaluation.
- **Trying models in the editor is exploration**; save the customer questions
  that matter as a dataset and turn the comparison into a repeatable,
  CI-gated eval — see [Evaluating your agent](evaluating-agents.md).

---

## 2. Evals first; fine-tune when a prompt isn't enough

Evals check whether your chosen model gets it right; when prompt tweaks plateau, the same cases can train the model. Fine-tuning takes evals, support conversations or a domain corpus, trains an open model locally, on Circuit Clusters, or on self-hosted servers, and gates the result on a held-out scorecard before you use it:

```python
from circuitflow_finetune import fine_tune

job = fine_tune(
    name="support-triage",
    base="auto",                  # picks an open model that fits the target
    data="evals/support.csv",     # evals, conversations, or a corpus
    recipe="sft",                 # sft · domain · dpo
    target="auto",
)
job.plan()      # data check, model shortlist, time and cost
job.run()       # trains where the compute is
job.evaluate()  # base vs tuned on held-out cases
job.package()    # serve, or export to GGUF / WASM for any device
```

The tuned model is a portable artifact: it registers as a normal model binding (`@agent(model="support-triage")`), serves from Ollama/llama.cpp/vLLM, or runs in the browser via WebAssembly.

Start with [Fine-tuning a model](fine-tuning.md), the data shapes in [Training data](training-data.md), and the deploy paths in [Portable models](portable-models.md).

---

## 3. Deployable software factories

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

## 4. Scale to a multi-factory platform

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

To install from source, clone the repository and run `pip install -e .` (or `pip install -e ".[langgraph,postgres]"` with your chosen extras). For OpenTelemetry tracing and metrics, add the `otel` extra: `pip install "circuitflow[otel]"`.

---

## Documentation map

### Getting started

- [Tutorial](tutorial.md) — build and run your first `@flow`, `@agent`, and `@harness`
- [Examples](examples.md) — complete runnable programs
- [Taking an agent to production](agent-lifecycle.md) — the team playbook: optional Circuitry Studio Step 0 → code baseline → offline eval gates → pre-deploy readiness → staged rollout → production monitoring, sampled online evaluation, incidents and feedback

### Agents and workflows

- [Agents](agents.md) — `@agent`, prompts, tools, [delegation](agents.md#delegating-to-other-agents), [guardrails](agents.md#guardrails), and [sessions/memory](agents.md#sessions-and-memory)
- [Harness](harness.md) — `@harness`, briefs, project tools, exit ops, compaction, and [sandboxing](sandbox.md)
- [Voice](voice.md) — speech-to-speech agents, turn-taking, mic loop, and provider adapters
- [Flows](flows.md) — `@flow`, branching, loops, retries, and Studio sync
- [Worktrees](worktrees.md) — isolated git checkouts with symlink / copy-on-write / copy onboarding for parallel work
- [Framework dialects](dialects.md) — running LangGraph, ADK, Microsoft Agent Framework, OpenAI Agents, BeeAI, CrewAI, LlamaIndex, and Strands inside factory lanes
- [Procedures](procedures.md) — `@proc`, tool schemas, and when agents should call them
- [Node functions](nodes.md) — built-in functions behind workflow nodes (HTTP, files, pauses, OCR, images, docs)
- [Building your own pipeline](custom-pipelines.md) — compose boards, stations, worktrees, gates, budgets and allocation helpers without the factory preset

### Software factory

- [Factory](factory.md) — boards, stations, lanes, human gates, and framework lane bodies
- [Board](board.md) — ticket lifecycle (`queued → in progress → review → approved/shipped`) and Triage
- [The ticket's journey](journey.md) — one ticket from tracker to shipped: the trail, peers, send-backs with comments, and the Fleet Manager
- [Recipes](recipes.md) — starting points to customize: triage factory, QA lab, release train, spec split
- [Issues](issues.md) — connecting Jira and GitHub issue tracking
- [Fleet design & SDLC](fleet-design.md) — multi-team architecture, epics, release trains, and QA gates
- [Fleet Manager](fleet.md) — operator guide: keys, permissions, UI pages, and deployment

### MLOps

- [The improvement loop](improvement-loop.md) — tutorial: run an eval, iterate, auto-compare with previous runs, prove improvement or regression, fine-tune when prompts plateau, promote/rollback, and let a coding agent drive it
- [MLOps coverage](mlops.md) — reference: what is tracked automatically (model versions, promotions, evals, costs, pricing), the local SQLite ledger and the hooks to bring your own store, price source or tracker

### Models and knowledge

- [Models](models.md) — bindings, providers, env credentials, CLI agents, [costs and budgets](models.md#costs-and-budgets), versioned tuned models, and windows
- [Knowledge](knowledge.md) — stores, [vector engines](knowledge.md#vector-engines-you-can-plug-in), and RAG gateways

### Evaluation and observability

- [Evaluating your agent](evaluating-agents.md) — customer-question dataset walkthrough, first eval, kinds of evals, frontier→review→internal-model benchmark, CI gate
- [Judges](judges.md) — what "correct" means: the deterministic-to-LLM judge ladder, judge-model choice, calibration and flakiness
- [Evals](evals.md) — evaluation API reference: datasets, `evaluate`/`evaluate_async`/`evaluate_repeated`, metrics/reports, judges, `generate`/`load_review` benchmark workflow, CLI
- [Checking your agent is safe](checking-agent-safety.md) — safety probe walkthrough, guardrail measurement, continuous safety checks, red-teaming checklist
- [Safety Evals](safety-evals.md) — probe packs, detectors, `safety_judge`, guardrails API (`GuardBlocked`/`run_guards`) and `guardrail_eval`
- [Monitoring your first agent](monitoring-agents.md) — run records/logs → console traces → metrics → OTLP backends walkthrough
- [Observability](observability.md) — OpenTelemetry traces, metrics, configuration, propagation, log bridge and instrumentation reference
- [Integrations](integrations.md) — connector matrix for observability/APM backends, evaluation platforms, identity, trackers, boards, deploy targets, and log/SIEM sinks

### Fine-tuning

- [Fine-tuning a model](fine-tuning.md) — when prompts plateau: train an open model on evals, conversations or a corpus; the scorecard gate; compute targets; deploy
- [Hugging Face to browser chat](hf-to-browser-guide.md) — download a reference model, fine-tune it, export a measured GGUF quant, and host its own reference chat page
- [Training data](training-data.md) — record kinds (`completion`, `conversation`, `text`, `trace`, `preference`), sources, loss masking, splits and the data card
- [Portable models](portable-models.md) — a tuned model as a portable artifact: servers, containers, in-process, and WebAssembly in the browser

### In production

- [In production](enterprise.md) — [retries](enterprise.md#reliability-kwargs), [tests that don't call a real model](enterprise.md#testing-and-evaluating), and [telemetry](enterprise.md#telemetry)
- [Durable runs](runs.md) — run records (`runs`/`inspect`), [approval pauses](runs.md#human-approval-pauses), `resume` and the `RunStore` protocol
- [Schedules & jobs](scheduling.md) — `@schedule` timers and cron, `enqueue`/`worker`
- [Queues & workers](queues.md) — named queues, sources, worker flows (`@worker`), leases, retries, dead-letter and the worker loop
- [Gates](gates.md) — batch approval holds, decisions and waiting; distinct from in-run Park pauses
- [Budgets](budget.md) — token/spend caps with optional persistence, usable anywhere
- [Serving APIs & workers](serving.md) — six HTTP dialects, [auth hooks](serving.md#serving-apis-and-auth), [SSE streaming](serving.md#streaming) and `bundle`
- [Deploying](deploy.md) — Circuitry cloud machines and deploying to AWS, GCP, Azure, or Kubernetes
- [Logging](logging.md) — opt-in logging to console, files, JSON, databases, or cloud sinks
- [Debugging](debugging.md) — Studio breakpoints, run logs, and CLI event tracing

### Safety and governance

- [Guardrails](guardrails.md) — blocking validators at agent seams, built-in detectors (and their blind spots), and measuring guard behaviour
- [Safety and governance](safety.md) — secrets, board roles, OIDC, [guardrails and sandboxing](safety.md#guardrails-and-sandboxing), and audit
- [Sandboxing](sandbox.md) — containing shell execution with Docker, OS sandboxes, or remote services

### Reference

- [API Reference](api.md) — full generated reference: every public module, class, method, function and signature, plus the stability guarantee
- [CLI reference](cli.md) — `run`, `eval`, `resume`, `schedule`, `runs`, `inspect`, `graph`, `new`, `deploy`
- [Fine-tune API](finetune-api.md) — generated reference for `circuitflow_finetune`
- [Fine-tune CLI](finetune-cli.md) — generated `--help` reference for `circuitflow finetune …`
- [Coming from other frameworks](migration.md) — mapping LangGraph, CrewAI, and other frameworks to CircuitFlow
- [Terminology](terminology.md) — what the words mean: durable runs, lanes, stations, gates, harnesses, and the rest of the vocabulary
