"""`@agent` — one step that asks a model.

The docstring is the prompt; the arguments are the material; the return
annotation says what shape the answer takes. Tools are plain functions, and
the schema is read from their signatures, so there is nothing to declare twice.

    @agent(model="fast", tools=[search])
    def classify(ticket: dict) -> str:
        'Is this ticket urgent, normal or spam?'

Calling `classify(ticket)` runs the loop: ask, run the tools it asks for, feed
the results back, stop when it answers. Nothing here is a flow construct —
this is the single step the flow, the harness and the factory all build on.
"""

from __future__ import annotations

import collections.abc as cabc
import inspect
import json
import re
import types
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, TypeVar, Union, get_args, get_origin, get_type_hints

from . import models as model_clients
from .models.base import (
    CircuitFlowError,
    Model,
    ModelNotFound,
    ModelReplyError,
    Reply,
    StepLimit,
    ToolCall,
)

F = TypeVar("F", bound=Callable[..., Any])

_TYPES = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    dict: "object",
    list: "array",
    tuple: "array",
}


def _is_union(origin: Any) -> bool:
    return origin is Union or origin is types.UnionType


def _json_type(annotation: Any) -> Optional[str]:
    if annotation in (inspect.Parameter.empty, Any, None):
        return None
    origin = get_origin(annotation)
    if _is_union(origin):
        args = [a for a in get_args(annotation) if a is not type(None)]
        return _json_type(args[0]) if len(args) == 1 else None
    if origin in (list, tuple, cabc.Sequence):
        return "array"
    if origin is dict or origin is cabc.Mapping:
        return "object"
    return _TYPES.get(annotation)


def _param_docs(fn: Callable[..., Any]) -> Dict[str, str]:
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
    documented = _param_docs(fn)
    properties: Dict[str, Any] = {}
    required: List[str] = []
    for name, parameter in signature.parameters.items():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        spec: Dict[str, Any] = {}
        json_type = _json_type(hints.get(name, parameter.annotation))
        if json_type:
            spec["type"] = json_type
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


def _render_call(args: Sequence[Any], kwargs: Mapping[str, Any]) -> str:
    if len(args) == 1 and not kwargs:
        value = args[0]
        return value if isinstance(value, str) else json.dumps(value, default=str)
    payload = {"args": list(args), "kwargs": dict(kwargs)}
    return json.dumps(payload, default=str)


def _assistant_message(reply: Reply) -> Dict[str, Any]:
    calls = []
    for call in reply.tool_calls:
        calls.append(
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments, default=str),
                },
            }
        )
    return {"role": "assistant", "content": reply.text or "", "tool_calls": calls}


def _run_tool(call: ToolCall, tools: Mapping[str, Callable[..., Any]]) -> str:
    fn = tools.get(call.name)
    if fn is None:
        return "error: no tool named %r (available: %s)" % (
            call.name,
            ", ".join(sorted(tools)) or "none",
        )
    try:
        result = fn(**call.arguments)
    except TypeError as exc:
        return "error: %s was called with the wrong arguments (%s)" % (call.name, exc)
    except Exception as exc:  # the model gets the failure, not a crashed step
        return "error: %s failed: %s: %s" % (call.name, type(exc).__name__, exc)
    if isinstance(result, str):
        return result
    return json.dumps(result, default=str)


def _json_text(text: str) -> str:
    """Strip a Markdown code fence if the model wrapped its JSON."""
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    body = stripped.split("\n", 1)[1] if "\n" in stripped else ""
    if body.rstrip().endswith("```"):
        body = body.rstrip()[:-3]
    return body.strip()


def _coerce(text: str, target: Any) -> Any:
    if target in (None, inspect.Signature.empty, Any, str):
        return text
    if isinstance(target, str):  # `from __future__ import annotations`
        target = {"dict": dict, "list": list, "int": int, "float": float, "bool": bool}.get(
            target.strip(), str
        )
    origin = get_origin(target)
    if _is_union(origin):
        args = [a for a in get_args(target) if a is not type(None)]
        return _coerce(text, args[0]) if len(args) == 1 else text
    if target is dict or origin is dict or origin is cabc.Mapping:
        try:
            value = json.loads(_json_text(text))
        except ValueError:
            raise ModelReplyError(
                "expected a JSON object, the model answered: %r" % text[:200]
            ) from None
        if not isinstance(value, dict):
            raise ModelReplyError("expected a JSON object, got %s" % type(value).__name__)
        return value
    if target is list or origin in (list, tuple, cabc.Sequence):
        try:
            value = json.loads(_json_text(text))
        except ValueError:
            raise ModelReplyError(
                "expected a JSON array, the model answered: %r" % text[:200]
            ) from None
        if not isinstance(value, list):
            raise ModelReplyError("expected a JSON array, got %s" % type(value).__name__)
        return value
    if target in (int, float, bool):
        try:
            if target is bool:
                low = text.strip().lower()
                if low in ("true", "yes", "1"):
                    return True
                if low in ("false", "no", "0"):
                    return False
                raise ValueError(text)
            return target(float(text.strip()) if target is int else text.strip())
        except ValueError:
            raise ModelReplyError(
                "expected %s, the model answered: %r" % (target.__name__, text[:200])
            ) from None
    return text


def _resolve_model(
    binding: Any, module_globals: Mapping[str, Any], step_name: str
) -> Model:
    if isinstance(binding, Model) or hasattr(binding, "complete"):
        return binding
    name = str(binding)
    config = module_globals.get("CONFIG")
    if not isinstance(config, dict):
        config = {}
    section = config.get("models") or {}
    if name == "default" and not section:
        raise ModelNotFound(
            "%s has no model configured: add CONFIG = {'models': {'default': "
            "{'provider': ..., 'model': ...}}} to the file, or name one in "
            "@agent(model=...)" % step_name
        )
    return model_clients.make(name, config)


def _return_type(fn: Callable[..., Any]) -> Any:
    try:
        return get_type_hints(fn).get("return")
    except Exception:  # unresolved annotation is not a reason to fail the step
        return getattr(fn, "__annotations__", {}).get("return")


def agent(
    _fn: Optional[F] = None,
    *,
    model: Any = "default",
    tools: Optional[Sequence[Callable[..., Any]]] = None,
    max_steps: int = 20,
    output_type: Any = None,
    system: Optional[str] = None,
) -> Any:
    """Decorator: a function that is one model step."""

    def decorate(fn: F) -> F:
        prompt = system if system is not None else (inspect.getdoc(fn) or "")
        if not prompt.strip():
            raise CircuitFlowError(
                "@agent %r needs a prompt: put it in the docstring" % fn.__name__
            )
        tool_list = list(tools or [])
        tool_map = {tool_fn.__name__: tool_fn for tool_fn in tool_list}
        schemas = [tool_schema(tool_fn) for tool_fn in tool_list]
        annotation = output_type if output_type is not None else _return_type(fn)

        def run(*args: Any, **kwargs: Any) -> Any:
            provider = _resolve_model(model, fn.__globals__, fn.__name__)
            messages: List[Dict[str, Any]] = [
                {"role": "system", "content": prompt},
                {"role": "user", "content": _render_call(args, kwargs)},
            ]
            for _ in range(max_steps):
                reply = provider.complete(messages, tools=schemas or None)
                if not reply.tool_calls:
                    return _coerce(reply.text, annotation)
                messages.append(_assistant_message(reply))
                for call in reply.tool_calls:
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": _run_tool(call, tool_map),
                        }
                    )
            raise StepLimit(
                "%s did not finish within %d steps" % (fn.__name__, max_steps)
            )

        run.__name__ = fn.__name__
        run.__qualname__ = fn.__qualname__
        run.__doc__ = fn.__doc__
        run.__module__ = fn.__module__
        setattr(
            run,
            "__circuitflow_agent__",
            {
                "model": model if isinstance(model, str) else getattr(model, "name", ""),
                "tools": sorted(tool_map),
                "prompt": prompt,
            },
        )
        return run  # type: ignore[return-value]

    return decorate(_fn) if _fn is not None else decorate
