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

from . import knowledge as knowledge_api
from . import procs as procs_api
from .models.base import (
    CircuitFlowError,
    ModelReplyError,
    Reply,
    StepLimit,
    ToolCall,
)
from .models.registry import resolve as resolve_model
from .schema import is_union, tool_schema
from .tools import Tool, as_tools

F = TypeVar("F", bound=Callable[..., Any])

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
    if is_union(origin):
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


def _return_type(fn: Callable[..., Any]) -> Any:
    try:
        return get_type_hints(fn).get("return")
    except Exception:  # unresolved annotation is not a reason to fail the step
        return getattr(fn, "__annotations__", {}).get("return")


def schema_for_tool(tool: Tool) -> Dict[str, Any]:
    """A Tool's contract as the model sees it: explicit schema first, else signature."""
    if tool.parameters is not None:
        return {
            "type": "function",
            "function": {
                "name": tool.tool_name,
                "description": tool.description or "",
                "parameters": tool.parameters,
            },
        }
    schema = tool_schema(tool.fn)
    schema["function"]["name"] = tool.tool_name
    if tool.description:
        schema["function"]["description"] = tool.description
    return schema


def _material_value(args: Sequence[Any], kwargs: Mapping[str, Any]) -> Any:
    if len(args) == 1 and not kwargs:
        return args[0]
    return {"args": list(args), "kwargs": dict(kwargs)}


def agent(
    _fn: Optional[F] = None,
    *,
    model: Any = "default",
    tools: Optional[Sequence[Any]] = None,
    knowledge: Optional[Sequence[Any]] = None,
    procs: bool = True,
    max_steps: int = 20,
    output_type: Any = None,
    system: Optional[str] = None,
    prompt_file: Optional[str] = None,
    input_guards: Any = None,
    output_guards: Any = None,
    on_token: Any = None,
    skills: Any = None,
) -> Any:
    """Decorator: a function that is one model step.

    `tools` takes functions, `Tool` specs (an explicit schema), or a toolset
    object with `.tools()`. `knowledge` takes stores or store names from
    CONFIG; each becomes a `search_<store>` tool and a note in the prompt, and
    models that cannot call tools get the top passages pre-fetched. `@proc`
    functions in the same module are exposed automatically as `proc_<name>`.
    `input_guards=`/`output_guards=` are callables run on the material
    going in and the coerced result coming out (`circuitflow.guardrails`):
    None/True passes, False or a reason string blocks with GuardBlocked.
    `prompt_file=` reads the prompt from a file beside the function
    (e.g. a versioned `prompts/classify.md`); precedence is prompt_file,
    then `system=`, then the docstring.
    """

    def decorate(fn: F) -> F:
        if prompt_file is not None:
            import os

            base = os.path.dirname(os.path.abspath(fn.__globals__.get("__file__") or "."))
            path = prompt_file if os.path.isabs(prompt_file) else os.path.join(base, prompt_file)
            try:
                with open(path, encoding="utf-8") as fh:
                    prompt = fh.read()
            except OSError as exc:
                raise CircuitFlowError(
                    "@agent %r prompt_file %r is not readable: %s"
                    % (fn.__name__, path, exc))
        else:
            prompt = system if system is not None else (inspect.getdoc(fn) or "")
        if not prompt.strip():
            raise CircuitFlowError(
                "@agent %r needs a prompt: put it in the docstring" % fn.__name__
            )
        declared = as_tools(tools)
        attachments_spec = list(knowledge or [])
        annotation = output_type if output_type is not None else _return_type(fn)
        from .guardrails import normalise_guards as _norm_guards

        from .skills import _coerce_skills, render_skills

        skill_text = render_skills(_coerce_skills(skills))
        if skill_text:
            prompt = prompt + "\n\n" + skill_text if prompt else skill_text
        in_guards = _norm_guards(input_guards, "input_guards")
        out_guards = _norm_guards(output_guards, "output_guards")

        def _run(*args: Any, **kwargs: Any) -> Any:
            provider = resolve_model(model, fn.__globals__, fn.__name__)
            config = fn.__globals__.get("CONFIG")
            config = config if isinstance(config, dict) else {}
            attachments = [knowledge_api.resolve(item, config) for item in attachments_spec]

            material = _material_value(args, kwargs)
            if in_guards:
                from .guardrails import run_guards as _run_guards

                _run_guards(in_guards, material, step=fn.__name__, phase="input")
            prepared = knowledge_api.prepare(
                attachments, material, supports_tools=bool(getattr(provider, "supports_tools", True))
            )
            chosen: Dict[str, Tool] = {tool.tool_name: tool for tool in declared}
            if procs:
                for tool in procs_api.discover(fn.__globals__):
                    chosen.setdefault(tool.tool_name, tool)
            for tool in prepared.tools:
                chosen.setdefault(tool.tool_name, tool)
            schemas = [schema_for_tool(tool) for tool in chosen.values()]
            tool_map = {name: tool.fn for name, tool in chosen.items()}
            if not getattr(provider, "supports_tools", True):
                # The model cannot call tools; the prompt was built for it
                # instead (knowledge pre-fetched, no schemas on the wire).
                schemas = []
                tool_map = {}

            system_prompt = prompt
            if prepared.note:
                system_prompt = system_prompt + "\n\n" + prepared.note

            user_text = _render_call(args, kwargs)
            if prepared.prefix:
                user_text = prepared.prefix + "\n\n" + user_text

            messages: List[Dict[str, Any]] = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_text},
            ]
            for _ in range(max_steps):
                if on_token is not None and hasattr(provider, "stream_complete"):
                    reply = None
                    for event in provider.stream_complete(messages, tools=schemas or None):
                        if event.get("type") == "text" and event.get("delta"):
                            on_token(event["delta"])
                        elif event.get("type") == "reply":
                            reply = event["reply"]
                    if reply is None:
                        raise CircuitFlowError(
                            "%s stream ended without a reply" % fn.__name__)
                else:
                    reply = provider.complete(messages, tools=schemas or None)
                    if on_token is not None and not reply.tool_calls and reply.text:
                        on_token(reply.text)
                try:
                    from .state import record_usage as _record_usage

                    _record_usage(
                        getattr(provider, "name", "") or "",
                        getattr(reply, "usage", None),
                        binding=model if isinstance(model, str) else None,
                        config=config,
                    )
                except Exception:
                    pass
                if not reply.tool_calls:
                    result = _coerce(reply.text, annotation)
                    if out_guards:
                        from .guardrails import run_guards as _run_guards

                        _run_guards(out_guards, result, step=fn.__name__, phase="output")
                    return result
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

        def run(*args: Any, **kwargs: Any) -> Any:
            from .telemetry import span as _span

            with _span("circuitflow.agent", {
                "circuitflow.agent": fn.__name__,
                "gen_ai.operation.name": "invoke_agent",
            }):
                return _run(*args, **kwargs)

        run.__name__ = fn.__name__
        run.__qualname__ = fn.__qualname__
        run.__doc__ = fn.__doc__
        run.__module__ = fn.__module__
        setattr(
            run,
            "__circuitflow_agent__",
            {
                "model": model if isinstance(model, str) else getattr(model, "name", ""),
                "tools": sorted(tool.tool_name for tool in declared),
                "knowledge": list(attachments_spec),
                "procs": procs,
                "prompt": prompt,
            },
        )
        return run  # type: ignore[return-value]

    return decorate(_fn) if _fn is not None else decorate
