"""Guardrail hooks — your validators at the agent/harness seams.

A guard is one callable: it receives the value about to cross a seam
(input material into a step, a step's coerced result out of it, a
harness tool's result back to the model) and answers:

- `None` or `True` — pass
- `False` — block, with the default reason
- a string — block, with that string as the reason
- raise `GuardBlocked("why")` — block, same thing with a type

Blocking raises `GuardBlocked` naming the step, the phase and the
reason. Everything else a guard raises propagates as-is — a buggy
guard is your bug, loudly, not a silent pass. Guards are plain
callables so your existing validators (a pydantic schema, a moderation
client, a regex deny-list) slot in unchanged:

    @agent(model="fast",
           input_guards=[lambda material: "ticket too long" if len(str(material)) > 4000 else None],
           output_guards=[reject_secrets])
    def classify(ticket: dict) -> str: ...
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, List, Optional, Sequence, Union

from .models.base import CircuitFlowError


class GuardBlocked(CircuitFlowError):
    """A guardrail blocked a value at a seam. Carries the reason."""

    def __init__(self, reason: str, *, step: str = "", phase: str = "") -> None:
        super().__init__(
            "guardrail blocked %s at %s: %s"
            % (phase or "value", step or "step", reason))
        self.reason = reason
        self.step = step
        self.phase = phase


Guard = Callable[[Any], Any]


def normalise_guards(guards: Union[Guard, Iterable[Guard], None],
                     param: str) -> tuple:
    """One guard, a sequence of them, or None -> a validated tuple."""
    if guards is None:
        return ()
    if callable(guards):
        return (guards,)
    normalised = tuple(guards)
    for guard in normalised:
        if not callable(guard):
            raise CircuitFlowError(
                "%s guards must be callable — got %r" % (param, guard))
    return normalised


def run_guards(guards: Sequence[Guard], value: Any, *, step: str = "",
               phase: str = "value") -> Any:
    """Run guards in order; the first block raises GuardBlocked.
    Returns the value unchanged when every guard passes."""
    for guard in guards:
        verdict = guard(value)
        if verdict is None or verdict is True:
            continue
        if isinstance(verdict, str):
            raise GuardBlocked(verdict, step=step, phase=phase)
        if verdict is False:
            raise GuardBlocked("rejected by %s guard %s"
                               % (phase, getattr(guard, "__name__", repr(guard))),
                               step=step, phase=phase)
        # Any other truthy/falsy shape: only an explicit False blocks.
        if not verdict:
            raise GuardBlocked("rejected by %s guard %s"
                               % (phase, getattr(guard, "__name__", repr(guard))),
                               step=step, phase=phase)
    return value


__all__ = ["GuardBlocked", "run_guards", "normalise_guards"]
