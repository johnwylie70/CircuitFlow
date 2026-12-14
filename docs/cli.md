# CLI reference

```bash
pip install circuitflow
circuitflow run triage.py --input '{"ticket_id": 7}'   # traced, recorded
circuitflow inspect <run-id>                           # what that run did
```

Every command prints JSON (NDJSON for live run events) and exits 0/1.
Where they live: `.circuitflow/runs.db` (records) and
`.circuitflow/schedule.db` (schedule state), overridable per command
below. `$CIRCUITFLOW_RUN_DB` overrides the record path everywhere.

## `circuitflow run FILE`

Run the file's `@flow` function (or `main`) under the trace runner,
streaming one event per node boundary, and record the run.

| Flag | Meaning |
|---|---|
| `--input JSON` | flow input (default `{}`) |
| `--input-file PATH` | input from a JSON file (wins over `--input`) |
| `--entry NAME` | entry function (default: the `@flow`, else `main`) |
| `--park` | park at the first `ui.*` call instead of prompting ([In production](enterprise.md#human-approval-pauses)) |
| `--record-db PATH` | run-record sqlite path |
| `--no-record` | do not record the run |

Ends with `{"status": "flow_done"|"flow_error"|"flow_parked", "runId": …}`;
load errors and flow exceptions are one JSON line, exit 1.

## `circuitflow resume RUN_ID [--answer JSON]…`

Continue a `parked` run: replays stored answers plus the new one(s)
(repeat `--answer` for multiple questions, in `ui.*` call order),
parks again at the next question or runs to completion. File and entry
come from the record; `--file`/`--entry` override.

## `circuitflow runs [--limit N]` · `circuitflow inspect RUN_ID`

Recorded runs newest-first, and one run with every node event
(including its `park` state when parked). `--record-db PATH` selects
the store.

## `circuitflow schedule FILE [--once] [--interval S] [--catch-up]`

Fire `@schedule` functions when due. Default is a poll loop (Ctrl-C
stops); `--once` fires what is due and exits. `--catch-up` also fires
cron jobs missed while the runner was down (once each).
`--schedule-db PATH` overrides the state file; `--no-record` /
`--record-db` control run recording as in `run`. See
[In production](enterprise.md#schedule-runner).

## `circuitflow enqueue FILE` · `circuitflow worker`

Queue one run for a worker, and the worker loop that processes the
queue (`.circuitflow/jobs.db`, `--queue-db` overrides):

```bash
circuitflow enqueue triage.py --input '{"ticket_id": 7}'   # {"jobId": …}
circuitflow worker                    # claim + run + stamp, forever
circuitflow worker --once             # one job then exit
```

`--entry`/`--input-file` as in `run`; worker runs are recorded like
`run` (same `--record-db`/`--no-record` flags). Claims are atomic, so
several workers can share one queue file.

## `circuitflow bundle FILE [--target DIALECT] [--out DIR]`

Write a runnable deploy directory: a copy of the flow file, a generated
entrypoint (`app.py`, or `handler.py` for lambda), `requirements.txt`,
and a README. Targets: `fastapi` (default), `flask`, `starlette`,
`django`, `lambda`, `stdlib`. `--entry` as in `run`; refuses a
non-empty `--out` directory without `--force`.

## `circuitflow graph FILE`

Inventory of the marked callables a module defines
(`@flow`/`@agent`/`@station`/`@tool`/`@proc`/`@schedule`/`@store`,
factories) as JSON — structure without executing flow bodies.

## `circuitflow new NAME [--dir DIR]`

Scaffold a runnable flow project (`flow.py` + `README.md`). Refuses a
non-empty existing directory.

## Environment

| Variable | Meaning |
|---|---|
| `CIRCUITFLOW_RUN_DB` | default run-record path |
| `CIRCUITFLOW_LOG` / `CIRCUITFLOW_LOG_FILE` | opt-in lib logging (see [Logging](logging.md)) |
| `CIRCUITFLOW_WEBHOOK_TOKEN` | shared-token gate for serve dialects |
| `CIRCUITFLOW_HEADLESS=1` | `ui.*` auto-decides instead of prompting |
