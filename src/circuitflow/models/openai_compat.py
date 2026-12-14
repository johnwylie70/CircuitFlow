"""The OpenAI-compatible wire — one adapter for most of the field.

OpenAI, OpenRouter, Groq, Mistral, DeepSeek, xAI, Together, Fireworks, LM
Studio, vLLM, llama.cpp and Ollama's `/v1` all speak the same
chat-completions JSON, so they share this file. A bare `host:port` is
accepted and defaulted to `http://` — that is what a model server on the LAN
looks like.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence

from .base import ProviderDown, Reply, ToolCall, Usage
from .transport import request_json, stream_sse_json

#: Where each provider lives when the caller only names it.
BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "xai": "https://api.x.ai/v1",
    "together": "https://api.together.xyz/v1",
    "fireworks": "https://api.fireworks.ai/inference/v1",
}


def normalise_base_url(value: str, provider: str = "") -> str:
    """`192.168.1.20:11434` -> `http://192.168.1.20:11434`.

    A scheme-less value is a LAN server (or a localhost port); anything that
    already carries a scheme is left alone. The trailing slash is dropped so
    `/chat/completions` composes predictably.
    """
    value = (value or "").strip()
    if not value:
        return BASE_URLS.get(provider, "")
    if "://" not in value:
        value = "http://" + value
    return value.rstrip("/")


def _argdict(raw: Any) -> Dict[str, Any]:
    """Tool arguments arrive as a JSON string; tolerate a dict or bad JSON."""
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


class OpenAICompatModel:
    """A model behind an OpenAI-compatible `/chat/completions` endpoint."""

    supports_tools = True

    def __init__(
        self,
        model: str,
        base_url: str = "",
        api_key: Optional[str] = None,
        provider: str = "openai",
        timeout: float = 120.0,
        window: Optional[int] = None,
        headers: Optional[Dict[str, str]] = None,
        effort: Optional[str] = None,
    ) -> None:
        self.name = model
        self.provider = provider
        self.base_url = normalise_base_url(base_url, provider)
        self.api_key = api_key
        self.timeout = timeout
        self.window = window
        self.headers = dict(headers or {})
        # Reasoning effort (binding `effort:`): sent as reasoning_effort
        # where the server accepts it; "off"/None sends nothing.
        self.effort = effort or None

    def complete(
        self,
        messages: Sequence[Dict[str, Any]],
        tools: Optional[Sequence[Dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> Reply:
        effort = kwargs.pop("effort", self.effort)
        body: Dict[str, Any] = {"model": self.name, "messages": list(messages)}
        if tools:
            body["tools"] = list(tools)
            body.setdefault("tool_choice", "auto")
        for key, value in kwargs.items():  # call-site options win
            if value is not None:
                body[key] = value
        if effort and effort != "off" and "reasoning_effort" not in body:
            body["reasoning_effort"] = effort
        data = request_json(
            self.base_url + "/chat/completions",
            payload=body,
            headers=self._headers(),
            timeout=self.timeout,
            model=self.name,
        )
        return self._parse(data)

    def stream_complete(self, messages, tools=None, **kwargs):
        """Yield {"type": "text", "delta": str} events, closing with
        {"type": "reply", "reply": Reply} — token streaming for UIs and
        @agent(on_token=...). Tool-call fragments are accumulated by
        index and surface only on the final reply."""
        effort = kwargs.pop("effort", self.effort)
        body: Dict[str, Any] = {"model": self.name, "messages": list(messages),
                                "stream": True}
        if tools:
            body["tools"] = list(tools)
            body.setdefault("tool_choice", "auto")
        for key, value in kwargs.items():
            if value is not None:
                body[key] = value
        if effort and effort != "off" and "reasoning_effort" not in body:
            body["reasoning_effort"] = effort
        texts: List[str] = []
        fragments: Dict[int, Dict[str, Any]] = {}
        finish_reason = ""
        usage_raw: Dict[str, Any] = {}
        for chunk in stream_sse_json(self.base_url + "/chat/completions",
                                     payload=body, headers=self._headers(),
                                     timeout=self.timeout, model=self.name):
            if chunk.get("usage"):
                usage_raw = chunk["usage"]
            choices = chunk.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            delta = choice.get("delta") or {}
            content = delta.get("content")
            if isinstance(content, str) and content:
                texts.append(content)
                yield {"type": "text", "delta": content}
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("text"):
                        texts.append(part["text"])
                        yield {"type": "text", "delta": part["text"]}
            for frag in delta.get("tool_calls") or []:
                slot = fragments.setdefault(int(frag.get("index") or 0),
                                            {"id": "", "name": "", "arguments": ""})
                if frag.get("id"):
                    slot["id"] = frag["id"]
                fn = frag.get("function") or {}
                if fn.get("name"):
                    slot["name"] = fn["name"]
                if fn.get("arguments"):
                    slot["arguments"] += fn["arguments"]
            if choice.get("finish_reason"):
                finish_reason = str(choice["finish_reason"])
        calls = [
            ToolCall(id=slot["id"] or ("call_%d" % i), name=slot["name"],
                     arguments=_argdict(slot["arguments"]),
                     raw_arguments=slot["arguments"])
            for i, slot in sorted(fragments.items())
        ]
        yield {"type": "reply", "reply": Reply(
            text="".join(texts), tool_calls=calls,
            usage=Usage(prompt_tokens=int(usage_raw.get("prompt_tokens") or 0),
                        completion_tokens=int(usage_raw.get("completion_tokens") or 0),
                        total_tokens=int(usage_raw.get("total_tokens") or 0)),
            finish_reason=finish_reason)}

    def _headers(self) -> Dict[str, str]:
        headers = dict(self.headers)
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        return headers

    def _parse(self, data: Dict[str, Any]) -> Reply:
        choices = data.get("choices") or []
        if not choices:
            error = data.get("error")
            if isinstance(error, dict):
                raise ProviderDown(
                    "%s: %s" % (error.get("type", "error"), error.get("message", error))
                )
            raise ProviderDown("%s returned no choices" % self.base_url)
        choice = choices[0]
        msg = choice.get("message") or {}
        text = msg.get("content") or ""
        if isinstance(text, list):  # some compatible servers return parts
            text = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in text
            )
        calls: List[ToolCall] = []
        for index, call in enumerate(msg.get("tool_calls") or []):
            fn = call.get("function") or {}
            raw = fn.get("arguments")
            calls.append(
                ToolCall(
                    id=str(call.get("id") or "call_%d" % index),
                    name=str(fn.get("name") or ""),
                    arguments=_argdict(raw),
                    raw_arguments=raw if isinstance(raw, str) else json.dumps(raw or {}),
                )
            )
        usage_raw = data.get("usage") or {}
        usage = Usage(
            prompt_tokens=int(usage_raw.get("prompt_tokens") or 0),
            completion_tokens=int(usage_raw.get("completion_tokens") or 0),
            total_tokens=int(usage_raw.get("total_tokens") or 0),
        )
        return Reply(
            text=text,
            tool_calls=calls,
            usage=usage,
            finish_reason=str(choice.get("finish_reason") or ""),
            raw=data,
        )
