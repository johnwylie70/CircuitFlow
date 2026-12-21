"""Token/spend budgets: a small reusable cap over reported usage.

    budget = Budget(tokens=500_000)
    budget.record({"input": 120, "output": 80})
    budget.used        # 200
    budget.exceeded    # False
    budget.remaining   # 499_800

The budget is deliberately independent of any factory or model wrapper. Pass
``loader=`` / ``saver=`` callables to persist the input/output tally, or use it
in-memory in a flow, agent or custom pipeline. A ``BudgetExceeded`` error is
raised by ``check()`` (or by a consumer that calls it) once the cap is met.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict, Optional

from .models.base import CircuitFlowError


class BudgetExceeded(CircuitFlowError):
    """The budget cap has been reached."""


def usage_amounts(usage: Any) -> Dict[str, int]:
    """Normalise one reported usage object to ``{"input", "output"}``.

    Accepts a harness result's ``{"prompt", "completion"}``, a ``Usage``
    object's fields, or a custom station's ``{"inputTokens", "outputTokens"}``.
    Junk or absent usage is zeros — estimates are never invented."""
    def _n(*names: str) -> int:
        for name in names:
            value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                return int(value)
        return 0
    if usage is None:
        return {"input": 0, "output": 0}
    return {"input": _n("input", "prompt_tokens", "promptTokens", "prompt",
                        "input_tokens", "inputTokens"),
            "output": _n("output", "completion_tokens", "completionTokens", "completion",
                         "output_tokens", "outputTokens")}


class Budget:
    """A token spend cap with optional persisted input/output tally."""

    def __init__(self, tokens: Optional[int] = None, *,
                 loader: Optional[Callable[[], Any]] = None,
                 saver: Optional[Callable[[Dict[str, int]], Any]] = None,
                 input: int = 0, output: int = 0) -> None:
        self._lock = threading.RLock()
        self._cap: Optional[int] = None if tokens is None else max(0, int(tokens))
        self._input = max(0, int(input or 0))
        self._output = max(0, int(output or 0))
        self._loader = loader
        self._saver = saver
        self._loaded = loader is None

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self._loader is None:
            return
        try:
            raw = self._loader() or {}
        except Exception:
            raw = {}
        amounts = usage_amounts(raw)
        self._input = amounts["input"]
        self._output = amounts["output"]

    @property
    def cap(self) -> Optional[int]:
        with self._lock:
            return self._cap

    @cap.setter
    def cap(self, value: Optional[int]) -> None:
        with self._lock:
            self._cap = None if value is None else max(0, int(value))

    @property
    def tokens(self) -> Optional[int]:
        return self.cap

    @tokens.setter
    def tokens(self, value: Optional[int]) -> None:
        self.cap = value

    def usage(self) -> Dict[str, int]:
        with self._lock:
            self._load()
            return {"input": self._input, "output": self._output}

    @property
    def input(self) -> int:
        return self.usage()["input"]

    @property
    def output(self) -> int:
        return self.usage()["output"]

    @property
    def used(self) -> int:
        counts = self.usage()
        return counts["input"] + counts["output"]

    @property
    def exceeded(self) -> bool:
        with self._lock:
            cap = self._cap
        return cap is not None and self.used >= cap

    @property
    def remaining(self) -> Optional[int]:
        cap = self.cap
        return None if cap is None else max(0, cap - self.used)

    def record(self, usage: Any) -> Dict[str, int]:
        """Add one reported usage object; persists through ``saver`` if given."""
        amounts = usage_amounts(usage)
        with self._lock:
            self._load()
            if not amounts["input"] and not amounts["output"]:
                return {"input": self._input, "output": self._output}
            self._input += amounts["input"]
            self._output += amounts["output"]
            snapshot = {"input": self._input, "output": self._output}
            if self._saver is not None:
                try:
                    self._saver(dict(snapshot))
                except OSError:
                    pass  # the in-memory tally still stands; next write retries
            return dict(snapshot)

    def check(self) -> None:
        """Raise ``BudgetExceeded`` once the cap is met."""
        if self.exceeded:
            raise BudgetExceeded(
                "budget exhausted: %d/%d tokens spent" % (self.used, self.cap))

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            usage = self.usage()
            used = usage["input"] + usage["output"]
            cap = self._cap
            return {"cap": cap, "used": used, "input": usage["input"],
                    "output": usage["output"],
                    "exceeded": cap is not None and used >= cap}


__all__ = ["Budget", "BudgetExceeded", "usage_amounts"]
