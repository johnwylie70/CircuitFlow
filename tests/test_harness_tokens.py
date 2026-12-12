"""Sizing and window rules."""

from __future__ import annotations

from circuitflow.harness import (
    ASSUMED_APPLE,
    ASSUMED_LOCAL,
    Window,
    assumed_window,
    cap_result,
    estimate_text,
    estimate_tokens,
    history_budget,
    messages_tokens,
    resolve_window,
)


def test_estimate_is_a_ceil_and_zero_safe():
    assert estimate_tokens(0) == 0
    assert estimate_tokens(1) == 1
    assert estimate_tokens(33) == 10
    assert estimate_tokens(34) == 11


def test_estimate_grows_with_text():
    assert estimate_text("a" * 330) == 100


def test_cap_keeps_the_head_and_says_what_was_dropped():
    capped = cap_result("x" * 100, maximum=10)
    assert capped.startswith("x" * 10)
    assert "90 more characters not kept" in capped


def test_whole_messages_are_measured_not_just_their_text():
    one = messages_tokens([{"role": "user", "content": "hello"}])
    longer = messages_tokens([{"role": "user", "content": "hello" * 100}])
    assert longer > one


def test_each_provider_has_an_honest_assumption():
    assert assumed_window("openai") == 128_000
    assert assumed_window("anthropic") == 200_000
    assert assumed_window("google") == 1_000_000
    assert assumed_window("ollama") == ASSUMED_LOCAL
    assert assumed_window("apple-intelligence") == ASSUMED_APPLE
    assert assumed_window("something-new") == 128_000


def test_a_models_own_number_wins_and_is_labelled():
    class Model:
        window = 65_536
        provider = "ollama"

    window = resolve_window(Model())
    assert window == Window(65_536, "server")
    assert window.assumed is False


def test_a_model_that_will_not_say_is_labelled_assumed():
    class Model:
        window = None
        provider = "ollama"

    assert resolve_window(Model()).assumed is True


def test_the_history_gets_less_than_the_whole_window():
    assert history_budget(100_000) == 55_000
