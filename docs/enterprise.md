# In production — run records, and what is coming

Enterprise features land here one slice at a time, each behind the
runner seam: the flow file never changes, and `python flow.py` keeps
working with nothing installed but the core. This page documents only
what has shipped; the roadmap at the bottom is labelled as such.

## Run records — every CLI run is remembered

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

Where they live: `.circuitflow/runs.db` in the working directory,
`$CIRCUITFLOW_RUN_DB` overrides it, `--record-db PATH` overrides both,
and `--no-record` opts out entirely. The store is one sqlite file —
open it with any sqlite tool; the schema is `runs` (one row per run:
entry, status, started/ended, args, result, error) and `run_events`
(one ordered row per node boundary). Outputs are JSON; values that are
not JSON-serialisable are stored as their `repr`, never pickled, and
re-parsed on read when they can be.

In library code the same seam is explicit and optional — recording is
a property of how a run is launched, never of the flow file:

```python
from circuitflow.core.runner import run
from circuitflow.runstore import SqliteRunStore

store = SqliteRunStore("runs.db")          # or circuitflow.runstore.MemoryRunStore in tests
run_id = store.start_run("triage", ({"ticket_id": 7},))
result = run(module, "triage", ({"ticket_id": 7},), run_store=store, run_id=run_id)
record = store.get_run(run_id)             # {"status": "done", "events": [...], ...}
```

The protocol is `circuitflow.runstore.RunStore` (`start_run` /
`record_event` / `finish_run` / `get_run` / `list_runs`): memory and
sqlite ship in the package; a Postgres or warehouse backend implements
the same five methods from outside. Recording failures never break the
flow — a broken store logs a warning and the run proceeds unrecorded.

`factory(...).serve()` still runs the plant and serves its board; run
records are about workflow execution (`circuitflow run`, the library
runner), which is the `run()` verb every other surface — CLI, generated
dialect helpers, LangGraph's `invoke` — converges on.

## Roadmap — planned, behind the same seams

Each item below lands the same way (protocol + memory/sqlite
implementations + docs here + tests, file syntax unchanged):

- **Human approval pauses** — `ui.*` pauses persist their state (a
  durable interrupt), so a run can resume after a restart by token.
  The factory's own human gate is the same mechanism at plant scale.
- **Schedule runner** — `run_due()` over `@schedule` functions as a
  CLI/process concern, with overlap/catch-up flags.
- **Reliability kwargs** — retries/timeouts/idempotency keys at the
  call sites that need them (`http.post(..., retries=3)`), CONFIG
  defaults elsewhere.
- **Telemetry** — optional OpenTelemetry extra; spans derived from the
  same runner events, redaction on by default.
- **Worker queue, evals, streaming** — a `circuitflow worker` process,
  a test/eval kit using the CONFIG model binding for fakes, and SSE
  streaming in the serve dialects. All opt-in; none adds a line to a
  flow file.
