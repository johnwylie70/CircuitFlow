"""Model clients: cloud, local and CLI behind one interface.

    from cogerra import models
    models.configure({"models": {"default": {"provider": "openai", "model": "gpt-4o-mini"}}})
    reply = models.get("default").complete([{"role": "user", "content": "hi"}])

Inside a flow file you rarely touch this: `@agent(model="fast")` resolves the
same registry against that file's own CONFIG.
"""

from __future__ import annotations

from .base import (
    AuthError,
    CogerraError,
    CircuitFlowError,
    ContextOverflow,
    Model,
    ModelNotFound,
    ModelReplyError,
    ProviderDown,
    RateLimit,
    Reply,
    ToolCall,
    UnsupportedProvider,
    Usage,
)
from .anthropic import AnthropicModel
from .cli import CliModel
from .fake import FakeModel
from .google import GoogleModel
from .discovery import clear_cache, find_executable, user_bin_dirs
from .ollama import OllamaModel
from .openai_compat import BASE_URLS, OpenAICompatModel
from .probe import probe
from .registry import CONVENTIONAL_KEYS, configure, get, make

__all__ = [
    "AnthropicModel",
    "AuthError",
    "BASE_URLS",
    "CONVENTIONAL_KEYS",
    "CogerraError",
    "CliModel",
    "GoogleModel",
    "FakeModel",
    "ContextOverflow",
    "Model",
    "ModelNotFound",
    "ModelReplyError",
    "OllamaModel",
    "OpenAICompatModel",
    "ProviderDown",
    "RateLimit",
    "Reply",
    "ToolCall",
    "UnsupportedProvider",
    "Usage",
    "clear_cache",
    "configure",
    "find_executable",
    "get",
    "make",
    "probe",
    "user_bin_dirs",
]
