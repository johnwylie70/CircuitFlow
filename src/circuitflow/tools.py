"""`@tool` — mark a function an agent may call.

The decorator is documentation for the reader and a hook for the editor; the
agent builds its schema from the signature, so marking a function is optional
when it is already listed in `tools=[...]`.
"""

from __future__ import annotations

from typing import Any, Callable, Optional, TypeVar

F = TypeVar("F", bound=Callable[..., Any])


def tool(
    fn: Optional[F] = None,
    *,
    name: Optional[str] = None,
    description: Optional[str] = None,
) -> Any:
    """Mark a function as callable by an agent."""

    def mark(function: F) -> F:
        setattr(
            function,
            "__circuitflow_tool__",
            {
                "name": name or function.__name__,
                "description": description or (function.__doc__ or "").strip(),
            },
        )
        return function

    return mark(fn) if fn is not None else mark
