"""The native Google (Gemini) wire (`generateContent`).

Same deal as the Anthropic adapter: internal OpenAI-shaped messages
become `contents` (system out to `systemInstruction`, roles
user/model, tool results as `functionResponse` parts), tool schemas
become `functionDeclarations`, and reply parts become text + ToolCalls.
Errors ride the shared transport classifier.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence

from .base import ProviderDown, Reply, ToolCall, Usage
from .transport import request_json, stream_sse_json


def _text_of(content: Any) -> str:
    if isinstance(content, list):
        return "".join(part.get("text", "") if isinstance(part, dict) else str(part)
                       for part in content)
    return str(content or "")


def _parts(message: Dict[str, Any]) -> List[Dict[str, Any]]:
    parts: List[Dict[str, Any]] = []
    text = _text_of(message.get("content"))
    if text:
        parts.append({"text": text})
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        arguments = fn.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments) if arguments.strip() else {}
            except ValueError:
                arguments = {}
        parts.append({"functionCall": {
            "name": str(fn.get("name") or call.get("name") or ""),
            "args": arguments if isinstance(arguments, dict) else {},
        }})
    return parts or [{"text": ""}]


def _convert_tools(tools: Optional[Sequence[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    if not tools:
        return None
    declarations = []
    for tool in tools:
        fn = tool.get("function") or tool
        declarations.append({
            "name": str(fn.get("name") or ""),
            "description": str(fn.get("description") or ""),
            "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
        })
    return [{"functionDeclarations": declarations}]


class GoogleModel:
    """A model behind Google's Gemini generateContent API."""

    supports_tools = True

    def __init__(self, model: str,
                 base_url: str = "https://generativelanguage.googleapis.com",
                 api_key: Optional[str] = None, timeout: float = 120.0,
                 window: Optional[int] = None, headers: Optional[Dict[str, str]] = None) -> None:
        self.name = model
        self.base_url = (base_url or "https://generativelanguage.googleapis.com").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.window = window
        self.headers = dict(headers or {})

    def complete(self, messages: Sequence[Dict[str, Any]],
                 tools: Optional[Sequence[Dict[str, Any]]] = None,
                 **kwargs: Any) -> Reply:
        system_parts: List[str] = []
        contents: List[Dict[str, Any]] = []
        for message in messages:
            role = str(message.get("role") or "user")
            if role == "system":
                text = _text_of(message.get("content"))
                if text:
                    system_parts.append(text)
            elif role == "tool":
                contents.append({"role": "user", "parts": [{"functionResponse": {
                    "name": str(message.get("name") or "tool"),
                    "response": {"result": _text_of(message.get("content"))},
                }}]})
            elif role == "assistant":
                contents.append({"role": "model", "parts": _parts(message)})
            else:
                contents.append({"role": "user", "parts": _parts(message)})
        body: Dict[str, Any] = {"contents": contents}
        if system_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        google_tools = _convert_tools(tools)
        if google_tools:
            body["tools"] = google_tools
        generation = kwargs.pop("generationConfig", None)
        if generation:
            body["generationConfig"] = generation
        for key, value in kwargs.items():
            if value is not None:
                body[key] = value
        headers = dict(self.headers)
        if self.api_key:
            headers["x-goog-api-key"] = self.api_key
        data = request_json(
            "%s/v1beta/models/%s:generateContent" % (self.base_url, self.name),
            payload=body, headers=headers, timeout=self.timeout, model=self.name)
        return self._parse(data)

    def stream_complete(self, messages, tools=None, **kwargs):
        """Yield text deltas from Gemini's SSE stream, closing with the
        assembled final Reply (functionCall parts become ToolCalls)."""
        system_parts: List[str] = []
        contents: List[Dict[str, Any]] = []
        for message in messages:
            role = str(message.get("role") or "user")
            if role == "system":
                text = _text_of(message.get("content"))
                if text:
                    system_parts.append(text)
            elif role == "tool":
                contents.append({"role": "user", "parts": [{"functionResponse": {
                    "name": str(message.get("name") or "tool"),
                    "response": {"result": _text_of(message.get("content"))},
                }}]})
            elif role == "assistant":
                contents.append({"role": "model", "parts": _parts(message)})
            else:
                contents.append({"role": "user", "parts": _parts(message)})
        body: Dict[str, Any] = {"contents": contents}
        if system_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        google_tools = _convert_tools(tools)
        if google_tools:
            body["tools"] = google_tools
        generation = kwargs.pop("generationConfig", None)
        if generation:
            body["generationConfig"] = generation
        for key, value in kwargs.items():
            if value is not None:
                body[key] = value
        headers = dict(self.headers)
        if self.api_key:
            headers["x-goog-api-key"] = self.api_key
        texts: List[str] = []
        calls: List[ToolCall] = []
        finish = ""
        usage_raw: Dict[str, Any] = {}
        url = "%s/v1beta/models/%s:streamGenerateContent?alt=sse" % (self.base_url, self.name)
        for chunk in stream_sse_json(url, payload=body, headers=headers,
                                     timeout=self.timeout, model=self.name):
            if chunk.get("usageMetadata"):
                usage_raw = chunk["usageMetadata"]
            candidates = chunk.get("candidates") or []
            if not candidates:
                continue
            candidate = candidates[0]
            finish = str(candidate.get("finishReason") or finish)
            for part in (candidate.get("content") or {}).get("parts") or []:
                if not isinstance(part, dict):
                    continue
                if part.get("text"):
                    texts.append(part["text"])
                    yield {"type": "text", "delta": part["text"]}
                call = part.get("functionCall")
                if isinstance(call, dict):
                    arguments = call.get("args")
                    calls.append(ToolCall(
                        id=str(part.get("id") or ("call_%d" % len(calls))),
                        name=str(call.get("name") or ""),
                        arguments=arguments if isinstance(arguments, dict) else {},
                        raw_arguments=json.dumps(arguments or {})))
        yield {"type": "reply", "reply": Reply(
            text="".join(texts), tool_calls=calls,
            usage=Usage(prompt_tokens=int(usage_raw.get("promptTokenCount") or 0),
                        completion_tokens=int(usage_raw.get("candidatesTokenCount") or 0),
                        total_tokens=int(usage_raw.get("totalTokenCount") or 0)),
            finish_reason=finish)}

    def _parse(self, data: Dict[str, Any]) -> Reply:
        candidates = data.get("candidates") or []
        if not candidates:
            raise ProviderDown("google returned no candidates")
        candidate = candidates[0]
        parts = (candidate.get("content") or {}).get("parts") or []
        texts: List[str] = []
        calls: List[ToolCall] = []
        for index, part in enumerate(parts):
            if not isinstance(part, dict):
                continue
            if "text" in part:
                texts.append(str(part.get("text") or ""))
            call = part.get("functionCall")
            if isinstance(call, dict):
                arguments = call.get("args")
                calls.append(ToolCall(
                    id=str(part.get("id") or "call_%d" % index),
                    name=str(call.get("name") or ""),
                    arguments=arguments if isinstance(arguments, dict) else {},
                    raw_arguments=json.dumps(arguments or {}),
                ))
        usage_raw = data.get("usageMetadata") or {}
        return Reply(
            text="".join(texts), tool_calls=calls,
            usage=Usage(
                prompt_tokens=int(usage_raw.get("promptTokenCount") or 0),
                completion_tokens=int(usage_raw.get("candidatesTokenCount") or 0),
                total_tokens=int(usage_raw.get("totalTokenCount") or 0),
            ),
            finish_reason=str(candidate.get("finishReason") or ""), raw=data)
