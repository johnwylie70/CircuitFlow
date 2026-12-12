"""The wire: real HTTP against a localhost server, and the error vocabulary."""

from __future__ import annotations

import socket

import pytest

from circuitflow.models import (
    AuthError,
    ContextOverflow,
    ModelNotFound,
    OllamaModel,
    OpenAICompatModel,
    ProviderDown,
    RateLimit,
)
from support import chat_reply, serve

MESSAGES = [{"role": "user", "content": "hello"}]


def test_openai_compatible_call_sends_messages_and_auth():
    def responder(path, headers, body):
        assert path == "/chat/completions"
        assert body["model"] == "qwen4"
        assert body["messages"] == MESSAGES
        return 200, {}, chat_reply("urgent")

    with serve(responder) as server:
        model = OpenAICompatModel("qwen4", base_url=server.url, api_key="sk-test")
        reply = model.complete(MESSAGES)

    assert reply.text == "urgent"
    assert reply.usage.total_tokens == 15
    assert server.requests[0]["headers"]["Authorization"] == "Bearer sk-test"


def test_tool_calls_are_parsed_into_arguments():
    def responder(path, headers, body):
        return 200, {}, chat_reply(
            "",
            tool_calls=[
                {
                    "id": "call_9",
                    "type": "function",
                    "function": {"name": "add", "arguments": '{"a": 1, "b": 2}'},
                }
            ],
        )

    with serve(responder) as server:
        model = OpenAICompatModel("m", base_url=server.url)
        reply = model.complete(MESSAGES)

    assert reply.wants_tools
    assert reply.tool_calls[0].name == "add"
    assert reply.tool_calls[0].arguments == {"a": 1, "b": 2}


@pytest.mark.parametrize(
    "status,body,error",
    [
        (401, {"error": "bad key"}, AuthError),
        (403, {"error": "forbidden"}, AuthError),
        (429, {"error": "slow down"}, RateLimit),
        (404, {"error": "model not found"}, ModelNotFound),
        (400, {"error": "maximum context length exceeded"}, ContextOverflow),
        (500, {"error": "boom"}, ProviderDown),
    ],
)
def test_http_failures_become_typed_errors(status, body, error):
    with serve(lambda path, headers, payload: (status, {}, body)) as server:
        model = OpenAICompatModel("m", base_url=server.url)
        with pytest.raises(error):
            model.complete(MESSAGES)


def test_rate_limit_keeps_the_retry_after_header():
    with serve(lambda path, headers, payload: (429, {"Retry-After": "2.5"}, {"error": "slow"})) as server:
        model = OpenAICompatModel("m", base_url=server.url)
        with pytest.raises(RateLimit) as caught:
            model.complete(MESSAGES)
    assert caught.value.retry_after == 2.5


def test_a_non_json_answer_is_provider_down():
    with serve(lambda path, headers, payload: (200, {"Content-Type": "text/html"}, "<html>")) as server:
        model = OpenAICompatModel("m", base_url=server.url)
        with pytest.raises(ProviderDown, match="not JSON"):
            model.complete(MESSAGES)


def test_connection_refused_names_the_url():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    model = OpenAICompatModel("m", base_url="127.0.0.1:%d" % port, timeout=2.0)
    with pytest.raises(ProviderDown, match=str(port)):
        model.complete(MESSAGES)


def test_ollama_chat_and_window_discovery():
    def responder(path, headers, body):
        if path == "/api/ps":
            return 200, {}, {"models": [{"name": "qwen4:latest", "context_length": 32768}]}
        assert path == "/api/chat"
        assert body["stream"] is False
        return 200, {}, {
            "message": {"role": "assistant", "content": "normal"},
            "done": True,
            "prompt_eval_count": 7,
            "eval_count": 3,
        }

    with serve(responder) as server:
        model = OllamaModel("qwen4", base_url=server.url)
        reply = model.complete(MESSAGES)
        window = model.discover_window()

    assert reply.text == "normal"
    assert reply.usage.prompt_tokens == 7
    assert window == 32768
