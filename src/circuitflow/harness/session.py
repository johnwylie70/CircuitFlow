"""One headless harness session: brief in, exit operation out.

The session owns the conversation and the loop — ask, run the tools, feed the
results back, compact when the window fills, stop when the model calls an exit
op. It renders nothing and prints nothing: the result is a structured object
and a trace, which is what a terminal, an editor or a factory board formats.

Two ways a model finishes, one vocabulary: an in-process model calls the exit
tool; a CLI agent (which cannot call our functions) answers in text and the
session records that as `complete` after validating the answer is non-empty.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from .. import knowledge as knowledge_api
from ..models.base import (
    CircuitFlowError,
    ContextOverflow,
    Model,
    RateLimit,
    Reply,
    StepLimit,
    Usage,
)
from .compaction import (
    MAX_FAILURES,
    apply_compaction,
    build_compaction,
    headings_filled,
    messages_tokens,
    plan_compaction,
    should_compact,
    summary_instruction,
    trigger_for_window,
    validate_summary,
    NUDGE,
)
from ..debuglog import get_logger
from ..tools import Tool
from .exit import Exit, ExitDefinition, contract, schemas as exit_schemas, validate as validate_exit

_log = get_logger("session")
from .tokens import estimate_text
from .tools import Workspace
from .trim import trim_results
from .window import history_budget, resolve_window


class MissingExit(CircuitFlowError):
    """A session that must end by calling an operation answered in prose instead."""


class SessionTimeout(CircuitFlowError):
    """A session ran past its wall-clock cap (the factory's max duration)."""


@dataclass
class SessionResult:
    """What one finished session produced."""

    exit: Exit
    messages: List[Dict[str, Any]] = field(default_factory=list)
    trace: List[Dict[str, Any]] = field(default_factory=list)
    steps: int = 0
    usage: Usage = field(default_factory=Usage)
    compacted: int = 0

    def as_dict(self) -> Dict[str, Any]:
        """A flow-friendly shape: the payload, plus what ended it and its trace."""
        return {
            **self.exit.payload,
            "exit": self.exit.name,
            "steps": self.steps,
            "usage": {
                "prompt": self.usage.prompt_tokens,
                "completion": self.usage.completion_tokens,
            },
            "compacted": self.compacted,
            "trace": self.trace,
        }


def material_text(args: Sequence[Any], kwargs: Mapping[str, Any]) -> str:
    if len(args) == 1 and not kwargs:
        value = args[0]
        if isinstance(value, str):
            return value
        return json.dumps(value, default=str)
    return json.dumps({"args": list(args), "kwargs": dict(kwargs)}, default=str)


def _strip_thinking(text: str) -> str:
    while "<think>" in text and "</think>" in text:
        start = text.index("<think>")
        end = text.index("</think>", start) + len("</think>")
        text = text[:start] + text[end:]
    return text.strip()


class Session:
    """A single run of a harness: one brief, one piece of work, one exit."""

    def __init__(
        self,
        model: Model,
        brief: str,
        context: Optional[str] = None,
        tools: Optional[Mapping[str, Callable[..., Any]]] = None,
        extra_tools: Optional[Sequence[Tool]] = None,
        knowledge: Optional[Sequence[knowledge_api.Knowledge]] = None,
        workspace: Optional[Workspace] = None,
        exits: Optional[Sequence[ExitDefinition]] = None,
        max_steps: int = 20,
        max_nudges: int = 2,
        context_share: float = 0.55,
        sleep: Callable[[float], None] = time.sleep,
        duration: Optional[float] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.duration = duration
        self._clock = clock
        self.model = model
        self.brief = brief.strip()
        if not self.brief:
            raise CircuitFlowError("a harness session needs a brief")
        self.context = (context or "").strip()
        self.tools = dict(tools or {})
        self.extra_tools = {tool.tool_name: tool for tool in (extra_tools or [])}
        self.attachments = list(knowledge or [])
        self.workspace = workspace
        self.exits = list(exits or [])
        self.max_steps = max_steps
        self.max_nudges = max_nudges
        self.context_share = context_share
        self.sleep = sleep
        self.delegated = not bool(getattr(model, "supports_tools", True))
        self.history: List[Dict[str, Any]] = []
        self.trace: List[Dict[str, Any]] = []
        self.usage = Usage()
        self.compacted = 0
        self.generation = 0
        self.failures = 0
        self._last_after: Optional[int] = None
        self._measured: int = 0

        parts = [self.brief]
        if self.context:
            parts.append("## Context\n" + self.context)
        if self.exits and not self.delegated:
            parts.append(contract(self.exits))
        elif self.exits and self.delegated:
            parts.append(
                "## Finishing\nWhen the work is done, answer with the finished result as plain "
                "text. Do not describe what you would do — do it, then report it."
            )
        self.base_system = "\n\n".join(parts)
        self.system = self.base_system

    # ── the run ─────────────────────────────────────────────────────────────

    def run(self, material: Any) -> SessionResult:
        prepared = knowledge_api.prepare(
            self.attachments, material, supports_tools=not self.delegated
        )
        self.system = self.base_system + ("\n\n" + prepared.note if prepared.note else "")
        for tool in prepared.tools:
            self.extra_tools.setdefault(tool.tool_name, tool)
        user_text = material if isinstance(material, str) else json.dumps(material, default=str)
        if prepared.prefix:
            user_text = prepared.prefix + "\n\n" + user_text
            self.trace.append(
                {"type": "knowledge", "stores": [a.name for a in self.attachments]}
            )
        self.history = [{"role": "user", "content": user_text}]
        tool_schemas = self._tool_schemas()
        nudges = 0
        started = self._clock()
        for step in range(1, self.max_steps + 1):
            if self.duration is not None and self._clock() - started > self.duration:
                _log.warning("session timed out at step %d (cap %ss)", step, self.duration)
                raise SessionTimeout(
                    "session exceeded its %ss wall-clock cap at step %d" % (self.duration, step)
                )
            self.compact()
            self._trim()
            reply = self._ask(tool_schemas)
            self._count(reply)
            calls = reply.tool_calls
            if not calls:
                text = (reply.text or "").strip()
                if self.delegated or not self.exits:
                    return self._finish("complete", {"summary": text}, step)
                nudges += 1
                self.trace.append({"type": "prose", "step": step, "chars": len(text)})
                if nudges > self.max_nudges:
                    _log.warning("session answered in prose %d times instead of calling an exit (step %d)",
                                 nudges, step)
                    raise MissingExit(
                        "the session answered in prose %d times instead of calling one of: %s"
                        % (nudges, ", ".join(definition.name for definition in self.exits))
                    )
                self.history.append({"role": "assistant", "content": text})
                self.history.append(
                    {
                        "role": "user",
                        "content": "That was a reply, not a finish. Call one of the operations "
                        "now: " + ", ".join(definition.name for definition in self.exits) + ".",
                    }
                )
                continue
            self.history.append(self._assistant_message(reply))
            ended = self._run_calls(reply, step)
            if ended is not None:
                return self._finish(ended.name, ended.payload, step)
        _log.warning("session hit step limit (%d) brief=%r", self.max_steps,
                     self.brief.splitlines()[0][:60] if self.brief else "")
        raise StepLimit("%s did not finish within %d steps" % (self.brief.splitlines()[0][:60], self.max_steps))

    # ── the pieces ──────────────────────────────────────────────────────────

    def _ask(self, tool_schemas: Optional[List[Dict[str, Any]]]) -> Reply:
        messages = [{"role": "system", "content": self.system}, *self.history]
        for attempt in range(2):
            try:
                return self.model.complete(messages, tools=tool_schemas)
            except ContextOverflow:
                if self.compact(force=True):
                    messages = [{"role": "system", "content": self.system}, *self.history]
                    continue
                raise
            except RateLimit as exc:
                if attempt:
                    raise
                delay = min(float(exc.retry_after or 1.0), 30.0)
                self.trace.append({"type": "rate-limit", "seconds": delay})
                self.sleep(delay)
        raise CircuitFlowError("the model never answered")  # pragma: no cover - loop guarantees a return

    def _count(self, reply: Reply) -> None:
        self.usage.prompt_tokens += reply.usage.prompt_tokens
        self.usage.completion_tokens += reply.usage.completion_tokens
        self.usage.total_tokens += reply.usage.total_tokens
        self._measured = reply.usage.total_tokens or self._measured

    def _assistant_message(self, reply: Reply) -> Dict[str, Any]:
        return {
            "role": "assistant",
            "content": reply.text or "",
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.arguments, default=str)},
                }
                for call in reply.tool_calls
            ],
        }

    def _tool_message(self, call_id: str, content: str) -> Dict[str, Any]:
        return {"role": "tool", "tool_call_id": call_id, "content": content}

    def _run_calls(self, reply: Reply, step: int) -> Optional[Exit]:
        by_name = {definition.name: definition for definition in self.exits}
        for call in reply.tool_calls:
            if self.delegated:
                continue
            if call.name in by_name:
                definition = by_name[call.name]
                ok, why = validate_exit(definition, call.arguments)
                if not ok:
                    self.history.append(self._tool_message(call.id, "error: " + why))
                    self.trace.append({"type": "exit-invalid", "name": call.name, "why": why})
                    continue
                self.history.append(
                    self._tool_message(call.id, "ok: the session will end with %s." % call.name)
                )
                self.trace.append({"type": "exit", "name": call.name, "step": step})
                return Exit(name=call.name, payload=dict(call.arguments))
            content = self._call_tool(call, step)
            self.history.append(self._tool_message(call.id, content))
        return None

    def _call_tool(self, call: Any, step: int) -> str:
        extra = self.extra_tools.get(call.name)
        handler = extra.fn if extra is not None else self.tools.get(call.name)
        if handler is None:
            self.trace.append({"type": "tool", "name": call.name, "ok": False, "why": "unknown"})
            return "error: no tool named %r (available: %s)" % (
                call.name,
                ", ".join(sorted(self.tools)) or "none",
            )
        try:
            result = handler(**call.arguments)
        except TypeError as exc:
            self.trace.append({"type": "tool", "name": call.name, "ok": False, "why": "arguments"})
            return "error: %s was called with the wrong arguments (%s)" % (call.name, exc)
        except Exception as exc:
            self.trace.append({"type": "tool", "name": call.name, "ok": False})
            return "error: %s failed: %s: %s" % (call.name, type(exc).__name__, exc)
        text = result if isinstance(result, str) else json.dumps(result, default=str)
        self.trace.append(
            {"type": "tool", "name": call.name, "ok": True, "chars": len(text), "step": step}
        )
        return text

    def _tool_schemas(self) -> Optional[List[Dict[str, Any]]]:
        if self.delegated:
            return None
        from ..agent import schema_for_tool, tool_schema  # shared readers, imported lazily

        schemas = [tool_schema(handler) for handler in self.tools.values()]
        schemas.extend(schema_for_tool(tool) for tool in self.extra_tools.values())
        schemas.extend(exit_schemas(self.exits))
        return schemas or None

    def _finish(self, name: str, payload: Dict[str, Any], step: int) -> SessionResult:
        _log.info("session finished exit=%s steps=%d tokens=%d brief=%r",
                  name, step, self.usage.total_tokens, self.brief.splitlines()[0][:60] if self.brief else "")
        self.trace.append({"type": "finished", "name": name, "step": step})
        return SessionResult(
            exit=Exit(name=name, payload=payload),
            messages=[*self.history],
            trace=self.trace,
            steps=step,
            usage=self.usage,
            compacted=self.compacted,
        )

    # ── staying inside the window ───────────────────────────────────────────

    def _overhead_tokens(self) -> int:
        schemas = self._tool_schemas() or []
        return messages_tokens([{"role": "system", "content": self.system}]) + estimate_text(
            json.dumps(schemas)
        )

    def _used_tokens(self) -> int:
        estimate = messages_tokens(self.history)
        measured = max(0, self._measured - self._overhead_tokens()) if self._measured else 0
        return max(estimate, measured)

    def compact(self, force: bool = False) -> bool:
        """Compact when the trigger fires (or now, when forced). Returns whether it did."""
        window = resolve_window(self.model)
        room = history_budget(window.tokens, self.context_share)
        overhead = self._overhead_tokens()
        used = self._used_tokens()
        growth = None if self._last_after is None else used - self._last_after
        trigger = trigger_for_window(window.tokens, room, overhead)
        if not force and not should_compact(used, room, self.failures, growth, trigger):
            return False
        # A session has one user request and many tool rounds, so it cuts
        # between rounds and keeps its request in front of the summary.
        if window.source == "server":
            tail_tokens = min(15_000, max(1, int(room * 0.5)))
        else:
            tail_tokens = int(room * 0.3)
        if force:
            tail_tokens = min(tail_tokens, int(room * 0.2), int(used * 0.3) or 1)
        keep_head = 1 if self.history and self.history[0].get("role") == "user" else 0
        plan = plan_compaction(
            self.history,
            max(1, tail_tokens),
            boundaries="assistant",
            keep_head=keep_head,
        )
        if plan is None:
            return False
        request = [*plan.cover, {"role": "user", "content": summary_instruction()}]
        if any(message.get("role") == "system" for message in plan.cover):
            pass  # a previous snapshot merges through the instruction; nothing special to do
        try:
            reply = self.model.complete(request)
            text = _strip_thinking(reply.text or "")
            if not headings_filled(text):
                text = _strip_thinking(self.model.complete([*request, {"role": "user", "content": NUDGE}]).text or "")
        except Exception as exc:  # a failed compaction never replaces live history
            self.failures += 1
            self.trace.append({"type": "compaction-failed", "why": str(exc)[:160]})
            return False
        verdict = validate_summary(text, plan.replaced_tokens)
        if not verdict.ok:
            self.failures += 1
            self.trace.append({"type": "compaction-rejected", "why": verdict.why})
            return False
        self.generation += 1
        compaction = build_compaction(self.history, plan, text, self.generation)
        self.history = apply_compaction(self.history, compaction)
        self._last_after = compaction.after_tokens
        self.failures = 0
        self.compacted += 1
        self.trace.append(
            {
                "type": "compaction",
                "generation": self.generation,
                "before": compaction.before_tokens,
                "after": compaction.after_tokens,
            }
        )
        return True

    def _trim(self) -> int:
        """Shorten old tool results when a single turn outgrows the window."""
        window = resolve_window(self.model)
        room = history_budget(window.tokens, self.context_share)
        return trim_results(
            self.history,
            trigger_tokens=room,
            target_tokens=int(room * 0.7),
            extra_tokens=self._overhead_tokens(),
        )
