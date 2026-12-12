"""Sizing the prompt: a token estimate, and the caps that keep storage bounded.

No tokenizer dependency. Characters per token is measured on code-leaning
text and deliberately a little pessimistic, because overshooting the window
fails a long run and undershooting only costs a compaction a turn early.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping, Sequence

#: Characters per token. Code and JSON tokenise worse than prose; 3.3 is the
#: figure the working implementation settled on after running long sessions.
CHARS_PER_TOKEN = 3.3

#: What is kept of one tool result, and of one turn's whole trace.
MAX_RESULT_CHARS = 20_000
MAX_TRACE_CHARS = 150_000

#: A result shorter than this is not worth eliding: the stub costs as much.
SMALL_RESULT_CHARS = 400


#: The ratio as integers: 33 characters to 10 tokens, so the ceiling is exact
#: (float division reports 330 / 3.3 as 100.00000000000001 and rounds up).
_CHARS_NUM = 33
_CHARS_DEN = 10


def estimate_tokens(chars: int) -> int:
    """Tokens for a character count (never negative, never zero for text)."""
    if chars <= 0:
        return 0
    return -(-chars * _CHARS_DEN // _CHARS_NUM)


def estimate_text(text: str) -> int:
    return estimate_tokens(len(text or ""))


def cap_result(result: str, maximum: int = MAX_RESULT_CHARS) -> str:
    """Keep the head of a long result and say how much was dropped."""
    if len(result) <= maximum:
        return result
    return "%s\n…[%d more characters not kept]" % (result[:maximum], len(result) - maximum)


def _length(value: Any) -> int:
    if isinstance(value, str):
        return len(value)
    return len(json.dumps(value, default=str))


def messages_tokens(messages: Sequence[Mapping[str, Any]]) -> int:
    """The wire size of a message list, estimated.

    Whole messages are measured as JSON because tool arguments, names and
    role markers are on the wire too; ignoring them is how an estimate runs
    two times low on a real prompt.
    """
    total = 0
    for message in messages:
        total += _length(dict(message))
    return estimate_tokens(total)


def trace_chars(calls: Iterable[Any]) -> int:
    """Characters of result text in a trace of calls (objects with `.result`)."""
    return sum(len(getattr(call, "result", "") or "") for call in calls)
