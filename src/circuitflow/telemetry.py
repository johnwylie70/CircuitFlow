"""Telemetry — OpenTelemetry tracing, metrics and trace propagation.

CircuitFlow stays stdlib-only: the OpenTelemetry API is imported lazily, only
when telemetry is actually configured or `otel_sink()` is called without your
own tracer. Every hook is a no-op until `configure_telemetry(...)` runs, so
ordinary library use pays nothing.

Two ways to use it:

1. **Zero-code-ish configuration** — call `configure_telemetry()` once early
   (or run `circuitflow run --otel` / `CIRCUITFLOW_OTEL=1`). The runner emits
   a root run span and child node spans, model calls become `gen_ai.*` chat
   spans with token usage and latency, guardrails record block spans/counters,
   and metrics are recorded alongside.

       from circuitflow.telemetry import configure_telemetry
       configure_telemetry(service_name="my-app")   # pip install circuitflow[otel]
       # or: configure_telemetry(otlp_endpoint="http://localhost:4318")

2. **Explicit sink** — `otel_sink(tracer=...)` turns runner events into one
   span per node, and `inject_events(events, sink)` replays a recorded run's
   events through a sink after the fact.

Redaction is on by default: spans carry ids, statuses, timings, token counts
and model names, never prompts, outputs or credentials. Pass
`capture_content=True` (or `include_output=True` for `otel_sink`) only for data
you are happy to send to your trace backend.

Enterprise systems (Datadog, Honeycomb, Grafana/Tempo, New Relic, Dynatrace,
Splunk, Elastic, AWS X-Ray/ADOT, Azure Monitor, GCP Cloud Trace, Langfuse,
Arize Phoenix, ...) all speak OTLP/OpenTelemetry; point an OTLP exporter at
them and the spans/metrics here flow in without per-vendor code.
"""

from __future__ import annotations

import contextvars
import json
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("telemetry")

# ── Active instrumentation state ──────────────────────────────────────────────


class _NullSpan:
    """No-op span surface so instrumentation code needs no branches."""

    def set_attribute(self, key: str, value: Any) -> None:
        pass

    def add_event(self, name: str, attributes: Optional[Mapping[str, Any]] = None) -> None:
        pass

    def record_exception(self, exception: BaseException) -> None:
        pass

    def set_status(self, *args: Any, **kwargs: Any) -> None:
        pass


_NULL_SPAN = _NullSpan()


class _TelemetryConfig:
    def __init__(
        self,
        *,
        service_name: str,
        tracer: Any,
        meter: Any = None,
        capture_content: bool = False,
        service_version: Optional[str] = None,
    ) -> None:
        self.service_name = service_name
        self.tracer = tracer
        self.meter = meter
        self.capture_content = bool(capture_content)
        self.service_version = service_version
        self._instruments: Dict[Tuple[str, str], Any] = {}
        self._lock = threading.Lock()
        self._active_sink: Optional[Callable[[Dict[str, Any]], None]] = None


_config: Optional[_TelemetryConfig] = None
_config_lock = threading.Lock()
_init_done = contextvars.ContextVar("circuitflow_telemetry_init_done", default=False)


def is_configured() -> bool:
    return _config is not None


def configure_telemetry(
    service_name: str = "circuitflow",
    *,
    tracer: Any = None,
    meter: Any = None,
    tracer_provider: Any = None,
    meter_provider: Any = None,
    otlp_endpoint: Optional[str] = None,
    otlp_protocol: str = "http",
    console: bool = False,
    resource_attributes: Optional[Mapping[str, Any]] = None,
    sample_ratio: Optional[float] = None,
    capture_content: bool = False,
    service_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Turn on OpenTelemetry tracing/metrics for the process.

    Pass an existing `tracer=` / `meter=` (or `tracer_provider=` /
    `meter_provider=`) to plug CircuitFlow into your configured pipeline, or
    let this helper build an SDK provider — optionally with an OTLP exporter
    (`otlp_endpoint=`, `otlp_protocol="http"|"grpc"`) and/or `console=True`
    (prints each finished span to stdout for a zero-backend local look),
    resource attributes and `sample_ratio=`. Without any of those it uses the
    globally configured OpenTelemetry tracer/meter (`pip install
    circuitflow[otel]`).

    Returns a small info dict (`service_name`, `tracer`, `meter`,
    `capture_content`). Call `reset_telemetry()` in tests or to turn it off.
    """
    global _config
    tracer_obj = tracer
    meter_obj = meter
    provider_trace = tracer_provider
    provider_meter = meter_provider
    attributes = dict(resource_attributes or {})
    attributes.setdefault("service.name", service_name)
    if service_version:
        attributes.setdefault("service.version", service_version)

    # Build SDK providers only when the caller asked for exporter/resource/sampling
    # behaviour; otherwise use the globally configured tracer/meter (which may be
    # a test double or the user's already-configured OTel SDK).
    build_sdk = bool(
        tracer_obj is None
        and provider_trace is None
        and (otlp_endpoint or console or resource_attributes
             or sample_ratio is not None or service_version)
    )
    if tracer_obj is None and provider_trace is None and not build_sdk:
        tracer_obj = _default_tracer(service_name)

    if build_sdk or otlp_endpoint:
        try:
            from opentelemetry.sdk.resources import Resource
        except ImportError:
            raise CircuitFlowError(
                "telemetry needs OpenTelemetry — pip install circuitflow[otel] "
                "(or pass your own tracer=)"
            )
        resource = Resource.create(attributes) if attributes else None
        if provider_trace is None and tracer_obj is None:
            try:
                from opentelemetry.sdk.trace import TracerProvider
                from opentelemetry.sdk.trace.export import (
                    BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor,
                )
            except ImportError:
                raise CircuitFlowError(
                    "telemetry needs OpenTelemetry — pip install circuitflow[otel] "
                    "(or pass your own tracer=)"
                )
            provider_trace = TracerProvider(
                resource=resource,
                sampler=_sampler(sample_ratio),
            )
            if console:
                provider_trace.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
            if otlp_endpoint:
                provider_trace.add_span_processor(BatchSpanProcessor(_otlp_span_exporter(otlp_endpoint, otlp_protocol)))
            try:
                from opentelemetry import trace as _otel_trace

                _otel_trace.set_tracer_provider(provider_trace)
            except Exception:
                pass
        if provider_meter is None and meter_obj is None:
            try:
                from opentelemetry.sdk.metrics import MeterProvider
                from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
            except ImportError:
                provider_meter = None
            else:
                readers = []
                if otlp_endpoint:
                    try:
                        reader = PeriodicExportingMetricReader(
                            _otlp_metric_exporter(otlp_endpoint, otlp_protocol)
                        )
                        readers.append(reader)
                    except Exception as exc:
                        _log.warning("OTLP metric exporter unavailable: %s", exc)
                provider_meter = MeterProvider(resource=resource, metric_readers=readers)
                try:
                    from opentelemetry import metrics as _otel_metrics

                    _otel_metrics.set_meter_provider(provider_meter)
                except Exception:
                    pass
        if tracer_obj is None and provider_trace is not None:
            tracer_obj = provider_trace.get_tracer(service_name)
        if meter_obj is None and provider_meter is not None:
            try:
                meter_obj = provider_meter.get_meter(service_name)
            except Exception:
                meter_obj = None

    if tracer_obj is None and provider_trace is not None:
        tracer_obj = provider_trace.get_tracer(service_name)
    if meter_obj is None and provider_meter is not None:
        try:
            meter_obj = provider_meter.get_meter(service_name)
        except Exception:
            meter_obj = None
    if meter_obj is None and tracer_obj is not None and not build_sdk:
        # Use the globally configured meter when available; metrics are optional.
        try:
            from opentelemetry import metrics as _otel_metrics

            meter_obj = _otel_metrics.get_meter(service_name)
        except Exception:
            meter_obj = None

    cfg = _TelemetryConfig(
        service_name=service_name,
        tracer=tracer_obj,
        meter=meter_obj,
        capture_content=capture_content,
        service_version=service_version,
    )
    with _config_lock:
        _config = cfg
    # Automatically observe runner events through the active sink unless the
    # caller explicitly passes their own otel_sink (duplicates are harmless for
    # spans but we still keep the active sink available for direct runner use).
    if cfg.tracer is not None:
        cfg._active_sink = _EventSink(
            cfg.tracer, include_output=capture_content, record_metrics=True
        )
    return {
        "service_name": service_name,
        "tracer": tracer_obj,
        "meter": meter_obj,
        "capture_content": bool(capture_content),
    }


def reset_telemetry() -> None:
    """Disable telemetry and drop the active tracer/meter (tests, teardown)."""
    global _config
    with _config_lock:
        _config = None


def _sampler(sample_ratio: Optional[float]) -> Any:
    if sample_ratio is None:
        return None
    try:
        from opentelemetry.sdk.trace.sampling import TraceIdRatioBased
    except ImportError:
        raise CircuitFlowError(
            "telemetry sampling needs OpenTelemetry — pip install circuitflow[otel]"
        )
    return TraceIdRatioBased(float(sample_ratio))


def _otlp_span_exporter(endpoint: str, protocol: str) -> Any:
    protocol = str(protocol or "http").lower()
    try:
        if protocol == "grpc":
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        else:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    except ImportError:
        raise CircuitFlowError(
            "OTLP export needs the OpenTelemetry exporter — pip install circuitflow[otel] "
            "(opentelemetry-exporter-otlp-proto-%s)" % ("grpc" if protocol == "grpc" else "http")
        )
    return OTLPSpanExporter(endpoint=endpoint)


def _otlp_metric_exporter(endpoint: str, protocol: str) -> Any:
    protocol = str(protocol or "http").lower()
    try:
        if protocol == "grpc":
            from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
        else:
            from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    except ImportError:
        raise CircuitFlowError(
            "OTLP metrics need the OpenTelemetry exporter — pip install circuitflow[otel] "
            "(opentelemetry-exporter-otlp-proto-%s)" % ("grpc" if protocol == "grpc" else "http")
        )
    return OTLPMetricExporter(endpoint=endpoint)


def auto_configure_from_env() -> bool:
    """Configure telemetry from `CIRCUITFLOW_OTEL` when set.

    Values: unset/`0`/`false` do nothing; `1`/`true` uses the globally
    configured OTel SDK; any other value is treated as an OTLP endpoint URL
    (`http://...` or `grpc://...` selects the OTLP protocol).
    """
    import os

    raw = os.environ.get("CIRCUITFLOW_OTEL")
    if not raw or str(raw).strip().lower() in ("0", "false", "no", "off"):
        return False
    raw = str(raw).strip()
    endpoint = None
    protocol = "http"
    console = False
    if raw.lower() in ("1", "true", "yes", "on"):
        if is_configured():
            return True
        configure_telemetry(service_name=os.environ.get("OTEL_SERVICE_NAME", "circuitflow"))
        return True
    if raw.lower() == "console":
        console = True
    elif raw.startswith("grpc://"):
        endpoint = raw
        protocol = "grpc"
    elif raw.startswith("http://") or raw.startswith("https://"):
        endpoint = raw
        protocol = "http"
    else:
        endpoint = raw
    if is_configured():
        return True
    configure_telemetry(
        service_name=os.environ.get("OTEL_SERVICE_NAME", "circuitflow"),
        otlp_endpoint=endpoint,
        otlp_protocol=protocol,
        console=console,
        capture_content=os.environ.get("CIRCUITFLOW_OTEL_CONTENT", "").lower() in ("1", "true", "yes"),
    )
    return True


# ── Span and metric helpers ───────────────────────────────────────────────────


def _clean(value: Any, *, limit: int = 500) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "…"
    try:
        return json.dumps(value, default=str)[:limit]
    except Exception:
        return repr(value)[:limit]


def _set_attributes(span: Any, attributes: Optional[Mapping[str, Any]]) -> None:
    if not attributes:
        return
    for key, value in attributes.items():
        if value is None:
            continue
        try:
            span.set_attribute(str(key), _clean(value))
        except Exception:
            pass


@contextmanager
def span(name: str, attributes: Optional[Mapping[str, Any]] = None):
    """Context manager for a span; a no-op when telemetry is not configured."""
    cfg = _config
    if cfg is None or cfg.tracer is None:
        yield _NULL_SPAN
        return
    manager = cfg.tracer.start_as_current_span(name)
    real_span = manager.__enter__()
    _set_attributes(real_span, attributes)
    try:
        yield real_span
    except Exception as exc:
        try:
            if hasattr(real_span, "record_exception"):
                real_span.record_exception(exc)
            manager.__exit__(type(exc), exc, exc.__traceback__)
        except Exception:
            pass
        raise
    else:
        try:
            manager.__exit__(None, None, None)
        except Exception as exc:
            _log.warning("telemetry span close failed for %s: %s", name, exc)


def _instruments(cfg: _TelemetryConfig) -> Dict[Tuple[str, str], Any]:
    return cfg._instruments


def counter(name: str, value: float = 1, attributes: Optional[Mapping[str, Any]] = None) -> None:
    """Record an OpenTelemetry counter (no-op when no meter is configured)."""
    cfg = _config
    if cfg is None or cfg.meter is None:
        return
    try:
        with cfg._lock:
            key = (name, "counter")
            instrument = cfg._instruments.get(key)
            if instrument is None:
                instrument = cfg.meter.create_counter(name)
                cfg._instruments[key] = instrument
        instrument.add(float(value), {str(k): _clean(v) for k, v in (attributes or {}).items()
                                      if v is not None})
    except Exception as exc:
        _log.debug("metric %s failed: %s", name, exc)


def histogram(name: str, value: float, attributes: Optional[Mapping[str, Any]] = None,
              unit: Optional[str] = None) -> None:
    """Record an OpenTelemetry histogram (no-op when no meter is configured)."""
    cfg = _config
    if cfg is None or cfg.meter is None:
        return
    try:
        with cfg._lock:
            key = (name, "histogram", unit or "")
            instrument = cfg._instruments.get(key)
            if instrument is None:
                kwargs = {"unit": unit} if unit else {}
                instrument = cfg.meter.create_histogram(name, **kwargs)
                cfg._instruments[key] = instrument
        instrument.record(float(value), {str(k): _clean(v) for k, v in (attributes or {}).items()
                                         if v is not None})
    except Exception as exc:
        _log.debug("metric %s failed: %s", name, exc)


def current_trace_id() -> Optional[str]:
    """Hex trace id of the active span, or None when unavailable."""
    try:
        from opentelemetry import trace as _otel_trace

        span_obj = _otel_trace.get_current_span()
        ctx = span_obj.get_span_context() if span_obj is not None else None
        trace_id = getattr(ctx, "trace_id", 0) if ctx is not None else 0
        if trace_id:
            return format(trace_id, "032x")
    except Exception:
        pass
    return None


def inject_trace_headers(carrier: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Inject W3C trace context (`traceparent`) into a header dict for propagation."""
    out = dict(carrier or {})
    try:
        from opentelemetry.propagate import inject

        inject(out)
    except Exception:
        pass
    return out


def extract_trace_headers(carrier: Mapping[str, str]) -> Any:
    """Extract W3C trace context from incoming headers into an OTel context."""
    try:
        from opentelemetry.propagate import extract

        return extract(dict(carrier))
    except Exception:
        return None


@contextmanager
def use_trace_context(carrier: Mapping[str, str]):
    """Make an incoming request's trace context current (for serve/worker edges)."""
    ctx = extract_trace_headers(carrier)
    if ctx is None:
        yield
        return
    try:
        from opentelemetry.context import attach, detach
    except Exception:
        yield
        return
    token = attach(ctx)
    try:
        yield
    finally:
        try:
            detach(token)
        except Exception:
            pass


def otel_log_handler(
    logger_provider: Any = None,
    *,
    endpoint: Optional[str] = None,
    service_name: str = "circuitflow",
    level: Any = None,
) -> Any:
    """A stdlib `logging.Handler` that ships `circuitflow` logs through OpenTelemetry.

    Pass your own `logger_provider=`, or let this helper build one (with an
    OTLP/HTTP log exporter when the exporter package is installed). Install it
    with `configure_logging(handlers=[otel_log_handler(...)])` or on any
    stdlib logger. Requires the `[otel]` extra; raises a named CircuitFlowError
    when OpenTelemetry logging support is unavailable.
    """
    try:
        from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.resources import Resource
    except ImportError:
        raise CircuitFlowError(
            "OpenTelemetry logging needs OpenTelemetry — pip install circuitflow[otel]"
        )
    provider = logger_provider
    if provider is None:
        try:
            from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        except ImportError:
            raise CircuitFlowError(
                "OTLP log export needs the OpenTelemetry exporter — "
                "pip install circuitflow[otel] (opentelemetry-exporter-otlp-proto-http)"
            )
        provider = LoggerProvider(
            resource=Resource.create({"service.name": service_name})
        )
        exporter = OTLPLogExporter(endpoint=endpoint) if endpoint else OTLPLogExporter()
        provider.add_log_record_processor(BatchLogRecordProcessor(exporter))
        try:
            from opentelemetry import _logs as _otel_logs

            _otel_logs.set_logger_provider(provider)
        except Exception:
            pass
    handler = LoggingHandler(logger_provider=provider)
    if level is not None:
        handler.setLevel(level)
    return handler


# ── Runner event sink ─────────────────────────────────────────────────────────


class _EventSink:
    """One span per node execution: opened on `running`, closed on
    `done`/`error`/`skipped` with status, timing and optional output recorded."""

    def __init__(self, tracer: Any, *, include_output: bool = False,
                 record_metrics: bool = False) -> None:
        self._tracer = tracer
        self._include_output = include_output
        self._record_metrics = record_metrics
        # Stack per (thread, nodeId) so same-named/reentrant nodes don't collide.
        self._open: Dict[Tuple[int, str], List[Tuple[Any, Any, float]]] = {}
        self._lock = threading.Lock()

    def _set(self, span: Any, key: str, value: Any) -> None:
        try:
            span.set_attribute(key, _clean(value))
        except Exception:
            pass

    def __call__(self, event: Dict[str, Any]) -> None:
        node_id = str(event.get("nodeId") or "unknown")
        status = str(event.get("status") or "")
        key = (threading.get_ident(), node_id)
        if status == "running":
            cm = self._tracer.start_as_current_span(node_id)
            span = cm.__enter__()
            self._set(span, "circuitflow.node", node_id)
            started_at = event.get("startedAt")
            if started_at is not None:
                self._set(span, "circuitflow.started_at", float(started_at))
            with self._lock:
                self._open.setdefault(key, []).append((cm, span, time.time()))
            return
        if status in ("done", "error", "skipped"):
            with self._lock:
                stack = self._open.get(key)
                opened = stack.pop() if stack else None
                if stack is not None and not stack:
                    self._open.pop(key, None)
            if opened is None:
                cm = self._tracer.start_as_current_span(node_id)
                span = cm.__enter__()
                opened = (cm, span, time.time())
            cm, span, started_wall = opened
            self._set(span, "circuitflow.status", status)
            started_at = event.get("startedAt")
            end_at = event.get("endedAt")
            if started_at is not None and end_at is not None:
                duration_ms = max(0.0, (float(end_at) - float(started_at)) * 1000.0)
            elif event.get("durationMs") is not None:
                duration_ms = max(0.0, float(event["durationMs"]))
            else:
                duration_ms = max(0.0, (time.time() - started_wall) * 1000.0)
            self._set(span, "circuitflow.duration_ms", duration_ms)
            if self._include_output:
                self._set(span, "circuitflow.output", repr(event.get("output"))[:500])
            if self._record_metrics:
                counter("circuitflow.node.runs", 1, {"status": status})
                histogram("circuitflow.node.duration_ms", duration_ms, unit="ms")
            exc_type, exc_value = (None, None)
            if status == "error":
                exc_type = RuntimeError  # duck-typed tracers accept a type
                exc_value = RuntimeError(str(event.get("output")))
            try:
                cm.__exit__(exc_type, exc_value, None)
            except Exception as exc:  # telemetry never breaks the flow
                _log.warning("telemetry span close failed for %s: %s", node_id, exc)


def otel_sink(tracer: Any = None, *, service_name: str = "circuitflow",
              include_output: bool = False) -> Callable[[Dict[str, Any]], None]:
    """An `on_event` sink emitting one span per node execution.

    `tracer` is anything with OTel's `start_as_current_span(name)` —
    normally the library's own (`pip install circuitflow[otel]`), but a
    test double or another vendor's tracer with the same protocol works.
    """
    resolved = tracer if tracer is not None else _default_tracer(service_name)
    return _EventSink(resolved, include_output=include_output)


def observe_event(event: Dict[str, Any]) -> None:
    """Feed a runner event to the configured telemetry sink (called by runner)."""
    cfg = _config
    if cfg is not None and cfg._active_sink is not None:
        try:
            cfg._active_sink(event)
        except Exception as exc:
            _log.debug("telemetry observe_event failed: %s", exc)


def _default_tracer(service_name: str):
    try:
        from opentelemetry import trace
    except ImportError:
        raise CircuitFlowError(
            "telemetry needs OpenTelemetry — pip install circuitflow[otel] "
            "(or pass your own tracer=)")
    return trace.get_tracer(service_name)


def inject_events(events: Iterable[Dict[str, Any]],
                  sink: Callable[[Dict[str, Any]], None]) -> int:
    """Replay recorded events through a sink; returns how many were sent."""
    count = 0
    for event in events:
        sink(dict(event))
        count += 1
    return count


# ── Model instrumentation ─────────────────────────────────────────────────────


class TracedModel:
    """Wrap a model object: every `complete`/`stream_complete` becomes a GenAI span.

    Delegates all attributes/other methods to the wrapped model. Safe to wrap
    even when telemetry is off — calls pass straight through with no span.
    """

    def __init__(self, inner: Any, *, provider: Optional[str] = None,
                 model_id: Optional[str] = None) -> None:
        self._inner = inner
        self._provider = provider
        self._model_id = model_id or getattr(inner, "name", "model")
        self.name = getattr(inner, "name", self._model_id)
        self.window = getattr(inner, "window", None)
        self.supports_tools = bool(getattr(inner, "supports_tools", False))
        self._inner_model = inner

    def _attrs(self) -> Dict[str, Any]:
        return {
            "gen_ai.operation.name": "chat",
            "gen_ai.system": self._provider or "circuitflow",
            "gen_ai.request.model": self._model_id,
            "gen_ai.response.model": getattr(self._inner, "name", self._model_id),
        }

    def complete(self, messages: Any, tools: Any = None, **kwargs: Any) -> Any:
        if _config is None:
            return self._inner.complete(messages, tools, **kwargs)
        started = time.perf_counter()
        attrs = self._attrs()
        try:
            with span("chat %s" % self._model_id, attrs) as sp:
                reply = self._inner.complete(messages, tools, **kwargs)
                usage = getattr(reply, "usage", None)
                prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
                total_tokens = int(getattr(usage, "total_tokens", 0) or
                                   (prompt_tokens + completion_tokens))
                if prompt_tokens:
                    _set_attributes(sp, {"gen_ai.usage.input_tokens": prompt_tokens})
                    counter("circuitflow.model.tokens", prompt_tokens,
                            {"kind": "input", "model": self._model_id})
                if completion_tokens:
                    _set_attributes(sp, {"gen_ai.usage.output_tokens": completion_tokens})
                    counter("circuitflow.model.tokens", completion_tokens,
                            {"kind": "output", "model": self._model_id})
                if total_tokens:
                    _set_attributes(sp, {"gen_ai.usage.total_tokens": total_tokens})
                finish = getattr(reply, "finish_reason", "")
                if finish:
                    _set_attributes(sp, {"gen_ai.response.finish_reasons": str(finish)})
                if _config is not None and _config.capture_content:
                    _set_attributes(sp, {
                        "gen_ai.prompt": json.dumps(messages, default=str)[:1000],
                        "gen_ai.completion": str(getattr(reply, "text", ""))[:1000],
                    })
                duration_ms = (time.perf_counter() - started) * 1000.0
                _set_attributes(sp, {"circuitflow.duration_ms": duration_ms})
                counter("circuitflow.model.calls", 1,
                        {"status": "ok", "model": self._model_id})
                histogram("circuitflow.model.duration_ms", duration_ms,
                          {"model": self._model_id}, "ms")
            return reply
        except Exception as exc:
            duration_ms = (time.perf_counter() - started) * 1000.0
            counter("circuitflow.model.calls", 1,
                    {"status": "error", "model": self._model_id,
                     "error": type(exc).__name__})
            counter("circuitflow.model.errors", 1,
                    {"model": self._model_id, "error": type(exc).__name__})
            histogram("circuitflow.model.duration_ms", duration_ms,
                      {"model": self._model_id, "status": "error"}, "ms")
            raise

    def stream_complete(self, messages: Any, tools: Any = None, **kwargs: Any) -> Any:
        if _config is None:
            yield from self._inner.stream_complete(messages, tools, **kwargs)
            return
        started = time.perf_counter()
        with span("chat %s" % self._model_id, self._attrs()) as sp:
            reply = None
            try:
                for event in self._inner.stream_complete(messages, tools, **kwargs):
                    if event.get("type") == "reply":
                        reply = event.get("reply")
                    yield event
            except Exception as exc:
                if hasattr(sp, "record_exception"):
                    sp.record_exception(exc)
                duration_ms = (time.perf_counter() - started) * 1000.0
                counter("circuitflow.model.calls", 1,
                        {"status": "error", "model": self._model_id})
                histogram("circuitflow.model.duration_ms", duration_ms,
                          {"model": self._model_id, "status": "error"}, "ms")
                raise
            usage = getattr(reply, "usage", None) if reply is not None else None
            if usage is not None:
                total = int(getattr(usage, "total_tokens", 0) or 0)
                if total:
                    _set_attributes(sp, {"gen_ai.usage.total_tokens": total})
            duration_ms = (time.perf_counter() - started) * 1000.0
            _set_attributes(sp, {"circuitflow.duration_ms": duration_ms})
            counter("circuitflow.model.calls", 1,
                    {"status": "ok", "model": self._model_id})
            histogram("circuitflow.model.duration_ms", duration_ms,
                      {"model": self._model_id}, "ms")

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def instrument_model(model: Any, *, provider: Optional[str] = None,
                     model_id: Optional[str] = None) -> Any:
    """Wrap any model object so its calls emit GenAI spans/metrics."""
    if isinstance(model, TracedModel):
        return model
    return TracedModel(model, provider=provider, model_id=model_id)


__all__ = [
    "otel_sink", "inject_events", "configure_telemetry", "reset_telemetry",
    "auto_configure_from_env", "is_configured", "span", "counter", "histogram",
    "current_trace_id", "inject_trace_headers", "extract_trace_headers",
    "use_trace_context", "observe_event", "instrument_model", "TracedModel",
    "otel_log_handler",
]
