"""The native Anthropic wire (`POST /v1/messages`).

Dialect flips happen here and nowhere else: OpenAI-shaped internal
messages become Anthropic content blocks (system split out, tool
results as `tool_result` blocks, assistant tool calls as `tool_use`
blocks), tool schemas become `input_schema`, and the reply's blocks
become text + ToolCalls. Errors ride the shared transport classifier,
so the vocabulary (`AuthError`, `RateLimit`, …) is unchanged.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence

from .base import ProviderDown, Reply, ToolCall, Usage
from .transport import request_json

ANTHROPIC_VERSION = "2023-06-01"


def _tool_result_block(message: Dict[str, Any]) -> Dict[str, Any]:
    content = message.get("content")
    if isinstance(content, list):
        text = "".join(part.get("text", "") if isinstance(part, dict) else str(part)
                       for part in content)
    else:
        text = str(content or "")
    return {"role": "user", "content": [{
        "type": "tool_result",
        "tool_use_id": str(message.get("tool_call_id") or message.get("tool_use_id") or ""),
        "content": text,
    }]}


def _assistant_blocks(message: Dict[str, Any]) -> Dict[str, Any]:
    blocks: List[Dict[str, Any]] = []
    content = message.get("content")
    if isinstance(content, list):
        blocks.extend(part for part in content if isinstance(part, dict))
    elif content:
        blocks.append({"type": "text", "text": str(content)})
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        arguments = fn.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments) if arguments.strip() else {}
            except ValueError:
                arguments = {}
        blocks.append({
            "type": "tool_use",
            "id": str(call.get("id") or fn.get("id") or ""),
            "name": str(fn.get("name") or call.get("name") or ""),
            "input": arguments if isinstance(arguments, dict) else {},
        })
    return {"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]}


def _convert_tools(tools: Optional[Sequence[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    if not tools:
        return None
    converted = []
    for tool in tools:
        fn = tool.get("function") or tool
        converted.append({
            "name": str(fn.get("name") or ""),
            "description": str(fn.get("description") or ""),
            "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
        })
    return converted


class AnthropicModel:
    """A model behind Anthropic's Messages API."""

    supports_tools = True

    def __init__(self, model: str, base_url: str = "https://api.anthropic.com",
                 api_key: Optional[str] = None, timeout: float = 120.0,
                 window: Optional[int] = None, headers: Optional[Dict[str, str]] = None,
                 max_tokens: int = 4096) -> None:
        self.name = model
        self.base_url = (base_url or "https://api.anthropic.com").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.window = window
        self.headers = dict(headers or {})
        self.max_tokens = int(max_tokens)

    def complete(self, messages: Sequence[Dict[str, Any]],
                 tools: Optional[Sequence[Dict[str, Any]]] = None,
                 **kwargs: Any) -> Reply:
        system_parts: List[str] = []
        converted: List[Dict[str, Any]] = []
        for message in messages:
            role = str(message.get("role") or "user")
            if role == "system":
                content = message.get("content")
                if isinstance(content, list):
                    system_parts.append("".join(
                        p.get("text", "") if isinstance(p, dict) else str(p) for p in content))
                elif content:
                    system_parts.append(str(content))
            elif role == "tool":
                converted.append(_tool_result_block(message))
            elif role == "assistant":
                converted.append(_assistant_blocks(message))
            else:
                converted.append({"role": "user", "content": message.get("content") or ""})
        body: Dict[str, Any] = {
            "model": self.name,
            "max_tokens": int(kwargs.pop("max_tokens", self.max_tokens)),
            "messages": converted,
        }
        if system_parts:
            body["system"] = "\n\n".join(system_parts)
        anthropic_tools = _convert_tools(tools)
        if anthropic_tools:
            body["tools"] = anthropic_tools
        for key, value in kwargs.items():
            if value is not None:
                body[key] = value
        headers = dict(self.headers)
        headers["anthropic-version"] = ANTHROPIC_VERSION
        if self.api_key:
            headers["x-api-key"] = self.api_key
        data = request_json(
            self.base_url + "/v1/messages", payload=body, headers=headers,
            timeout=self.timeout, model=self.name)
        return self._parse(data)

    def _parse(self, data: Dict[str, Any]) -> Reply:
        blocks = data.get("content") or []
        texts: List[str] = []
        calls: List[ToolCall] = []
        for index, block in enumerate(blocks):
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                texts.append(str(block.get("text") or ""))
            elif block.get("type") == "tool_use":
                arguments = block.get("input")
                calls.append(ToolCall(
                    id=str(block.get("id") or "call_%d" % index),
                    name=str(block.get("name") or ""),
                    arguments=arguments if isinstance(arguments, dict) else {},
                    raw_arguments=json.dumps(arguments or {}),
                ))
        if not texts and not calls:
            raise ProviderDown("anthropic returned no content blocks")
        usage_raw = data.get("usage") or {}
        prompt = int(usage_raw.get("input_tokens") or 0)
        completion = int(usage_raw.get("output_tokens") or 0)
        return Reply(
            text="".join(texts), tool_calls=calls,
            usage=Usage(prompt_tokens=prompt, completion_tokens=completion,
                        total_tokens=prompt + completion),
            finish_reason=str(data.get("stop_reason") or ""), raw=data)
