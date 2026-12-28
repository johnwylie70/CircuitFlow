# Observability

Reference for OpenTelemetry traces, metrics, logs and trace context in
CircuitFlow (`circuitflow.telemetry`). For the guided first steps start with
[Monitoring your first agent](monitoring-agents.md); for the complete
signature-level listing see the [API Reference](api-runtime.md#circuitflowtelemetry).

CircuitFlow stays standard-library-only: OpenTelemetry is imported lazily and
every hook is a no-op until configured. Any OTLP/OpenTelemetry backend works
(Datadog, Honeycomb, Grafana/Tempo, New Relic, Dynatrace, Splunk, Elastic,
AWS X-Ray/ADOT, Azure Monitor, GCP Cloud Trace, Langfuse, Phoenix, ...); see
[Integrations](integrations.md#observability-and-apm).

```bash
pip install "circuitflow[otel]"   # opentelemetry-api, -sdk, OTLP/HTTP exporter
```

---

## Public surface at a glance

| Name | Purpose |
|---|---|
| `configure_telemetry(...)` / `reset_telemetry()` / `is_configured()` | Configure or disable OTel tracing/metrics |
| `auto_configure_from_env()` | Configure from `CIRCUITFLOW_OTEL` (called by CLI) |
| `otel_sink(tracer=None, *, service_name="circuitflow", include_output=False)` | Explicit `on_event` sink emitting one span per runner node |
| `inject_events(events, sink)` | Replay recorded runner events through a sink |
| `observe_event(event)` | Feed a runner event to the active configured sink |
| `span(name, attributes=None)` | Context manager for custom spans (records exceptions/status); no-op unconfigured |
| `counter(name, value=1, attributes=None)` / `histogram(name, value, attributes=None, unit=None)` | OTel metrics helpers; no-op unconfigured |
| `instrument_model(model, *, provider=None, model_id=None)` / `TracedModel` | Wrap any model object for `gen_ai.*` spans/metrics |
| `otel_log_handler(logger_provider=None, *, endpoint=None, service_name="circuitflow", level=None)` | Stdlib `logging.Handler` bridge to OpenTelemetry logs |
| `current_trace_id()`, `inject_trace_headers(carrier=None)`, `extract_trace_headers(carrier)`, `use_trace_context(carrier)` | Trace-id lookup and W3C trace-context propagation |

---

## `configure_telemetry` options

| Option | Default | Meaning |
|---|---|---|
| `service_name` | `"circuitflow"` | Service name for tracer/meter/resource |
| `tracer` / `meter` | `None` | Existing OTel-compatible tracer/meter (test doubles allowed) |
| `tracer_provider` / `meter_provider` | `None` | Existing SDK providers |
| `otlp_endpoint` | `None` | Build SDK providers with an OTLP exporter |
| `otlp_protocol` | `"http"` | `"http"` or `"grpc"` OTLP exporter protocol |
| `console` | `False` | Build an SDK provider printing finished spans to stdout (`ConsoleSpanExporter` + `SimpleSpanProcessor`) |
| `resource_attributes` | `None` | Resource attributes (e.g. `{"deployment.environment": "prod"}`) |
| `sample_ratio` | `None` | `TraceIdRatioBased` sampler ratio when building an SDK provider |
| `capture_content` | `False` | Opt in to prompt/completion (`gen_ai.prompt`/`gen_ai.completion`) and runner output attributes |
| `service_version` | `None` | Sets `service.version` resource attribute |

Without `tracer`/`tracer_provider`/`otlp_endpoint`/`console`/resource/sampling
options it uses the globally configured OpenTelemetry tracer/meter. Passing
`otlp_endpoint`/`console`/resource/sampling builds a `TracerProvider` (and
`MeterProvider` when metrics can be configured); builds with `otlp_endpoint`
add `BatchSpanProcessor` and periodic OTLP metric reader. For gRPC or other
exporters install the matching `opentelemetry-exporter-*` package or pass your
own configured provider.

`configure_telemetry` returns an info dict (`service_name`, `tracer`, `meter`,
`capture_content`). `reset_telemetry()` clears the active config;
`is_configured()` reports whether a config is active.

### Environment and CLI

`auto_configure_from_env()` reads `CIRCUITFLOW_OTEL`:

| Value | Effect |
|---|---|
| unset / `0` / `false` / `no` / `off` | Do nothing |
| `1` / `true` / `yes` / `on` | Use the globally configured OTel SDK (`configure_telemetry(service_name=...)`) |
| `console` | Print spans to stdout via `configure_telemetry(console=True)` |
| `http://...` / `https://...` | Build with OTLP/HTTP endpoint (also accepts a bare endpoint string) |
| `grpc://...` | Build with OTLP/gRPC endpoint |

Other variables: `OTEL_SERVICE_NAME` (service name),
`CIRCUITFLOW_OTEL_CONTENT=1` (content capture). The CLI calls
`auto_configure_from_env()` before dispatch and accepts `--otel` on `run` and
`eval`.

---

## What is instrumented

| Surface | Spans / attributes | Metrics |
|---|---|---|
| `core.runner.run` | `circuitflow.run` root span (`circuitflow.entry`, `circuitflow.run_id`); child node spans named by node id with `circuitflow.node`, `circuitflow.started_at`, `circuitflow.status`, `circuitflow.duration_ms`; runner events include `endedAt`/`durationMs` (and `runId` when recorded) | `circuitflow.node.runs` counter, `circuitflow.node.duration_ms` histogram |
| Model calls (`models.make` results while telemetry is configured, or `instrument_model`) | `chat <model>` span with `gen_ai.operation.name=chat`, `gen_ai.system`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.total_tokens`, `gen_ai.response.finish_reasons`, `circuitflow.duration_ms`; content attrs only with `capture_content=True` | `circuitflow.model.calls`, `circuitflow.model.errors`, `circuitflow.model.tokens` (kind input/output), `circuitflow.model.duration_ms` |
| `@agent` | `circuitflow.agent` span (`circuitflow.agent`, `gen_ai.operation.name=invoke_agent`) around the model/tool loop | covered via model calls |
| `@harness` | `circuitflow.harness` span (`circuitflow.harness`, `gen_ai.operation.name=invoke_agent`, after run: `circuitflow.harness.steps`, `circuitflow.harness.usage.total_tokens`) | covered via model calls |
| Guardrails (`run_guards`) | `circuitflow.guardrail` span (`circuitflow.step`, `circuitflow.phase`, `circuitflow.guard.count`; on block `circuitflow.guardrail.blocked`, `circuitflow.guardrail.reason`) | `circuitflow.guardrail.blocks` counter |
| `evalkit.evaluate` | — | `circuitflow.eval.cases` counter (`status=ok\|fail`), `circuitflow.eval.passed` counter, `circuitflow.eval.pass_rate` histogram, `circuitflow.eval.duration_ms` histogram |

Note: auto-instrumentation currently covers flow runs/nodes, model calls,
agents, harnesses, guardrails and eval metrics. Tool execution (`execute_tool`)
spans, knowledge/retrieval spans, handoff spans, factory/board lifecycle,
workers, scheduler and serve HTTP server spans are not auto-emitted yet — wrap
those with `span(...)` where needed; see
[Monitoring your first agent](monitoring-agents.md) for reading traces.

Redaction is the default: ids, statuses, timings, model names and token counts
only; prompts/outputs/credentials never go into spans unless
`capture_content=True` (`include_output=True` for `otel_sink`).

---

## Explicit runner sink and replay

```python
from circuitflow.core.runner import run
from circuitflow.telemetry import otel_sink, inject_events

events = []
run(module, "triage", (input,), on_event=otel_sink(tracer=my_tracer))
```

`otel_sink(tracer=None, service_name="circuitflow", include_output=False)`
returns a callable `on_event` sink; each `running` event opens a span and
`done`/`error`/`skipped` closes it with `circuitflow.node`,
`circuitflow.started_at`, `circuitflow.status`, `circuitflow.duration_ms` and
optional `circuitflow.output` (`repr` truncated to 500 chars). Same-named/
nested nodes on a thread use a stack. `inject_events(events, sink)` replays
recorded events through any sink and returns the count.

When telemetry is configured, `observe_event` feeds runner events into the
active sink automatically. A custom `tracer` only needs
`start_as_current_span(name)`.

---

## Custom spans, metrics and logs

```python
from circuitflow.telemetry import span, counter, histogram

with span("render_invoice", {"invoice.id": "INV-42"}) as s:
    counter("invoice.rendered", 1, {"format": "pdf"})
    histogram("invoice.render_ms", 128.0, {"format": "pdf"}, unit="ms")
```

No-ops when telemetry is not configured. `span` records exceptions and closes
with error status; `counter`/`histogram` cache instruments per meter (`unit=`
sets histogram unit).

Logs: `configure_logging("INFO", handlers=[otel_log_handler(...)])` ships
`circuitflow` logs via OpenTelemetry (`[otel]` extra; OTLP/HTTP log exporter
when creating a provider, or pass `logger_provider=`). Any other stdlib
handler works for CloudWatch/Cloud Logging/Event Hub/SIEM — see
[Logging](logging.md).

---

## Trace context propagation

```python
from circuitflow.telemetry import (
    current_trace_id, inject_trace_headers, extract_trace_headers, use_trace_context,
)

trace_id = current_trace_id()                          # hex id or None
headers = inject_trace_headers({"x-request-id": "abc"})  # adds traceparent when available
with use_trace_context(incoming_headers):
    run_flow(...)
```

Delegates to OpenTelemetry's configured propagator when installed and degrades
to harmless no-ops when unavailable. `inject_trace_headers` returns a new dict
with injected headers; `extract_trace_headers` returns an OTel context or
`None`.

---

## Testing

With telemetry off, instrumentation is silent. In tests pass fake tracer/meter
objects to `configure_telemetry(tracer=..., meter=...)`, inspect recorded spans
and metric points, then call `reset_telemetry()`. See
`tests/test_telemetry.py` and `tests/test_telemetry_extended.py`.

---

## Extend and integrate

- **More spans** — automatic spans cover flow runs/nodes, model calls, agents,
  harnesses, guardrails and eval metrics; wrap serve HTTP requests,
  factory/board lifecycle, worker/job processing or scheduler runs with
  `span(...)`, or feed runner events through your own `on_event` sink.
- **Cost** — usage is metered and priced in the local state ledger
  ([MLOps coverage](mlops.md)); add cost attributes to custom spans/metrics or
  register a price source when your billing level differs.
- **Content capture** — off by default; enable only for data allowed to reach
  your backend and redact at the boundary first.
- **Exporters** — any OTLP backend, custom `tracer=`/`meter=`/`tracer_provider=`;
  the `[otel]` extra covers OTLP/HTTP, and gRPC or vendor exporters can be
  installed and passed as your own provider.
