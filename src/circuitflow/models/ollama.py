"""Ollama's native API — the local model server.

Two reasons this is not just the OpenAI-compatible path with another URL:
`/api/ps` reports the context length the model is actually RUNNING with (the
only honest number for compaction), and `/api/chat` is the shape a local
server natively speaks.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from .base import Reply, ToolCall, Usage
from .openai_compat import normalise_base_url
from .transport import request_json

DEFAULT_URL = "http://localhost:11434"


def _matches(name: str, target: str) -> bool:
    """`qwen4` should find `qwen4:latest` (and vice versa)."""
    left = (name or "").split(":")[0]
    right = (target or "").split(":")[0]
    return bool(left) and left == right


class OllamaModel:
    """A model on an Ollama server, local or on the LAN."""

    supports_tools = True

    def __init__(
        self,
        model: str,
        base_url: str = "",
        timeout: float = 300.0,
        window: Optional[int] = None,
        api_key: Optional[str] = None,  # accepted for symmetry; Ollama has none
    ) -> None:
        self.name = model
        self.base_url = normalise_base_url(base_url, "ollama") or DEFAULT_URL
        self.timeout = timeout
        self.window = window
        self.api_key = api_key

    def complete(
        self,
        messages: Sequence[Dict[str, Any]],
        tools: Optional[Sequence[Dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> Reply:
        body: Dict[str, Any] = {
            "model": self.name,
            "messages": list(messages),
            "stream": False,
        }
        if tools:
            body["tools"] = list(tools)
        for key, value in kwargs.items():
            if value is not None:
                body[key] = value
        data = request_json(
            self.base_url + "/api/chat",
            payload=body,
            timeout=self.timeout,
            model=self.name,
        )
        message = data.get("message") or {}
        calls: List[ToolCall] = []
        for index, call in enumerate(message.get("tool_calls") or []):
            fn = call.get("function") or {}
            arguments = fn.get("arguments")
            if not isinstance(arguments, dict):
                arguments = {}
            calls.append(
                ToolCall(
                    id=str(call.get("id") or "call_%d" % index),
                    name=str(fn.get("name") or ""),
                    arguments=arguments,
                )
            )
        usage = Usage(
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            completion_tokens=int(data.get("eval_count") or 0),
            total_tokens=int(data.get("prompt_eval_count") or 0)
            + int(data.get("eval_count") or 0),
        )
        return Reply(
            text=message.get("content") or "",
            tool_calls=calls,
            usage=usage,
            finish_reason=str(data.get("done_reason") or ""),
            raw=data,
        )

    def discover_window(self) -> Optional[int]:
        """What `/api/ps` says the loaded model is running with, if anything."""
        try:
            data = request_json(self.base_url + "/api/ps", timeout=10.0)
        except Exception:
            return None
        models = data.get("models") or []
        match = next((m for m in models if _matches(str(m.get("name") or m.get("model") or ""), self.name)), None)
        if match is None and len(models) == 1:
            match = models[0]
        if not isinstance(match, dict):
            return None
        value = match.get("context_length")
        if isinstance(value, (int, float)) and value >= 512:
            return int(value)
        return None
