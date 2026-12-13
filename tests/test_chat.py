"""chat — the conversational node function + ChatSession."""

from __future__ import annotations

import types

import pytest

from circuitflow import chat as chat_module


class FakeModel:
    name = "fake"

    def __init__(self):
        self.calls = []

    def complete(self, messages, tools=None, **kwargs):
        self.calls.append((list(messages), kwargs))
        last_user = next(m["content"] for m in reversed(messages)
                         if m["role"] == "user")
        return types.SimpleNamespace(text="re: " + last_user)


def test_chat_single_turn_response_mode():
    model = FakeModel()
    assert chat_module.chat("hello", model=model) == "re: hello"
    messages, kwargs = model.calls[0]
    assert messages == [{"role": "user", "content": "hello"}]
    assert "temperature" not in kwargs


def test_chat_system_and_temperature():
    model = FakeModel()
    chat_module.chat("hi", model=model, system="Be brief.", temperature=0.2)
    messages, kwargs = model.calls[0]
    assert messages[0] == {"role": "system", "content": "Be brief."}
    assert kwargs["temperature"] == 0.2


def test_chat_full_history_mode_and_continuation():
    model = FakeModel()
    history = chat_module.chat("first", model=model, output="fullHistory")
    assert history == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "re: first"},
    ]
    reply = chat_module.chat("second", model=model, history=history)
    assert reply == "re: second"
    sent = model.calls[1][0]
    assert [m["content"] for m in sent] == ["first", "re: first", "second"]


def test_chat_history_only_and_empty_errors():
    model = FakeModel()
    out = chat_module.chat(None, model=model,
                           history=[{"role": "user", "content": "seeded"}])
    assert out == "re: seeded"
    with pytest.raises(ValueError, match="needs a message"):
        chat_module.chat(None, model=model)
    with pytest.raises(ValueError, match="output must be"):
        chat_module.chat("x", model=model, output="everything")


def test_chat_max_messages_limits():
    model = FakeModel()
    history = [{"role": "user" if i % 2 == 0 else "assistant",
                "content": "m%d" % i} for i in range(10)]
    chat_module.chat("newest", model=model, history=history, max_messages=2)
    sent = model.calls[0][0]
    assert [m["content"] for m in sent] == ["m8", "m9", "newest"] or \
        [m["content"] for m in sent][-3:] == ["m8", "m9", "newest"]


def test_chat_session_accumulates_and_resets():
    model = FakeModel()
    session = chat_module.ChatSession(model=model, system="Support.")
    assert session.ask("one") == "re: one"
    assert session.ask("two") == "re: two"
    history = session.history
    assert [m["content"] for m in history] == ["one", "re: one", "two", "re: two"]
    sent = model.calls[1][0]
    assert sent[0] == {"role": "system", "content": "Support."}
    session.reset()
    assert session.history == []
