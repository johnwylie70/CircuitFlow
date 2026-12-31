# CLI reference

```bash
pip install cogerra
cogerra run triage.py --input '{"ticket_id": 7}'   # traced, recorded
cogerra inspect <run-id>                           # what that run did
```

Data commands print JSON (NDJSON for live run events) and exit 0/1; the
MLOps commands (`models`, `pricing`, `state`) print one-line receipts and
accept `--json`. Where they live: `.cogerra/runs.db` (records),
`.cogerra/schedule.db` (schedule state) and `.cogerra/state.db`
(model versions, promotions, evals, prices), overridable per command or via
`$COGERRA_RUN_DB` / `$COGERRA_STATE_DB`. `COGERRA_STATE=off`
disables automatic state recording.

## `cogerra run FILE`

Run the file's `@flow` function (or `main`) under the trace runner,
streaming one event per node boundary, and record the run.

| Flag | Meaning |
|---|---|
| `--input JSON` | flow input (default `{}`) |
| `--input-file PATH` | input from a JSON file (wins over `--input`) |
| `--entry NAME` | entry function (default: the `@flow`, else `main`) |
| `--park` | park at the first `ui.*` call instead of prompting ([Durable runs](runs.md#human-approval-pauses)) |
| `--record-db PATH` | run-record sqlite path |
| `--no-record` | do not record the run |

Ends with `{"status": "flow_done"|"flow_error"|"flow_parked", "runId": …}`;
load errors and flow exceptions are one JSON line, exit 1.

`--otel` emits OpenTelemetry spans/metrics for the run (see
[Monitoring your first agent](monitoring-agents.md)).

## `cogerra eval FILE`

Evaluate one callable over a dataset and print one JSON status line
(`eval_done` / `eval_error`), exiting 0 when the gate passes and 1 otherwise.

| Flag | Meaning |
|---|---|
| `--entry NAME` | Callable to evaluate (default: the `@flow` function, else `main`) |
| `--dataset PATH` | JSON, JSONL/NDJSON or CSV dataset (alias `--cases`) |
| `--inputs PATH` | Unlabeled inputs (`.txt`/`.json`/`.jsonl`/`.csv`): run in **generate** mode and write review outputs (`generate_done`) instead of scoring |
| `--review PATH` | Reviewed generation sheet (`.csv`/`.jsonl`/`.json`): promote accepted/corrected rows to labeled cases and score against them |
| `--judge exact\|normalized\|similarity\|token-f1\|llm` | Judge (`exact` default) |
| `--threshold N` | Pass threshold for numeric/rubric scores |
| `--judge-model NAME`, `--rubric TEXT\|FILE` | Model binding/id and rubric inline or rubric file path for `--judge llm` |
| `--repeats N` | Repeat each case for reliability metrics (`pass@k`, flakes) |
| `--retries N`, `--timeout SECS` | Per-call retry count and timeout |
| `--concurrency N` | Run cases in parallel (`>1` uses `evaluate_async`; default from `CONFIG["eval"]["concurrency"]`) |
| `--baseline PATH` | Baseline report JSON to diff against (fixed/regressed/deltas) |
| `--fail-under N` | Minimum pass rate required to exit 0 |
| `--fail-on-regression` | Exit 1 when the baseline diff has regressions |
| `--output PATH` | Write report/review sheet as `.json`, `.jsonl`, `.csv`, `.md`, `.xml`/`.junit` or `.html` |
| `--otel` | Emit OpenTelemetry spans/metrics for the eval run |

Typical golden-set workflow: run `--inputs examples/triage/new-questions.txt
--output reports/review.csv` with a frontier model, review/verify or correct
the CSV rows, then run `--review reports/review.csv` with the internal model.

Every scored eval is recorded automatically in `.cogerra/state.db`; the
payload gains `eval_id` (and `auto_baseline` on a repeat run) and a receipt
prints on stderr, while stdout stays one JSON line for CI:

```text
✓ 42/42 passed (100.0%) · +4.0 pts vs eval_7f3a · $0.0012 · eval_1c9b · .cogerra/state.db
```

Full guide: [Evaluating your agent](evaluating-agents.md) · [MLOps coverage](mlops.md).

## `cogerra models list|show|promote|rollback|history`

The local model-version registry (`.cogerra/state.db`, `--state-db PATH`
on every subcommand, `--json` for machine output):

```bash
cogerra models list
cogerra models show support-triage@2
cogerra models promote support-triage@2 --to prod --by alice --note "v2 passes gate"
cogerra models history support-triage
cogerra models rollback support-triage --to prod --by bob --note "regression"
```

`promote` points alias (`prod`, `staging`, …) at a version and keeps the
previous version as the rollback target; `show` prints the manifest/bundle
paths, binding entry, scorecard and lineage; `--json` includes all fields.
Packaged tuned models register automatically (`cogerra finetune package`).

## `cogerra pricing list|show|set`

Model rates per million tokens, seeded from bundled estimates and stored in
the state ledger:

```bash
cogerra pricing list
cogerra pricing show gpt-4o-mini
cogerra pricing set acme/internal-7b --input 0.20 --output 0.60 \
  --source "2026 rate card" --effective-date 2026-01-01
```

Override for one project with `CONFIG["pricing"]`; a missing price leaves
eval cost unknown (never zero). See [MLOps coverage](mlops.md).

## `cogerra state show|export`

Inspect or export the local MLOps ledger:

```bash
cogerra state show                # path, counts, active aliases
cogerra state export > state.json # models, versions, evals, prices
```

## `cogerra resume RUN_ID [--answer JSON]…`

Continue a `parked` run: replays stored answers plus the new one(s)
(repeat `--answer` for multiple questions, in `ui.*` call order),
parks again at the next question or runs to completion. File and entry
come from the record; `--file`/`--entry` override.

## `cogerra runs [--limit N]` · `cogerra inspect RUN_ID`

Recorded runs newest-first, and one run with every node event
(including its `park` state when parked). `--record-db PATH` selects
the store.

## `cogerra schedule FILE [--once] [--interval S] [--catch-up]`

Fire `@schedule` functions when due. Default is a poll loop (Ctrl-C
stops); `--once` fires what is due and exits. `--catch-up` also fires
cron jobs missed while the runner was down (once each).
`--schedule-db PATH` overrides the state file; `--no-record` /
`--record-db` control run recording as in `run`. See
[Schedules & jobs](scheduling.md#schedule-runner).

## `cogerra enqueue FILE` · `cogerra worker`

Queue one run for a worker, and the worker loop that processes the
queue (`.cogerra/jobs.db`, `--queue-db` overrides):

```bash
cogerra enqueue triage.py --input '{"ticket_id": 7}'   # {"jobId": …}
cogerra worker                    # claim + run + stamp, forever
cogerra worker --once             # one job then exit
```

`--entry`/`--input-file` as in `run`; worker runs are recorded like
`run` (same `--record-db`/`--no-record` flags). Claims are atomic, so
several workers can share one queue file. This is the simple job queue (FIFO table, no lease/retry policy); for named
durable queues, sources and `@worker` flows see [Queues & workers](queues.md).

## `cogerra queue FILE [--once] [--interval S] [--queue NAME] [--lanes N]`

Run `@worker` flows on a module's named queues (`.cogerra/queues.db`,
`--queue-db` overrides):

```bash
cogerra queue billing.py --once     # poll sources, drain claimable items
cogerra queue billing.py            # worker loop (Ctrl-C stops)
cogerra queue billing.py --queue invoices --lanes 4
```

`--once` polls sources once and drains what is claimable, printing a JSON
summary; `--interval` sets the loop poll delay; `--queue` (repeatable) limits
the run to named queues; `--lanes N` overrides every worker's lane count.
Worker runs are recorded like `run` (`--no-record` / `--record-db`). See
[Queues & workers](queues.md).

## `cogerra bundle FILE [--target DIALECT] [--out DIR]`

Write a runnable deploy directory: a copy of the flow file, a generated
entrypoint (`app.py`, or `handler.py` for lambda), `requirements.txt`,
and a README. Targets: `fastapi` (default), `flask`, `starlette`,
`django`, `lambda`, `stdlib`. `--entry` as in `run`; refuses a
non-empty `--out` directory without `--force`.

## `cogerra graph FILE`

Inventory of the marked callables a module defines
(`@flow`/`@agent`/`@station`/`@tool`/`@proc`/`@schedule`/`@store`,
factories) as JSON — structure without executing flow bodies.

## `cogerra new NAME [--dir DIR]`

Scaffold a runnable flow project (`flow.py` + `README.md`). Refuses a
non-empty existing directory.

## `cogerra login` · `logout` · `token` · `whoami`

Sign in to Circuitry cloud: opens the browser (Google or Apple), you approve
the code, the CLI stores its token at `~/.cogerra/credentials.json`
(mode 0600). Tokens expire after 90 days; re-running `login` revokes the
token it replaces on this machine. List and revoke tokens in Circuitry
Settings → Circuits → CLI tokens. For CI, copy the token into your secret store as
`COGERRA_TOKEN` (see [Deploying](deploy.md#in-ci)) — treat it like a
password. `cogerra token` prints the current token for saving into
a CI secret or environment; login itself never prints it.

## `cogerra machine …`

Your Circuitry cloud machines: `create NAME [--cpus 1|2|4] [--sleep MIN]`,
`list`, `resize NAME --cpus N`, `sleep NAME [--minutes N]`, `wake NAME`,
`destroy NAME`, `shell NAME` (opens the machine's terminal in Circuitry),
`disk NAME --size GB` (attach a drive at `~/data`; size is set once, billed
on space used, on top of the 32 GB root disk). `create` takes `--disk GB`.
See [Deploying](deploy.md) for the shape of every deploy.

## `cogerra deploy FILE` · `factory deploy` · `fleet deploy`

Deploy a webhook flow as an API (`deploy`), a `factory()` (`factory deploy`),
or a `FleetManager` (`fleet deploy`). Default target is Circuitry cloud
(`--machine NAME`); external providers generate the bundle and provider
config, then run the provider's CLI with your sign-in.

| Flag | Meaning |
|---|---|
| `--provider circuitry\|aws\|gcp\|azure\|kubernetes` | where to deploy |
| `--target DIALECT` | API serve dialect (as `bundle`) |
| `--region R` | provider region |
| `--machine NAME` | Circuitry cloud machine |
| `--cpus N`, `--sleep MIN` | machine size + idle window when created |
| `--network public\|private` | ingress exposure |
| `--enterprise` | registry image + Terraform/Helm files to review |
| `--offline` | bundle an offline image tarball |
| `--dry-run` | write files, print commands, change nothing |
| `--out DIR`, `--force` | bundle output (external providers) |

## `cogerra usage [NAME] [--all]`

Account credits, cycle and category breakdown, plus per-machine spend
(running time, storage, data), retained-disk monthly cost and the
running/storage rates. `NAME` narrows to one machine; `--all` lists every
machine's totals.

## `cogerra open NAME` · `secrets set|list`

`open` prints a machine's board/app URL, waking it if asleep. `secrets set
MACHINE KEY` prompts for the value and stores it on the machine (0600,
injected into deployed apps at launch); `secrets list` shows names only.

## Environment

| Variable | Meaning |
|---|---|
| `COGERRA_RUN_DB` | default run-record path |
| `COGERRA_STATE_DB` | local MLOps ledger path (default `.cogerra/state.db`) |
| `COGERRA_STATE` | set `off` to disable automatic state recording |
| `COGERRA_STATE_FULL_REPORTS` | set `1` to store full eval reports in SQLite (default: compact outcomes only) |
| `COGERRA_LOG` / `COGERRA_LOG_FILE` | opt-in lib logging (see [Logging](logging.md)) |
| `COGERRA_WEBHOOK_TOKEN` | shared-token gate for serve dialects |
| `COGERRA_HEADLESS=1` | `ui.*` auto-decides instead of prompting |
| `COGERRA_TOKEN` | Circuitry cloud sign-in token (skips `login`) |
| `COGERRA_API_URL` | Circuitry cloud API base (default `https://circuitry.dev`) |
