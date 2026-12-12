# CircuitFlow

[![MIT licence](https://img.shields.io/badge/licence-MIT-green)](LICENSE)

**CircuitFlow** is an agentic orchestration library: write your automation as plain Python and the graph lives in the code — visible, runnable, shareable. Or draw the flow and the code writes itself. **It is the same file; both views are always true.** It runs on its own, and it complements LangGraph and the other graph libraries.

## The pieces

Eight of them carry the whole design.

| Piece | What it is |
|---|---|
| `@agent` | A step that asks a model. Its docstring is the prompt; the reply is the step's value. |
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

## A release factory, drawn

Planning, building, validating and reviewing are stations in a lane, the loop-backs are edges, and a human gate holds the batch before anything ships. Drawn in Circuitry Studio — the Python side is the same plant: a station is a harness session with its own brief, the loop-backs are edges, the gate is a blocking wait, and the manager hands out the lanes.

![The release factory designed in Circuitry Studio](docs/assets/release-factory.png)

```python
from circuitflow import factory, manager, station

@station(role="plan",     brief_file="briefs/plan.md")
def plan(ticket: dict) -> dict: ...

@station(role="build",    brief_file="briefs/build.md", model="builder")
def build(work: dict) -> dict: ...

@station(role="validate", brief_file="briefs/validate.md")
def validate(work: dict) -> dict: ...

@station(role="review",   brief_file="briefs/review.md")
def review(work: dict) -> dict: ...

@station(role="integrate", brief_file="briefs/integrate.md", model="builder")
def integrate(batch: list[dict]) -> dict: ...

@manager(model="fast", brief_file="manager/policy.md")
def schedule(ready: list[dict]) -> list[dict]:
    'What goes on which lane, and what waits.'

release = factory(
    board="jira", project="OPS",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    manager=schedule, lanes=3, worktrees=True,
    pipeline=[plan, build, validate, review],
    loopbacks={validate: build, review: build},      # the drawn ↻ edges
    gate="human", then=[integrate],
)

if __name__ == "__main__":
    release.run()      # claims, schedules lanes, holds at the gate, integrates
```

The layout is the code: `pipeline` is the station chain, `loopbacks` are the drawn edges, `manager` allocates lanes as work becomes ready, `then=` is the batch step after the gate. `release.run()` watches the board; `release.once()` takes one batch. A station's body is `...` because its work is the brief, run as a harness session. The constructs are designed but not shipped; the [factory page](docs/factory.md) has the full file and says what exists.

## It runs on its own

```
python triage.py             # or: circuitflow run triage.py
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

## Docs

The [docs](docs/) cover models, agents, harness sessions, knowledge, procedures
and flows. They live in this repository; Circuitry's user help will carry a
copy at release, so the two never describe different software.

## Author

CircuitFlow and [Circuitry Studio](https://www.circuitry.dev) are created by John Wylie. For commercial discussions, or if you would like help applying them to a project, reach me on [LinkedIn](https://www.linkedin.com/in/jowylie/).

## Licence

MIT.
