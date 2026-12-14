"""FakeModel — a deterministic model for tests (`provider: "fake"`).

The binding shape is the same CONFIG users already write; the provider
just never leaves the process:

    CONFIG = {"models": {"fast": {"provider": "fake",
                                  "replies": ["urgent", "normal"]}}}

Each `complete()` consumes the next reply (the last one repeats);
`reply=` may instead be one string or a callable `(messages) -> str` for
content-dependent answers. Every call's messages are recorded on
`.calls` for assertions. This is the test/eval seam: swap the binding,
keep the flow file.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from .base import ModelReplyError, Reply


class FakeModel:
    name = "fake"
    window: Optional[int] = 128000
    supports_tools = True

    def __init__(self, replies: Any = (), *, reply: Any = None,
                 name: str = "fake") -> None:
        self.name = name
        self.window = 128000
        # A fake simulates a capable model: replies may carry tool calls,
        # and the loop must be allowed to ask for them.
        self.supports_tools = True
        self.calls: List[List[Dict[str, Any]]] = []
        if reply is not None:
            self._reply_source: Any = reply
        elif isinstance(replies, (list, tuple)):
            self._reply_source = list(replies)
        else:
            self._reply_source = replies

    @classmethod
    def from_binding(cls, entry: Dict[str, Any]) -> "FakeModel":
        return cls(entry.get("replies") or (), reply=entry.get("reply"),
                   name=str(entry.get("model") or entry.get("name") or "fake"))

    def complete(self, messages: Sequence[Dict[str, Any]],
                 tools: Optional[Sequence[Dict[str, Any]]] = None,
                 **kwargs: Any) -> Reply:
        snapshot = [dict(m) for m in messages]
        self.calls.append(snapshot)
        source = self._reply_source
        if callable(source):
            value = source(snapshot)
        elif isinstance(source, list):
            if not source:
                raise ModelReplyError("FakeModel has no replies configured")
            value = source.pop(0) if len(source) > 1 else source[0]
        else:
            value = source
        if isinstance(value, Reply):
            return value
        return Reply(text="" if value is None else str(value))

    def stream_complete(self, messages, tools=None, **kwargs):
        """The fake's reply as one text delta + the final reply event."""
        reply = self.complete(messages, tools, **kwargs)
        if reply.text:
            yield {"type": "text", "delta": reply.text}
        yield {"type": "reply", "reply": reply}
