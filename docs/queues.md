# Queues & workers

A queue is a durable boundary **between runs**: producers put items in,
worker flows claim one item at a time, and people can inspect, pause and
retry the queue. It is deliberately not a step inside a flow — a worker is a
plain `@flow` function that receives one item as its input.

```python
from circuitflow import flow, worker, Queue

inbox = Queue("invoices", backend="sqlite", retries=3, lease_seconds=300)


@worker(queue="invoices", lanes=4)
@flow
def handle_invoice(item: dict) -> dict:
    return {"id": item["id"], "status": "paid"}


inbox.put({"id": 7, "total": 42.0}, key="invoice:7")
```

```bash
circuitflow queue billing.py --once     # poll sources, drain claimable items
circuitflow queue billing.py            # worker loop (Ctrl-C stops)
```

The library is stdlib-only by default; queues live behind a backend protocol
(memory, sqlite, Postgres, or any object with the same methods). The same
`Queue` declaration runs inside Circuitry (where the Queue node compiles to
this Python) and standalone.

## Declaring a queue

```python
Queue(
    name,
    *,
    backend=None,          # "memory" | "sqlite" | "postgres" | backend object
    path=None,             # sqlite file; default .circuitflow/queues.db (or CIRCUITFLOW_QUEUE_DB)
    dsn=None,              # postgres URL (or CIRCUITFLOW_QUEUE_DSN / DATABASE_URL)
    retries=0,             # retries after the first attempt (total attempts = retries + 1)
    lease_seconds=300.0,   # how long a claim stays valid before the reaper returns it
    backoff_seconds=1.0,   # first retry delay; doubles per attempt, capped at max_backoff
    max_backoff=300.0,
    priority=0,            # default priority; higher is claimed first
    concurrency=None,      # max simultaneously leased items
    rate_limit=None,       # max claims per rolling 60 seconds
    sources=None,          # single-provider intake adapters (see Sources)
    on_fail=None,          # callable or message/database/http sink (see Dead-letter)
)
```

`backend=None` resolves from `CIRCUITFLOW_QUEUE_BACKEND` (default `sqlite`).
Named queues are independent: `Queue("invoices", …)` and `Queue("emails", …)`
can share a backend file but never see each other's items. Optional `[postgres]`
extra installs `psycopg` for the shared Postgres backend.

## Producing

```python
item_id = inbox.put(
    {"id": 7, "total": 42.0},
    key="invoice:7",     # idempotency key: repeats return the existing item id
    priority=5,          # optional per-item priority (higher first)
    delay=60,            # optional seconds before the item becomes claimable
)
```

Items are dicts. `key` dedupes repeated puts across the queue: a second put
with the same key returns the existing item's id and creates no new row.
`delay` is a claim delay, not a sleep loop: the row waits in `queued` until
its `availableAt` passes.

## Consuming: `@worker` and the queue loop

Mark a function as a worker with `@worker(queue="…", lanes=N)`; stack it over
`@flow`. The body receives the item payload as its input and returns the
result stored on the item. `lanes` sets how many worker lanes share the queue
when the loop runs (default 1); `lease_seconds` can be overridden per worker.

Run workers in code:

```python
from circuitflow.queues import run_workers, process_one

summary = run_workers(module, once=True)   # poll sources, drain claimable items, exit
run_workers(module)                        # loop until Ctrl-C
done = process_one(queue, handle_invoice)  # claim one item, run, stamp done/failed
```

`run_workers` finds `@worker` functions on a module (or iterable), reuses the
`Queue` objects declared there by name (defaulting to a `Queue(name)` when no
declaration exists), runs **each worker lane** in a thread, reaps expired
leases, and polls sources. `once=True` returns a summary:

```python
{"processed": 2, "done": 2, "failed": 0, "dead": 0,
 "queues": {"invoices": {"done": 2, "failed": 0, "dead": 0, "sources": 1}}}
```

From the CLI, `circuitflow queue FILE` runs the same loop (`--once`,
`--interval`, `--queue`, `--lanes`, `--queue-db`, `--record-db` /
`--no-record`). `--queue NAME` restricts the run to one queue (repeatable);
`--lanes N` overrides every worker's declared lane count. Worker runs are
recorded like any other run when a run store is opened.

### Leases, heartbeats and recovery

`claim()` atomically leases the next due item (`priority` high → low, then
`availableAt`, then insertion order) for `lease_seconds`. While
`process_one` runs the handler it renews the lease every third of the lease
length in a daemon heartbeat thread, so long work is not mistaken for a dead
worker. A crashed worker's lease expires; `reap()` (called by the worker loop)
returns it to `failed` for retry, or moves it to `dead` after the retry
budget. Claims are safe across threads and processes on the same sqlite file
(`BEGIN IMMEDIATE`) and on Postgres (`FOR UPDATE SKIP LOCKED`).

Manual methods on a queue:

| Method | What it does |
|---|---|
| `claim(worker_id=…, lease_seconds=…)` | Lease the next due item; returns its envelope (or `None`). |
| `heartbeat(item_id, worker_id=…, lease_seconds=…)` | Extend a held lease. |
| `complete(item_id, result=…, worker_id=…)` | Mark the item `done` and store its result. |
| `fail(item_id, error=…, worker_id=…)` | Retry with backoff or dead-letter (`on_fail` fires once on `dead`). |
| `reap(now=…)` | Return expired leases to the queue (or dead-letter them). |
| `retry(item_id)` | Requeue a dead/failed/done item with a fresh attempt budget. |
| `get(item_id)` / `list(state=…, limit=…)` / `stats()` | Inspect items and counts by state. |
| `pause()` / `resume()` / `paused()` | Stop or resume claiming (items stay put). |
| `close()` | Close the backend connection (sqlite/Postgres). |

Item states: `queued` → `leased` → `done`; failures move to `failed` (waiting
for backoff, then claimable again) until attempts exceed `retries`, then
`dead`. `concurrency` and `rate_limit` are checked at claim time; `pause`
holds claims until resumed.

## Sources

A source is a **single-provider intake adapter** attached to the queue. The
queue runner polls it with `poll_sources()`, respecting each source's `every`
seconds (state is stored in the queue meta, so restarts do not poll faster
than declared). `run_workers` polls sources in loop mode and once on
`--once`; you can also call `inbox.poll_sources()` yourself. Anything that
needs several steps before enqueueing belongs in a feeder flow that calls
`inbox.put()`.

```python
inbox = Queue(
    "invoices",
    backend="sqlite",
    sources=[
        {"kind": "database", "label": "Unpaid invoices", "backend": "sqlite",
         "file": "billing.db",
         "sql": "select id, total from invoices where state = 'new'", "every": 60,
         "key": "invoice:{id}"},              # optional dedupe key template per row
        {"kind": "start", "label": "Every minute", "nodeType": "schedule",
         "every": 60, "payload": {"tick": True}},
    ],
    on_fail={"kind": "message", "label": "Ops alerts",
             "channel": "slack", "webhookUrl": "{{env.OPS_SLACK_WEBHOOK}}"},
)
```

| Source `kind` | Fields | Behaviour |
|---|---|---|
| `database` | `backend` (or `engine`), `sql`, `params`, `file`/`sqliteFile`, `dsn`, `every`, optional `key` template or `key_field` | Queries rows and puts each row as an item. |
| `start` (`nodeType: "schedule"`) | `every` or `cron`/`daily`, optional `payload` | Puts the payload on each runtime tick. |
| `start` (`nodeType: "webhook"`) | — | Not polled: mount `circuitflow.serve.queue_route(inbox)` on a route, or call `inbox.put(request)` from your own HTTP handler. |

`{{env.NAME}}` references in adapter/sink descriptors resolve from the
environment. A failing source is reported in `poll_sources()`'s results and
logged; it never stops the queue.

For a webhook source, mount a queue route on any `circuitflow.serve` dialect
instead of polling:

```python
from circuitflow.serve import build_app, queue_route

app = build_app({"/invoices": queue_route(inbox)})   # POST -> 202 {"id", "queue", "status"}
```

`queue_route(queue, key=None, priority=None, delay=None)` enqueues the POSTed
JSON object as the item and answers `202` with its id, so the request returns
before any worker runs. It works with every serve dialect (FastAPI, Flask,
Django, Starlette, Lambda, stdlib) and honours their `token=` / `auth=` gates.

## Dead-letter hook (`on_fail`)

When an item dies (`attempts > retries`), `on_fail` fires once with the item
envelope (`id`, `queue`, `item`, `error`, `attempts`, state, times). It can
be a callable or a descriptor using the existing node configs:

- `{"kind": "message", "label": "Ops alerts", "channel": "slack", "webhookUrl": "{{env.OPS_SLACK_WEBHOOK}}"}` — `notify.send`;
- `{"kind": "database", …}` — `database.execute` (same fields as the database source);
- `{"kind": "http"|"plugin"|"action", "url": …, "method": …, "body": …}` — `http.post`;
- a callable (`on_fail=envelope -> None`) for anything else.

A hook failure is logged and never loses the dead-letter state.

## Feeder flows: `queue.put` inside a flow

A flow can hand work off with `inbox.put(...)`; this is the explicit form for
multi-step intake and the feeder side of a queue boundary:

```python
@flow
def watch_invoices(input: dict) -> dict:
    rows = database.query("select id, payload from invoices where state = 'new'")
    for row in rows:
        inbox.put(row, key="invoice:%s" % row["id"])
    return {"queued": len(rows)}
```

## Circuitry canvas

In Circuitry Studio the same model is a thin **Queue** node with reference
wires:

- existing **source** nodes attach to the queue — written into `sources=[…]`
  with the node type as `kind` and its display name as `label`. Built-in poll
  adapters cover a database query and a schedule Start; a webhook Start
  enqueues through `circuitflow.serve.queue_route(inbox)`. Other integrations
  use a feeder flow (`Send to queue`) or a custom adapter descriptor; the
  writer warns when a source node has no built-in adapter;
- the queue attaches to a worker flow's Start — written as
  `@worker(queue=…, lanes=…)` above `@flow`;
- a queue-level failure sink attaches to the queue for `on_fail={…}`;
- Slack/DB/API nodes after the worker's work stay ordinary data-flow steps;
- a feeder flow drops a **Send to queue** step, written as `inbox.put(...)`.

Readers rebuild those side nodes by label on open, so code and canvas stay
two views of the same file. Selecting the **Queue** node edits the
declaration fields (name, backend, retries, lease, backoff, priority,
concurrency, rate limit, path/DSN); selecting a reference wire shows its role
and edits the worker lane count for `@worker`. A queue is never a
queue-in-the-middle node. Item inspection, pause/resume and retries use the
queue object (`stats()`, `list()`, `pause()`, `retry()`) or the
`circuitflow queue FILE` runner.

## What queues do not do

Queues provide lease/retry/recovery semantics, not workflow-engine replay
determinism or exactly-once execution. A handler can run again after a crash
or lease expiry — make side effects idempotent using the item `key` or your
own idempotency key. Workflow determinism, backfills and lineage stay with
engines such as Temporal/Dagster (and CircuitFlow's dialect bridges).

## Where to go next

- [Schedules & jobs](scheduling.md) — timers and the simpler job queue
- [Durable runs](runs.md) — run records and approval pauses
- [Serving APIs & workers](serving.md) — HTTP seams for enqueuing work
- [CLI reference](cli.md) — `queue`, `enqueue`, `worker`
