"""Compaction: when to summarise, what to summarise, and when to refuse.

The rules are a port of the working implementation in Circuitry (the chat UI
and the coding harness share it), distilled to their decisions:

- trigger at 75% of the room, summarise down to about 40%, and never redo a
  snapshot until history has grown by a quarter of the room (hysteresis: the
  prompt prefix is rewritten once, not every turn);
- give up after three failed attempts in a session;
- cut at a TURN boundary, so a tool call is never separated from its result;
- accept a summary only if it is non-empty, in the required shape, and
  meaningfully shorter than what it replaces;
- a failed compaction never replaces live history.

The deterministic ledger and the verbatim user requests in this module are the
model-free record that rides with the summary, so a weak model is never the
only thing standing between the session and its facts.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .tokens import estimate_tokens, messages_tokens

# ── The trigger ─────────────────────────────────────────────────────────────

#: Compact when the conversation passes this share of the room left to it.
COMPACT_AT = 0.75
#: …and summarise down to about this share (hysteresis).
COMPACT_TO = 0.4
#: After this many failures in a row, stop trying in this session.
MAX_FAILURES = 3
#: Whole turns kept verbatim: never fewer than this many.
MIN_TAIL_TURNS = 2

#: The sections a summary must contain (the last two in the template are
#: useful but not worth failing a good summary over).
REQUIRED_HEADINGS = ("Objective", "Requirements", "Decisions", "Work State", "Next Move")

SUMMARY_TEMPLATE = "\n\n".join(
    (
        "## Objective\n- [one or two brief sentences: what the user is trying to accomplish]",
        "## Requirements\n- [constraints, preferences and scope boundaries stated by the user, or \"(none)\"]",
        "## Decisions\n- [decisions already made and why, or \"(none)\"]",
        "## Work State\n### Completed\n- [goals already completed, or \"(none)\"]\n"
        "### Active\n- [goals currently being worked on, or \"(none)\"]\n"
        "### Blocked\n- [what is blocking progress, and why, or \"(none)\"]",
        "## Next Move\n1. [ordered next actions, or \"(none)\"]",
        "## Relevant Files\n- `[path]`: [why another agent needs it]. At most 15, most important first; \"(none)\" if there are none.",
        "## Important Context\n- [facts the next agent cannot continue without and cannot easily find on its own, or \"(none)\"]",
    )
)

SUMMARY_RULES = "\n".join(
    (
        "Rules: keep each section concise, with terse single-line bullets, not paragraphs. The whole summary under 250 words.",
        "Prefer short references over detailed restatement. It is fine to leave out information the next agent can recover from the code or the files listed above.",
        "Preserve exact file paths, symbols, commands, error strings, URLs and identifiers.",
        "Carry forward unanswered user requests in Objective / Requirements — preserve their exact wording; do not repeat requests newer history has answered.",
        "Note consequential workflow state: uncommitted, committed, pushed, under review or merged.",
        "Do not mention the compaction process. Return only the Markdown sections, with no preamble.",
    )
)

NUDGE = (
    "The previous response did not fill in the required summary template. "
    "Do not call tools. Return the summary as text using the exact section "
    "headings from the template."
)


def should_compact(
    history_tokens: int,
    room_tokens: int,
    failures: int = 0,
    growth_since_last: Optional[int] = None,
    trigger_tokens: Optional[int] = None,
) -> bool:
    """Is it time to compact?

    `room_tokens` is what the conversation may take; `trigger_tokens`, when
    the window is known, is the provider-relative ceiling (window minus the
    reserve the working implementation uses).
    """
    if failures >= MAX_FAILURES:
        return False
    if growth_since_last is not None and growth_since_last < room_tokens * 0.25:
        return False
    threshold = trigger_tokens if trigger_tokens is not None else room_tokens * COMPACT_AT
    return history_tokens > threshold


def trigger_for_window(window_tokens: int, room_tokens: int, overhead_tokens: int = 0) -> int:
    """The history ceiling implied by a known window.

    Reserve the larger of 15% of the window and 16k for the system brief, tool
    schemas and the incoming turn — the same reserve the working
    implementation uses — then subtract the overhead already accounted for.
    """
    reserve = max(int(window_tokens * 0.15), 16_000 if window_tokens >= 32_000 else 0)
    ceiling = window_tokens - reserve
    fixed = overhead_tokens or max(0, int(window_tokens * 0.55) - room_tokens)
    return max(1, ceiling - fixed)


# ── The plan: where to cut ──────────────────────────────────────────────────


@dataclass
class Plan:
    """What a compaction would replace, and what it would keep verbatim."""

    cut: int
    cover: List[Dict[str, Any]]
    tail: List[Dict[str, Any]]
    replaced_tokens: int
    #: Messages before this index are never replaced by the snapshot — the
    #: session keeps the original request in front of everything.
    keep_head: int = 0


def _turn_starts(messages: Sequence[Dict[str, Any]], start: int = 0) -> List[int]:
    return [
        index
        for index, message in enumerate(messages)
        if index >= start and message.get("role") == "user"
    ]


def plan_compaction(
    messages: Sequence[Dict[str, Any]],
    tail_tokens: int,
    boundaries: str = "user",
    keep_head: int = 0,
) -> Optional[Plan]:
    """Cut at a safe boundary, keeping the newest units that fit `tail_tokens`.

    `boundaries="user"` cuts between turns (a chat). `boundaries="assistant"`
    cuts between tool rounds — the shape of a harness session, which has ONE
    user request and many rounds, so turn boundaries would never allow a
    compaction at all.

    `keep_head` protects the first messages (a session keeps its original
    request) from being replaced, though they are still shown to the
    summariser.

    The conversation carries no system brief (the harness keeps that apart); a
    leading system message is a PREVIOUS summary and is replaced by the new one
    when this plan is applied.

    Returns None when there is nothing worth compacting.
    """
    prefix = 0
    while prefix < len(messages) and messages[prefix].get("role") == "system":
        prefix += 1
    head = max(prefix, keep_head)
    if boundaries == "assistant":
        starts = [
            index
            for index, message in enumerate(messages)
            if index >= head and message.get("role") == "assistant"
        ]
    else:
        starts = _turn_starts(messages, head)
    if len(starts) <= MIN_TAIL_TURNS:
        return None
    keep_from = len(starts)
    used = 0
    for index in range(len(starts) - 1, -1, -1):
        end = starts[index + 1] if index + 1 < len(starts) else len(messages)
        unit = messages[starts[index] : end]
        unit_tokens = messages_tokens(unit)
        if used + unit_tokens > tail_tokens:
            break
        used += unit_tokens
        keep_from = index
    if keep_from >= len(starts):
        # Even the newest unit does not fit the tail: keep it anyway and cover
        # everything older. Refusing here would leave a long session with no
        # way to shrink at all (the summary still replaces many rounds).
        keep_from = len(starts) - 1
    cut = starts[keep_from]
    if cut <= head:
        return None
    cover = messages[:cut]
    return Plan(
        cut=cut,
        cover=cover,
        tail=messages[cut:],
        replaced_tokens=messages_tokens(cover),
        keep_head=keep_head,
    )


# ── The model-free record ───────────────────────────────────────────────────

LEDGER_CAP = 1_600
REQUESTS_CAP = 2_400
LEDGER_LINES = 24


def _calls(messages: Sequence[Dict[str, Any]]) -> List[Tuple[str, Dict[str, Any], str, bool]]:
    """(name, arguments, result, ok) for every tool call, oldest first."""
    found: List[Tuple[str, Dict[str, Any], str, bool]] = []
    pending: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    for message in messages:
        if message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                arguments = function.get("arguments")
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except ValueError:
                        arguments = {}
                pending[str(call.get("id"))] = (
                    str(function.get("name") or ""),
                    arguments if isinstance(arguments, dict) else {},
                )
        elif message.get("role") == "tool":
            name, arguments = pending.get(str(message.get("tool_call_id")), ("", {}))
            content = str(message.get("content") or "")
            found.append((name, arguments, content, not content.startswith("error:")))
    return found


def _short(value: str, limit: int) -> str:
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _argument_summary(arguments: Dict[str, Any]) -> str:
    interesting = [key for key in ("path", "command", "query", "url") if key in arguments]
    keys = interesting or list(arguments)
    parts = []
    for key in keys[:3]:
        value = arguments[key]
        parts.append("%s=%s" % (key, _short(str(value), 60)))
    return ", ".join(parts)


def build_ledger(messages: Sequence[Dict[str, Any]]) -> str:
    """What was done, from the tool calls alone — no model involved.

    Deterministic and honest about the limitation: with user-defined tools the
    lib cannot know what a call MEANS, so it records what was called and how
    it ended, deduplicated, newest last.
    """
    seen: Dict[str, int] = {}
    order: List[str] = []
    for name, arguments, result, ok in _calls(messages):
        if not name:
            continue
        line = "- %s(%s) → %s" % (
            name,
            _argument_summary(arguments),
            "ok" if ok else "failed",
        )
        if line in seen:
            seen[line] += 1
            continue
        seen[line] = 1
        order.append(line)
    lines = [line for line in order[-LEDGER_LINES:]]
    rendered = [
        line + (" ×%d" % seen[line] if seen[line] > 1 else "") for line in lines
    ]
    return _short("\n".join(rendered), LEDGER_CAP)


def build_requests(messages: Sequence[Dict[str, Any]]) -> str:
    """Every user request, verbatim, newest kept when the list must be cut."""
    lines = [
        "- " + _short(str(message.get("content") or ""), 220)
        for message in messages
        if message.get("role") == "user" and str(message.get("content") or "").strip()
    ]
    kept: List[str] = []
    used = 0
    for line in reversed(lines):
        if used + len(line) > REQUESTS_CAP:
            break
        kept.insert(0, line)
        used += len(line) + 1
    if len(kept) < len(lines):
        kept.insert(0, "- (earlier requests omitted)")
    return "\n".join(kept)


# ── The summary request and its checks ──────────────────────────────────────


def summary_instruction(previous: Optional[str] = None, previous_is_above: bool = False) -> str:
    parts = [
        "Summarize the conversation above into a structured checkpoint for another agent to resume the work. "
        "Do not continue the conversation and do not call tools.",
        "Summarize only what the user and the assistant said and did. Leave out setup instructions and "
        "environment details — the next agent receives current versions of these separately.",
        "You MUST use exactly these headings, in this order (write \"(none)\" where a section has nothing):",
        SUMMARY_TEMPLATE,
        SUMMARY_RULES,
    ]
    if previous_is_above:
        parts.append(
            "The FIRST message above is an earlier summary of the older part of the conversation. "
            "Merge it into yours — newer history wins; keep what still matters; do not repeat it as a separate section."
        )
    if previous:
        parts.append(
            "An earlier summary of the OLDER part is below. Merge it into yours — newer history wins; "
            "keep what still matters; do not repeat it as a separate section.\n\n" + previous
        )
    return "\n\n".join(parts)


def headings_filled(summary: str) -> bool:
    text = str(summary or "")
    return all(
        re.search(r"^#{1,3}\s*%s\b" % re.escape(heading), text, re.IGNORECASE | re.MULTILINE)
        for heading in REQUIRED_HEADINGS
    )


@dataclass
class Verdict:
    ok: bool
    why: str = ""


def validate_summary(summary: str, replaced_tokens: int) -> Verdict:
    """Non-empty, in the asked shape, and meaningfully shorter than what it replaces."""
    text = (summary or "").strip()
    if len(text) < 40:
        return Verdict(False, "empty or far too short")
    if not headings_filled(text):
        return Verdict(False, "not in the asked shape (missing a required section)")
    if estimate_tokens(len(text)) >= replaced_tokens * 0.8:
        return Verdict(False, "not shorter than what it replaces")
    if re.match(r"^\s*(i['’]ll|let me|sure|okay)\b", text, re.IGNORECASE) and not re.search(
        r"^#", text, re.MULTILINE
    ):
        return Verdict(False, "continued the conversation instead of summarising it")
    return Verdict(True)


# ── The snapshot ────────────────────────────────────────────────────────────


@dataclass
class Compaction:
    summary: str
    cut: int
    keep_head: int = 0
    generation: int = 1
    before_tokens: int = 0
    after_tokens: int = 0
    ledger: str = ""
    requests: str = ""
    at: float = field(default_factory=time.time)


def render_snapshot(summary: str) -> Dict[str, Any]:
    """The one message that stands in for everything older.

    A system message, not a user turn: the summary is context the runtime
    added, and replaying it as a user message invites the model to answer it.
    """
    return {"role": "system", "content": (summary or "").strip()}


def apply_compaction(messages: Sequence[Dict[str, Any]], compaction: Compaction) -> List[Dict[str, Any]]:
    """The conversation with the covered prefix replaced by the snapshot.

    Messages the plan protected (`keep_head`) stay in place after the snapshot,
    so a session keeps its original request in front of the remaining rounds.
    """
    cut = max(0, min(compaction.cut, len(messages)))
    head = max(0, min(getattr(compaction, "keep_head", 0), cut))
    return [render_snapshot(compaction.summary), *messages[:head], *messages[cut:]]


def build_compaction(
    messages: Sequence[Dict[str, Any]],
    plan: Plan,
    summary: str,
    generation: int = 1,
) -> Compaction:
    """Assemble the record the caller keeps after a summary was accepted."""
    snapshot = render_snapshot(summary)
    kept_head = list(messages[: plan.keep_head])
    return Compaction(
        summary=summary.strip(),
        cut=plan.cut,
        keep_head=plan.keep_head,
        generation=generation,
        before_tokens=messages_tokens(messages),
        after_tokens=messages_tokens([snapshot, *kept_head, *plan.tail]),
        ledger=build_ledger(plan.cover),
        requests=build_requests(plan.cover),
    )
