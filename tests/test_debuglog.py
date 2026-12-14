"""Opt-in debug logging: silent by default, explicit when configured."""
from __future__ import annotations

import io
import logging

import pytest

from circuitflow import debuglog
from circuitflow.debuglog import configure_logging, get_logger


@pytest.fixture(autouse=True)
def _restore_logger():
    yield
    root = logging.getLogger("circuitflow")
    for handler in list(debuglog._configured):
        root.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    debuglog._configured.clear()
    root.setLevel(logging.NOTSET)
    root.propagate = True


def test_silent_by_default():
    root = logging.getLogger("circuitflow")
    assert any(isinstance(h, logging.NullHandler) for h in root.handlers)
    assert not debuglog._configured


def test_configure_logging_to_stream():
    stream = io.StringIO()
    configure_logging("DEBUG", stream=stream)
    get_logger("factory").info("pass %s claimed %s", "p1", ["A"])
    text = stream.getvalue()
    assert "INFO" in text and "circuitflow.factory" in text and "pass p1 claimed" in text


def test_configure_logging_to_file_via_env(monkeypatch, tmp_path):
    log_file = tmp_path / "factory.log"
    monkeypatch.setenv("CIRCUITFLOW_LOG_FILE", str(log_file))
    configure_logging("WARNING")
    get_logger("factory").warning("connection issue on A: down")
    for handler in debuglog._configured:
        handler.flush()
    assert "connection issue on A" in log_file.read_text(encoding="utf-8")


def test_configure_logging_rejects_unknown_level():
    with pytest.raises(ValueError, match="unknown log level"):
        configure_logging("SHOUTY", stream=io.StringIO())


def test_retry_and_session_log_lines():
    from circuitflow import harness, retry
    from circuitflow.flow import RetryExhausted
    from support import ScriptedModel, ToolStep

    stream = io.StringIO()
    configure_logging("DEBUG", stream=stream)

    attempts = {"n": 0}

    def step(work):
        attempts["n"] += 1
        return {"attempt": attempts["n"]}

    def judge(result):
        return {"passed": result["attempt"] >= 2, "findings": "not yet"}

    assert retry(step, judge, {}, max_attempts=3) == {"attempt": 2}
    with pytest.raises(RetryExhausted):
        retry(step, lambda r: False, {}, max_attempts=2)
    text = stream.getvalue()
    assert "retry attempt 1/3 rejected" in text and "retry attempt 2/3 passed" in text
    assert "retry exhausted after 2 attempts" in text

    @harness(model=ScriptedModel(ToolStep("complete", {"summary": "done"}).reply), tools=[])
    def build(ticket: dict) -> dict:
        "Build the ticket."

    stream.truncate(0)
    stream.seek(0)
    build({"id": "T1"})
    assert "session finished exit=complete" in stream.getvalue()


def test_reconfigure_replaces_the_handler():
    configure_logging("DEBUG", stream=io.StringIO())
    assert len(debuglog._configured) == 1
    configure_logging("INFO", stream=io.StringIO())
    assert len(debuglog._configured) == 1
    assert len(logging.getLogger("circuitflow").handlers) == 2  # NullHandler + ours


def test_configure_logging_with_plugged_handlers():
    captured = []

    class ListHandler(logging.Handler):
        closed = False

        def emit(self, record):
            captured.append(record.getMessage())

        def close(self):
            self.closed = True

    handler = ListHandler()
    configure_logging("INFO", handlers=[handler])
    get_logger("factory").info("plugged in")
    assert captured == ["plugged in"]

    configure_logging("INFO", stream=io.StringIO())
    assert handler not in logging.getLogger("circuitflow").handlers
    assert handler.closed is False  # caller's handler: removed, never closed for them
