# CircuitFlow docs

**CircuitFlow** is an agentic orchestration library for Python for building AI harnesses for coding pipelines or business process automation. Design Factories with a ticket management system or integrate with Jira or Github to automate fixes or implement features and have a pipeline that checks the work and ensures security and compliance is done on all work before a human review stage pending release.

You can also visually design, debug and test workflows and factories in Circuitry Studio if you prefer and it generates the code too.

```bash
pip install circuitflow
```

## A workflow is plain Python

No builder, no state schema, no `compile()` step: `@flow` marks the entry
function and the body *is* the execution — calls are steps, `if` is a
branch, `return` ends it. (Graph-builder frameworks like LangGraph make
you assemble a `StateGraph` object first; Circuitry generates that file
for you when you choose that dialect — the native file never pays for
the ceremony.)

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

Run it traced and recorded, then inspect the run afterwards
([In production](enterprise.md)):

```bash
circuitflow run triage.py --input '{"ticket_id": 7}'   # traced, recorded
circuitflow runs                                       # list recorded runs
circuitflow inspect <run-id>                           # one run, every node event
```

Open the same file in Circuitry Studio and it appears as a diagram beside
the code — two-way editable: edit in the workflow editor or the code
editor and the other view follows.

## The factory, designed visually, running as code

![The release factory designed in Circuitry Studio](assets/release-factory.png)

```python
from circuitflow import factory, station

CONFIG = {
    "models": {
        "claude-code": {"provider": "cli", "cli": "claude-code",
                        "model": "claude-opus-5-5", "effort": "high"},
        "opencode": {"provider": "cli", "cli": "opencode",
                     "model": "opencode-go/kimi-k3.1-pro", "effort": "deep"},
    }
}

release_factory = factory(
    board="jira", board_project="OPS", project="/path/to/your-project", model="claude-code",
    fallback_model="opencode",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=3, worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build", "review": "build"},
    gate="human",
    then=["integrate", "deploy", "release-pr"],
)

release_factory.serve()
```

Standalone, `serve()` serves the ticket board itself in the browser — the same board as Circuitry's, served by the Python process to manage the project:

![The factory board served by serve() in the browser](assets/served-board.png)

## Many factories, one estate

One factory serves one team or platform. A company runs many — backend on
a team server, iOS on a dev's machine, QA outsourced — and the **Fleet
Manager** looks after the estate: the project lead's or manager's
dashboard for health, attention, the cross-factory board and the
approvals, coordinating teams without opening each board.

Factories come in postures: **manned** (humans man the plan/build/
validate/review stations), **autonomous** (the plant claims and walks its
own backlog), **hybrid** (the plant claims Queued; humans hold Triage and
the gate), or **QA-only** — testers with their own board, taking slices
and sending verdicts back.

What connects them is **peers**: each factory declares the factories —
and the Fleet Manager — it collaborates with, and work flows along those
declarations. Backend's API release hands off to the iOS and Android
teams; a reviewer's grant releases the sender's work; QA pulls a slice
from each team and returns verdicts. The enterprise divides the work;
the peers carry it.

Both the architecture and the pipelines are designed visually in
Circuitry Studio and generated as plain Python: the Fleet canvas draws
factories and the typed flow between them (triggers, deploy targets,
review relationships), the factory canvas draws each pipeline — stations,
gate, then-steps, and the fleet comm nodes (send for review, wait for
factory, notify, hand off). The generated code is the contract in both
directions: the writer emits it, the reader parses it back.

![The Fleet Manager Design page: the fleet graph with the configured flow and the review relationships in amber](assets/fleet-design.png)

Start with [Fleet Manager](fleet.md) and [Fleet design & SDLC](fleet-design.md).

## Install

Python 3.9 or newer. The core library is standard-library only — this is
the whole install for flows, agents, the harness and factories:

```bash
pip install circuitflow
```

Framework dialects and database boards are optional extras, installed
only if you use them. The dialects are the integration surface:
CircuitFlow — and Circuitry Studio, which generates the code — works
with the agent/workflow frameworks a team already runs, legacy or
preferred. Generate a workflow directly in their dialect (two-way with
the canvas), run their graphs as factory lane bodies, or open their
existing files in Studio: LangGraph, ADK, Microsoft Agent Framework,
OpenAI Agents, BeeAI, CrewAI, LlamaIndex Workflows and Strands.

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

From source instead: clone this repository and run
`pip install -e .` (add the extras the same way, e.g.
`pip install -e ".[langgraph,adk,maf,openai,beeai,crewai,llama,strands,postgres]"`).

## Getting started

- [Tutorial](tutorial.md) — your first factory, step by step
- [Examples](examples.md) — complete runnable programs, each on its home page

## Software factory

Ship software with a team of agents: intake from your board, parallel
stations that plan/build/validate/review, and a human gate before release.

- [Factory](factory.md) — the plant: boards, stations, lanes, human
  gate, the served board, framework dialect lane bodies
- [Board](board.md) — how a ticket moves: queued → in progress → review →
  approved/shipped, and triage when it can't be resolved
- [Issues](issues.md) — Jira and GitHub tracking: connecting, credentials,
  and the mirror lanes
- [Fleet Manager](fleet.md) — many factories, one estate: the manager's
  dashboard, peers and reviews, the Design page, keys and policy
- [Fleet design & SDLC](fleet-design.md) — epics, release trains, QA
  gates: how the programme is designed and divided

## Agents and workflows

Build the agents and workflows the factory — and everything else — is
made of: model steps, coding-agent steps, plain-Python flows you can
reuse as tools, and what every canvas node compiles to.

- [Agents](agents.md) — `@agent`, prompts, tools, [delegation](agents.md#delegating-to-other-agents),
  [guardrails](agents.md#guardrails), [sessions and memory](agents.md#sessions-and-memory),
  knowledge, procedures
- [Harness](harness.md) — `@harness`, briefs, project tools, exit operations,
  sessions and compaction, [sandboxing](sandbox.md)
- [Voice](voice.md) — speech in, agent (with tools) answers, speech
  out; turn-taking/nudges, remote event callers, local mic loop,
  provider adapters, the realtime boundary
- [Flows](flows.md) — `@flow`, control, branches, loops and the retry edge
- [Procedures](procedures.md) — `@proc`, schemas, when an agent should call one
- [Node functions](nodes.md) — every processing function behind an
  exported workflow (HTTP, files, pauses, OCR, images, documents,
  integrations), how to call each, and its pip extra

## Models and knowledge

- [Models](models.md) — bindings, providers, credentials from the
  environment, CLI agents, [costs and limits](models.md#costs-and-limits)
  (budgets, fallbacks), windows
- [Knowledge](knowledge.md) — stores, [vector engines you can plug in](knowledge.md#vector-engines-you-can-plug-in),
  RAG gateways, wiring rules

## In production

- [In production](enterprise.md) — run records;
  [human approval pauses](enterprise.md#human-approval-pauses),
  [schedule runner](enterprise.md#schedule-runner),
  [reliability kwargs](enterprise.md#reliability-kwargs),
  [streaming](enterprise.md#streaming),
  [testing and evaluating](enterprise.md#testing-and-evaluating),
  [telemetry](enterprise.md#telemetry),
  [deploying: APIs, workers, bundles](enterprise.md#deploying-apis-and-workers)
- [Deploying](deploy.md) — Circuitry cloud machines, factories and APIs
  on your own cloud account
- [Logging](logging.md) — opt-in lib logging, examples-first: console,
  file, JSON, your database, event APIs, cloud sinks
- [Debugging](debugging.md) — Studio breakpoint debugging, the run log,
  and the opt-in lib logging

## Safety and governance

- [Safety and governance](safety.md) — secrets, access and approvals
  (board roles, OIDC), [guardrails and sandboxing](safety.md#guardrails-and-sandboxing),
  audit
- [Sandboxing](sandbox.md) — containing the harness shell: docker,
  OS-native backends per platform, sandbox services

## Reference

- [API](api.md) — every public name, one line each, plus the stability rule
- [CLI reference](cli.md) — run / resume / schedule / runs / inspect / graph / new
- [Coming from other frameworks](migration.md) — LangGraph, CrewAI and friends, mapped

---

These pages are the library's documentation and stand on their own: everything here works with the library alone, no Studio required. Circuitry's user help carries its own version at
<https://www.circuitry.dev/docs/circuitflow> — the same software described
for a reader who already has Circuitry open, so wording and context there
may differ slightly (canvas, panels, in-app runs) while the facts agree.
The docstrings in `src/circuitflow/` are the API source of truth; these
pages explain the same thing at the level of a task, with working
examples. The HTML pages beside them are generated from these markdown
files by `scripts/build_docs.py` — edit the `.md`, re-run the script,
commit both.
