"""`@flow` — the workflow marker.

A flow is an ordinary Python function: its calls are steps, its `if` is a
branch, its `return` is the end. The decorator adds nothing at run time, so
`python triage.py` behaves exactly like the function it looks like. Tools that
want to read the structure (an editor, a runner, a diagram export) attach to
the marker attribute instead of guessing.
"""

from __future__ import annotations

from typing import Any, Callable, Optional, TypeVar

F = TypeVar("F", bound=Callable[..., Any])


def flow(fn: Optional[F] = None, *, name: Optional[str] = None) -> Any:
    """Mark a function as a flow. Usable as `@flow` or `@flow(name="triage")`."""

    def mark(function: F) -> F:
        setattr(function, "__circuitflow_flow__", {"name": name or function.__name__})
        return function

    return mark(fn) if fn is not None else mark
