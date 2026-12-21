"""Gate: batch approval hold usable outside factories."""

from __future__ import annotations

import threading
import time

import pytest

from circuitflow import Gate


def test_hold_decide_and_queries():
    gate = Gate()
    held = gate.hold("t1", item={"id": "t1"}, reason="review")
    assert held["id"] == "t1" and held["item"] == {"id": "t1"}
    assert gate.pending_ids() == ["t1"]
    assert gate.decision("t1") is None
    decision = gate.approve("t1", note="looks good", by="alice")
    assert decision["state"] == "approved" and decision["by"] == "alice"
    assert gate.pending() == []
    assert gate.decision("t1")["state"] == "approved"
    assert gate.decisions() == {"t1": "approved"}
    assert gate.resolved()[0]["decision"]["note"] == "looks good"


def test_reject_decide_and_rehold_resets():
    gate = Gate()
    gate.hold("a")
    assert gate.reject("a", reason="no")["state"] == "rejected"
    assert gate.decision("a")["note"] == "no"
    gate.hold("a", reason="again")
    assert gate.decision("a") is None and gate.pending_ids() == ["a"]
    with pytest.raises(KeyError):
        gate.decide("missing", "approved")


def test_drain_applies_handler_dispositions():
    gate = Gate()
    gate.hold("a", item={"id": "a"})
    gate.hold("b", item={"id": "b"})
    seen = []

    def handler(items):
        seen.append([i["id"] for i in items])
        return {"a": "done", "b": "triage"}

    assert gate.drain(handler) == {"a": "done", "b": "triage"}
    assert seen == [["a", "b"]]
    assert gate.pending() == []


def test_wait_returns_true_when_cleared_and_false_stopped():
    gate = Gate(poll_interval=0.005)
    gate.hold("x")
    ticks = {"n": 0}

    def on_tick(g):
        ticks["n"] += 1
        if ticks["n"] >= 2:
            g.approve("x")

    assert gate.wait(on_tick=on_tick) is True
    assert ticks["n"] >= 2

    gate.hold("y")
    stop = threading.Event()
    stop.set()
    assert gate.wait(stop_event=stop) is False
    assert gate.pending_ids() == ["y"]
    gate.clear()
    assert gate.pending() == [] and gate.resolved() == []
