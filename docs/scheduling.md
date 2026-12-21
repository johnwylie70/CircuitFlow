# Schedules & jobs

Two ways to give work a clock and a queue, both recorded in the same
durable run records — see [Durable runs](runs.md). Timers fire functions
(`@schedule`); queues hand work to workers when you would rather offload
it than answer inline. Named queues with workers, leases and retries live on
[Queues & workers](queues.md); this page covers timers and the simpler job
queue. The factory's ticket board is its own queue — see [The board](board.md).

## Schedule runner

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

## Jobs and workers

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

In library code that is `circuitflow.jobs.SqliteJobQueue` (`enqueue`/
`claim`/`complete`/`fail`) and `process_one(queue, loader, run_store=store)`.

This is the **current small queue**: one FIFO table with atomic claims and
`done`/`failed` stamps. It has no claim lease or automatic recovery for a
crashed worker, no retry/backoff/dead-letter policy, and no named queues.
The factory's board is a separate ticket queue with its own states and gate
— see [The board](board.md).

## Named queues

Durable named queues — multiple queues per program, sources, worker flows,
leases/heartbeats, retries/backoff, priority/delay/dedupe, dead-letter hooks
and a worker runner — have their own page: **[Queues & workers](queues.md)**.

```python
from circuitflow import flow, worker, Queue

inbox = Queue("invoices", backend="sqlite", retries=3, lease_seconds=300)


@worker(queue="invoices", lanes=4)
@flow
def handle_invoice(item: dict) -> dict:
    ...


inbox.put({"id": 7}, key="invoice:7")
```

```bash
circuitflow queue jobs.py --once     # poll sources, drain claimable items
```

The factory board remains the factory's opinionated ticket queue; named
queues do not change a factory ([The board](board.md)).

## The shape a small ops bot takes

Two integrations, a schedule, one board — whole:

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

## Where to go next

- [Durable runs](runs.md) — the records every firing lands in
- [Serving APIs & workers](serving.md) — the HTTP seam for the same flows
- [CLI reference](cli.md) — `schedule`, `enqueue`, `worker`
