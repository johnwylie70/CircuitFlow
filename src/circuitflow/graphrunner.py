"""The generic graph runner: any framework's graph as a factory lane body.

A factory lane runs on a sync thread. Most graph frameworks are async-first
(their graphs expose `ainvoke`/`run_async`/`astream`), so the lane needs one
adapter that:

- finds the graph's entry point (`ainvoke`, `invoke`, `run_async`, `run`,
  `kickoff`, a stream, or a callable you supply as `invoke=`) and calls it;
- crosses the sync/async boundary for you — `asyncio.run` per invocation,
  or a helper thread with the lane's context copied over when the calling
  thread already runs an event loop;
- maps the ticket envelope to the framework's state and back (`to_state=` /
  `from_state=`, or the default LaneState convention: envelope in `work`,
  `exit`/`findings`/`attempts` beside it);
- forwards streaming chunks as events (your `on_event=` callback, and —
  inside a lane — a trail entry on the board ticket per event).

The result is the final envelope with its `exit` restored, the same shape
`run_lane_graph` returns for LangGraph:

```python
from circuitflow import factory, run_graph

@factory(board="local", gate="human", name="release")
def release(ticket):
    return run_graph(my_graph, ticket)          # sync lane, any graph
```

Framework-specific adapters (per-dialect entry points, state shapes and
event vocabularies) sit on top of this; the runner itself imports no
framework — it duck-types whatever graph object it is handed.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import threading
import time
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("graphrunner")

#: The default state convention (the shape the Circuitry factory writer
#: emits and `circuitflow.langgraph.LaneState` declares).
WORK_KEY = "work"
EXIT_KEY = "exit"
FINDINGS_KEY = "findings"
ATTEMPTS_KEY = "attempts"

_ENTRY_POINTS = ("ainvoke", "invoke", "run_async", "arun", "run", "kickoff")
_STREAM_ENTRY_POINTS = ("astream", "stream", "run_stream")


def _is_awaitable(value: Any) -> bool:
    return inspect.isawaitable(value)


def _is_iterator(value: Any) -> bool:
    if isinstance(value, (dict, str, bytes, list, tuple)):
        return False
    return hasattr(value, "__aiter__") or hasattr(value, "__anext__") \
        or hasattr(value, "__next__") and hasattr(value, "__iter__")


def _call_with_state(fn: Callable[..., Any], state: Any) -> Any:
    """Call a graph entry point with the state the way its signature wants:
    one positional input when it takes one, none when it takes none."""
    try:
        params = [p for p in inspect.signature(fn).parameters.values()
                  if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                                inspect.Parameter.POSITIONAL_OR_KEYWORD)]
    except (TypeError, ValueError):
        params = [None]
    return fn(state) if params else fn()


def _find_entry(graph: Any, method: Optional[str], stream: bool) -> Callable[..., Any]:
    if method is not None:
        fn = getattr(graph, method, None)
        if callable(fn):
            return fn
        raise CircuitFlowError(
            "graph %r has no callable %r (tried the explicit method=)" % (graph, method))
    names = _STREAM_ENTRY_POINTS if stream else _ENTRY_POINTS
    for name in names:
        fn = getattr(graph, name, None)
        if callable(fn):
            return fn
    if stream:
        return _find_entry(graph, None, stream=False)
    if callable(graph):
        return graph
    raise CircuitFlowError(
        "graph %r exposes no entry point (%s) and is not callable; "
        "pass invoke= with a callable that takes the state"
        % (graph, ", ".join(_ENTRY_POINTS)))


def _state_get(state: Any, key: str) -> Any:
    if isinstance(state, dict):
        return state.get(key)
    return getattr(state, key, None)


def _state_items(state: Any) -> Dict[str, Any]:
    if isinstance(state, dict):
        return dict(state)
    return {k: v for k, v in vars(state).items() if not k.startswith("_")}


def default_to_state(ticket: Dict[str, Any], *, work_key: str = WORK_KEY,
                     exit_key: str = EXIT_KEY, findings_key: str = FINDINGS_KEY,
                     attempts_key: str = ATTEMPTS_KEY) -> Dict[str, Any]:
    """Envelope -> the default LaneState-shaped state dict."""
    return {work_key: ticket, exit_key: "", findings_key: "", attempts_key: {}}


def default_from_state(state: Any, ticket: Dict[str, Any], *,
                       work_key: str = WORK_KEY, exit_key: str = EXIT_KEY,
                       findings_key: str = FINDINGS_KEY,
                       attempts_key: str = ATTEMPTS_KEY) -> Dict[str, Any]:
    """Final state -> envelope, with the exit restored (the plant routes on
    it — give_up/error/send_back-exhausted must survive the lane boundary).

    Works for dict states (the envelope under `work_key`, or the envelope
    itself) and object states (the envelope under a `work`/`ticket`/
    `envelope` attribute, or the object's fields over the ticket)."""
    if state is None:
        return {**ticket, "exit": ticket.get("exit") or "complete"}
    work = None
    for key in (work_key, "ticket", "envelope"):
        candidate = _state_get(state, key)
        if isinstance(candidate, dict):
            work = dict(candidate)
            break
    if work is None:
        items = _state_items(state)
        work = {**ticket, **{k: v for k, v in items.items()
                             if k not in (exit_key, findings_key, attempts_key)}}
    exit_name = _state_get(state, exit_key)
    if isinstance(exit_name, str) and exit_name:
        work["exit"] = exit_name
    else:
        work.setdefault("exit", "complete")
    findings = _state_get(state, findings_key)
    if findings:
        work["findings"] = findings
    attempts = _state_get(state, attempts_key)
    if isinstance(attempts, dict) and attempts:
        work["attempts"] = dict(attempts)
    return work


def _map_via(fn: Callable[..., Any], *args: Any) -> Any:
    """A mapper takes one arg (state) or two (state, ticket) — call it the
    way it is declared."""
    try:
        params = [p for p in inspect.signature(fn).parameters.values()
                  if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                inspect.Parameter.VAR_POSITIONAL)]
    except (TypeError, ValueError):
        return fn(*args)
    return fn(*args[:len(params)]) if len(params) <= len(args) else fn(*args)


def _event_record(chunk: Any) -> Dict[str, Any]:
    """One streamed chunk -> the small record events are reported as."""
    record: Dict[str, Any] = {"event": "graph", "at": time.time()}
    if isinstance(chunk, dict):
        if len(chunk) == 1:
            node, updates = next(iter(chunk.items()))
            if isinstance(updates, dict):
                record.update({"event": "node", "node": str(node),
                               "exit": updates.get(EXIT_KEY, ""),
                               "keys": sorted(updates.keys())})
                return record
        exit_name = chunk.get(EXIT_KEY)
        record["keys"] = sorted(chunk.keys())
        if isinstance(exit_name, str) and exit_name:
            record["exit"] = exit_name
        if isinstance(chunk.get("type"), str):
            record["type"] = chunk["type"]
        return record
    record["kind"] = type(chunk).__name__
    for attr in ("name", "node", "type"):
        value = getattr(chunk, attr, None)
        if isinstance(value, str) and value:
            record[attr] = value
            break
    return record


def _board_trail(record: Dict[str, Any], ticket_id: Optional[str]) -> None:
    """Inside a lane, mirror the event onto the board ticket's trail so the
    served board shows the graph moving (station-monitor parity). Best
    effort: a board write must never kill the lane."""
    if not ticket_id:
        return
    try:
        from .factory import _current_lane

        lane = _current_lane.get()
        if lane is None:
            return
        board = getattr(lane.get("factory"), "_board", None)
        if board is None:
            return
        entry = {"event": "graph", "node": record.get("node", ""),
                 "type": record.get("type", ""), "exit": record.get("exit", ""),
                 "at": record.get("at", time.time())}
        board.update(ticket_id, trail=entry)
    except Exception as exc:  # noqa: BLE001 - trail is observability, not control flow
        _log.debug("graph event trail write failed: %s", exc)


class GraphRunner:
    """A graph invocation with its mapping and event policy bound once.

    ```python
    runner = GraphRunner(on_event=lambda e: print(e["event"], e.get("node", "")))
    def release(ticket):
        return runner.run(graph, ticket)
    ```
    """

    def __init__(self, *, to_state: Optional[Callable[..., Any]] = None,
                 from_state: Optional[Callable[..., Any]] = None,
                 work_key: str = WORK_KEY, exit_key: str = EXIT_KEY,
                 findings_key: str = FINDINGS_KEY, attempts_key: str = ATTEMPTS_KEY,
                 on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                 invoke: Optional[Callable[..., Any]] = None,
                 method: Optional[str] = None, stream: bool = False) -> None:
        self._to_state = to_state
        self._from_state = from_state
        self._keys = {"work_key": work_key, "exit_key": exit_key,
                      "findings_key": findings_key, "attempts_key": attempts_key}
        self._on_event = on_event
        self._invoke = invoke
        self._method = method
        self._stream = stream

    def _to(self, ticket: Dict[str, Any]) -> Any:
        if self._to_state is not None:
            return _map_via(self._to_state, ticket)
        return default_to_state(ticket, **self._keys)

    def _from(self, state: Any, ticket: Dict[str, Any]) -> Dict[str, Any]:
        if self._from_state is not None:
            out = _map_via(self._from_state, state, ticket)
            if isinstance(out, dict):
                return {**ticket, **out} if "id" not in out and ticket.get("id") else dict(out)
            return default_from_state(out, ticket, **self._keys)
        return default_from_state(state, ticket, **self._keys)

    async def _execute(self, graph: Any, ticket: Dict[str, Any]) -> Dict[str, Any]:
        state = self._to(ticket)
        events: List[Dict[str, Any]] = []

        def emit(chunk: Any) -> Dict[str, Any]:
            record = _event_record(chunk)
            events.append(record)
            _board_trail(record, ticket.get("id") if isinstance(ticket, dict) else None)
            if self._on_event is not None:
                self._on_event({**record, "raw": chunk})
            return record

        if self._invoke is not None:
            result = _call_with_state(self._invoke, state)
        else:
            entry = _find_entry(graph, self._method, self._stream)
            result = _call_with_state(entry, state)
        if _is_awaitable(result):
            result = await result
        final: Any = result
        if _is_iterator(result):
            final = None
            streamed: Optional[Dict[str, Any]] = None
            async for chunk in _iterate(result):
                emit(chunk)
                # A stream yields either full states (values mode) or
                # per-node update wrappers ({"build": {...updates...}}).
                # Unwrap the latter and accumulate: the final state is the
                # successive updates applied in order.
                unwrapped = chunk
                if isinstance(chunk, dict) and len(chunk) == 1:
                    only = next(iter(chunk.values()))
                    if isinstance(only, dict) and (self._keys["work_key"] in only
                                                   or self._keys["exit_key"] in only):
                        unwrapped = only
                if isinstance(unwrapped, dict):
                    streamed = {**(streamed or {}), **unwrapped}
                    final = streamed
                else:
                    final = unwrapped
        elif self._stream:
            emit(result)
        envelope = self._from(final, ticket) if final is not None \
            else {**ticket, "exit": ticket.get("exit") or "complete"}
        if events:
            envelope["trail"] = list(envelope.get("trail") or []) + [
                {"event": "graph", "node": e.get("node", ""), "type": e.get("type", ""),
                 "exit": e.get("exit", ""), "at": e.get("at", time.time())}
                for e in events]
        return envelope

    async def arun(self, graph: Any, ticket: Dict[str, Any]) -> Dict[str, Any]:
        """Run the graph over one envelope, awaiting it in the caller's loop."""
        return await self._execute(graph, ticket)

    def run(self, graph: Any, ticket: Dict[str, Any]) -> Dict[str, Any]:
        """Run the graph over one envelope from a sync thread (a lane)."""
        coro = self._execute(graph, ticket)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        # An event loop already runs on this thread (an async lane body, a
        # notebook, a test): hop to a helper thread with this context —
        # including the factory lane binding — copied over, so `stations.*`
        # resolves inside the graph exactly as it would on a lane thread.
        outcome: Dict[str, Any] = {}
        context = contextvars.copy_context()

        def target() -> None:
            try:
                outcome["value"] = asyncio.run(coro)
            except BaseException as exc:  # noqa: BLE001 - re-raised on the caller thread
                outcome["error"] = exc

        thread = threading.Thread(target=lambda: context.run(target), daemon=True)
        thread.start()
        thread.join()
        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("value") or {**ticket, "exit": "complete"}

    __call__ = run


async def _iterate(result: Any) -> Any:
    if hasattr(result, "__aiter__"):
        async for chunk in result:
            yield chunk
        return
    for chunk in result:
        yield chunk


def run_graph(graph: Any, ticket: Dict[str, Any], *,
              to_state: Optional[Callable[..., Any]] = None,
              from_state: Optional[Callable[..., Any]] = None,
              work_key: str = WORK_KEY, exit_key: str = EXIT_KEY,
              findings_key: str = FINDINGS_KEY, attempts_key: str = ATTEMPTS_KEY,
              on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
              invoke: Optional[Callable[..., Any]] = None,
              method: Optional[str] = None, stream: bool = False) -> Dict[str, Any]:
    """Run any framework graph over one ticket envelope; return the final
    envelope with its exit restored. The lane-body one-liner for graphs
    that are not LangGraph's:

        @factory(board="local", gate="human", name="release")
        def release(ticket):
            return run_graph(workflow, ticket)

    `invoke=` overrides entry-point detection with your own callable
    (state -> final state, sync or async — the escape hatch for runners
    whose signature is not state-in/state-out). `stream=True` prefers the
    graph's streaming entry point and reports each chunk to `on_event=`
    (and to the board trail inside a lane)."""
    runner = GraphRunner(to_state=to_state, from_state=from_state, work_key=work_key,
                         exit_key=exit_key, findings_key=findings_key,
                         attempts_key=attempts_key, on_event=on_event,
                         invoke=invoke, method=method, stream=stream)
    return runner.run(graph, ticket)


async def arun_graph(graph: Any, ticket: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
    """`run_graph` for an async caller: awaits the graph in the current loop."""
    runner = GraphRunner(**kwargs)
    return await runner.arun(graph, ticket)


def async_station_node(step: Any, **kwargs: Any) -> Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]:
    """Adapt one CircuitFlow step into an async node function, for
    async-first frameworks whose nodes are coroutines. The station call
    itself stays the synchronous one (stations drive CLIs/models
    synchronously); the wrapper is async so the framework can await it,
    and the merge is the same `merge_station_result` semantics the sync
    `station_node` applies."""
    from .langgraph import station_node

    node = station_node(step, **kwargs)

    async def async_node(state: Dict[str, Any]) -> Dict[str, Any]:
        return node(state)

    async_node.__name__ = getattr(node, "__name__", "async_station")
    return async_node


__all__ = ["GraphRunner", "run_graph", "arun_graph", "async_station_node",
           "default_to_state", "default_from_state"]
