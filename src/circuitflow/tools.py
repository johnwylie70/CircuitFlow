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


# ── Flexible tool definitions ───────────────────────────────────────────────
#
# A tool is a callable plus an optional explicit contract. Signature-derived
# schemas are the short form; a `Tool` is for what a signature cannot say —
# a procedure's JSON Schema, an MCP server's advertised description, a wrapped
# third-party callable whose name is not its Python name.

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence


@dataclass
class Tool:
    """A callable with an explicit name, description and JSON Schema."""

    fn: Callable[..., Any]
    name: Optional[str] = None
    description: Optional[str] = None
    #: JSON Schema for the arguments; None derives it from the signature.
    parameters: Optional[Dict[str, Any]] = None

    @property
    def tool_name(self) -> str:
        return self.name or getattr(self.fn, "__name__", "tool")


def define_tool(
    fn: Callable[..., Any],
    *,
    name: Optional[str] = None,
    description: Optional[str] = None,
    parameters: Optional[Dict[str, Any]] = None,
) -> Tool:
    return Tool(fn=fn, name=name, description=description, parameters=parameters)


def as_tool(item: Any) -> Tool:
    """Normalise a function, a Tool, or a toolset object into Tools."""
    if isinstance(item, Tool):
        return item
    if isinstance(item, (list, tuple)):
        # A nested list is flattened by the caller; a single item is not.
        raise TypeError("pass tools as a flat list")
    supplied = getattr(item, "tools", None)
    if callable(supplied) and not isinstance(item, type):
        result = supplied()
        if isinstance(result, Tool):
            return result
        raise TypeError("a toolset's tools() must return a list of tools")
    if callable(item):
        return Tool(fn=item)
    raise TypeError("not a tool: %r" % (item,))


def as_tools(items: Optional[Sequence[Any]]) -> List[Tool]:
    """Flatten functions, Tool specs and toolset objects into a list of Tools."""
    tools: List[Tool] = []
    for item in items or ():
        supplied = getattr(item, "tools", None)
        if callable(supplied) and not isinstance(item, type) and not isinstance(item, Tool):
            tools.extend(as_tools(supplied()))
        else:
            tools.append(as_tool(item))
    seen: Dict[str, Tool] = {}
    for tool in tools:
        seen[tool.tool_name] = tool
    return list(seen.values())
