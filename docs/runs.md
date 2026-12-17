# Durable runs

`circuitflow run` records every run durably — each node event, the args,
the result — so a run that happened can be read back, and a run that
stopped at a question can be answered and resumed later, possibly in
another process or after a restart. The records live in one sqlite file
you can open with any sqlite tool, and the store is a small protocol you
can implement yourself. None of this changes your flow file: whether a
run is recorded is decided when you launch it, never inside the flow.

## Run records — what each run did

`circuitflow run` records each run durably and prints its id on the
closing line:

```bash
$ circuitflow run triage.py --input '{"ticket_id": 7}'
{"nodeId": "triage", "status": "running", ...}
{"nodeId": "classify", "status": "done", "output": "urgent", ...}
{"status": "flow_done", "result": "...", "runId": "635f72f0e8ff4de2a83269a0d4d6027e"}
```

Read the records back:

```bash
circuitflow runs                      # summaries, newest first
circuitflow inspect <run-id>          # one run with every node event
circuitflow inspect <run-id> --record-db other.db
```

Where they live: `.circuitflow/runs.db` in the working directory.
`$CIRCUITFLOW_RUN_DB` overrides it, `--record-db PATH` overrides both,
and `--no-record` opts out entirely. The schema is `runs` (one row per
run: entry, status, started/ended, args, result, error) and `run_events`
(one ordered row per node boundary). Outputs are JSON; values that are
not JSON-serialisable are stored as their `repr`, never pickled, and
re-parsed on read when they can be.

From your own code it is just as simple, and just as optional:

```python
from circuitflow.core.runner import run
from circuitflow.runstore import SqliteRunStore

store = SqliteRunStore("runs.db")          # or circuitflow.runstore.MemoryRunStore in tests
run_id = store.start_run("triage", ({"ticket_id": 7},))
result = run(module, "triage", ({"ticket_id": 7},), run_store=store, run_id=run_id)
record = store.get_run(run_id)             # {"status": "done", "events": [...], ...}
```

Want the records somewhere else, like Postgres or a warehouse?
`circuitflow.runstore.RunStore` is the small protocol a store
implements (`start_run`, `record_event`, `finish_run`, `get_run`,
`list_runs`, plus `park_run`/`resume_run` below). Memory and sqlite
ship in the package; your own backend implements the same methods from
outside it. A broken store can never break your flow: the failure shows
up as a warning in the log and the run carries on, unrecorded.

One distinction worth keeping straight: `factory(...).serve()` runs
the plant and serves its board. Run records are about running a
workflow — `circuitflow run` here, or the library runner's `run()`,
which is also what the CLI, the generated framework helpers and
LangGraph's `invoke` all end up calling under the hood.

## Human approval pauses

A `ui.*` call parks the run instead of blocking: the question and the
answers given so far are stored in the run record, the run ends
`parked`, and a person can answer later — in another process, after a
restart. Resuming replays the answers in call order and continues;
when the answers run out, the run parks again at the next question.

```python
@flow
def triage(input: dict) -> dict:
    ticket = load_ticket(input["ticket_id"])
    if not ui.confirm("Page the on-call for ticket %s?" % ticket["id"]):
        return queue(ticket)
    return page_oncall(ticket)
```

```bash
circuitflow run triage.py --input '{"ticket_id": 7}' --park
# {"status": "flow_parked", "question": {"kind": "confirm", "prompt": "Page the on-call…"}, "runId": "…"}
circuitflow resume <run-id> --answer true      # replayed; the flow continues
circuitflow inspect <run-id>                   # status parked|done, park.answers
```

From your own code, the same thing is two keywords on the runner — and
again, the flow file never hears about it:

```python
from circuitflow.core.runner import run
from circuitflow.parks import Parked

try:
    run(module, "triage", ({"ticket_id": 7},), run_store=store, park_at_ui=True)
except Parked as park:
    question = park.question          # {"kind": ..., "prompt": ..., "options": [...]}
    # ... a person answers ...
run(module, "triage", ({"ticket_id": 7},), run_store=store,
    run_id=run_id, park_answers=[True])   # positional, ui.* call order
```

Note on resume: it re-runs the flow from the top, feeding the
stored answers back in as it reaches each `ui.*` call. Anything
before a pause should be a read, or safe to do twice; there is no
half-finished stack to resume from. We would rather say so here
than have you discover it in production. Without `--park` or
`park_at_ui=`, `ui.*` keeps its terminal prompt / headless
auto-decide behaviour. The factory's own `gate="human"` is the same
mechanism at plant scale: a finished pass parks at the Review lane
until a person approves or sends it back (see [Factory](factory.md)).

## Where to go next

- [In production](enterprise.md) — reliability, testing and telemetry
- [Schedules & jobs](scheduling.md) — timers and queues over the same records
- [The ticket's journey](journey.md) — the ticket-side record across factories
- [CLI reference](cli.md) — `run`, `runs`, `inspect`, `resume`
