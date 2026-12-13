"""The CrewAI bridge: CircuitFlow stations as CrewAI Flow methods, and a
CrewAI Flow as a factory lane body. The BeeAI bridge's sibling — same
seam, CrewAI's idiom.

How the pieces compare:

- **CrewAI Flows** are event-driven method graphs on a `Flow[State]`
  subclass: `@start()` runs first, `@listen("label_or_method")` methods
  run when triggered, and `@router(trigger)` methods run on a trigger
  and return a label that dispatches the next `@listen(label)` methods.
  State is a pydantic model on `self.state`; methods mutate it in place.
- **CircuitFlow** runs *inside* the method, exactly as with the other
  bridges: a station is a `work -> result` callable. This module adapts
  between them.

```python
from crewai.flow.flow import Flow, router, start

from circuitflow.crewai import LaneState, apply_station_result, run_lane_workflow


class ReleaseFlow(Flow[LaneState]):
    @start()
    @router("to_build")
    def build(self):                     # your editable method
        result = stations.build(self.state.work)
        return apply_station_result(self.state, result, "build",
                                    next_name="validate")

    @router("to_validate")
    def validate(self):
        result = stations.validate(self.state.work)
        return apply_station_result(self.state, result, "validate",
                                    loopback=("build", 3))
```

Every station is a `@router("to_<station>")` method returning a label:
`to_<next>` on success, `to_<loopback-target>` on a within-bound
`send_back`, `to_end` (no listener — the flow ends) on exhaustion or
`give_up`/`error`, where the plant triages on the restored exit. The
uniform router form is what lets a plain station stop the walk: a
`@listen` method's completion would trigger its successor regardless
of the station's verdict.

The short form is `build_lane_workflow([...], loopbacks={...})` — the
same flow class built for you (a fresh instance runs per ticket, with
CrewAI's console events suppressed). Either way the flow drops into a
factory lane unchanged (`run_lane_workflow(flow, ticket)` in an
`@factory` body): inside a lane the method adapters call through the
plant's station proxy, so worktrees, the connection cycle and station
memory behave as in the shortform pipeline.

State convention (the LaneState shape): the envelope rides in `work`;
`exit`/`findings`/`attempts` sit beside it on `self.state`.

`crewai` is an optional extra (`pip install circuitflow[crewai]`; it
requires Python >=3.10,<3.14): importing this module never requires
it; building or running a flow does.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterable, Optional, Tuple, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("crewai")

#: The label that ends the flow: a router returning it dispatches no
#: listener, so the walk stops with the exit the last station left.
END_LABEL = "to_end"


def _framework() -> Any:
    try:
        from crewai.flow.flow import Flow, listen, router, start
    except Exception as exc:
        raise CircuitFlowError(
            "crewai is not installed: pip install 'circuitflow[crewai]' "
            "(or pip install crewai; note it needs Python >=3.10,<3.14)") from exc
    return Flow, listen, router, start


def _pydantic() -> Any:
    try:
        import pydantic
    except Exception as exc:
        raise CircuitFlowError(
            "pydantic is not installed: pip install 'circuitflow[crewai]' "
            "(it arrives with crewai)") from exc
    return pydantic


def lane_state_cls(work_key: str = "work", exit_key: str = "exit",
                   findings_key: str = "findings",
                   attempts_key: str = "attempts") -> Any:
    """The CrewAI state class for a lane: a pydantic model with the envelope
    in `work` and `exit`/`findings`/`attempts` beside it (the key names are
    parameters, so a flow with its own state shape keeps its names)."""
    pydantic = _pydantic()
    fields = {
        work_key: (dict, pydantic.Field(default_factory=dict)),
        exit_key: (str, ""),
        findings_key: (str, ""),
        attempts_key: (dict, pydantic.Field(default_factory=dict)),
    }
    return pydantic.create_model("LaneState", **fields)


def __getattr__(name: str) -> Any:
    # `LaneState` is a real class for hand-written flows
    # (`class ReleaseFlow(Flow[LaneState])`), built lazily: pydantic rides
    # with the extra, so the class cannot exist at import time.
    if name == "LaneState":
        return lane_state_cls()
    raise AttributeError(name)


def _get(state: Any, key: str, default: Any = None) -> Any:
    if isinstance(state, dict):
        return state.get(key, default)
    return getattr(state, key, default)


def _set(state: Any, key: str, value: Any) -> None:
    if isinstance(state, dict):
        state[key] = value
    else:
        setattr(state, key, value)


def route_for_exit(exit_name: str, *, loopback_target: Optional[str] = None,
                   within_bound: bool = True,
                   next_name: Optional[str] = None) -> str:
    """The CrewAI label one station's exit returns — the loop-back
    semantics every bridge shares: within-bound `send_back` names the
    loop-back target, exhaustion and give_up/error return END_LABEL,
    anything else names the next station (`to_end` when none)."""
    if exit_name in ("give_up", "error"):
        return END_LABEL
    if exit_name == "send_back":
        return "to_%s" % loopback_target if (loopback_target and within_bound) else END_LABEL
    return "to_%s" % next_name if next_name else END_LABEL


def _parse_loopback(loopback: Optional[Union[str, Tuple[str, int]]],
                    station: str) -> Tuple[Optional[str], Optional[str], int]:
    if loopback is None:
        return None, None, 0
    target = loopback[0] if isinstance(loopback, tuple) else loopback
    retries = int(loopback[1]) if isinstance(loopback, tuple) and len(loopback) > 1 else 3
    return str(target), "%s->%s" % (station, target), retries


def apply_station_result(state: Any, result: Any, station: str, *,
                         loopback: Optional[Union[str, Tuple[str, int]]] = None,
                         next_name: Optional[str] = None,
                         work_key: str = "work", exit_key: str = "exit",
                         findings_key: str = "findings",
                         attempts_key: str = "attempts") -> str:
    """Thread one station result through a CrewAI state and return the
    method's route label (`to_<next>`, `to_<loopback>`, or `to_end`).

    The editable-method companion to `merge_station_result`: merges the
    envelope (artifacts keyed by station, trail appended), counts the
    loop-back attempt, writes `work`/`exit`/`findings`/`attempts` onto
    the state, and returns the label the router method should return.
    Generated longform methods call this so their bodies stay a readable
    station call plus one line; the merge/attempts semantics stay
    lib-owned, identical across dialects."""
    if not isinstance(result, dict):
        result = {"exit": "complete", "result": result}
    exit_name = str(result.get("exit", "complete"))
    target, edge, retries = _parse_loopback(loopback, station)
    attempts: Dict[str, Any] = dict(_get(state, attempts_key) or {})
    within_bound = True
    if edge is not None and exit_name == "send_back":
        attempts[edge] = int(attempts.get(edge, 0)) + 1
        within_bound = attempts[edge] <= retries
    from .factory import merge_station_result

    work: Dict[str, Any] = dict(_get(state, work_key) or {})
    _set(state, work_key, merge_station_result(work, result, station))
    _set(state, exit_key, exit_name)
    _set(state, findings_key, str(result.get("findings", "") or ""))
    _set(state, attempts_key, attempts)
    return route_for_exit(exit_name, loopback_target=target,
                          within_bound=within_bound, next_name=next_name)


def station_method(step: Any, *, project: Any = None, model: Any = None,
                   loopback: Optional[Union[str, Tuple[str, int]]] = None,
                   next_name: Optional[str] = None,
                   extra_tools: Optional[Iterable[Any]] = None,
                   work_key: str = "work", exit_key: str = "exit",
                   findings_key: str = "findings",
                   attempts_key: str = "attempts") -> Callable[[Any], str]:
    """Adapt one CircuitFlow step into a CrewAI flow method body
    (`self -> route label`). `build_lane_workflow` decorates it with
    `@router("to_<station>")` (and `@start()` for the first station);
    hand-written flows call the same shape directly."""
    from .langgraph import _call_step, _step_key

    key = _step_key(step)

    def crewai_method(self: Any) -> str:
        # The parameter MUST be named `self`: CrewAI's runtime decides
        # whether to pass the triggering result by skipping a first
        # parameter named `self` (live-caught).
        work: Dict[str, Any] = dict(_get(self.state, work_key) or {})
        result = _call_step(step, key, work, project, model, extra_tools)
        return apply_station_result(self.state, result, key,
                                    loopback=loopback, next_name=next_name,
                                    work_key=work_key, exit_key=exit_key,
                                    findings_key=findings_key,
                                    attempts_key=attempts_key)

    crewai_method.__name__ = key
    return crewai_method


def _quiet(flow_obj: Any) -> None:
    try:
        flow_obj.suppress_flow_events = True
    except Exception:  # noqa: BLE001 - a foreign flow shape keeps its defaults
        pass


def build_lane_workflow(steps: Iterable[Any], *,
                        loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None,
                        name: str = "lane", project: Any = None, model: Any = None,
                        extra_tools: Optional[Iterable[Any]] = None,
                        work_key: str = "work", exit_key: str = "exit",
                        findings_key: str = "findings",
                        attempts_key: str = "attempts") -> Any:
    """Assemble a linear lane of CircuitFlow steps as a CrewAI Flow.

    `steps` in order; `loopbacks={"validate": "build"}` (or
    `{"validate": ("build", 2)}`) becomes a router label with attempts
    counters — the same shape the shortform pipeline runs. Returns a
    flow instance; invoke it via `run_lane_workflow`."""
    Flow, _listen, router, start = _framework()
    from .langgraph import _step_key

    step_list = list(steps)
    keys = [_step_key(s) for s in step_list]
    if len(set(keys)) != len(keys):
        raise CircuitFlowError("lane workflow station names must be unique: %s" % (keys,))
    edges_map: Dict[str, Tuple[str, int]] = {}
    for src, spec in (loopbacks or {}).items():
        edges_map[src] = (spec[0], int(spec[1])) if isinstance(spec, tuple) else (spec, 3)
    reserved = set(dir(Flow))

    def effective(key: str) -> str:
        return key if (key.isidentifier() and key not in reserved) else "station_%s" % key

    eff_keys = [effective(k) for k in keys]
    ns: Dict[str, Any] = {}
    for idx, (step, key, eff) in enumerate(zip(step_list, keys, eff_keys)):
        nxt_eff = eff_keys[idx + 1] if idx + 1 < len(keys) else None
        loopback = edges_map.get(key)
        # loopback targets label by their effective method name too
        if loopback is not None:
            tgt = loopback[0]
            loopback = (effective(str(tgt)), loopback[1])
        fn = station_method(step, project=project, model=model,
                            extra_tools=extra_tools, loopback=loopback,
                            next_name=nxt_eff, work_key=work_key,
                            exit_key=exit_key, findings_key=findings_key,
                            attempts_key=attempts_key)
        fn = router("to_%s" % eff)(fn)
        if idx == 0:
            fn = start()(fn)
        ns[eff] = fn
    schema = lane_state_cls(work_key, exit_key, findings_key, attempts_key)
    class_name = "".join(part.capitalize() for part in name.replace("-", "_").split("_") if part) or "Lane"
    if not class_name[0].isalpha():
        class_name = "Lane%s" % class_name
    flow_cls = type("%sFlow" % class_name, (Flow[schema],), ns)
    flow_obj = flow_cls()
    _quiet(flow_obj)
    return flow_obj


def _fresh(flow_obj: Any) -> Any:
    """A per-ticket instance of the flow's class (CrewAI instances carry
    mutable state; concurrent lanes must not share one). Instance
    attributes the user set are carried over; a class whose construction
    needs arguments falls back to the object as handed."""
    if isinstance(flow_obj, type):
        return flow_obj()
    try:
        fresh = type(flow_obj)()
        extra = {k: v for k, v in vars(flow_obj).items() if k != "state"}
        fresh.__dict__.update(extra)
        _quiet(fresh)
        return fresh
    except Exception:  # noqa: BLE001 - fall back to the handed instance
        return flow_obj


def _final_dict(flow_obj: Any, *, work_key: str, exit_key: str,
                findings_key: str, attempts_key: str) -> Dict[str, Any]:
    state = getattr(flow_obj, "state", None)
    out: Dict[str, Any] = {}
    for key in (work_key, exit_key, findings_key, attempts_key):
        value = _get(state, key)
        if value is not None:
            out[key] = value
    return out


async def _run_flow_async(flow_obj: Any, ticket: Dict[str, Any], *,
                          on_event: Optional[Callable[[Dict[str, Any]], Any]],
                          work_key: str, exit_key: str,
                          findings_key: str, attempts_key: str) -> Dict[str, Any]:
    _framework()
    from .graphrunner import _board_trail

    flow_obj = _fresh(flow_obj)
    _quiet(flow_obj)
    inputs = {work_key: dict(ticket), exit_key: "", findings_key: "", attempts_key: {}}
    schema_fields = getattr(type(flow_obj.state), "model_fields", {}) if getattr(flow_obj, "state", None) is not None else {}
    if schema_fields:
        inputs = {k: v for k, v in inputs.items() if k in schema_fields}
    result = flow_obj.kickoff_async(inputs=inputs)
    if _is_awaitable(result):
        await result
    final = _final_dict(flow_obj, work_key=work_key, exit_key=exit_key,
                        findings_key=findings_key, attempts_key=attempts_key)
    record = {"event": "node", "node": "", "exit": str(final.get(exit_key, "") or ""),
              "type": "crewai", "at": time.time()}
    _board_trail(record, ticket.get("id") if isinstance(ticket, dict) else None)
    if on_event is not None:
        on_event({**record, "raw": final})
    return final


def _is_awaitable(value: Any) -> bool:
    import inspect

    return inspect.isawaitable(value)


async def arun_lane_workflow(flow_obj: Any, ticket: Dict[str, Any], *,
                             on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                             work_key: str = "work", exit_key: str = "exit",
                             findings_key: str = "findings",
                             attempts_key: str = "attempts") -> Dict[str, Any]:
    """Await a CrewAI flow over one envelope (the async caller's form)."""
    from .graphrunner import default_from_state

    final = await _run_flow_async(
        flow_obj, ticket, on_event=on_event, work_key=work_key,
        exit_key=exit_key, findings_key=findings_key, attempts_key=attempts_key)
    return default_from_state(final, ticket, work_key=work_key, exit_key=exit_key,
                              findings_key=findings_key, attempts_key=attempts_key)


def run_lane_workflow(flow_obj: Any, ticket: Dict[str, Any], *,
                      on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                      work_key: str = "work", exit_key: str = "exit",
                      findings_key: str = "findings",
                      attempts_key: str = "attempts") -> Dict[str, Any]:
    """Run a CrewAI flow over one ticket envelope; return the final
    envelope WITH its exit restored (the plant routes on it). The
    longform-lane one-liner:

        @factory(board="local", gate="human")
        def release(ticket):
            return run_lane_workflow(lane_flow, ticket)
    """
    from .graphrunner import run_graph

    async def invoke(state: Dict[str, Any]) -> Dict[str, Any]:
        work = state.get(work_key) if isinstance(state, dict) else None
        return await _run_flow_async(
            flow_obj, work if isinstance(work, dict) else ticket,
            on_event=on_event, work_key=work_key, exit_key=exit_key,
            findings_key=findings_key, attempts_key=attempts_key)

    return run_graph(flow_obj, ticket, invoke=invoke, work_key=work_key,
                     exit_key=exit_key, findings_key=findings_key,
                     attempts_key=attempts_key)


__all__ = ["station_method", "apply_station_result", "route_for_exit",
           "build_lane_workflow", "run_lane_workflow", "arun_lane_workflow",
           "lane_state_cls", "LaneState", "END_LABEL"]
