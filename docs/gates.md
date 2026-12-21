# Gates

A **gate** is a batch approval hold: items wait for a decision while the
caller keeps running, and a later approve/reject/disposition releases them.
`Gate` is the small reusable primitive; the factory’s `gate="human"` Review
lane is the opinionated plant-level wiring built on the same idea.

```python
from circuitflow import Gate

gate = Gate()
gate.hold("deploy-7", item={"commit": "abc123"}, reason="awaiting sign-off")
gate.approve("deploy-7", note="ship it", by="alice")

gate.decision("deploy-7")["state"]   # "approved"
gate.pending()                       # []
gate.decisions()                     # {"deploy-7": "approved"}
```

## API

- `hold(item_id, *, item=None, reason="", **meta)` — register an item awaiting
  a decision. Re-holding the same id resets its decision.
- `approve(item_id, note=..., by=...)` / `reject(item_id, reason=..., note=..., by=...)`
- `decide(item_id, state, note=..., by=...)` — record any decision string
  (`approved`, `rejected`, `done`, `triage`, …).
- `pending()` / `pending_ids()` — unresolved holds in hold order.
- `decision(item_id)` / `decisions()` / `resolved()` — read results.
- `drain(handler)` — pass pending items to a handler returning
  `{item_id: state}` and apply its decisions.
- `wait(stop_event=None, poll_interval=..., on_tick=None)` — block until no
  holds are pending (`True`) or `stop_event` is set (`False`). `on_tick(gate)`
  can sync decisions from your own board/store before each check.
- `clear()` — drop all holds and decisions.

A Gate is in-memory by default. For durable visibility, keep the pending state
in your board/ticket store and sync dispositions into the Gate (as the factory
does with its Review lane).

## Gate vs Park

[Park](runs.md) pauses one running flow and stores the question/answers so the
same call can resume later. A **Gate** holds a batch while the surrounding
process continues claiming or doing other work — use Park for in-run human
input, and Gate for a review/approval queue between stages.

## In a factory

`factory(gate="human", ...)` parks a completed pass in the board’s Review lane,
keeps claiming new tickets while the pass waits, and runs `then=[...]` steps
after the gate drains. Pass `gate_handler=` for an automated/test disposition,
or drain through the served board. The `then` steps are not a separate
primitive — in a custom loop they are simply the code you run after the gate
approves.

A factory also exposes its gate for inspection and programmatic decisions:

- `plant.pending_approvals()` — board-backed view of tickets parked in Review
  (persisted, so it survives restarts).
- `plant.gate_state` — the plant’s in-memory `Gate`, tracking holds and
  decisions applied during this process (`pending()`, `decisions()`, ...).
- `plant.approve(ticket_id, note=...)` / `plant.reject(ticket_id, reason=...)`
  — dispose a parked ticket directly on the board (`approve` moves it to
  `done`; `reject` moves it to `triage` with a `gate-dispose` trail event),
  syncing the in-memory gate when it has a hold for that ticket.

## Where to go next

- [Building your own pipeline](custom-pipelines.md) — compose gates with worktrees, budgets and stations
- [Factory](factory.md) — the gate in the opinionated factory preset
- [Durable runs](runs.md) — in-run Park pauses
