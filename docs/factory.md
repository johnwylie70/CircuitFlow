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
@station(role="plan", brief_file="briefs/plan.md")
def plan(ticket: dict) -> dict: ...

@manager(model="fast", brief_file="manager/policy.md")
def schedule(ready: list[dict]) -> list[dict]:
    'What goes on which lane, and what waits.'

release = factory(
    board="jira", queue={"status": "Ready for Factory", "label": "factory-ready"},
    manager=schedule, lanes=3, worktrees=True,
    pipeline=[plan, build, validate, review],
    loopbacks={validate: build, review: build},
    gate="human", then=[integrate],
)

release.run()
```

- **Station** — a harness with a role, a brief, an artifact contract and its
  own exit operations. The role is a keyword because it carries the powers
  (exit ops, tool grants, orientation); the function name is the station's
  name. Each station is its own session with its own context; what crosses
  between them is the envelope, not the transcript.
- **Intake** — `queue` names what "ready" means on the board. `run()` watches
  it and fires the loop as tickets appear; `once()` takes one batch.
- **Manager** — allocates the ready tickets to lanes; the library validates the
  plan and creates the worktrees.
- **Lanes** — one ticket per lane, a git worktree per lane, so builds run in
  parallel without fighting over files.
- **Gate** — a blocking wait: the work parks until a person disposes. The gate
  state persists, so a parked factory survives a restart.
- **Loop-backs** — the drawn ↻ edges. `loopbacks={validate: build}` says a
  `send_back` from Validate re-runs Build with the findings; the attempts
  counter lives on the envelope and is bounded; over the bound the ticket goes
  to triage.
- **Then** — `then=[integrate]` runs on the approved batch after the gate.

## The manager

A factory's scheduler is its own role: what work is ready, how many lanes, what
goes on each, what waits, and where a worktree is created.

**It is an AI role by default**, because a board is not guaranteed to be clean.
Well-formed tickets — parent, acceptance, dependencies, type — can be scheduled
deterministically. Real boards have orphans, vague titles, duplicates and
missing links, and those need judgement.

```python
@manager(model="fast", brief_file="manager/policy.md")
def schedule(work: dict) -> dict:
    ...
```

- **The manager decides, the library executes.** The manager reads the board
  and the spec tree and returns a plan: lanes, assignments, deferrals (with
  reasons), release order. The library validates that plan — every ticket
  exists, no lane is doubled, caps respected — then creates the worktrees and
  starts the sessions. A malformed plan is rejected by name, not half-run.
- **Read-only tools.** The manager gets board and spec reads. It never creates a
  worktree and never starts a session itself.
- **The plan is data.** It is stored with the run, so "why was this deferred?"
  is answerable, and a test can replay it.
- **The policy lives in a file** — priorities, release rules, lane limits,
  house constraints — so the factory file stays short.

### Deterministic scheduling

For a clean board, or CI where judgement is unwanted, a deterministic manager
schedules by explicit rule:

```python
@manager(deterministic="fifo")      # or "spec-parenting"
def schedule(work: dict) -> dict: ...
```

It is chosen explicitly, never silently used as a fallback — a factory that
needs judgement should not get FIFO without saying so.

On the canvas the manager's settings live on Intake (threads, worktrees, policy
file, model). The writer emits `@manager` above the factory; the reader maps it
back onto Intake. No new node to learn.

## A worked example: Jira → release (target output)

The shape the writer should emit for the release factory template, configured
to claim Jira issues by status and label. **Not runnable yet** — it names
constructs the lib still has to ship (`@factory`, `@station`).

```python
"""Release factory: Jira → plan/build/validate/review → human gate → integrate."""

from circuitflow import factory, manager, station

CONFIG = {
    "models": {
        "default": {"provider": "openai", "model": "gpt-4o-mini"},
        "builder": {"provider": "cli", "model": "claude-code"},
    },
    "board": {
        "engine": "jira",
        "url": "https://acme.atlassian.net",
        "project": "OPS",
        "email_key": "JIRA_EMAIL",
        "token_key": "JIRA_TOKEN",
    },
}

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

@manager(model="default", brief_file="manager/policy.md")
def schedule(ready: list[dict]) -> list[dict]: ...

release = factory(
    board="jira", project="OPS",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    manager=schedule, lanes=3, worktrees=True,
    pipeline=[plan, build, validate, review],
    loopbacks={validate: build, review: build},
    gate="human", then=[integrate],
)

if __name__ == "__main__":
    release.run()
```

## What the runtime does with it

The body says what one ticket goes through; the factory supplies the rest:

- **claims** up to `lanes` issues from the queue (status + label);
- gives each claimed ticket a **lane and a worktree**, and runs the body there;
- when a station exits `send_back`, re-runs the station named by
  `sends_back_to` (`retries`) with the findings carried forward — the drawn
  loop-back, as a station property rather than plumbing in the file;
- **holds** the batch at `gate="human"` until a person approves or declines;
- runs `then=[...]` on the approved batch — the canvas's Then rejoin — and
  reports the outcome to the board.

Every one of those is a setting or a station property, which is why the file
stays a page.

The canvas maps onto it node for node: Intake → `board.claim`, the Loop →
lanes, Plan/Build/Validate/Review → the station calls, Then → `then=`, Human
review → the gate, Integrate → the `then` station, Report out → `board.report`.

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
