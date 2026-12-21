# Building your own pipeline

`factory(...)` is the opinionated, short way to declare a plant. Everything it
uses underneath is also available as small pieces, so a workflow or plain
script can build a completely custom pipeline without changing or emulating
the factory API.

| Mechanic | Use it for | Docs |
|---|---|---|
| `Board` (`MemoryBoard`, `SqliteBoard`, `PostgresBoard`) | tickets, queues of ready work, states, dependencies, trail | [The board](board.md) |
| `Station` / `@station` / `@harness` | role-scoped agent steps | [Factory](factory.md), [Harness](harness.md) |
| `Queue` / `@worker` | durable work between runs | [Queues & workers](queues.md) |
| `Worktree` | isolated git checkouts with symlink/CoW/copy onboarding | [Worktrees](worktrees.md) |
| `Gate` | batch approval holds | [Gates](gates.md) |
| `Budget` | token/spend caps | [Budgets](budget.md) |
| `allocation` helpers | deterministic grouping, ordering and plan validation | below |

## A custom loop

This is ordinary Python — no plant class required:

```python
from circuitflow import Budget, Gate, Worktree
from circuitflow.allocation import allocation_plan, validate_plan
from circuitflow.board import MemoryBoard
from circuitflow.stations import make_station

PROJECT = "/path/to/repo"
board = MemoryBoard()
board.add({"id": "T1", "title": "Fix checkout", "state": "queued"})
board.add({"id": "T2", "title": "Document it", "state": "queued", "depends_on": ["T1"]})

gate = Gate()
budget = Budget(500_000)

ready = board.list("queued")
plan = validate_plan(allocation_plan(ready, free_lanes=1), ready, 1)
for assignment in plan:
    ticket = board.claim(assignment["ticket_id"], lane=0)
    with Worktree(PROJECT, ticket["id"], title_slug=ticket["title"],
                  onboard="symlink") as tree:
        build = make_station("build", project=str(tree.path))
        result = build(ticket)
        budget.record(result.get("usage"))
    if result["exit"] == "complete":
        board.update(ticket["id"], state="review", trail={"event": "gate-park"})
        gate.hold(ticket["id"], item=board.get(ticket["id"]))
    else:
        board.update(ticket["id"], state="triage")

# Later (your UI, CLI or handler): gate.approve("T1") / gate.reject("T1")
# Then run your own post-gate code — factory's `then=[...]` is sugar for this.
```

The deterministic helpers in `circuitflow.allocation` are pure and work on
ticket dicts:

- `feature_groups(ready, done_ids=())` — group eligible tickets by spec
  parent / dependency chain.
- `allocation_plan(ready, free_lanes, done_ids=(), worktree_scope="ticket", worktrees=False)`
  — the deterministic one-feature-per-lane plan.
- `validate_plan(assignments, ready, free_lanes)` / `normalise_plan(raw, ready)`
  — validate or coerce a custom manager’s output.

`allocation_plan` expects ready tickets in the shape `board.ready()` returns
(specs excluded), so a custom loop can pass `board.ready()` straight through.
`Worktree`’s context manager releases only trees it created; pre-existing
checkouts are left untouched.

## Where to go next

- [Factory](factory.md) — the recommended default when the standard plant fits
- [The board](board.md) — ticket states, dependencies and trail
- [Worktrees](worktrees.md) · [Gates](gates.md) · [Budgets](budget.md)
