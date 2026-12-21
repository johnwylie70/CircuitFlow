# In production

Running a flow on your laptop is one thing. Running it for real — on a
schedule, for other people, at 3am when it breaks — asks for a few more
things. The pieces that carry that load each have their own page:

- [Durable runs](runs.md) — run records, approval pauses, `resume`, and the `RunStore` protocol
- [Schedules & jobs](scheduling.md) — `@schedule` timers and cron, and the simple enqueue/worker queue
- [Queues & workers](queues.md) — named durable queues, sources, `@worker` flows, leases, retries and dead-letter hooks
- [Serving APIs & workers](serving.md) — six HTTP dialects, auth hooks, SSE streaming, `bundle`

None of it changes your flow file. You switch each piece on where you
launch the run: a CLI flag, a store you hand to the runner, or a keyword
on a call. So `python flow.py` keeps working exactly as it did, with
nothing installed but the core.

This page covers the rest of the production checklist: reliability,
tests that don't call a real model, and traces you can look at.

## Reliability kwargs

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

## Testing and evaluating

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
judge decides what "correct" means — see [Judges](judges.md); the
default is equality. A raising step or judge fails that case with the
error recorded; the run continues.

The evaluation kit goes further: JSON/JSONL/CSV datasets, per-tag and
classification metrics (precision/recall/F1/confusion matrix), latency
and usage/cost hooks, repeated runs with `pass@k` and flake rate,
baseline report diffs with CI gates, and safety probes/guardrail
scoring. `circuitflow eval` runs a callable over a dataset and exits
0/1. Full guide: [Evaluating your agent](evaluating-agents.md) ·
[Checking your agent is safe](checking-agent-safety.md).

## Telemetry

Runner events, model calls, agents, harnesses, guardrails and evaluations
emit OpenTelemetry traces and metrics when configured — in whatever
trace backend you already run:

```python
from circuitflow.telemetry import configure_telemetry
configure_telemetry(service_name="my-app")            # pip install circuitflow[otel]
# or: configure_telemetry(otlp_endpoint="http://localhost:4318")
```

Traces include a root run span and node spans, `gen_ai.*` model spans with
token usage and latency, agent/harness/guardrail spans, and metrics for
calls/errors/tokens/durations/node runs/guardrail blocks/eval pass rates.
Redaction is on by default: spans carry ids, statuses, timings, token
counts and model names, never prompts, outputs or credentials
(`capture_content=True` opts in). The CLI accepts `--otel`, and
`CIRCUITFLOW_OTEL` enables configuration from the environment. Full
guide: [Monitoring your first agent](monitoring-agents.md) ·
[Integrations](integrations.md).
