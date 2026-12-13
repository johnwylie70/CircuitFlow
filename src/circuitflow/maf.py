"""The Microsoft Agent Framework bridge: CircuitFlow stations as MAF
executors, and a MAF workflow as a factory lane body. The LangGraph/ADK
bridges' sibling — same seam, MAF's idiom.

How the pieces compare:

- **MAF workflows** are message-passing graphs: *executors* (classes with
  `@handler` methods, or `@executor` functions) receive a typed message
  and `ctx.send_message(...)` it onward or `ctx.yield_output(...)` it as a
  terminal output; a `WorkflowBuilder` wires edges, including switch-case
  edge groups whose conditions route on the message.
- **CircuitFlow** runs *inside* the handler: a station is a
  `work -> result` callable; the handler merges the result into the
  envelope, counts loop-back attempts, and decides send-vs-yield by the
  shared exit semantics (within-bound `send_back` forwards — the switch
  edge routes it back; exhaustion/`give_up`/`error` yield, ending the
  branch with the exit the plant triages on).

```python
from agent_framework import Case, Default, Executor, WorkflowBuilder, WorkflowContext, handler

from circuitflow.maf import LaneMessage, run_lane_workflow, station_message, station_should_send


class ValidateExecutor(Executor):
    @handler
    async def validate(self, msg: LaneMessage, ctx: WorkflowContext[LaneMessage, LaneMessage]) -> None:
        result = stations.validate(msg.work)   # your customization point
        out = station_message(msg, result, "validate", loopback=("build", 3))
        if station_should_send(out, loopback=("build", 3)):
            await ctx.send_message(out)
        else:
            await ctx.yield_output(out)
```

The short form is `build_lane_workflow([...], loopbacks={...})` — the
same graph assembled for you from `StationExecutor`s. Either way the
workflow drops into a factory lane unchanged
(`run_lane_workflow(workflow, ticket)` in an `@factory` body): inside a
lane the executors call through the plant's station proxy, so worktrees,
the connection cycle and station memory behave as in the shortform
pipeline.

State convention: one typed message rides the whole graph —
`LaneMessage(work=<envelope>, exit=<last verdict>, findings=...,
attempts={...})` — the bridge's counterpart to the other dialects'
state dicts.

`agent-framework` is an optional extra (`pip install
circuitflow[maf]`): importing this module never requires it (not even
pydantic); building or running a workflow does.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterable, Optional, Tuple, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("maf")

_LANE_MESSAGE: Any = None
_STATION_EXECUTOR: Any = None


def _framework() -> Any:
    try:
        import agent_framework  # noqa: F401

        return agent_framework
    except Exception as exc:
        raise CircuitFlowError(
            "agent-framework is not installed: pip install 'circuitflow[maf]' "
            "(or pip install agent-framework)") from exc


def _lane_message_cls() -> Any:
    global _LANE_MESSAGE
    if _LANE_MESSAGE is None:
        _framework()
        from pydantic import BaseModel

        class LaneMessage(BaseModel):
            """The one message type that rides a lane graph: the ticket
            envelope plus the last station's verdict and the loop-back
            attempt counters ("validate->build")."""

            work: dict
            exit: str = ""
            findings: str = ""
            attempts: Dict[str, Any] = {}

        _LANE_MESSAGE = LaneMessage
        # MAF resolves handler type hints against the defining module's
        # globals; register the lazily built class there so
        # `WorkflowContext[LaneMessage, LaneMessage]` annotations resolve.
        globals()["LaneMessage"] = LaneMessage
    return _LANE_MESSAGE


def __getattr__(name: str) -> Any:
    # Lazy so `from circuitflow.maf import LaneMessage` works without the
    # extra installed until the name is actually reached — and raises the
    # named error then.
    if name == "LaneMessage":
        return _lane_message_cls()
    if name == "StationExecutor":
        return _station_executor_cls()
    raise AttributeError(name)


def _parse_loopback(loopback: Optional[Union[str, Tuple[str, int]]],
                    station: str) -> Tuple[Optional[str], Optional[str], int]:
    if loopback is None:
        return None, None, 0
    target = loopback[0] if isinstance(loopback, tuple) else loopback
    retries = int(loopback[1]) if isinstance(loopback, tuple) and len(loopback) > 1 else 3
    return str(target), "%s->%s" % (station, target), retries


def _attempts_of(msg: Any) -> Dict[str, Any]:
    if isinstance(msg, dict):
        return dict(msg.get("attempts") or {})
    return dict(getattr(msg, "attempts", None) or {})


def station_message(msg: Any, result: Any, station: str, *,
                    loopback: Optional[Union[str, Tuple[str, int]]] = None) -> Any:
    """Thread one station result into the lane message.

    The editable-handler companion to `merge_station_result`: merges the
    envelope (artifacts keyed by station, trail appended), counts the
    loop-back attempt on `send_back`, and returns the next `LaneMessage`.
    The send-vs-yield decision is `station_should_send`'s; the routing
    back itself is the switch-case edge's."""
    cls = _lane_message_cls()
    if isinstance(msg, dict):
        work = dict(msg.get("work") or {})
        attempts = dict(msg.get("attempts") or {})
    else:
        work = dict(getattr(msg, "work", None) or {})
        attempts = dict(getattr(msg, "attempts", None) or {})
    if not isinstance(result, dict):
        result = {"exit": "complete", "result": result}
    exit_name = str(result.get("exit", "complete"))
    _target, edge, _retries = _parse_loopback(loopback, station)
    if edge is not None and exit_name == "send_back":
        attempts[edge] = int(attempts.get(edge, 0)) + 1
    from .factory import merge_station_result

    return cls(work=merge_station_result(work, result, station), exit=exit_name,
               findings=str(result.get("findings", "") or ""), attempts=attempts)


def station_should_send(msg: Any, *, loopback: Optional[Union[str, Tuple[str, int]]] = None,
                        terminal: bool = False) -> bool:
    """Send the message onward (True) or yield it as the output (False).

    The shared semantics: the last station always yields; `give_up`/
    `error` yield (the plant triages); `send_back` forwards only within
    its loop-back bound (the switch-case edge then routes it to the
    target); everything else forwards."""
    exit_name = str(msg.get("exit", "") if isinstance(msg, dict) else getattr(msg, "exit", ""))
    if exit_name in ("give_up", "error"):
        return False
    if exit_name == "send_back":
        # Checked before `terminal`: the last station still forwards a
        # within-bound send_back — its loop-back edge is the only way the
        # walk continues. Exhaustion yields (the plant triages).
        target, _edge, retries = _parse_loopback(loopback, "")
        if target is None:
            return False
        for key, count in _attempts_of(msg).items():
            if str(key).endswith("->%s" % target):
                return int(count) <= retries
        return False
    if terminal:
        return False
    return True


def _station_executor_cls() -> Any:
    global _STATION_EXECUTOR
    if _STATION_EXECUTOR is not None:
        return _STATION_EXECUTOR
    af = _framework()
    LaneMessage = _lane_message_cls()
    # Handler hints resolve against this module's globals (see
    # _lane_message_cls); the bare WorkflowContext annotation needs the
    # name registered there too.
    globals().setdefault("WorkflowContext", af.WorkflowContext)

    class StationExecutor(af.Executor):
        """One CircuitFlow station as a MAF executor: run the station,
        merge its result into the lane message, then send or yield by
        `station_should_send`."""

        def __init__(self, step: Any = None, *, id: Optional[str] = None,
                     loopback: Optional[Union[str, Tuple[str, int]]] = None,
                     terminal: bool = False, project: Any = None, model: Any = None,
                     extra_tools: Optional[Iterable[Any]] = None, key: Optional[str] = None) -> None:
            from .langgraph import _step_key

            self._step = step
            self._key = key or (str(id) if id else _step_key(step))
            self._loopback = loopback
            self._terminal = terminal
            self._project = project
            self._model = model
            self._extra_tools = extra_tools
            super().__init__(id=id or self._key)

        @af.handler
        async def handle(self, msg: LaneMessage, ctx: WorkflowContext[LaneMessage, LaneMessage]) -> None:
            from .langgraph import _call_step

            work = dict(msg.work or {})
            result = _call_step(self._step, self._key, work, self._project,
                                self._model, self._extra_tools)
            out = station_message(msg, result, self._key, loopback=self._loopback)
            if station_should_send(out, loopback=self._loopback, terminal=self._terminal):
                await ctx.send_message(out)
            else:
                await ctx.yield_output(out)

    _STATION_EXECUTOR = StationExecutor
    return StationExecutor


def station_executor(step: Any = None, **kwargs: Any) -> Any:
    """Build one `StationExecutor` (the short-form building block)."""
    return _station_executor_cls()(step, **kwargs)


def build_lane_workflow(steps: Iterable[Any], *,
                        loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None,
                        project: Any = None, model: Any = None,
                        extra_tools: Optional[Iterable[Any]] = None) -> Any:
    """Assemble a linear lane of CircuitFlow steps as a MAF workflow.

    `steps` in order; `loopbacks={"validate": "build"}` (or
    `{"validate": ("build", 2)}`) becomes a switch-case edge group —
    within-bound `send_back` routes to the target, everything else takes
    the default edge to the next station. Returns the workflow; invoke
    it via `run_lane_workflow`."""
    af = _framework()
    from .langgraph import _step_key

    step_list = list(steps)
    keys = [_step_key(s) for s in step_list]
    if len(set(keys)) != len(keys):
        raise CircuitFlowError("lane workflow station names must be unique: %s" % (keys,))
    if not keys:
        raise CircuitFlowError("a lane workflow needs at least one step")
    edges_map: Dict[str, Tuple[str, int]] = {}
    for src, spec in (loopbacks or {}).items():
        edges_map[src] = (spec[0], int(spec[1])) if isinstance(spec, tuple) else (spec, 3)
    executors = []
    for idx, (step, key) in enumerate(zip(step_list, keys)):
        executors.append(station_executor(
            step, id=key, loopback=edges_map.get(key),
            terminal=idx == len(keys) - 1,
            project=project, model=model, extra_tools=extra_tools))
    by_key = dict(zip(keys, executors))
    builder = af.WorkflowBuilder(start_executor=executors[0])
    for idx, (key, executor) in enumerate(zip(keys, executors)):
        nxt = executors[idx + 1] if idx + 1 < len(executors) else None
        if key in edges_map:
            target, retries = edges_map[key]
            edge_name = "%s->%s" % (key, target)

            def _is_loopback(m: Any, _edge: str = edge_name, _bound: int = retries) -> bool:
                return (str(getattr(m, "exit", "")) == "send_back"
                        and int(_attempts_of(m).get(_edge, 0)) <= _bound)

            if nxt is not None:
                builder.add_switch_case_edge_group(executor, cases=[
                    af.Case(condition=_is_loopback, target=by_key[target]),
                    af.Default(target=nxt),
                ])
            else:
                # No next station to default to (and switch groups need a
                # default): a conditional edge carries just the loop-back.
                # The terminal executor yields on every other exit, so
                # the condition only ever sees within-bound send_backs.
                builder.add_edge(executor, by_key[target], condition=_is_loopback)
        elif nxt is not None:
            builder.add_edge(executor, nxt)
    return builder.build()


def _message_from_output(output: Any) -> Optional[Dict[str, Any]]:
    if output is None:
        return None
    if isinstance(output, dict):
        work = output.get("work")
        return dict(output) if not isinstance(work, dict) else {
            "work": dict(work), "exit": str(output.get("exit", "") or ""),
            "findings": str(output.get("findings", "") or ""),
            "attempts": dict(output.get("attempts") or {})}
    LaneMessage = _lane_message_cls()
    if isinstance(output, LaneMessage):
        return {"work": dict(output.work or {}), "exit": output.exit or "",
                "findings": output.findings or "", "attempts": dict(output.attempts or {})}
    work = getattr(output, "work", None)
    if isinstance(work, dict):
        return {"work": dict(work),
                "exit": str(getattr(output, "exit", "") or ""),
                "findings": str(getattr(output, "findings", "") or ""),
                "attempts": dict(getattr(output, "attempts", None) or {})}
    return None


def _event_record(event: Any) -> Optional[Dict[str, Any]]:
    event_type = str(getattr(event, "type", "") or "")
    if event_type not in ("executor_invoked", "executor_completed", "output"):
        return None
    exit_name = ""
    data = getattr(event, "data", None)
    candidates = data if isinstance(data, (list, tuple)) else [data]
    for candidate in candidates:
        state = _message_from_output(candidate)
        if state is not None and state.get("exit"):
            exit_name = state["exit"]
    return {"event": "node", "node": str(getattr(event, "executor_id", "") or ""),
            "exit": exit_name, "type": event_type, "at": time.time()}


async def _run_workflow_async(workflow: Any, ticket: Dict[str, Any], *,
                              on_event: Optional[Callable[[Dict[str, Any]], Any]],
                              stream: bool) -> Dict[str, Any]:
    from .graphrunner import _board_trail

    # A MAF Workflow instance serves ONE run at a time ("concurrent runs
    # are not allowed on the same instance") and factory lanes run in
    # parallel threads — so each ticket runs on a fresh clone.
    clone = getattr(workflow, "clone", None)
    if callable(clone):
        try:
            workflow = clone()
        except Exception as exc:  # noqa: BLE001 - fall back to the shared instance
            _log.debug("workflow clone failed, running the shared instance: %s", exc)
    LaneMessage = _lane_message_cls()
    msg = LaneMessage(work=dict(ticket), exit="", findings="", attempts={})
    records = []
    final_state: Optional[Dict[str, Any]] = None

    def note(record: Optional[Dict[str, Any]], raw: Any = None) -> None:
        if record is None or not record.get("node"):
            return
        if record.get("event") == "node" and record.get("exit") == "" and record.get("type") == "executor_invoked":
            pass  # invoked records still show the graph moving; keep them
        records.append(record)
        _board_trail(record, ticket.get("id") if isinstance(ticket, dict) else None)
        if on_event is not None:
            on_event({**record, "raw": raw})

    if stream or on_event is not None:
        response = workflow.run(msg, stream=True)
        async for event in response:
            note(_event_record(event), event)
            data = getattr(event, "data", None)
            candidates = data if isinstance(data, (list, tuple)) else [data]
            for candidate in candidates:
                state = _message_from_output(candidate)
                if state is not None:
                    final_state = state
        getter = getattr(response, "get_outputs", None)
        if callable(getter):
            for output in getter() or []:
                state = _message_from_output(output)
                if state is not None:
                    final_state = state
    else:
        result = await workflow.run(msg)
        for output in (result.get_outputs() if hasattr(result, "get_outputs") else []) or []:
            state = _message_from_output(output)
            if state is not None:
                final_state = state
    if final_state is None:
        return {"work": dict(ticket), "exit": "complete", "findings": "", "attempts": {}}
    work = final_state.get("work") or {}
    # LaneMessage outputs carry per-station trail entries already merged
    # by station_message; append the graph-level records once.
    seen = {(t.get("event"), t.get("node"), t.get("at")) for t in (work.get("trail") or [])
            if isinstance(t, dict)}
    work = dict(work)
    work["trail"] = list(work.get("trail") or []) + [
        {"event": "graph", "node": r["node"], "type": r["type"], "exit": r["exit"], "at": r["at"]}
        for r in records if (r.get("event"), r.get("node"), r.get("at")) not in seen]
    return {**final_state, "work": work}


async def arun_lane_workflow(workflow: Any, ticket: Dict[str, Any], *,
                             on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                             stream: bool = False) -> Dict[str, Any]:
    """Await a MAF workflow over one envelope (the async caller's form)."""
    from .graphrunner import default_from_state

    final = await _run_workflow_async(workflow, ticket, on_event=on_event, stream=stream)
    return default_from_state(final, ticket)


def run_lane_workflow(workflow: Any, ticket: Dict[str, Any], *,
                      on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                      stream: bool = False) -> Dict[str, Any]:
    """Run a MAF workflow over one ticket envelope; return the final
    envelope WITH its exit restored (the plant routes on it). The
    longform-lane one-liner:

        @factory(board="local", gate="human")
        def release(ticket):
            return run_lane_workflow(workflow, ticket)

    With `on_event=` (or `stream=True`) the workflow runs streamed and
    each executor event is reported (and trailed on the board inside a
    lane); the final message is reconstructed from the streamed outputs.
    """
    from .graphrunner import run_graph

    async def invoke(state: Dict[str, Any]) -> Dict[str, Any]:
        work = state.get("work") if isinstance(state, dict) else None
        return await _run_workflow_async(
            workflow, work if isinstance(work, dict) else ticket,
            on_event=on_event, stream=stream)

    return run_graph(workflow, ticket, invoke=invoke)


__all__ = ["station_executor", "StationExecutor", "station_message",
           "station_should_send", "build_lane_workflow", "run_lane_workflow",
           "arun_lane_workflow"]
