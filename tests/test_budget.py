"""Budget: reusable token/spend cap."""

from __future__ import annotations

import pytest

from circuitflow import Budget, BudgetExceeded
from circuitflow.budget import usage_amounts


def test_budget_tracks_usage_and_cap():
    budget = Budget(tokens=100)
    assert budget.used == 0 and budget.remaining == 100 and not budget.exceeded
    budget.record({"input": 30, "output": 20})
    assert budget.usage() == {"input": 30, "output": 20}
    assert budget.used == 50 and budget.remaining == 50
    budget.record({"prompt_tokens": 25, "completion_tokens": 25})
    assert budget.used == 100 and budget.exceeded
    with pytest.raises(BudgetExceeded):
        budget.check()
    budget.cap = 200
    assert not budget.exceeded and budget.tokens == 200
    assert budget.snapshot() == {
        "cap": 200, "used": 100, "input": 55, "output": 45, "exceeded": False}


def test_budget_unlimited_and_zero_usage_no_write():
    saves = []
    budget = Budget(None, saver=saves.append)
    assert budget.cap is None and budget.remaining is None and not budget.exceeded
    budget.check()
    assert budget.record(None) == {"input": 0, "output": 0}
    assert budget.record({"input": 0, "output": 0}) == {"input": 0, "output": 0}
    assert saves == []
    budget.record({"value": 5})
    assert budget.used == 0


def test_budget_loader_and_saver_persist():
    disk = {"input": 10, "output": 5}
    budget = Budget(tokens=100, loader=lambda: dict(disk),
                    saver=lambda usage: disk.update(usage))
    assert budget.used == 15
    budget.record({"input": 20, "output": 10})
    assert disk == {"input": 30, "output": 15}
    # A second Budget reads the persisted tally.
    again = Budget(tokens=100, loader=lambda: dict(disk))
    assert again.used == 45 and again.remaining == 55


def test_usage_amounts_shapes():
    class U:
        inputTokens = 4
        outputTokens = 6
    assert usage_amounts({"prompt": 2, "completion": 3}) == {"input": 2, "output": 3}
    assert usage_amounts(U()) == {"input": 4, "output": 6}
    assert usage_amounts({"total_tokens": 9}) == {"input": 0, "output": 0}
    assert usage_amounts({"input": True, "output": -3}) == {"input": 0, "output": 0}
    assert usage_amounts(None) == {"input": 0, "output": 0}
