"""A function's signature as the JSON Schema a model sees.

Kept apart from @agent because procedures and tools need the same reader, and
neither should import the other's decorator to get it.
"""

from __future__ import annotations

import collections.abc as cabc
import inspect
import re
import types
from typing import Any, Callable, Dict, List, Optional, Union, get_args, get_origin, get_type_hints

_TYPES = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    dict: "object",
    list: "array",
    tuple: "array",
}


def is_union(origin: Any) -> bool:
    # `types.UnionType` (the `str | None` syntax) exists from 3.10; the library
    # still supports 3.9, where the attribute is simply absent.
    union_type = getattr(types, "UnionType", None)
    return origin is Union or (union_type is not None and origin is union_type)


def json_type(annotation: Any) -> Optional[str]:
    if annotation in (inspect.Parameter.empty, Any, None):
        return None
    origin = get_origin(annotation)
    if is_union(origin):
        args = [argument for argument in get_args(annotation) if argument is not type(None)]
        return json_type(args[0]) if len(args) == 1 else None
    if origin in (list, tuple, cabc.Sequence):
        return "array"
    if origin is dict or origin is cabc.Mapping:
        return "object"
    return _TYPES.get(annotation)


def param_docs(fn: Callable[..., Any]) -> Dict[str, str]:
    """`name: what it is` lines from the docstring (Google/Sphinx tolerant)."""
    found: Dict[str, str] = {}
    for line in (inspect.getdoc(fn) or "").splitlines():
        match = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s+(.+)", line)
        if match and match.group(1) not in found:
            found[match.group(1)] = match.group(2).strip()
    return found


def tool_schema(fn: Callable[..., Any]) -> Dict[str, Any]:
    """The function's signature as an OpenAI-style tool schema."""
    signature = inspect.signature(fn)
    try:
        hints = get_type_hints(fn)
    except Exception:  # unresolved annotations are not a reason to fail a step
        hints = {}
    documented = param_docs(fn)
    properties: Dict[str, Any] = {}
    required: List[str] = []
    for name, parameter in signature.parameters.items():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        spec: Dict[str, Any] = {}
        value_type = json_type(hints.get(name, parameter.annotation))
        if value_type:
            spec["type"] = value_type
        if name in documented:
            spec["description"] = documented[name]
        properties[name] = spec
        if parameter.default is parameter.empty:
            required.append(name)
    description = (inspect.getdoc(fn) or "").strip().split("\n\n")[0]
    return {
        "type": "function",
        "function": {
            "name": fn.__name__,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def parameters_of(fn: Callable[..., Any]) -> Dict[str, Any]:
    """Just the parameters object, for callers that build the rest themselves."""
    return tool_schema(fn)["function"]["parameters"]
