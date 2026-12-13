"""How a harness session ends: named operations, called — never guessed.

A station finishes by CALLING one of its operations, the way a function returns
by returning. Reply text is not a result: "I'm done" is a sentence, and the
runtime cannot route it. So each exit is a tool with a schema, and the session
stops when one is called.

CLI providers cannot call our tools; there the session asks for the same
information as a final structured answer and validates it instead. One
vocabulary, two enforcement paths.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class ExitDefinition:
    name: str
    description: str
    properties: Dict[str, Dict[str, Any]]
    required: Tuple[str, ...] = ()

    @property
    def when(self) -> str:
        return self.description

    def schema(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": dict(self.properties),
                    "required": list(self.required),
                },
            },
        }


COMPLETE = ExitDefinition(
    name="complete",
    description="Finish the work and report what you did. The only exit that means the job is done.",
    properties={
        "summary": {"type": "string", "description": "What you changed and what proves it."},
    },
    required=("summary",),
)

SEND_BACK = ExitDefinition(
    name="send_back",
    description="Hand the work back for more work, naming what is wrong and what would satisfy it.",
    properties={
        "findings": {
            "type": "string",
            "description": "What is wrong, where it is, what the expected state is, and how to verify the fix.",
        },
        "to": {"type": "string", "description": "The station that should fix it, when it is not the one before."},
    },
    required=("findings",),
)

GIVE_UP = ExitDefinition(
    name="give_up",
    description="Stop because a blocker makes progress impossible. Say what blocked you.",
    properties={"reason": {"type": "string", "description": "The blocker, concretely."}},
    required=("reason",),
)

FILE_TICKET = ExitDefinition(
    name="file_ticket",
    description="Add a new card to the board for work discovered along the way.",
    properties={
        "title": {"type": "string", "description": "One line, imperative."},
        "body": {"type": "string", "description": "What needs doing and why."},
    },
    required=("title",),
)

ATTACH = ExitDefinition(
    name="attach",
    description="Put evidence on the card: a file, a capture, a log.",
    properties={
        "path": {"type": "string", "description": "Where the evidence lives, inside the project."},
        "note": {"type": "string", "description": "What it shows."},
    },
    required=("path",),
)

NOTIFY = ExitDefinition(
    name="notify",
    description="Record a note on the card without ending the session.",
    properties={"message": {"type": "string", "description": "The note."}},
    required=("message",),
)

ERROR = ExitDefinition(
    name="error",
    description="The session could not act (a tool failed, the provider refused, the state is broken). Say what happened; the ticket files to Triage with your message verbatim.",
    properties={"message": {"type": "string", "description": "What went wrong, concretely."}},
    required=("message",),
)

ALL: Dict[str, ExitDefinition] = {
    definition.name: definition
    for definition in (COMPLETE, SEND_BACK, GIVE_UP, FILE_TICKET, ATTACH, NOTIFY, ERROR)
}

DEFAULT_NAMES = ("complete", "send_back", "give_up")


def resolve_definitions(names: Optional[Iterable[str]] = None) -> List[ExitDefinition]:
    """The operations this session may end with (defaults: the three core ones)."""
    chosen = list(DEFAULT_NAMES if names is None else names)
    unknown = [name for name in chosen if name not in ALL]
    if unknown:
        raise ValueError(
            "unknown exit operation %r (available: %s)"
            % (unknown[0], ", ".join(sorted(ALL)))
        )
    return [ALL[name] for name in chosen]


def schemas(definitions: Sequence[ExitDefinition]) -> List[Dict[str, Any]]:
    return [definition.schema() for definition in definitions]


def contract(definitions: Sequence[ExitDefinition]) -> str:
    """The paragraph in the brief that says how this session must finish."""
    lines = [
        "## Finishing",
        "End the session by calling one of these operations. Reply text alone is not a result.",
    ]
    for definition in definitions:
        arguments = ", ".join(definition.required) or "no arguments"
        lines.append("- `%s(%s)` — %s" % (definition.name, arguments, definition.description))
    return "\n".join(lines)


def validate(
    definition: ExitDefinition, arguments: Dict[str, Any]
) -> Tuple[bool, str]:
    """Required fields present and non-empty; the rest is the caller's business."""
    missing = [
        name
        for name in definition.required
        if not str(arguments.get(name, "") or "").strip()
    ]
    if missing:
        return False, "%s needs %s" % (definition.name, ", ".join(missing))
    return True, ""


@dataclass
class Exit:
    """A finished session's ending."""

    name: str
    payload: Dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.name == "complete"

    @property
    def text(self) -> str:
        for key in ("summary", "findings", "reason", "message", "title"):
            if self.payload.get(key):
                return str(self.payload[key])
        return ""
