"""Telemetry — runner events as OpenTelemetry spans (`circuitflow[otel]`).

The runner already emits one event per node boundary. This module is an
`on_event` sink that turns those events into spans, so a run shows up in
whatever trace backend you already run (Jaeger, Tempo, Datadog, Honeycomb,
your cloud's collector…). circuitflow itself stays stdlib-only: the
OpenTelemetry API is imported lazily, only when `otel_sink` is called
without your own tracer, and fails naming the extra.

    from circuitflow.telemetry import otel_sink
    from circuitflow.core.runner import run

    run(module, "triage", (input,), on_event=otel_sink())   # your OTLP exporter configures itself

Redaction is the default: spans carry node id, status and timing, never
outputs. Pass `include_output=True` only for data you are happy to send
to your trace backend.

`inject_events(events, sink)` replays a *recorded* run's events through
a sink after the fact — spans for a run that already happened, from the
run store, no re-execution.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("telemetry")


def _default_tracer(service_name: str):
    try:
        from opentelemetry import trace
    except ImportError:
        raise CircuitFlowError(
            "telemetry needs OpenTelemetry — pip install circuitflow[otel] "
            "(or pass your own tracer=)")
    return trace.get_tracer(service_name)


class _EventSink:
    """One span per node execution: opened on `running`, closed on
    `done`/`error` with the status recorded as an attribute."""

    def __init__(self, tracer: Any, *, include_output: bool = False) -> None:
        self._tracer = tracer
        self._include_output = include_output
        self._open: Dict[str, Any] = {}

    def _set(self, span: Any, key: str, value: Any) -> None:
        try:
            span.set_attribute(key, value)
        except Exception:
            pass

    def __call__(self, event: Dict[str, Any]) -> None:
        node_id = str(event.get("nodeId") or "unknown")
        status = str(event.get("status") or "")
        if status == "running":
            cm = self._tracer.start_as_current_span(node_id)
            span = cm.__enter__()
            self._set(span, "circuitflow.node", node_id)
            if event.get("startedAt") is not None:
                self._set(span, "circuitflow.started_at", float(event["startedAt"]))
            self._open[node_id] = (cm, span)
            return
        if status in ("done", "error", "skipped"):
            opened = self._open.pop(node_id, None)
            if opened is None:
                cm = self._tracer.start_as_current_span(node_id)
                span = cm.__enter__()
                opened = (cm, span)
            cm, span = opened
            self._set(span, "circuitflow.status", status)
            if self._include_output:
                self._set(span, "circuitflow.output", repr(event.get("output"))[:500])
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


def inject_events(events: Iterable[Dict[str, Any]],
                  sink: Callable[[Dict[str, Any]], None]) -> int:
    """Replay recorded events through a sink; returns how many were sent."""
    count = 0
    for event in events:
        sink(dict(event))
        count += 1
    return count


__all__ = ["otel_sink", "inject_events"]
