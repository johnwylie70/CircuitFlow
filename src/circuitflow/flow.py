"""`@flow` — the workflow marker.

A flow is an ordinary Python function: its calls are steps, its `if` is a
branch, its `return` is the end. The decorator adds nothing at run time, so
`python triage.py` behaves exactly like the function it looks like. Tools that
want to read the structure (an editor, a runner, a diagram export) attach to
the marker attribute instead of guessing.
"""

from __future__ import annotations

from typing import Any, Callable, Optional, TypeVar

from .debuglog import get_logger

_log = get_logger("flow")

F = TypeVar("F", bound=Callable[..., Any])


class RetryExhausted(Exception):
    """A retry edge used up its attempts without the judge passing it.

    Carries the last result and how many attempts ran, so the caller decides
    where exhaustion goes (escalate, file a ticket, fall back) — the edge
    never silently drops the work.
    """

    def __init__(self, result: Any, attempts: int, findings: str = "") -> None:
        super().__init__(
            "retry exhausted after %d attempt(s)%s"
            % (attempts, ": " + findings if findings else "")
        )
        self.result = result
        self.attempts = attempts
        self.findings = findings


def retry(step: Any, judge: Any, work: Any, *, max_attempts: int = 3,
          feedback_key: str = "feedback") -> Any:
    """The retry edge: produce, judge, and loop back with the findings.

    `step(work)` produces a result; `judge(result)` returns either a bool or
    ``{"passed": bool, "findings": str}``. The verdict is checked FIRST each
    lap, then the cap (default 3). On rejection the findings ride forward
    into the next lap's work under `feedback_key` — a blind retry is never
    performed. Exhaustion raises `RetryExhausted` with the last result.

    This is the one loop-back mechanism: a flow writes it inline as the
    bounded `for` it compiles to, and a factory's `loopbacks` run on the
    same attempts/findings contract inside a lane.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    current = work
    for attempt in range(1, max_attempts + 1):
        result = step(current)
        verdict = judge(result)
        if isinstance(verdict, dict):
            passed = bool(verdict.get("passed", False))
            findings = str(verdict.get("findings", "") or "")
        else:
            passed, findings = bool(verdict), ""
        if passed:
            _log.debug("retry attempt %d/%d passed", attempt, max_attempts)
            return result
        _log.debug("retry attempt %d/%d rejected%s", attempt, max_attempts,
                   (": " + findings[:200]) if findings else "")
        if attempt == max_attempts:
            _log.warning("retry exhausted after %d attempts%s", attempt,
                         (": " + findings[:200]) if findings else "")
            raise RetryExhausted(result, attempt, findings)
        if isinstance(current, dict):
            current = {**current, feedback_key: findings,
                       "previous": result, "attempt": attempt + 1}
        else:
            current = {feedback_key: findings, "previous": result,
                       "attempt": attempt + 1, "input": current}
    raise AssertionError("unreachable")  # pragma: no cover


def flow(fn: Optional[F] = None, *, name: Optional[str] = None) -> Any:
    """Mark a function as a flow. Usable as `@flow` or `@flow(name="triage")`."""

    def mark(function: F) -> F:
        setattr(function, "__circuitflow_flow__", {"name": name or function.__name__})
        return function

    return mark(fn) if fn is not None else mark
