"""Telemetry sink: runner events become spans; outputs redacted by default."""

from __future__ import annotations

import pytest

from circuitflow.models.base import CircuitFlowError
from circuitflow.telemetry import inject_events, otel_sink


class FakeSpan:
    def __init__(self):
        self.attributes = {}

    def set_attribute(self, key, value):
        self.attributes[key] = value


class FakeCM:
    def __init__(self, tracer, name):
        self.tracer = tracer
        self.name = name
        self.span = FakeSpan()
        self.closed_with = "unset"

    def __enter__(self):
        self.tracer.spans.append(self)
        return self.span

    def __exit__(self, exc_type, exc_value, tb):
        self.closed_with = (exc_type, exc_value)
        return False


class FakeTracer:
    def __init__(self):
        self.spans = []

    def start_as_current_span(self, name):
        return FakeCM(self, name)


def test_sink_makes_one_span_per_node_execution():
    tracer = FakeTracer()
    sink = otel_sink(tracer)
    sink({"nodeId": "triage", "status": "running", "startedAt": 1.0})
    sink({"nodeId": "triage", "status": "done", "output": {"secret": "x"}})
    assert len(tracer.spans) == 1
    span = tracer.spans[0]
    assert span.name == "triage"
    assert span.span.attributes["circuitflow.status"] == "done"
    # Redaction on by default: the output never reaches the span.
    assert "circuitflow.output" not in span.span.attributes
    assert span.closed_with == (None, None)


def test_sink_include_output_is_opt_in():
    tracer = FakeTracer()
    sink = otel_sink(tracer, include_output=True)
    sink({"nodeId": "n", "status": "running"})
    sink({"nodeId": "n", "status": "error", "output": "ValueError: bad"})
    span = tracer.spans[0]
    assert span.span.attributes["circuitflow.output"] == "'ValueError: bad'"
    assert span.closed_with[0] is RuntimeError


def test_inject_events_replays_a_recorded_run():
    tracer = FakeTracer()
    sink = otel_sink(tracer)
    events = [
        {"nodeId": "a", "status": "running"},
        {"nodeId": "a", "status": "done", "output": 1},
        {"nodeId": "b", "status": "running"},
        {"nodeId": "b", "status": "done", "output": 2},
    ]
    assert inject_events(events, sink) == 4
    assert [s.name for s in tracer.spans] == ["a", "b"]


def test_missing_otel_names_the_extra():
    import circuitflow.telemetry as telemetry

    original = telemetry._default_tracer

    def broken(service_name):
        raise CircuitFlowError(
            "telemetry needs OpenTelemetry — pip install circuitflow[otel] "
            "(or pass your own tracer=)")

    telemetry._default_tracer = broken
    try:
        with pytest.raises(CircuitFlowError, match=r"circuitflow\[otel\]"):
            otel_sink()
    finally:
        telemetry._default_tracer = original
