# CircuitFlow

[![MIT licence](https://img.shields.io/badge/licence-MIT-green)](LICENSE)

**CircuitFlow** is an agentic orchestration library for Python: build AI harnesses for coding pipelines and business-process automation, with a ticket board driving plan → build → validate → review behind a human gate. The Python file is the artifact of record; Circuitry Studio is its live, two-way diagram.

```bash
pip install circuitflow
```

## A workflow is plain Python

No builder, no state schema, no `compile()` step: `@flow` marks the entry function and the body *is* the execution — calls are steps, `if` is a branch, `return` ends it. Graph-builder frameworks (LangGraph's `StateGraph`, ADK's `Workflow`) are generated dialects you choose when you want their runtime; the native file never pays for the ceremony.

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
circuitflow inspect <run-id>                           # one run, every node event
python triage.py                                       # same flow, no record
```

Open the same file in [Circuitry Studio](https://www.circuitry.dev) and it appears as a diagram beside the code — two-way editable: edit in the workflow editor or the code editor and the other view follows.

## The pieces

Eight of them carry the whole design:

| Piece | What it is |
|---|---|
| `@flow` | The workflow itself: functions are steps, calls are edges, `if` is a branch, `return` ends it. |
| `@agent` | One model step: docstring prompt, tools, knowledge, structured result — any provider, including CLI coding assistants. |
| `@harness` | A coding agent as a step: a project folder, file and shell tools, a standing brief, named exit operations. |
| `@factory` | The plant over a board: specs and tickets in, parallel stations build/validate/review, a human gate, then integrate/release. |
| `@station` / `@manager` | A harness with a role brief (plan, build, validate, …); the manager allocates lanes and order, the lib validates the plan. |
| `@proc` / `@tool` | A workflow or plain function exposed as an agent-callable tool. |
| `model=` | Which model answers: hosted API, local Ollama, or a CLI coding assistant such as `claude-code` or `opencode` (with fallbacks). |
| `board` | Where tickets live: sqlite locally by default, Postgres, GitHub Issues or Jira when wired. |

## The factory is plain Python

```python
from circuitflow import factory

CONFIG = {
    "models": {
        "claude-code": {"provider": "cli", "cli": "claude-code",
                        "model": "claude-opus-5-5", "effort": "high"},
        "opencode": {"provider": "cli", "cli": "opencode",
                     "model": "opencode-go/kimi-k3.1-pro", "effort": "deep"},
    }
}

release_factory = factory(
    board="local", board_project="OPS", project="/path/to/your-project", model="claude-code",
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

Standalone, `serve()` serves the ticket board itself in the browser — the same board as Circuitry's, served by the Python process:

![The factory board served by serve()](docs/assets/served-board.png)

Alternatively, you can design in Circuitry Studio and it will generate
the code: the factory canvas holds the plant as nodes — Intake, stations,
the human gate, post-gate steps — two-way with the file above.

![The release factory designed in Circuitry Studio](docs/assets/release-factory.png)

`serve()` is the plant: claim, allocate, walk, gate — a batch parked at the gate never stops intake. `once()` is the one-batch CI form. Tune any station with `@station(role=...)`; roles are `plan`, `build`, `validate`, `review`, `security`, `visualqa`, `integrate`, `retro`, `deploy`, `release-pr`.

## Many factories, one estate

One factory per team or platform; the **Fleet Manager** looks after the
estate — the lead's or manager's dashboard for health, attention, the
cross-factory board and the approvals. Teams are manned, autonomous,
hybrid, or QA-only (testers with their own board); **peers** connect the
factories so work flows between teams — a backend release hands off to
iOS and Android, a reviewer's grant releases, QA returns verdicts. Design
the architecture (Fleet canvas) and each pipeline (factory canvas) in
Circuitry Studio; CircuitFlow generates the Python, and the generated
code reads back into the canvas. See [docs/fleet.md](docs/fleet.md).

## It runs on its own

The decorators are real runtime objects, and the core is standard-library only — a generated file runs anywhere Python does: your laptop, a server, a container. The file names the *role* of each integration; a `CONFIG` block at the top names the engine underneath it:

```python
CONFIG = {
    "models": {"llm": {"provider": "openai", "model": "gpt-4o-mini", "key": "OPENAI_API_KEY"}},
    "stores": {"kb":  {"engine": "chroma", "path": ".index"}},
    "db":     {"engine": "sqlite", "file": "tickets.db"},
}
```

so the same code binds sqlite or Postgres, a local index or a hosted one — a binding change, not a code edit. Credentials come from the environment, UI steps fall back to terminal prompts, and extras are lazy: using a family drags in only its backend, otherwise the error names the exact `pip install circuitflow[extra]`.

Enterprise machinery lives behind the runner, never as ceremony in the file: runs are recorded and inspectable (`circuitflow runs` / `inspect`, above), human approvals park and resume, `@schedule` functions fire from a runner loop, retries/timeouts/idempotency keys sit on the calls that need them, telemetry exports as OpenTelemetry spans, and webhook flows serve in six dialects behind a token or your own auth hook — each switched on where you launch, none of it a line in the flow file ([In production](docs/enterprise.md)).

## Existing frameworks

CircuitFlow stands on its own — it needs no other framework — but it integrates with the ones already in place:

- LangGraph
- ADK (Google)
- Microsoft Agent Framework
- OpenAI Agents
- BeeAI
- CrewAI
- LlamaIndex Workflows
- Strands

Use their workflow as one step inside a CircuitFlow flow or factory, add CircuitFlow's board, harness and node functions around it, or generate the same workflow back into that framework's code. A webhook-start flow likewise becomes an API endpoint in your framework's idiom — FastAPI, Flask, Django, Starlette, Lambda or stdlib — via `circuitflow.serve`.

[Circuitry Studio](https://www.circuitry.dev) is useful for working with CircuitFlow or with any of these frameworks: open the file (CircuitFlow or theirs) and its graph displays beside the code, two-way editable, your builder calls unchanged.

## Inside Circuitry Studio

Studio is the visual half: draw the workflow and it generates working Python for your target dialect; select a node and its code is selected, put the cursor in the code and the node is selected. The generated Python runs in the same runner and debugger as any Python document in the IDE — Pyodide in the browser or the bundled interpreter on device. Its factory builds software from specs in parallel, validating the work and running checks before it reaches human review.

## Install

Python 3.9 or newer. The core install above is the whole library — flows, agents, harness, factories. Extras only for what you use:

- **Frameworks** — `[langgraph]` `[adk]` `[maf]` `[openai]` `[beeai]` (Python ≥3.11,<3.14) `[crewai]` (≥3.10,<3.14) `[llama]` `[strands]`
- **Serving** — `[serve]` (FastAPI) `[flask]` `[django]` `[starlette]` (Lambda and stdlib need none)
- **Backends and families** — `[postgres]` `[images]` `[db]` `[docs]` `[vision]` `[tovec]` `[stores]` `[qdrant]` `[pgvector]` `[otel]`

From source: clone this repository and `pip install -e .` (extras the same way).

## Docs

Feature-first, in the order you'd reach for them:

- [Tutorial](docs/tutorial.md) — your first factory, step by step
- **Software factory** — [Factory](docs/factory.md) · [Board](docs/board.md) · [Issues](docs/issues.md) · [Fleet Manager](docs/fleet.md) · [Fleet design & SDLC](docs/fleet-design.md)
- **Agents and workflows** — [Agents](docs/agents.md) · [Harness](docs/harness.md) · [Flows](docs/flows.md) · [Procedures](docs/procedures.md) · [Node functions](docs/nodes.md)
- **Models and knowledge** — [Models](docs/models.md) · [Knowledge](docs/knowledge.md)
- **In production** — [run records and enterprise features](docs/enterprise.md) · [Deploying](docs/deploy.md) · [Logging](docs/logging.md) · [Debugging](docs/debugging.md)
- **Safety and governance** — [Safety](docs/safety.md)
- **Reference** — [API at a glance](docs/api.md) · [CLI reference](docs/cli.md) · [Coming from other frameworks](docs/migration.md) · [Examples](docs/examples.md)

These pages live in this repository; Circuitry's user help carries the same pages at <https://www.circuitry.dev/docs/circuitflow>, so the two never describe different software.

## Author

CircuitFlow and [Circuitry Studio](https://www.circuitry.dev) are created by John Wylie. For commercial discussions, or if you would like help applying them to a project, reach me on [LinkedIn](https://www.linkedin.com/in/jowylie/).

## Licence

MIT.
