"""Bindings: the name in the file resolves to the right client and key."""

from __future__ import annotations

import pytest

from circuitflow.models import (
    AuthError,
    CliModel,
    ModelNotFound,
    OllamaModel,
    OpenAICompatModel,
    UnsupportedProvider,
    make,
)
from circuitflow.models.openai_compat import normalise_base_url


def test_bare_host_port_becomes_http_lan_server():
    model = make(
        "qwen",
        {"models": {"qwen": {"base_url": "192.168.1.20:11434", "model": "qwen4"}}},
        environ={},
    )
    assert isinstance(model, OpenAICompatModel)
    assert model.base_url == "http://192.168.1.20:11434"
    assert model.name == "qwen4"
    assert model.api_key is None  # a LAN server needs no key


def test_full_url_is_left_alone():
    assert normalise_base_url("https://llm.example.com/v1/") == "https://llm.example.com/v1"
    assert normalise_base_url("http://10.0.0.5:8000") == "http://10.0.0.5:8000"


def test_provider_defaults_its_base_url():
    model = make(
        "default",
        {"models": {"default": {"provider": "openai", "model": "gpt-4o-mini"}}},
        environ={"OPENAI_API_KEY": "sk-test"},
    )
    assert model.base_url == "https://api.openai.com/v1"
    assert model.api_key == "sk-test"


def test_conventional_variable_names_are_used():
    for provider, variable in (
        ("openai", "OPENAI_API_KEY"),
        ("groq", "GROQ_API_KEY"),
        ("openrouter", "OPENROUTER_API_KEY"),
        ("mistral", "MISTRAL_API_KEY"),
    ):
        model = make(
            "x",
            {"models": {"x": {"provider": provider, "model": "m"}}},
            environ={variable: "secret"},
        )
        assert model.api_key == "secret", provider


def test_named_key_variable_is_read():
    model = make(
        "gateway",
        {"models": {"gateway": {"base_url": "llm.internal:443", "key": "ACME_LLM_KEY",
                                "model": "internal-7b"}}},
        environ={"ACME_LLM_KEY": "sk-acme"},
    )
    assert model.api_key == "sk-acme"


def test_named_key_variable_that_is_empty_fails_by_name():
    with pytest.raises(AuthError, match="ACME_LLM_KEY"):
        make(
            "gateway",
            {"models": {"gateway": {"base_url": "llm.internal:443", "key": "ACME_LLM_KEY",
                                    "model": "internal-7b"}}},
            environ={},
        )


def test_cloud_provider_without_key_names_the_variable():
    with pytest.raises(AuthError, match="OPENAI_API_KEY"):
        make(
            "default",
            {"models": {"default": {"provider": "openai", "model": "gpt-4o-mini"}}},
            environ={},
        )


def test_unknown_binding_lists_what_exists():
    with pytest.raises(ModelNotFound, match="default"):
        make(
            "typo",
            {"models": {"default": {"base_url": "127.0.0.1:11434", "model": "qwen4"}}},
            environ={},
        )


def test_unbuilt_provider_says_so():
    with pytest.raises(UnsupportedProvider, match="cohere"):
        make(
            "co",
            {"models": {"co": {"provider": "cohere", "model": "command-r"}}},
            environ={"COHERE_API_KEY": "x"},
        )


def test_local_provider_needs_an_address():
    with pytest.raises(ModelNotFound, match="base_url"):
        make("local", {"models": {"local": {"provider": "local", "model": "qwen4"}}}, environ={})


def test_ollama_uses_its_native_client_and_can_default_its_host():
    model = make(
        "qwen",
        {"models": {"qwen": {"provider": "ollama", "model": "qwen4"}}},
        environ={},
    )
    assert isinstance(model, OllamaModel)
    assert model.base_url == "http://localhost:11434"


def test_cli_binding_has_no_key_and_defaults_the_command():
    model = make(
        "builder",
        {"models": {"builder": {"provider": "cli", "model": "claude-code"}}},
        environ={},
    )
    assert isinstance(model, CliModel)
    assert model.command == ["claude", "-p"]
    assert model.supports_tools is False


def test_cli_command_can_be_overridden():
    model = make(
        "builder",
        {"models": {"builder": {"provider": "cli", "model": "custom",
                                "command": ["my-agent", "--stdin"]}}},
        environ={},
    )
    assert model.command == ["my-agent", "--stdin"]


def test_a_literal_model_id_works_when_no_bindings_exist():
    model = make("gpt-4o-mini", {}, environ={"OPENAI_API_KEY": "sk-test"})
    assert isinstance(model, OpenAICompatModel)
    assert model.name == "gpt-4o-mini"


def test_configure_sets_the_process_default():
    from circuitflow import models

    models.configure({"models": {"x": {"base_url": "127.0.0.1:11434", "model": "qwen4"}}})
    try:
        assert models.get("x").name == "qwen4"
    finally:
        models.configure({})


# ── cloud credentials: explicit key= and the conventional fallback ─────────
# (docs/models.md asserts both forms; these lock them in lockstep.)

def test_cloud_explicit_key_names_the_env_var():
    model = make(
        "cloud",
        {"models": {"cloud": {"provider": "openrouter",
                              "model": "deepseek/deepseek-chat",
                              "key": "OPENROUTER_API_KEY"}}},
        environ={"OPENROUTER_API_KEY": "sk-explicit"},
    )
    assert isinstance(model, OpenAICompatModel)
    assert model.api_key == "sk-explicit"


def test_cloud_explicit_key_missing_from_env_names_the_variable():
    with pytest.raises(AuthError, match="MY_LLM_KEY"):
        make(
            "cloud",
            {"models": {"cloud": {"provider": "openai", "model": "gpt-4o-mini",
                                  "key": "MY_LLM_KEY"}}},
            environ={},
        )


def test_cloud_omitted_key_falls_back_to_convention():
    model = make(
        "cloud",
        {"models": {"cloud": {"provider": "openai", "model": "gpt-4o-mini"}}},
        environ={"OPENAI_API_KEY": "sk-conventional"},
    )
    assert model.api_key == "sk-conventional"


def test_cloud_no_key_anywhere_fails_naming_the_conventional_var():
    with pytest.raises(AuthError, match="OPENAI_API_KEY"):
        make(
            "cloud",
            {"models": {"cloud": {"provider": "openai", "model": "gpt-4o-mini"}}},
            environ={},
        )


# ── budget + fallback policy (locked with docs/models.md Costs) ────────────

def test_fallback_binding_answers_on_rate_limit():
    from circuitflow.models.base import RateLimit, Reply

    def flaky(messages):
        raise RateLimit("slow down", retry_after=1)

    config = {"models": {
        "main": {"provider": "fake", "reply": flaky, "fallback": "backup"},
        "backup": {"provider": "fake", "replies": ["from backup"]},
    }}
    model = make("main", config, environ={})
    assert model.complete([{"role": "user", "content": "hi"}]).text == "from backup"


def test_auth_error_does_not_fall_through():
    from circuitflow.models.base import AuthError

    def bad_auth(messages):
        raise AuthError("no key")

    config = {"models": {
        "main": {"provider": "fake", "reply": bad_auth, "fallback": "backup"},
        "backup": {"provider": "fake", "replies": ["from backup"]},
    }}
    model = make("main", config, environ={})
    with pytest.raises(AuthError):
        model.complete([{"role": "user", "content": "hi"}])


def test_budget_tokens_cap_instance_spend():
    from circuitflow.models.base import Reply, Usage

    spent = {"n": 0}

    def pricey(messages):
        spent["n"] += 1
        return Reply(text="ok", usage=Usage(total_tokens=60))

    config = {"models": {"main": {"provider": "fake", "reply": pricey,
                                  "budget_tokens": 100}}}
    model = make("main", config, environ={})
    model.complete([{"role": "user", "content": "a"}])   # 60 spent
    model.complete([{"role": "user", "content": "b"}])   # 120 spent
    with pytest.raises(Exception, match="budget exhausted"):
        model.complete([{"role": "user", "content": "c"}])
    assert spent["n"] == 2  # the third call never reached the model


# ── native Anthropic / Google wires ─────────────────────────────────────────

def test_anthropic_binding_and_missing_key():
    from circuitflow.models import AnthropicModel

    model = make("a", {"models": {"a": {"provider": "anthropic",
                                        "model": "claude-sonnet-4-5"}}},
                 environ={"ANTHROPIC_API_KEY": "sk-a"})
    assert isinstance(model, AnthropicModel)
    assert model.api_key == "sk-a"
    with pytest.raises(AuthError, match="ANTHROPIC_API_KEY"):
        make("a", {"models": {"a": {"provider": "anthropic", "model": "x"}}},
             environ={})


def test_anthropic_wire_shapes_and_parses(monkeypatch):
    import circuitflow.models.anthropic as anthropic_mod

    seen = {}

    def fake_request(url, payload=None, headers=None, timeout=0, model=""):
        seen["url"], seen["payload"], seen["headers"] = url, payload, headers
        return {
            "content": [
                {"type": "text", "text": "hello "},
                {"type": "tool_use", "id": "t1", "name": "lookup",
                 "input": {"orderId": "42"}},
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }

    monkeypatch.setattr(anthropic_mod, "request_json", fake_request)
    model = anthropic_mod.AnthropicModel("claude-x", api_key="sk-a")
    reply = model.complete(
        [{"role": "system", "content": "be brief"},
         {"role": "user", "content": "hi"},
         {"role": "assistant", "content": "", "tool_calls": [
             {"id": "t0", "function": {"name": "lookup",
                                      "arguments": "{\"orderId\": \"1\"}"}}]},
         {"role": "tool", "tool_call_id": "t0", "content": "found"}],
        tools=[{"type": "function", "function": {
            "name": "lookup", "description": "d",
            "parameters": {"type": "object", "properties": {"orderId": {"type": "string"}}}}}],
    )
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "sk-a"
    assert seen["payload"]["system"] == "be brief"
    assert seen["payload"]["tools"][0]["input_schema"]["properties"] == {"orderId": {"type": "string"}}
    kinds = [b.get("type") for m in seen["payload"]["messages"] for b in
             (m["content"] if isinstance(m["content"], list) else [])]
    assert "tool_use" in kinds and "tool_result" in kinds
    assert reply.text == "hello "
    assert reply.tool_calls[0].name == "lookup"
    assert reply.tool_calls[0].arguments == {"orderId": "42"}
    assert reply.usage.total_tokens == 15


def test_google_binding_and_missing_key():
    from circuitflow.models import GoogleModel

    model = make("g", {"models": {"g": {"provider": "gemini",
                                        "model": "gemini-2.5-flash"}}},
                 environ={"GEMINI_API_KEY": "sk-g"})
    assert isinstance(model, GoogleModel)
    with pytest.raises(AuthError, match="GEMINI_API_KEY"):
        make("g", {"models": {"g": {"provider": "google", "model": "x"}}},
             environ={})


def test_google_wire_shapes_and_parses(monkeypatch):
    import circuitflow.models.google as google_mod

    seen = {}

    def fake_request(url, payload=None, headers=None, timeout=0, model=""):
        seen["url"], seen["payload"], seen["headers"] = url, payload, headers
        return {
            "candidates": [{"content": {"parts": [
                {"text": "hi "},
                {"functionCall": {"name": "lookup", "args": {"orderId": "9"}}},
            ]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 4,
                              "totalTokenCount": 7},
        }

    monkeypatch.setattr(google_mod, "request_json", fake_request)
    model = google_mod.GoogleModel("gemini-x", api_key="sk-g")
    reply = model.complete(
        [{"role": "system", "content": "be brief"},
         {"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {
            "name": "lookup", "description": "d",
            "parameters": {"type": "object", "properties": {}}}}],
    )
    assert seen["url"].endswith("/v1beta/models/gemini-x:generateContent")
    assert seen["headers"]["x-goog-api-key"] == "sk-g"
    assert seen["payload"]["systemInstruction"]["parts"][0]["text"] == "be brief"
    assert seen["payload"]["tools"][0]["functionDeclarations"][0]["name"] == "lookup"
    assert reply.text == "hi "
    assert reply.tool_calls[0].arguments == {"orderId": "9"}
    assert reply.usage.total_tokens == 7


def test_apple_intelligence_binding_explains_on_device_only():
    from circuitflow.models.base import CircuitFlowError

    with pytest.raises(CircuitFlowError, match="on-device"):
        make("apple",
             {"models": {"apple": {"provider": "apple-intelligence",
                                   "model": "apple-intelligence"}}},
             environ={})


def test_anthropic_streaming_assembles_reply(monkeypatch):
    import circuitflow.models.anthropic as anthropic_mod

    def fake_stream(url, payload=None, headers=None, timeout=0, model=""):
        assert payload["stream"] is True
        yield {"type": "message_start", "message": {"usage": {"input_tokens": 5}}}
        yield {"type": "content_block_start", "index": 0,
               "content_block": {"type": "text", "text": ""}}
        yield {"type": "content_block_delta", "index": 0,
               "delta": {"type": "text_delta", "text": "Hel"}}
        yield {"type": "content_block_delta", "index": 0,
               "delta": {"type": "text_delta", "text": "lo"}}
        yield {"type": "content_block_start", "index": 1,
               "content_block": {"type": "tool_use", "id": "t1",
                                 "name": "lookup", "input": {}}}
        yield {"type": "content_block_delta", "index": 1,
               "delta": {"type": "input_json_delta", "partial_json": '{"x": 2}'}}
        yield {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
               "usage": {"output_tokens": 9}}
        yield {"type": "message_stop"}

    monkeypatch.setattr(anthropic_mod, "stream_sse_json", fake_stream)
    events = list(anthropic_mod.AnthropicModel("c").stream_complete(
        [{"role": "user", "content": "hi"}]))
    deltas = [e["delta"] for e in events if e["type"] == "text"]
    assert deltas == ["Hel", "lo"]
    reply = events[-1]["reply"]
    assert reply.text == "Hello"
    assert reply.tool_calls[0].arguments == {"x": 2}
    assert reply.usage.total_tokens == 14


def test_google_streaming_assembles_reply(monkeypatch):
    import circuitflow.models.google as google_mod

    def fake_stream(url, payload=None, headers=None, timeout=0, model=""):
        assert "streamGenerateContent" in url and "alt=sse" in url
        yield {"candidates": [{"content": {"parts": [{"text": "Hel"}]}}]}
        yield {"candidates": [{"content": {"parts": [
            {"text": "lo"},
            {"functionCall": {"name": "lookup", "args": {"x": 3}}}]},
            "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 5,
                              "totalTokenCount": 9}}

    monkeypatch.setattr(google_mod, "stream_sse_json", fake_stream)
    events = list(google_mod.GoogleModel("g").stream_complete(
        [{"role": "user", "content": "hi"}]))
    reply = events[-1]["reply"]
    assert reply.text == "Hello"
    assert reply.tool_calls[0].arguments == {"x": 3}
    assert reply.usage.total_tokens == 9


def test_openai_streaming_assembles_reply(monkeypatch):
    import circuitflow.models.openai_compat as compat

    def fake_stream(url, payload=None, headers=None, timeout=0, model=""):
        assert payload["stream"] is True
        yield {"choices": [{"delta": {"content": "Hel"}}]}
        yield {"choices": [{"delta": {"content": "lo", "tool_calls": [
            {"index": 0, "id": "c1", "function": {"name": "lookup",
                                                  "arguments": '{"x":'}}]}}]}
        yield {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": " 1}"}}]},
            "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}}

    monkeypatch.setattr(compat, "stream_sse_json", fake_stream)
    events = list(compat.OpenAICompatModel("m").stream_complete(
        [{"role": "user", "content": "hi"}]))
    reply = events[-1]["reply"]
    assert reply.text == "Hello"
    assert reply.tool_calls[0].arguments == {"x": 1}
    assert reply.usage.total_tokens == 7


def test_agent_on_token_streams_fake_reply():
    from circuitflow import agent, models

    deltas = []

    @agent(model="fast", on_token=deltas.append)
    def classify(ticket: str) -> str:
        """Classify."""

    models.configure({"models": {"fast": {"provider": "fake",
                                          "replies": ["urgent"]}}})
    try:
        assert classify("down") == "urgent"
    finally:
        models.configure({})
    assert deltas == ["urgent"]
