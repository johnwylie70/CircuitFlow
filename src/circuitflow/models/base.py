"""What every model looks like from the runtime's side.

A model is a caller: hand it messages and tool schemas, get a reply. It holds
no conversation — the harness owns the transcript, the budget and the
compaction. The one exception is a CLI model, which may keep a session; it
exposes `session()` when it does.

Provider differences stop here. The agent loop, the harness and the factory
never branch on which model is behind the interface.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, Sequence, runtime_checkable


class CircuitFlowError(Exception):
    """Base of everything this library raises."""


class AuthError(CircuitFlowError):
    """No usable credential. The message names the variable to set."""


class RateLimit(CircuitFlowError):
    """The provider asked us to slow down; `retry_after` may be set."""

    def __init__(self, message: str, retry_after: Optional[float] = None):
        super().__init__(message)
        self.retry_after = retry_after


class ContextOverflow(CircuitFlowError):
    """The conversation no longer fits the model. The harness compacts."""


class ProviderDown(CircuitFlowError):
    """The endpoint is unreachable, refused the connection, or broke its own protocol."""


class ModelNotFound(CircuitFlowError):
    """A binding named in the file is not defined anywhere the runtime can see."""


class UnsupportedProvider(CircuitFlowError):
    """The binding asks for a provider this build cannot speak yet."""


class ModelReplyError(CircuitFlowError):
    """The model answered in a shape the step could not use (e.g. bad JSON)."""


class StepLimit(CircuitFlowError):
    """A step used its whole tool budget without finishing."""


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class ToolCall:
    """One tool invocation requested by the model."""

    id: str
    name: str
    arguments: Dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = ""


@dataclass
class Reply:
    """What a model returns for one turn."""

    text: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    finish_reason: str = ""
    raw: Any = None

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)


@runtime_checkable
class Model(Protocol):
    """The interface the agent loop depends on."""

    name: str
    #: the context window in tokens, when it is known; None when the provider
    #: will not say (the harness then assumes, and labels it as assumed).
    window: Optional[int]
    #: whether this model can be handed tool schemas at all
    supports_tools: bool

    def complete(
        self,
        messages: Sequence[Dict[str, Any]],
        tools: Optional[Sequence[Dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> Reply:
        ...


def message(role: str, content: Any = "", **extra: Any) -> Dict[str, Any]:
    """One message in the internal format (OpenAI-shaped, the lingua franca)."""
    msg: Dict[str, Any] = {"role": role, "content": content}
    for key, value in extra.items():
        if value is not None:
            msg[key] = value
    return msg
