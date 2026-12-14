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
implementations + tests + a runnable example on this page, file syntax
unchanged). Headings are in place first so the page reads as a contents
list; sections fill in as slices ship.

### Human approval pauses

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

In library code the same seam is two kwargs on the runner — the flow
file does not change:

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

Replay honesty: resuming re-runs the flow from the top feeding the
stored answers back, so steps before a pause should be reads or
idempotent — there is no serialised stack to resume from, and the docs
do not pretend otherwise. Without `--park`/`park_at_ui=`, `ui.*` keeps
its terminal prompt / headless auto-decide behaviour. The factory's
own `gate="human"` is the same mechanism at plant scale: a finished
pass parks at the Review lane until a person approves or sends it back
(see [Factory](factory.md)).

### Schedule runner

`@schedule` marks a function timer-triggered; the runner is the timer.
One poll — `run_due` — fires what is due, records each firing when
handed a run store, and stamps last-run state so polls never double-fire:

```python
from circuitflow import schedule


@schedule(every=300)               # seconds; or cron="0 9 * * *", daily="09:30"
def poll_inbox() -> dict:
    return {"checked": 3}
```

```bash
circuitflow schedule jobs.py                 # poll loop (Ctrl-C stops)
circuitflow schedule jobs.py --once          # fire what is due now, exit
circuitflow schedule jobs.py --catch-up      # also fire cron jobs missed while down (once)
```

Due semantics: `every` fires when never fired, then at last+interval;
cron fires when its next fire time is at most now. Without `--catch-up`
a cron job with no history fires only if its fire time fell in the last
minute; with it, the runner looks back 8 days and fires each missed job
once on startup. A firing that raises is reported (and visible in the
run record) and still stamped — a broken job cannot spin the loop.

State lives in `.circuitflow/schedule.db` (`--schedule-db` overrides);
in library code it is `circuitflow.scheduler.SqliteScheduleState` (or
`MemoryScheduleState` in tests): `run_due(module, state=..., run_store=store)`.
Scheduled functions take no arguments, or one `{}` input if they
declare a required parameter.

### Reliability kwargs

Retries, timeouts and idempotency keys live at the call site that needs
them — keyword-only, defaults unchanged, so existing files behave
exactly as before:

```python
out = http.post(url, method="POST", body=payload,
                retries=3, retry_backoff=0.5, timeout=10,
                idempotency_key="ticket-7-notify")
rows = database.query(sql, params, engine="postgres", dsn=dsn, retries=2)
```

`http` retries on connection errors and on 429/5xx responses (a normal
4xx returns its `{"error", "status", "data"}` shape immediately, as
always); backoff doubles from `retry_backoff` seconds, capped at 30.
`idempotency_key=` sends an `Idempotency-Key` header so a retried POST
can be deduped by the receiver. `database` retries lock/timeout/
deadlock failures — the shared-sqlite-file case — with the same backoff
shape; other errors propagate on the first attempt.

Defaults for a whole program go in CONFIG once, call sites win:

```python
http.configure(CONFIG)   # CONFIG["http"] = {"retries": 2, "timeout": 10, "retry_backoff": 0.5}
```

### Streaming — planned (library events shipped)

Runner events already stream live to any `on_event` callable — the CLI
prints them as NDJSON as the flow runs, and the telemetry sink above is
the same seam. SSE framing inside the serve dialects is the remaining
piece; the flow file is untouched either way.

### Testing and evaluating

Fake the model by binding, evaluate by cases — no credential, no
network, nothing hosted:

```python
from circuitflow import agent, models
from circuitflow.evalkit import evaluate

CONFIG = {"models": {"fast": {"provider": "fake", "replies": ["urgent", "normal"]}}}
models.configure(CONFIG)

@agent(model="fast")
def classify(ticket: str) -> str:
    """Classify as urgent or normal."""

report = evaluate(classify, [
    {"input": "checkout is down", "expected": "urgent"},
    {"input": "thanks!", "expected": "normal"},
])
print(report.summary())            # 2/2 passed
assert report.ok                   # for CI
```

`{"provider": "fake", "replies": [...]}` is a real binding: each call
consumes the next reply (the last repeats), or `reply=` takes a callable
for content-dependent answers; calls are recorded for assertions. The
judge defaults to equality; `judge=` takes your callable — bool verdict
or numeric score (≥1.0 passes) — so a second model, a rubric, or a
string check all slot in. A raising step or judge fails that case with
the error recorded; the run continues. Cases are dicts or
`(input, expected)` pairs.

### Telemetry

Runner events become OpenTelemetry spans through an `on_event` sink —
one span per node execution, in whatever trace backend you already run:

```python
from circuitflow.core.runner import run
from circuitflow.telemetry import otel_sink

run(module, "triage", (input,), on_event=otel_sink())   # pip install circuitflow[otel]
```

Redaction is on by default: spans carry node id, status and timing,
never outputs (`include_output=True` opts in). `inject_events(events, sink)`
replays a recorded run's events after the fact — spans for a run that
already happened, from the run store, no re-execution. A custom tracer
with OTel's `start_as_current_span` protocol plugs in via `tracer=`.

### Deploying: APIs and workers

API-style serving is shipped in the library (`circuitflow.serve` — see
[Node functions](nodes.md)), now with an `auth=` hook on every dialect:
your callable receives `{"method", "path", "headers", "body"}` and
returns truthy to allow — falsy or raising fails closed with 401:

```python
def auth(info):
    return verify_jwt(info["headers"].get("authorization", ""))  # your IdP, your SDK

app = build_app({"/triage": triage}, auth=auth)          # FastAPI dialect
handler = lambda_handler(routes, auth=auth)              # same hook, Lambda dialect
```

Deploy bundles remain planned. The worker queue is shipped — producers
enqueue `(file, entry, input)` triples into one sqlite queue, workers
claim atomically (many workers, one file), each job runs through the
trace runner and is stamped done/failed:

```bash
circuitflow enqueue triage.py --input '{"ticket_id": 7}'   # {"jobId": …}
circuitflow worker            # loop chewing the queue (.circuitflow/jobs.db)
circuitflow worker --once     # one job, then exit (CI/cron)
```

In library code: `circuitflow.jobs.SqliteJobQueue` (`enqueue`/`claim`/
`complete`/`fail`) and `process_one(queue, loader, run_store=store)`.
All opt-in; none adds a line to a flow file.

Two integrations, a schedule, one board — the shape a small ops bot
takes, whole:

```python
from circuitflow import notify, schedule
from circuitflow.board import SqliteBoard, create_ticket, list_tickets

board = SqliteBoard("ops.db")                     # the factory db you already run


@schedule(every=300)
def slack_to_board():
    """Mirror new Slack alerts onto the board's Triage lane."""
    alerts = fetch_alerts()                       # your own code, your API
    known = {t["title"] for t in list_tickets(board)}
    created = 0
    for alert in alerts:
        if alert["title"] not in known:           # dedupe against the board
            create_ticket(board, {"id": alert["id"], "title": alert["title"], "list": "Triage"})
            created += 1
    if created:
        notify.send("%d new alerts on the board" % created, channel="slack")
    return {"created": created}
```

```bash
circuitflow schedule ops.py     # fires every 5 minutes, recorded
```
