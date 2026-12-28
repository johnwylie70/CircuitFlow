"""Tests stay offline and do not write the repo's `.circuitflow/state.db`.

New tests for the state ledger configure a MemoryStateStore or a tmp-path
SqliteStateStore explicitly; the default auto-tracking is exercised there.
"""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _disable_default_state(monkeypatch):
    monkeypatch.setenv("CIRCUITFLOW_STATE", "off")
    try:
        from circuitflow import state

        state.reset_state()
        yield
        state.reset_state()
    except Exception:
        yield
