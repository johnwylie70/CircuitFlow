"""Keeping one turn's tool results inside the window.

Within a turn the results pile up and nothing else bounds them: a dozen file
reads, each large. When the messages pass a trigger, the OLDEST results are
shortened in place, oldest first, until they are under a lower target — a
lower mark, so this happens occasionally rather than every round. The newest
results are never touched: the model is about to use them.

Nothing is removed, only shortened: every tool call keeps an answer, which
providers require (an unanswered tool call is rejected outright).
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, MutableSequence, Optional, Sequence

from .tokens import SMALL_RESULT_CHARS, estimate_tokens, messages_tokens

#: How many of the newest results stay whole.
KEEP_LAST_RESULTS = 6
#: Head and tail kept from an oversized result (what was there stays visible).
HEAD_TAIL_CHARS = 2_000
#: Below twice the clip, a bare stub is both smaller and more honest.
HEAD_TAIL_MINIMUM = HEAD_TAIL_CHARS * 2

STUB_PREFIX = "[Result not kept"


def _name_by_call_id(messages: Sequence[Mapping[str, Any]]) -> Dict[str, str]:
    names: Dict[str, str] = {}
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            names[str(call.get("id"))] = str(function.get("name") or "tool")
    return names


def _target(arguments: Any) -> str:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return ""
    if not isinstance(arguments, dict):
        return ""
    for key in ("path", "url", "query", "command"):
        if arguments.get(key):
            return str(arguments[key])
    return ""


def stub(name: str, content: str) -> str:
    """The shortest honest replacement for a result that is being elided."""
    if len(content) > HEAD_TAIL_MINIMUM:
        return (
            "%s\n…[the middle is not kept — run it again for the whole result]…\n%s"
            % (content[:HEAD_TAIL_CHARS], content[-HEAD_TAIL_CHARS:])
        )
    return "%s to save context: %s — call it again if you need it.]" % (
        STUB_PREFIX,
        name or "a tool result",
    )


def trim_results(
    messages: MutableSequence[Dict[str, Any]],
    trigger_tokens: int,
    target_tokens: int,
    keep_last: int = KEEP_LAST_RESULTS,
    extra_tokens: int = 0,
) -> int:
    """Shorten the oldest large results until the messages fit under the target.

    Mutates `messages` (the caller owns the transcript) and returns how many
    results were shortened. `extra_tokens` is the overhead not in the message
    list — the system brief, the tool schemas, the reply being generated.
    """
    if messages_tokens(messages) + extra_tokens <= trigger_tokens:
        return 0
    names = _name_by_call_id(messages)
    candidates: List[int] = []
    for index, message in enumerate(messages):
        if message.get("role") != "tool":
            continue
        content = message.get("content")
        if not isinstance(content, str) or len(content) <= SMALL_RESULT_CHARS:
            continue
        if content.startswith(STUB_PREFIX):
            continue
        candidates.append(index)
    if keep_last:
        candidates = candidates[:-keep_last] if len(candidates) > keep_last else []
    shortened = 0
    for index in candidates:
        if messages_tokens(messages) + extra_tokens <= target_tokens:
            break
        message = messages[index]
        name = names.get(str(message.get("tool_call_id")), "tool")
        message["content"] = stub(name, str(message.get("content") or ""))
        shortened += 1
    return shortened


def results_tokens(messages: Sequence[Mapping[str, Any]]) -> int:
    """How much of the prompt is tool output — useful for a trace line."""
    total = 0
    for message in messages:
        if message.get("role") == "tool" and isinstance(message.get("content"), str):
            total += estimate_tokens(len(message["content"]))
    return total
