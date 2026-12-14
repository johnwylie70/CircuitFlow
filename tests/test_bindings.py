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
    with pytest.raises(UnsupportedProvider, match="anthropic"):
        make(
            "claude",
            {"models": {"claude": {"provider": "anthropic", "model": "claude-sonnet"}}},
            environ={"ANTHROPIC_API_KEY": "x"},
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
