# CircuitFlow

[![MIT licence](https://img.shields.io/badge/licence-MIT-green)](LICENSE)

**CircuitFlow** is an agentic orchestration library for Python for building AI harnesses for coding pipelines or business process automation. Design Factories with a ticket mamagement system or integrate with Jira or Github to automate fixes or implement features and have a pipeline that check the work and ensures security and compliance is done on all work before a human review stage pending release.

You can also visuallly design, debug and test workflows and factories in Circuitry Studio if you prefer and it generates the code too.

```bash
pip install circuitflow
```

## The pieces

Eight of them carry the whole design.

| Piece | What it is |
|---|---|
| `@agent` | An agent can talk to any LLM, with knowledge from a vector store or mcp tools |
| `@harness` | A coding agent as a step: a project folder, file and shell tools, a standing brief, and named operations to finish — complete, send back, file a ticket. Any model or CLI coding assistant behind it: Claude Code, OpenCode, a hosted model. |
| `@factory` | A high-level harness over a flow. It takes specs and tickets from your board — GitHub Issues, Jira, or the local board — builds them with harnesses in parallel, verifies the work and hands back what passed. A manager decides the lanes and the order; you assemble the rest from agents and stations for whatever workflow you run. |
| `@manager` | The factory's AI scheduler: reads the board and the spec tree, decides what work is ready, how many lanes, what goes on each, what to defer and why. The library validates the plan and creates the worktrees. |
| `@station` | A harness with a role brief — plan, build, validate, review. One workstation in a factory. |
| `@flow` | The workflow itself: calls are steps, `if` is a branch, `return` ends it. Agents, harnesses and factories are steps inside it. |
| `model=` | Which model answers: hosted, or a CLI coding assistant such as `claude-code` or `opencode`. |
| `board` | Where tickets live: sqlite on your machine by default, GitHub Issues or Jira when you wire one. |

A flow is a Python file. Functions are nodes, calls are edges, and the layout of the picture is kept in one block at the bottom that is safe to delete.

```python
from circuitflow import flow, agent

@agent(model="gpt-4o-mini")
def classify(ticket: dict) -> str:
    'Is this ticket urgent, normal or spam?'

@flow
def triage(ticket_id: str) -> dict:
    ticket = load_ticket(ticket_id)
    severity = classify(ticket)
    if severity == "urgent":
        page_oncall(ticket)
    else:
        queue(ticket)
    return {**ticket, "severity": severity}
```

`load_ticket`, `page_oncall` and `queue` are ordinary functions in the same file. Open the file in [Circuitry Studio](https://www.circuitry.dev) and the same program appears as a diagram, in the positions kept in the LAYOUT block. Edit the canvas and the code is patched; edit the code and the canvas follows. The canvas patches, it never rewrites.

## Design your own factory

Design a factory in Circutiry Studio IDE and it writes the code or configure the code direct, a factory is a pipeline that can take Specs and issues a drive it through a production loop checking and specialist agents validating other agents work and sending it back itself if not right. It can work in parallel and has a manager agent distributing to work in multiple production lines, you dont babysit a chat reporting back all its silly mistakes you review much more complete or finished work.

![The release factory designed in Circuitry Studio](docs/assets/release-factory.png)

```python
from circuitflow import factory, station

# Extra instructions to the review station
@station(role="review")
def review(work: dict) -> dict:
    'Use headless Playwright for visual review.'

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
    pipeline=["plan", "build", "validate", review],   # roles by name; the tuned station as itself
    loopbacks={"validate": "build", "review": "build"},
    gate="human",
    then=["integrate", "deploy", "release-pr"],
)

if __name__ == "__main__":
    release_factory.serve()      # the plant keeps running: claims, gates, feeds
```

Standalone, `serve()` serves the ticket board itself in the browser — the
same board as Circuitry's, served by the Python process to manage the project:

![The factory board served by serve() — specs, backlog, triage, queued, in progress, review, approved and shipped lanes](docs/assets/served-board.png)

Model this in Circuitry Studio and it writes the Python for you. Every node in
the picture is here — intake (`queue`), the loop (`serve()`), the stations
(`pipeline`), the loop-backs (`loopbacks`), the gate, Then (`then`) and the
report. `serve()` is a service: a batch parked at the gate does not stop intake.
`once()` is the CI mode. The roles are `plan`, `build`, `validate`, `review`,
`security`, `visualqa`, `integrate`, `retro`, `deploy` and `release-pr`, each
with an editable brief. A default manager allocates the lanes; declare
`@manager(...)` when its policy needs to say something specific. A role name in `pipeline` uses that role's default
station; the `@station` above is the tuned one, so it goes in the pipeline as
the function. That is the pattern for tuning any station — swap the role and
the instruction; a station can also take optional `before=`/`after=` hooks for
deterministic code around its session. The runner core and the served board
above are implemented; the Jira/GitHub adapters are the next slice — the
[factory page](docs/factory.md) has the station table, the hooks, the
status, and the rest of the API.

## It runs on its own

```bash
circuitflow run triage.py --input '{"ticket_id": 7}'   # traced, recorded
circuitflow runs                                       # list recorded runs
circuitflow inspect <run-id>                           # one run, every node event
python triage.py                                       # same flow, no record
```

The decorators are real runtime objects. The file names the **role** of each integration, and a CONFIG block at the top names the engine:

```python
CONFIG = {
    "db":    {"engine": "sqlite", "path": "tickets.db"},
    "store": {"engine": "chroma", "path": ".index"},
    "llm":   {"provider": "openai", "model": "gpt-4o-mini"},
}
```

so `db.query(...)`, `store.search(...)` and `llm.complete(...)` stay unchanged when you move from sqlite to Postgres, or from a local index to a hosted one — a binding change, not a code edit. Credentials come from the environment. UI nodes fall back to terminal prompts, and `to_langgraph()` compiles the same flow to a StateGraph when you want a graph engine's scheduling.

The core is pure standard library, so the file runs anywhere Python does: servers, laptops, Pyodide, phones. Extras are optional and load only for the families a file actually uses.

## It works alongside LangGraph

Already have LangGraph code? Open it and the graph displays. This file needs no circuitflow import and no changes:

```python
from langgraph.graph import StateGraph

g = StateGraph(TicketState)
g.add_node("fetch", fetch)
g.add_node("classify", classify)
g.add_edge("fetch", "classify")
g.add_conditional_edges("classify", route, ["notify", "archive"])
```

Nodes are recognised by what they do and re-typed on read, so the diagram is not a second copy of the file. Your builder calls stay yours, and the graph is read-only until you choose to co-edit.

The decorator names are shared across the ecosystem (`@flow` is Prefect's, `@tool` is LangChain's). circuitflow never confuses them: it reads which import each decorator came from, so files that use several libraries coexist. Import with a namespace when a file uses more than one:

```python
import circuitflow as cf

@cf.flow
def triage(ticket: dict) -> dict: ...
```

CircuitFlow is a sibling of [Pyctures](https://github.com/johnwylie70/pyctures) and [synths](https://github.com/johnwylie70/synths-py).

## Inside Circuitry Studio

[Circuitry Studio](https://www.circuitry.dev) is the agentic IDE built around this file format. Use it like any coding-agent harness — OpenCode, Claude Code and the rest — with local or cloud frontier models, for everyday engineering or graphic design. Its customisable **factory** builds software from specs in parallel, validating the code and running visual and compliance checks before handing it back.

For flows, Studio is the visual half. Draw the workflow and it generates working Python for each target: CircuitFlow flows, complemented LangGraph modules, and FastAPI or Flask endpoints when a flow starts from a webhook — with the target chosen in the editor header. The generated Python runs in the same runner and debugger as any other Python document in the IDE, whether that is Pyodide in the browser or the bundled interpreter on device.

Selection runs both ways: select a node and its code is selected; put the cursor in the code and the node is selected. A diagram becomes a readable API contract for stakeholders and a runnable program for the engineer, from one file.

## Install

Python 3.9 or newer; the core library is standard-library only:

```bash
pip install circuitflow
```

The dialects are the integration surface: CircuitFlow — and Circuitry
Studio, which generates the code — works with the agent/workflow
frameworks a team already runs, legacy or preferred. Generate a workflow
directly in their dialect (two-way with the canvas), run their graphs as
factory lane bodies, or open their existing files in Studio.

Optional extras, only if you use them: `circuitflow[langgraph]`,
`circuitflow[adk]`, `circuitflow[maf]`, `circuitflow[openai]`,
`circuitflow[beeai]`, `circuitflow[crewai]`, `circuitflow[llama]`,
`circuitflow[strands]`
(framework dialects; BeeAI needs Python >=3.11,<3.14, CrewAI
>=3.10,<3.14),
`circuitflow[postgres]` (Postgres-backed boards). From source:
clone this repository and `pip install -e .`.

## Docs

The [docs](docs/) cover models, agents, harness sessions, knowledge, procedures,
flows, [node functions](docs/nodes.md) — what every canvas node compiles
to and the library calls underneath — factories, and running in
production ([run records](docs/enterprise.md), `circuitflow runs` / `inspect`).
They live in this repository; Circuitry's user help will carry a
copy at release, so the two never describe different software.

## Author

CircuitFlow and [Circuitry Studio](https://www.circuitry.dev) are created by John Wylie. For commercial discussions, or if you would like help applying them to a project, reach me on [LinkedIn](https://www.linkedin.com/in/jowylie/).

## Licence

MIT.
