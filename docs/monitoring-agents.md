# Monitoring your first agent

An agent is harder to debug than normal code. One ticket can hide several
model turns, tool calls, retries, token charges and a fallback to another
model. When a customer question gets the wrong answer — or the bill jumps —
“what actually ran?” is hard to answer from a print statement.

**Monitoring** means recording what happened per step and being able to see it:
which path ran, how long each step took, which model answered, how many tokens
it used, and where it failed. Start locally with a trace printed in your
terminal, then point the same data at your team’s observability backend when
you have one.

If you prototyped in **Circuitry Studio**, the Run Log and run preview are your
local development view. When the workflow becomes a Python file running in CI
or production, OpenTelemetry gives you the same visibility with timestamps,
durations, token usage, errors and backend integration.

---

## Start where you already are

You do not need a backend, collector or vendor account to begin. In order:

| Level | What you use | Good for |
|---|---|---|
| **0. Run records & logs** | `circuitflow run`/`runs`/`inspect`, `configure_logging` | What happened on a local or recent run |
| **1. Console traces** | `configure_telemetry(console=True)` or `CIRCUITFLOW_OTEL=console` | Seeing the agent → model-call span tree and timings in your terminal |
| **2. Metrics** | the same telemetry config, sent to your backend | Token spend, error/fallback rates, latency, guardrail blocks over time |
| **3. Production traces** | OTLP to your backend/collector | Team dashboards, search, alerts, sampled online evaluation |

### Level 0 — what a run already records

```bash
circuitflow run triage.py --input '{"question": "Where is my order?"}'
circuitflow runs                 # list recorded runs
circuitflow inspect <run-id>     # every node event for that run
```

Flow runs can also be logged with `configure_logging("DEBUG")` — see
[Logging](logging.md). This answers “what happened in that local run” but does
not give you model-level spans, token metrics or a backend search UI.

---

## Step 1 — See your first trace, with no backend

Install the OpenTelemetry extra, then run the triage example with the console
exporter:

```bash
pip install "circuitflow[otel]"
CIRCUITFLOW_OTEL=console python examples/triage/triage.py
```

Or configure it in code at startup, before the agent runs:

```python
from circuitflow.telemetry import configure_telemetry

configure_telemetry(service_name="support-triage", console=True)

# ... now run the agent / flow as usual
reply = route_customer_question("Where is my order #4821?")
```

With telemetry on, the terminal prints one span per finished operation. A
single `@agent` call produces a small tree:

```text
circuitflow.agent  support-triage  route_customer_question
└── chat fast
    gen_ai.operation.name = chat
    gen_ai.request.model  = fast
    gen_ai.usage.total_tokens = …
    circuitflow.duration_ms   = …
```

For a `@flow` that calls several functions, the root span `circuitflow.run`
contains a child span per node, so you can see which step was slow or failed.

Content is **not** captured by default — spans carry names, ids, status,
timing, model names and token counts, never prompts, outputs or credentials.
`capture_content=True` (or `CIRCUITFLOW_OTEL_CONTENT=1`) opts in when you
really want content in your trace backend.

---

## Adding monitoring to a single agent you already have

Before — a working agent and nothing else:

```python
from circuitflow import agent

@agent(model="fast")
def route_customer_question(question: str) -> str:
    """Route the customer question to one label."""
```

After — one setup call at process startup (or the `--otel` flag / env var
when launched from the CLI); the agent code is unchanged:

```python
from circuitflow.telemetry import configure_telemetry

configure_telemetry(service_name="support-triage", console=True)

from circuitflow import agent

@agent(model="fast")
def route_customer_question(question: str) -> str:
    """Route the customer question to one label."""
```

- **CLI:** `circuitflow run triage.py --otel` or
  `CIRCUITFLOW_OTEL=console` / `CIRCUITFLOW_OTEL=http://collector:4318`.
- **A model object built directly** (not through `models.make`):
  `instrument_model(model, provider=..., model_id=...)` wraps its calls.
- **Already in a flow / factory?** No flow changes are needed; the runner and
  agents emit spans automatically once telemetry is configured before they
  run.

---

## What gets instrumented

| Surface | What you see |
|---|---|
| Flow run (`core.runner.run`) | `circuitflow.run` root span + child node spans with `circuitflow.status`, `circuitflow.duration_ms`; node runs/duration metrics |
| Model calls (`models.make` results, or `instrument_model`) | `chat <model>` span with `gen_ai.*` attributes (system, request/response model, input/output/total tokens, finish reasons, duration); `circuitflow.model.calls`, `.errors`, `.tokens`, `.duration_ms` metrics |
| `@agent` | `circuitflow.agent` span around the model/tool loop, with `gen_ai.operation.name=invoke_agent` |
| `@harness` | `circuitflow.harness` span with harness name, steps and total tokens |
| Guardrails (`run_guards`) | `circuitflow.guardrail` span (step/phase/blocked/reason) and `circuitflow.guardrail.blocks` counter on a block |
| Evaluations (`evalkit.evaluate`) | `circuitflow.eval.cases`, `.passed` counters and `.pass_rate`/`.duration_ms` histograms |

How to read that for debugging:

- **Wrong route?** Follow the `circuitflow.agent` span to its `chat` child and
  confirm which model binding actually answered (a fallback shows as the
  response model).
- **Slow?** Compare child span durations and look at model duration vs tool
  steps.
- **Expensive?** Check `gen_ai.usage.*` token attributes and
  `circuitflow.model.tokens`.
- **Failed?** Error spans carry the status and exception; provider calls add
  to `circuitflow.model.errors`.

---

## Step 2 — Metrics and alerts

Traces tell you about one run; metrics tell you what is happening across many
runs. The model/agent/guardrail/eval counters and histograms above are
recorded automatically when a meter is configured. With a real backend you can
chart and alert on:

- model call rate, error rate, fallback/rate-limit signals,
- token usage and duration percentiles,
- guardrail block rate,
- eval pass rate from CI or production evaluation runs.

For local experiments you can also pass a custom `meter` / `tracer` to
`configure_telemetry(...)` (see the library’s telemetry tests for a tiny fake
implementation).

---

## Step 3 — Send the same trace to your real backend

When you are ready to share with a team, change where the spans go — not your
agent code:

```python
from circuitflow.telemetry import configure_telemetry

configure_telemetry(
    service_name="support-triage",
    otlp_endpoint="http://localhost:4318",   # or https://<vendor otlp endpoint>
    resource_attributes={"deployment.environment": "production"},
)
```

or via environment/CLI:

```bash
export CIRCUITFLOW_OTEL=http://collector:4318
export OTEL_SERVICE_NAME=support-triage
export OTEL_EXPORTER_OTLP_HEADERS="..."      # backend auth headers
circuitflow run triage.py --otel
```

Any OTLP/OpenTelemetry backend works without vendor-specific code — see
[Integrations](integrations.md#observability-and-apm) for
the connector matrix (Datadog, Honeycomb, Grafana/Tempo, New Relic, Dynatrace,
Splunk, Elastic, AWS X-Ray/CloudWatch, Azure Monitor, GCP Cloud Trace/Langfuse/
Phoenix and more). If you already configured an OpenTelemetry SDK/provider, use
`configure_telemetry(service_name=...)` or pass `tracer=`/`meter=`/
`tracer_provider=`/`meter_provider=`.

---
---

For the complete telemetry surface — every configuration option, instrumented span/metric, export format, propagation helper and log bridge — see [Observability](observability.md) and the [API Reference](api.md).
