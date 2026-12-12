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

This is the shape the writer should emit for the release factory template,
configured to claim Jira issues by status and label. **It is not runnable yet** —
it names the constructs the lib still has to ship (`@factory`, `@station`,
`@manager`, `board`, `ui`, `run_lanes`).

```python
"""Release factory: Jira → plan/build/validate/review → human gate → release."""

from circuitflow import board, factory, gather, manager, station, ui, worktree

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
    "factory": {
        "queue": {"status": "Ready for Factory", "label": "factory-ready"},
        "lanes": 3,
        "worktrees": True,
        "loopback_retries": 3,
    },
}

# ── Stations: a harness session each, brief from a file ──────────────────

@station("plan", model="default", brief_file="briefs/plan.md", tools=["files", "shell"])
def plan_station(ticket: dict) -> dict: ...

@station("build", model="builder", brief_file="briefs/build.md", tools=["files", "shell"])
def build_station(work: dict) -> dict: ...

@station("validate", model="default", brief_file="briefs/validate.md",
         tools=["files", "shell"], exits=["complete", "send_back"])
def validate_station(work: dict) -> dict: ...

@station("review", model="default", brief_file="briefs/review.md",
         tools=["files", "shell"], exits=["complete", "send_back"])
def review_station(work: dict) -> dict: ...

@station("integrate", model="builder", brief_file="briefs/integrate.md", tools=["files", "shell"])
def integrate_station(batch: list[dict]) -> dict: ...

@station("deploy", model="builder", brief_file="briefs/deploy.md", tools=["files", "shell"])
def deploy_station(batch: list[dict]) -> dict: ...

@station("release-pr", model="builder", brief_file="briefs/release-pr.md", tools=["files", "shell"])
def release_pr_station(batch: list[dict]) -> dict: ...

# ── The manager: an AI scheduler, policy in a file ──────────────────────

@manager(model="default", brief_file="manager/policy.md",
         tools=["board", "files"], threads=CONFIG["factory"]["lanes"])
def schedule(work: dict) -> dict: ...

# ── One ticket through the stations, with the drawn loop-backs ──────────

def run_ticket(ticket: dict) -> dict:
    plan = plan_station(ticket)
    with worktree(ticket["id"]) as project:        # this lane's tree
        for attempt in range(CONFIG["factory"]["loopback_retries"]):
            build = build_station({**ticket, "plan": plan, "project": project})
            verdict = validate_station({**ticket, "plan": plan, "build": build})
            if verdict["exit"] == "complete":
                review = review_station({**ticket, "plan": plan, "build": build,
                                         "validation": verdict})
                if review["exit"] == "complete":
                    return {**ticket, "plan": plan, "build": build,
                            "validation": verdict, "review": review}
                ticket = {**ticket, "findings": review["findings"]}
            else:
                ticket = {**ticket, "findings": verdict["findings"]}
    board.update(ticket["id"], status="Needs Attention", comment=ticket["findings"])
    return {**ticket, "exhausted": True}

# ── The plant ───────────────────────────────────────────────────────────

@factory(manager=schedule)
def release(_: None = None) -> dict:
    batch = board.claim(**CONFIG["factory"]["queue"], limit=CONFIG["factory"]["lanes"])
    if not batch:
        return {"released": 0, "note": "nothing ready"}

    plan = schedule({"tickets": batch})
    results = gather(*[run_ticket(ticket) for ticket in plan["lanes"]])

    passed = [result for result in results if not result.get("exhausted")]
    if not passed:
        board.report(results)
        return {"released": 0, "results": results}

    approved = ui.confirm(
        "Release these tickets?",
        details=[{"ticket": r["id"], "title": r["title"], "summary": r["review"]["summary"]}
                 for r in passed],
    )
    if not approved:
        for result in passed:
            board.update(result["id"], status="Ready for Factory",
                         comment="held at the human gate")
        return {"released": 0, "held": len(passed)}

    merged = integrate_station(passed)
    staged = deploy_station(merged)
    pr = release_pr_station(staged)
    board.report(pr)
    return {"released": len(passed), "pr": pr.get("url", ""), "results": results}
```

The canvas maps onto it node for node: Intake → `board.claim`, the Loop →
`gather` over the lanes, Plan/Build/Validate/Review → the station calls,
Then → the result list, Human review → `ui.confirm`, Integrate/Deploy/Release
PR → the batch stations, Report out → `board.report`. The two symbolic edges
(Validate → Build, Review → Build) are the `for` loop and the findings it
carries into the next attempt.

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
