"""Human approval pauses — the park mechanism (DESIGN §75 slice 2).

A `ui.*` call inside a run launched with parking enabled does not prompt
and does not auto-decide: it raises `Parked`, carrying the question
(kind, prompt, options). The runner closes the run record as
``parked`` with the question and the answers already given stored
alongside, and the process may exit. Resuming re-runs the flow from the
top with the stored answers replayed in order — the `ui.*` calls consume
them positionally, and the first call beyond the supplied answers parks
again at the next question:

    try:
        run(module, "triage", (input,), run_store=store, park_at_ui=True)
    except Parked as park:
        pending = park.question          # {"kind": "confirm", "prompt": ...}
        # ... a person answers, later (maybe another process):
    run(module, "triage", (input,), run_store=store, run_id=run_id,
        park_answers=[True])             # replays, then continues

Replay honesty: steps before the park re-run on resume, so they should
be reads or idempotent. That is the price of plain-Python flows — there
is no serialised stack to resume from, and pretending otherwise would be
worse. The factory's `gate="human"` is the same idea at plant scale
(ticket parked at Review); this is the per-run equivalent.

Zero syntax tax: the flow file still just calls `ui.confirm()`. Parking
is a property of how the run is launched (`park_at_ui=`) or of the CLI
(`circuitflow run --park`, `circuitflow resume <id> --answer …`).
Without parking enabled, `ui.*` keeps its terminal/headless behaviour.
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple


class Parked(Exception):
    """A `ui.*` call parked the run. `question` says what was asked."""

    def __init__(self, question: Dict[str, Any], answers: Sequence[Any] = ()) -> None:
        super().__init__("run parked: %s" % question.get("kind", "ui"))
        self.question = dict(question)
        self.answers = list(answers)


class _ParkState:
    def __init__(self, answers: Sequence[Any] = ()) -> None:
        self.answers: List[Any] = list(answers)
        self.consumed = 0
        self.ordinal = 0


_state: contextvars.ContextVar[Optional[_ParkState]] = contextvars.ContextVar(
    "circuitflow_park_state", default=None)


@contextmanager
def park_context(answers: Sequence[Any] = ()) -> Iterator[_ParkState]:
    """Activate parking/replay for this context (the runner does this)."""
    state = _ParkState(answers)
    token = _state.set(state)
    try:
        yield state
    finally:
        _state.reset(token)


def current_state() -> Optional[_ParkState]:
    return _state.get()


def consume(kind: str, detail: Dict[str, Any]) -> Tuple[bool, Any]:
    """One `ui.*` pause point. Returns (True, answer) when replaying an
    answer; raises Parked when parking is active and answers are spent;
    (False, None) when no park context is active (legacy behaviour)."""
    state = _state.get()
    if state is None:
        return False, None
    state.ordinal += 1
    if state.consumed < len(state.answers):
        answer = state.answers[state.consumed]
        state.consumed += 1
        return True, answer
    question = {"kind": kind, "call": state.ordinal}
    question.update(detail)
    raise Parked(question, answers=state.answers[:state.consumed])


__all__ = ["Parked", "park_context", "consume", "current_state"]
