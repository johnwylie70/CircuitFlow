"""The chat node — a conversational model call with history.

The canvas chat node holds its history on the canvas and answers the
latest input. Standalone, the history is yours to carry:

    reply = chat("why is checkout slow?", model="fast", system="You are support.")
    reply, history = chat("and refunds?", history=history, output="fullHistory")
    # or hold it yourself:
    session = ChatSession(model="fast", system="You are support.")
    answer = session.ask("why is checkout slow?")
    answer = session.ask("and refunds?")          # session.history carries both

`chat(...)` mirrors the canvas config: `system` (systemPrompt),
`temperature`, and `max_messages` (the canvas limitMessages option —
unlimited by default here; pass an int to keep only the last N×2
messages, system prompt excluded from the count). `output="response"`
(the default) returns the reply text; `output="fullHistory"` returns
the updated history list — the canvas's two output modes. History
entries are ``{"role", "content"}`` dicts (the canvas also stamps
timestamps; the lib leaves timekeeping to the caller).

`model` resolves through the model registry like `@agent` (a binding
name, or a model object with `complete()`); `config=` resolves names
against a specific CONFIG.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

from .debuglog import get_logger
from .models.registry import make as _make_model

_log = get_logger("chat")

Message = Union[str, Mapping[str, Any]]


def _resolve(model: Any, config: Optional[Mapping[str, Any]]) -> Any:
    if hasattr(model, "complete"):
        return model
    return _make_model(str(model), config)


def _normalise(history: Optional[Sequence[Mapping[str, Any]]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for entry in history or ():
        out.append({"role": str(entry.get("role") or "user"),
                    "content": str(entry.get("content") or "")})
    return out


def chat(message: Optional[Union[str, Mapping[str, Any]]] = None, *,
         history: Optional[Sequence[Mapping[str, Any]]] = None,
         model: Any = "default", system: str = "",
         temperature: Optional[float] = None,
         max_messages: Optional[int] = None,
         output: str = "response",
         config: Optional[Mapping[str, Any]] = None) -> Any:
    """One conversational turn. See module docstring for the contract."""
    if output not in ("response", "fullHistory"):
        raise ValueError("output must be 'response' or 'fullHistory', got %r" % output)
    convo = _normalise(history)
    if message is not None:
        if isinstance(message, Mapping):
            convo.append({"role": str(message.get("role") or "user"),
                          "content": str(message.get("content") or "")})
        else:
            convo.append({"role": "user", "content": str(message)})
    if not convo:
        raise ValueError("chat() needs a message or a non-empty history")
    if max_messages is not None and len(convo) > max_messages * 2:
        convo = convo[-(max_messages * 2):]
    messages: List[Dict[str, Any]] = (
        [{"role": "system", "content": system}] if system else []) + convo
    provider = _resolve(model, config)
    kwargs: Dict[str, Any] = {}
    if temperature is not None:
        kwargs["temperature"] = temperature
    reply = provider.complete(messages, **kwargs)
    text = str(getattr(reply, "text", "") or "")
    updated = convo + [{"role": "assistant", "content": text}]
    _log.debug("chat: %d messages via %s", len(messages), getattr(provider, "name", model))
    return updated if output == "fullHistory" else text


class ChatSession:
    """A held conversation: history in, reply out, limits applied."""

    def __init__(self, model: Any = "default", *, system: str = "",
                 temperature: Optional[float] = None,
                 max_messages: Optional[int] = None,
                 config: Optional[Mapping[str, Any]] = None) -> None:
        self._model = model
        self._system = system
        self._temperature = temperature
        self._max_messages = max_messages
        self._config = config
        self._history: List[Dict[str, Any]] = []

    @property
    def history(self) -> List[Dict[str, Any]]:
        return [dict(entry) for entry in self._history]

    def ask(self, message: Union[str, Mapping[str, Any]]) -> str:
        updated = chat(
            message, history=self._history, model=self._model,
            system=self._system, temperature=self._temperature,
            max_messages=self._max_messages, output="fullHistory",
            config=self._config)
        self._history = updated
        if self._max_messages is not None and len(self._history) > self._max_messages * 2:
            self._history = self._history[-(self._max_messages * 2):]
        return self._history[-1]["content"] if self._history else ""

    def reset(self) -> None:
        self._history = []


__all__ = ["chat", "ChatSession"]
