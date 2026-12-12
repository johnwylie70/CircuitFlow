"""Procedures: a named sub-flow an agent can call, with no wiring.

On the canvas a Procedure is a named Start; every agent in the workflow gets
`proc_<name>` automatically. In a file the same thing is a plain function
marked `@proc` in the agent's module — the agent finds it, the model calls it,
and the result comes back as a tool result.

    @proc(description="Look up an order by its ID. Use when the user mentions one.")
    def lookup_order(orderId: str) -> dict:
        ...

The description is what the model reads, so it says WHEN to call, not how it
works. Parameters come from the signature, or from an explicit JSON Schema
when the procedure has one (the canvas's Parameters Schema maps onto this).
"""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, TypeVar

from .schema import parameters_of
from .tools import Tool

F = TypeVar("F", bound=Callable[..., Any])


@dataclass
class ProcSpec:
    name: str
    description: str
    parameters: Optional[Dict[str, Any]] = None


def _slug(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", (name or "").strip()).strip("_")
    return cleaned or "procedure"


def proc(
    fn: Optional[F] = None,
    *,
    name: Optional[str] = None,
    description: Optional[str] = None,
    parameters: Optional[Dict[str, Any]] = None,
) -> Any:
    """Mark a function as a procedure (a callable sub-flow)."""

    def mark(function: F) -> F:
        setattr(
            function,
            "__circuitflow_proc__",
            ProcSpec(
                name=_slug(name or function.__name__),
                description=(description or inspect.getdoc(function) or "").strip(),
                parameters=parameters,
            ),
        )
        return function

    return mark(fn) if fn is not None else mark


def discover(module_globals: Mapping[str, Any]) -> List[Tool]:
    """Every @proc defined in the agent's module, as `proc_<name>` tools."""
    found: List[Tool] = []
    seen: set = set()
    for value in list(module_globals.values()):
        spec = getattr(value, "__circuitflow_proc__", None)
        if not isinstance(spec, ProcSpec) or id(value) in seen:
            continue
        seen.add(id(value))
        found.append(_as_tool(value, spec))
    found.sort(key=lambda tool: tool.tool_name)
    return found


def _as_tool(function: Callable[..., Any], spec: ProcSpec) -> Tool:
    def call(**arguments: Any) -> Any:
        return function(**arguments)

    call.__name__ = "proc_" + spec.name
    call.__doc__ = spec.description
    return Tool(
        fn=call,
        name="proc_" + spec.name,
        description=spec.description,
        parameters=spec.parameters or parameters_of(function),
    )
