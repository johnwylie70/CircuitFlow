"""Extended telemetry: configure, spans/metrics, model/runner/guardrail hooks."""

from __future__ import annotations

import importlib.util
import sys

import pytest

from circuitflow import telemetry
from circuitflow.models.fake import FakeModel
from circuitflow.telemetry import (
    configure_telemetry,
    current_trace_id,
    histogram,
    instrument_model,
    is_configured,
    reset_telemetry,
    span,
)


class FakeSpan:
    def __init__(self):
        self.attributes = {}
        self.exceptions = []

    def set_attribute(self, key, value):
        self.attributes[key] = value

    def record_exception(self, exc):
        self.exceptions.append(exc)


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


class FakeCounter:
    def __init__(self, name):
        self.name = name
        self.adds = []

    def add(self, value, attributes=None):
        self.adds.append((value, dict(attributes or {})))


class FakeHistogram:
    def __init__(self, name, unit=""):
        self.name = name
        self.unit = unit
        self.records = []

    def record(self, value, attributes=None):
        self.records.append((value, dict(attributes or {})))


class FakeMeter:
    def __init__(self):
        self.counters = {}
        self.histograms = {}

    def create_counter(self, name):
        return self.counters.setdefault(name, FakeCounter(name))

    def create_histogram(self, name, unit=None, **kwargs):
        return self.histograms.setdefault(name, FakeHistogram(name, unit or ""))


@pytest.fixture(autouse=True)
def _clean_telemetry():
    reset_telemetry()
    yield
    reset_telemetry()


def test_configure_span_and_metrics_with_fake_sdk():
    tracer, meter = FakeTracer(), FakeMeter()
    info = configure_telemetry(service_name="test-svc", tracer=tracer, meter=meter, capture_content=True)
    assert is_configured() and info["tracer"] is tracer and info["meter"] is meter

    with span("work", {"circuitflow.test": "yes"}):
        histogram("work.duration_ms", 12.5, {"kind": "x"}, unit="ms")
        telemetry.counter("work.calls", 2, {"kind": "x"})

    assert len(tracer.spans) == 1
    assert tracer.spans[0].name == "work"
    assert tracer.spans[0].span.attributes["circuitflow.test"] == "yes"
    assert meter.counters["work.calls"].adds == [(2.0, {"kind": "x"})]
    hist = meter.histograms["work.duration_ms"]
    assert hist.unit == "ms" and hist.records[0][0] == 12.5


def test_span_records_exception_and_reraises():
    tracer = FakeTracer()
    configure_telemetry(tracer=tracer)
    with pytest.raises(ValueError, match="boom"):
        with span("failing"):
            raise ValueError("boom")
    assert tracer.spans[0].closed_with[0] is ValueError
    assert isinstance(tracer.spans[0].span.exceptions[0], ValueError)


def test_instrument_model_emits_genai_attributes_and_metrics():
    tracer, meter = FakeTracer(), FakeMeter()
    configure_telemetry(tracer=tracer, meter=meter)
    model = instrument_model(FakeModel(["urgent"]), provider="fake", model_id="fast")
    reply = model.complete([{"role": "user", "content": "hi"}])
    assert reply.text == "urgent"
    assert tracer.spans[0].name == "chat fast"
    attrs = tracer.spans[0].span.attributes
    assert attrs["gen_ai.operation.name"] == "chat"
    assert attrs["gen_ai.system"] == "fake"
    assert attrs["gen_ai.request.model"] == "fast"
    assert "circuitflow.duration_ms" in attrs
    assert meter.counters["circuitflow.model.calls"].adds[0][1]["status"] == "ok"
    assert "circuitflow.model.duration_ms" in meter.histograms


def test_model_errors_recorded_in_metrics():
    tracer, meter = FakeTracer(), FakeMeter()
    configure_telemetry(tracer=tracer, meter=meter)

    class Boom(FakeModel):
        def complete(self, messages, tools=None, **kwargs):
            raise RuntimeError("provider down")

    model = instrument_model(Boom(["x"]), provider="fake", model_id="b")
    with pytest.raises(RuntimeError):
        model.complete([{"role": "user", "content": "hi"}])
    assert meter.counters["circuitflow.model.errors"].adds[0][1]["error"] == "RuntimeError"
    assert meter.counters["circuitflow.model.calls"].adds[0][1]["status"] == "error"


def _module(tmp_path, source: str, name="tele_target"):
    path = tmp_path / (name + ".py")
    path.write_text(source)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_runner_auto_instruments_root_and_nodes(tmp_path):
    tracer, meter = FakeTracer(), FakeMeter()
    configure_telemetry(tracer=tracer, meter=meter)
    module = _module(tmp_path, '''
from circuitflow import flow

def double(v):
    return v * 2

@flow
def triage(v):
    return double(v) + 1
''')
    from circuitflow.core.runner import run

    assert run(module, "triage", (20,)) == 41
    names = [s.name for s in tracer.spans]
    assert "circuitflow.run" in names
    assert "triage" in names and "double" in names
    node_span = next(s for s in tracer.spans if s.name == "double")
    assert "circuitflow.duration_ms" in node_span.span.attributes
    assert "circuitflow.node.duration_ms" in meter.histograms
    assert meter.counters["circuitflow.node.runs"].adds


def test_guardrail_blocks_span_and_counter():
    tracer, meter = FakeTracer(), FakeMeter()
    configure_telemetry(tracer=tracer, meter=meter)
    from circuitflow.guardrails import GuardBlocked, run_guards

    with pytest.raises(GuardBlocked):
        run_guards([lambda value: "not allowed"], "payload", step="classify", phase="input")
    span_obj = tracer.spans[0]
    assert span_obj.name == "circuitflow.guardrail"
    assert span_obj.span.attributes["circuitflow.guardrail.blocked"] is True
    assert meter.counters["circuitflow.guardrail.blocks"].adds[0][1]["phase"] == "input"


def test_no_telemetry_is_silent():
    assert not is_configured()
    assert current_trace_id() is None
    with span("nothing", {"a": 1}) as s:
        s.set_attribute("x", 1)
    histogram("nothing.duration_ms", 1.0)
    telemetry.counter("nothing.calls", 1)
