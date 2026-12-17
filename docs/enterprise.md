# In production

Running a flow on your laptop is one thing. Running it for real — on a
schedule, for other people, at 3am when it breaks — asks for a few more
things: a record of what each run did, a way to pause and ask a human,
timers, retries, tests that don't call a real model, traces you can
look at, and a choice of how to serve it over HTTP.

Everything on this page does one of those jobs, and none of it changes
your flow file. You switch each piece on where you launch the run: a
CLI flag, a store you hand to the runner, or a keyword on a call. So
`python flow.py` keeps working exactly as it did, with nothing
installed but the core.

Start with run records; the rest hang off them.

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
and `--no-record` opts out entirely. The store is one sqlite file you
can open with any sqlite tool. The schema is `runs` (one row per run:
entry, status, started/ended, args, result, error) and `run_events`
(one ordered row per node boundary). Outputs are JSON; values that are
not JSON-serialisable are stored as their `repr`, never pickled, and
re-parsed on read when they can be.

From your own code it is just as simple, and just as optional. Whether
a run is recorded is decided when you launch it, never inside the
flow:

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

## The rest of the toolbox

Each piece below is off until you ask for it, and each one shows its
own switch in the example.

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

A few details worth knowing. `every` fires straight away the first
time, then every interval after its last firing. A cron job fires when
its next scheduled time has passed. If the runner has been down:
without `--catch-up`, a cron job with no history only fires if its
time fell in the last minute; with `--catch-up`, it looks back eight
days and fires each missed job once. And if a firing raises, the error
is reported and stamped anyway — a broken job should complain loudly
once, not spin the loop complaining forever.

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

### Streaming

Runner events stream live two ways. From the CLI they print as NDJSON
while the flow runs. Over HTTP, turn on `stream=True` in any serve
dialect and the endpoint answers with server-sent events — one
`data:` frame per runner event as it happens, closing with the
outcome:

```python
from circuitflow.serve import build_app

# A (module, entry) route streams real node events:
app = build_app({"/triage": (triage_module, "triage")}, stream=True)
# data: {"nodeId": "load_ticket", "status": "running", ...}
# data: {"nodeId": "load_ticket", "status": "done", "output": {...}, ...}
# data: {"status": "done", "result": {...}}
```

Plain callable routes stream their closing result frame (there are no
node events to stream from a function the runner did not drive), and
tuple routes without `stream=True` fail at build time saying so.
Lambda is the one dialect that cannot stream — API Gateway responses
are not server-sent events — and `lambda_handler(stream=True)` says
that at build instead of pretending. Your flow file is untouched
either way: streaming is about who is listening, not how the flow is
written.

Token-level streaming is the other seam: providers implement
`stream_complete()` (text deltas, closing with the assembled reply —
tool calls included), and `@agent(on_token=...)` forwards each delta
as it arrives; the serve-dialect SSE above streams node events.
Budget and fallback wrappers pass streaming through unchanged.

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
or numeric score (>= `threshold`, default 1.0) — so a second model, a
rubric, or a plain string check all fit. A raising step or judge fails
that case with the error recorded; the run continues.

The evaluation kit goes further: JSON/JSONL/CSV datasets, per-tag and
classification metrics (precision/recall/F1/confusion matrix), latency
and usage/cost hooks, retries/timeouts, async parallel cases, repeated
runs with `pass@k` and flake rate, built-in similarity/token-F1 and
`llm_judge`/`pairwise_judge` judges, baseline report diffs with CI
gates, JSON/JUnit/HTML exports, and safety probes/guardrail scoring.
`circuitflow eval` runs a callable over a dataset and exits 0/1. Full
guide: [Evaluating your agent](evaluating-agents.md) ·
[Checking your agent is safe](checking-agent-safety.md).

### Telemetry

Runner events, model calls, agents, harnesses, guardrails and evaluations
emit OpenTelemetry traces and metrics when configured — in whatever trace
backend you already run:

```python
from circuitflow.telemetry import configure_telemetry
configure_telemetry(service_name="my-app")            # pip install circuitflow[otel]
# or: configure_telemetry(otlp_endpoint="http://localhost:4318")
```

Traces include a root run span and node spans, `gen_ai.*` model spans with
token usage and latency, agent/harness/guardrail spans, and metrics for
calls/errors/tokens/durations/node runs/guardrail blocks/eval pass rates.
Redaction is on by default: spans carry ids, statuses, timings, token counts
and model names, never prompts, outputs or credentials (`capture_content=True`
opts in). `otel_sink(tracer=...)` is an explicit `on_event` sink for runner
events, and `inject_events(events, sink)` replays a recorded run's events
after the fact. The CLI accepts `--otel`, and `CIRCUITFLOW_OTEL` enables
configuration from the environment. Full guide:
[Monitoring your first agent](monitoring-agents.md) ·
[Integrations](integrations.md).

### Deploying: APIs and workers

You can serve a flow as an HTTP endpoint in six dialects
(`circuitflow.serve` — see [Node functions](nodes.md)), and every one
of them takes the same `auth=` hook: your callable receives
`{"method", "path", "headers", "body"}` and answers truthy to let the
request through. Answer falsy or raise, and it fails closed with 401; your flow never runs:

```python
def auth(info):
    return verify_jwt(info["headers"].get("authorization", ""))  # your IdP, your SDK

app = build_app({"/triage": triage}, auth=auth)          # FastAPI dialect
handler = lambda_handler(routes, auth=auth)              # same hook, Lambda dialect
```

If you would rather hand work out than answer it inline, there is a
small queue. Producers enqueue `(file, entry, input)` triples into one
sqlite file. Workers claim jobs atomically, and you can run as many as
you like against the same file. Each job runs through the trace runner
and is stamped done or failed:

```bash
circuitflow enqueue triage.py --input '{"ticket_id": 7}'   # {"jobId": …}
circuitflow worker            # loop chewing the queue (.circuitflow/jobs.db)
circuitflow worker --once     # one job, then exit (CI/cron)
```

In library code that is `circuitflow.jobs.SqliteJobQueue`
(`enqueue`/`claim`/`complete`/`fail`) and `process_one(queue, loader,
run_store=store)`.

When a flow is ready to ship, `circuitflow bundle` writes a small
deploy directory — a copy of your flow file, a generated entrypoint
for the dialect you picked, requirements, and a README. Plain files
you own:

```bash
circuitflow bundle triage.py --target fastapi --out deploy/
# deploy/{triage.py, app.py, requirements.txt, README.md}
circuitflow bundle triage.py --target lambda  --out deploy/
# deploy/{triage.py, handler.py, requirements.txt, README.md}
```

Targets: `fastapi`, `flask`, `starlette`, `django`, `lambda`, `stdlib`.
The bundle refuses a non-empty output directory unless `--force` is
passed; your files are never overwritten silently.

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
