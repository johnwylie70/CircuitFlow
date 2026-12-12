"""Test support: a scripted model and a real JSON server on localhost."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

from circuitflow.models.base import Reply, ToolCall, Usage


class ScriptedModel:
    """A model that answers from a list — the loop's unit-test provider.

    Each reply is a Reply, or a function of (messages, tools) that returns one,
    so a test can assert on what the loop sent before deciding what comes back.
    """

    name = "scripted"
    window = 128_000
    supports_tools = True

    def __init__(self, *replies: Any) -> None:
        self.replies: List[Any] = list(replies)
        self.calls: List[Dict[str, Any]] = []

    def complete(self, messages, tools=None, **kwargs) -> Reply:
        self.calls.append({"messages": list(messages), "tools": tools, "kwargs": kwargs})
        if not self.replies:
            return Reply(text="done", usage=Usage(1, 1, 2))
        reply = self.replies.pop(0)
        return reply(messages, tools) if callable(reply) else reply


class ToolStep:
    """Convenience: one reply that asks for a tool call."""

    def __init__(self, name: str, arguments: Dict[str, Any], call_id: str = "call_1") -> None:
        self.call = ToolCall(id=call_id, name=name, arguments=arguments)
        self.reply = Reply(text="", tool_calls=[self.call])


Responder = Callable[[str, Dict[str, str], Any], Tuple[int, Dict[str, str], Any]]


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - the stdlib name
        self._handle()

    def do_POST(self) -> None:  # noqa: N802 - the stdlib name
        self._handle()

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw.decode("utf-8", "replace")
        record = {"path": self.path, "headers": dict(self.headers), "body": body}
        self.server.requests.append(record)  # type: ignore[attr-defined]
        status, headers, payload = self.server.responder(  # type: ignore[attr-defined]
            self.path, dict(self.headers), body
        )
        if isinstance(payload, bytes):
            data = payload
        elif isinstance(payload, str):
            data = payload.encode("utf-8")
        else:
            data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: Any) -> None:  # silence the test log
        pass


class Served:
    """A running localhost server; use as a context manager."""

    def __init__(self, responder: Responder) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.responder = responder  # type: ignore[attr-defined]
        self.server.requests = []  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return "http://%s:%s" % (host, port)

    @property
    def requests(self) -> List[Dict[str, Any]]:
        return self.server.requests  # type: ignore[attr-defined]

    def __enter__(self) -> "Served":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def serve(responder: Responder) -> Served:
    return Served(responder)


def chat_reply(text: str, tool_calls: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """The OpenAI-compatible envelope a server would send."""
    message: Dict[str, Any] = {"role": "assistant", "content": text}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
