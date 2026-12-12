# Factory (design — not shipped)

A factory is a flow with a contract: tickets in from a board, stations that do
the work, a human gate, and an integrate step that lands what passed. It is a
library construct so a factory drawn on a canvas produces a factory that runs
the same as Python.

![The release factory designed in Circuitry Studio](assets/release-factory.png)

This page records the design. **Nothing here is implemented yet**; the pieces it
builds on — models, agents, harness sessions, exit operations, compaction — are.

## The shape

```python
from circuitflow import factory, station

@station("plan")
def plan(ticket: dict) -> dict: ...

@station("build")
def build(plan: dict) -> dict: ...

@factory(threads=3, gate=True)
def release(spec: dict) -> dict:
    plan = plan_station(spec)
    build = build_station(plan)
    review = review_station(build)
    return review
```

- **Station** — a harness with a role brief, an artifact contract and its own
  exit operations. Each station is its own session with its own context; what
  crosses between them is the envelope, not the transcript.
- **Intake** — claims a ticket from the board (or takes one as an argument when
  there is no board). This is the start flavour: a factory with intake runs as
  a claim loop, a factory without one runs once on its input.
- **Lanes** — one ticket per lane, a git worktree per lane, so builds run in
  parallel without fighting over files.
- **Gate** — a blocking wait: the work parks until a person disposes. The gate
  state persists, so a parked factory survives a restart.
- **Loop-backs** — `send_back` from a station routes to the station that can
  fix it, with the findings. The attempts counter lives on the envelope and is
  bounded; over the bound the ticket goes to triage.

## The manager

A factory's scheduler is its own role: what work is ready, how many lanes, what
goes on each, and where a worktree is created. Today it hides inside intake on
the canvas; in code it is named.

```python
@manager(threads=3, worktrees=True)
def schedule(tickets: list[dict]) -> list[dict]:
    'One ticket per lane, specs before their children, smallest first.'
    ...

@factory(manager=schedule)
def release(spec: dict) -> dict:
    ...
```

- **Deterministic by default.** A manager is a function: tickets in, lane
  assignments out. No model, no prose, fully testable. A built-in default runs
  when a factory declares none.
- **A model only where judgement is needed.** Prioritisation, release
  readiness, splitting an ambiguous spec — those can use an agent overlay,
  with the policy in a file:

```python
@manager(model="fast", brief_file="manager/policy.md")
def schedule(tickets: list[dict]) -> list[dict]: ...
```

- **Mechanics never go to the model.** Lane counts, worktree creation, attempts
  and guards are library code. A worktree failure (dirty tree, branch exists,
  collision) is the manager's error to report, not something a session
  discovers halfway through a build.
- **File vs code.** A policy file for the agent-assisted manager; no policy file
  for a deterministic one — its policy is the code.

On the canvas the manager's settings live on Intake (threads, worktrees, policy
file, optional model). The writer emits `@manager` above the factory; the reader
maps it back onto Intake. No new node to learn.

## The board

The board is a role with a small protocol — `claim`, `list`, `update`,
`report`, `comment`. The default is sqlite on the local machine; GitHub Issues
and Jira are adapters; the editor's board is one more client of the same
protocol, never a dependency of the library.

A factory works with no board at all: the ticket rides the envelope, which is
what CI and tests want.

## What it compiles to

Two dialects, both idiomatic:

- **CircuitFlow** — plain Python: a `for` for the lanes, `ui.confirm(...)` for
  the gate, a bounded `for` for the retry.
- **LangGraph** — `interrupt()` for the gate, conditional edges and a counter
  for the loop-back, `Send` for the lanes. The converged primitives, so a
  generated file reads like something a LangGraph engineer wrote.

## Build order

1. Harness parity and git tools (stations).
2. The retry edge as a shared construct.
3. Exit operations routed as edges; attempts on the envelope.
4. The gate: park, persist, resume.
5. The board protocol and the sqlite board.

Until then, a factory-shaped workflow in plain Python is a `for` loop over
tickets calling harness sessions — useful, and the thing the construct will
formalise.
