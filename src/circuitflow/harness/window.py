"""How much a model can hold, and what to assume when it will not say.

A server that reports its window is believed; otherwise the provider's
assumption is used and LABELLED as an assumption, so a compaction decision
can be explained later instead of looking arbitrary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

#: Provider defaults when the model cannot be asked. Cloud sizes are the
#: vendors' documented windows; a local server is assumed modest until it says
#: otherwise (Ollama's /api/ps is the honest answer and the adapter asks).
ASSUMED_CLOUD = {"anthropic": 200_000, "openai": 128_000, "google": 1_000_000}
ASSUMED_LOCAL = 32_768
ASSUMED_APPLE = 4_096
ASSUMED_DEFAULT = 128_000

_SMALL_WINDOW_PROVIDERS = {"apple", "on-device", "apple-intelligence"}
_LOCAL_PROVIDERS = {"local", "ollama", "lmstudio", "vllm", "llamacpp"}


@dataclass(frozen=True)
class Window:
    """A context window and where the number came from."""

    tokens: int
    source: str  # "server" | "assumed"

    @property
    def assumed(self) -> bool:
        return self.source == "assumed"


def assumed_window(provider: str) -> int:
    provider = (provider or "").lower()
    if provider in _SMALL_WINDOW_PROVIDERS:
        return ASSUMED_APPLE
    if provider in _LOCAL_PROVIDERS:
        return ASSUMED_LOCAL
    return ASSUMED_CLOUD.get(provider, ASSUMED_DEFAULT)


def resolve_window(model: Any) -> Window:
    """The model's own number when it has one, else the provider's assumption."""
    value = getattr(model, "window", None)
    if isinstance(value, int) and value >= 512:
        return Window(value, "server")
    provider = getattr(model, "provider", "") or ""
    return Window(assumed_window(provider), "assumed")


def history_budget(window_tokens: int, share: float = 0.55) -> int:
    """How much of the window the replayed conversation may take.

    The rest is room for the system brief, the tool schemas and the turn being
    added — the fixed overhead a compaction trigger must not spend.
    """
    return max(1, int(window_tokens * share))
