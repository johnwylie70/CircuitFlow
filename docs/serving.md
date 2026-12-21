# Serving APIs & workers

Serve a flow as an HTTP endpoint in six dialects — FastAPI, Flask,
Django, Starlette, Lambda and the standard library — with the same
routing, auth and streaming shape in every one. Your flow file is
untouched either way: serving is about who is listening, not how the
flow is written.

## Serving APIs and auth

You can serve a flow as an HTTP endpoint in six dialects
(`circuitflow.serve`; see [Node functions](nodes.md)), and every one
of them takes the same `auth=` hook: your callable receives
`{"method", "path", "headers", "body"}` and answers truthy to let the
request through. Answer falsy or raise, and it fails closed with 401.
The flow never runs:

```python
def auth(info):
    return verify_jwt(info["headers"].get("authorization", ""))  # your IdP, your SDK

app = build_app({"/triage": triage}, auth=auth)       # FastAPI dialect
handler = lambda_handler(routes, auth=auth)           # same hook, Lambda dialect
```

## Streaming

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
that at build instead of pretending.

Token-level streaming is the other seam: providers implement
`stream_complete()` (text deltas, closing with the assembled reply —
tool calls included), and `@agent(on_token=...)` forwards each delta
as it arrives; the serve-dialect SSE above streams node events.
Budget and fallback wrappers pass streaming through unchanged.

## Bundling for deployment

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

Targets: `fastapi`, `flask`, `django`, `starlette`, `lambda`, `stdlib`.
The bundle refuses a non-empty output directory unless `--force` is
passed; your files are never overwritten silently.

## Queues

An API route is a natural intake seam for long-running work: the request
enqueues an item and answers `202` with an item id, while a worker flow claims
and runs it — the named-queue model (sources → queue → worker) described on
[Queues & workers](queues.md). The flow file stays plain Python either way.
`queue_route(inbox)` from `circuitflow.serve` builds that route for any serve
dialect:

```python
from circuitflow.serve import build_app, queue_route

app = build_app({"/invoices": queue_route(inbox)})   # 202 {"id", "queue", "status": "queued"}
```

## Where to go next

- [Deploying](deploy.md) — machines, AWS, GCP, Azure and Kubernetes
- [Queues & workers](queues.md) — handing work to workers
- [Schedules & jobs](scheduling.md) — timers and the simple job queue
- [Node functions](nodes.md) — `http`, `serve` and the rest behind workflow nodes
