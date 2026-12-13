"""The LlamaIndex Workflows bridge: CircuitFlow stations as workflow
steps, and a LlamaIndex workflow as a factory lane body. The BeeAI
bridge's sibling — same seam, LlamaIndex's event idiom.

How the pieces compare:

- **LlamaIndex Workflows** are event-driven: `@step` async methods on a
  `Workflow` subclass receive a typed `Event` and return the next
  `Event` (routing is by event *type*); `StartEvent` begins a run and
  a step returning `StopEvent(result=...)` ends it with that result.
  There is no shared mutable state object — the events themselves
  carry the data (a `Context` store exists, but the lane convention
  below rides the events, so every step sees the full envelope).
- **CircuitFlow** runs *inside* the step, exactly as with the other
  bridges: a station is a `work -> result` callable. This module
  adapts between them.

```python
from workflows import Workflow, step
from workflows.events import StartEvent, StopEvent

from circuitflow import stations
from circuitflow.llama import apply_station_result, lane_event_cls, run_lane_workflow

BuildEvent = lane_event_cls("build")
ValidateEvent = lane_event_cls("validate")
EVENTS = {"build": BuildEvent, "validate": ValidateEvent}


class ReleaseWorkflow(Workflow):
    @step
    async def step_build(self, ev: StartEvent) -> ValidateEvent:
        result = stations.build(ev.get("work") or {})
        return apply_station_result(ev, result, "build", events=EVENTS,
                                    next_name="validate")

    @step
    async def step_validate(self, ev: ValidateEvent) -> BuildEvent | StopEvent:
        result = stations.validate(ev.work)
        return apply_station_result(ev, result, "validate", events=EVENTS,
                                    loopback=("build", 3))
```

Routing is by event type, so a lane needs one event class per station
for the runtime to dispatch to the right step. The bridge builds those
for you: `build_lane_workflow([...], loopbacks={...})` creates a
`<Station>Event` class per station (fields `work`/`exit`/`findings`/
`attempts`), steps annotated to take theirs and return the next
station's (or `StopEvent` carrying the final state).

LaneState convention (carried on the events): the envelope rides in
`work`; `exit`/`findings`/`attempts` sit beside it. Loop-back routing
mirrors the other bridges: `send_back` within the bound returns the
target station's event, exhaustion and `give_up`/`error` return
`StopEvent` (the plant triages on the restored exit), everything else
returns the next station's event.

`llama-index-workflows` is an optional extra
(`pip install circuitflow[llama]`): importing this module never
requires it; building or running a workflow does.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterable, Optional, Tuple, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("llama")

#: The route that ends the run: `apply_station_result` returns a
#: StopEvent carrying the final state instead of a station event.
END = "__end__"


def _framework() -> Any:
    try:
        from workflows import Workflow, step
        from workflows.events import Event, StartEvent, StopEvent

        return Workflow, step, Event, StartEvent, StopEvent
    except Exception:
        try:
            from llama_index.core.workflow import Workflow, step
            from llama_index.core.workflow import Event, StartEvent, StopEvent

            return Workflow, step, Event, StartEvent, StopEvent
        except Exception as exc:
            raise CircuitFlowError(
                "llama-index-workflows is not installed: pip install "
                "'circuitflow[llama]' (or pip install llama-index-workflows)") from exc


def _pydantic() -> Any:
    try:
        import pydantic
    except Exception as exc:
        raise CircuitFlowError(
            "pydantic is not installed: pip install 'circuitflow[llama]' "
            "(it arrives with llama-index-workflows)") from exc
    return pydantic


def lane_event_cls(station: str = "lane", *, work_key: str = "work",
                   exit_key: str = "exit", findings_key: str = "findings",
                   attempts_key: str = "attempts") -> Any:
    """One station's event class: an `Event` carrying the lane state
    (`work` envelope + `exit`/`findings`/`attempts`). Routing is by
    event type, so each station in a lane has its own class."""
    _Workflow, _step, Event, _Start, _Stop = _framework()
    pydantic = _pydantic()
    fields = {
        work_key: (dict, pydantic.Field(default_factory=dict)),
        exit_key: (str, ""),
        findings_key: (str, ""),
        attempts_key: (dict, pydantic.Field(default_factory=dict)),
    }
    name = "".join(p.capitalize() for p in station.replace("-", "_").split("_") if p) or "Lane"
    return pydantic.create_model("%sEvent" % name, __base__=Event, **fields)


class LaneEvent:
    """Placeholder for docs/type hints only — the runtime event classes
    are built by `lane_event_cls` (pydantic rides with the extra)."""

    work: dict
    exit: str
    findings: str
    attempts: dict


def _ev_get(ev: Any, key: str, default: Any = None) -> Any:
    if isinstance(ev, dict):
        return ev.get(key, default)
    getter = getattr(ev, "get", None)
    value = getattr(ev, key, None)
    if value is not None:
        return value
    if callable(getter):
        try:
            return getter(key)
        except Exception:  # noqa: BLE001 - fall back to the default
            return default
    return default


def route_for_exit(exit_name: str, *, loopback_target: Optional[str] = None,
                   within_bound: bool = True,
                   next_name: Optional[str] = None) -> str:
    """The event one station's exit returns — the loop-back semantics
    every bridge shares: within-bound `send_back` names the loop-back
    target's event, exhaustion and give_up/error end the run, anything
    else names the next station's event (END when none)."""
    if exit_name in ("give_up", "error"):
        return END
    if exit_name == "send_back":
        return loopback_target if (loopback_target and within_bound) else END
    return next_name or END


def _parse_loopback(loopback: Optional[Union[str, Tuple[str, int]]],
                    station: str) -> Tuple[Optional[str], Optional[str], int]:
    if loopback is None:
        return None, None, 0
    target = loopback[0] if isinstance(loopback, tuple) else loopback
    retries = int(loopback[1]) if isinstance(loopback, tuple) and len(loopback) > 1 else 3
    return str(target), "%s->%s" % (station, target), retries


def apply_station_result(ev: Any, result: Any, station: str, *,
                         events: Optional[Dict[str, Any]] = None,
                         loopback: Optional[Union[str, Tuple[str, int]]] = None,
                         next_name: Optional[str] = None,
                         work_key: str = "work", exit_key: str = "exit",
                         findings_key: str = "findings",
                         attempts_key: str = "attempts") -> Any:
    """Thread one station result through a LlamaIndex event and return
    the next event (or a `StopEvent` carrying the final state).

    The editable-step companion to `merge_station_result`: reads the
    lane state off the incoming event (a station event, a `StartEvent`
    via `.get`, or a plain dict), merges the envelope (artifacts keyed
    by station, trail appended), counts the loop-back attempt, and
    returns the routed event — the loop-back target's event class on a
    within-bound `send_back`, the next station's otherwise, a
    `StopEvent(result=state)` on exhaustion / give_up / error / last
    station. `events` maps station names to their event classes (the
    bridge builds it for you in `build_lane_workflow`; hand-written
    workflows pass their own classes, or omit it to get the state dict
    wrapped in a StopEvent / a fresh lane event for the target)."""
    _Workflow, _step, _Event, _Start, StopEvent = _framework()
    if not isinstance(result, dict):
        result = {"exit": "complete", "result": result}
    exit_name = str(result.get("exit", "complete"))
    target, edge, retries = _parse_loopback(loopback, station)
    attempts: Dict[str, Any] = dict(_ev_get(ev, attempts_key) or {})
    within_bound = True
    if edge is not None and exit_name == "send_back":
        attempts[edge] = int(attempts.get(edge, 0)) + 1
        within_bound = attempts[edge] <= retries
    from .factory import merge_station_result

    work: Dict[str, Any] = dict(_ev_get(ev, work_key) or {})
    state = {
        work_key: merge_station_result(work, result, station),
        exit_key: exit_name,
        findings_key: str(result.get("findings", "") or ""),
        attempts_key: attempts,
    }
    route = route_for_exit(exit_name, loopback_target=target,
                           within_bound=within_bound, next_name=next_name)
    if route == END:
        return StopEvent(result=state)
    cls = (events or {}).get(route) or lane_event_cls(route, work_key=work_key,
                                                      exit_key=exit_key,
                                                      findings_key=findings_key,
                                                      attempts_key=attempts_key)
    return cls(**state)


def station_step(step: Any, *, events: Dict[str, Any], station: str,
                 in_event: Any, out_event: Any,
                 project: Any = None, model: Any = None,
                 loopback: Optional[Union[str, Tuple[str, int]]] = None,
                 next_name: Optional[str] = None,
                 extra_tools: Optional[Iterable[Any]] = None,
                 work_key: str = "work", exit_key: str = "exit",
                 findings_key: str = "findings",
                 attempts_key: str = "attempts") -> Callable[..., Any]:
    """Adapt one CircuitFlow step into an async LlamaIndex step method
    (`(self, ev) -> next event`). `build_lane_workflow` supplies the
    event classes and annotations; the returned function is undecorated
    (apply `@step` yourself for hand-written flows)."""
    from .langgraph import _call_step

    async def llama_step(self: Any, ev: Any) -> Any:
        work: Dict[str, Any] = dict(_ev_get(ev, work_key) or {})
        result = _call_step(step, station, work, project, model, extra_tools)
        return apply_station_result(ev, result, station, events=events,
                                    loopback=loopback, next_name=next_name,
                                    work_key=work_key, exit_key=exit_key,
                                    findings_key=findings_key,
                                    attempts_key=attempts_key)

    llama_step.__name__ = "step_%s" % station
    llama_step.__annotations__ = {"ev": in_event, "return": out_event}
    return llama_step


def build_lane_workflow(steps: Iterable[Any], *,
                        loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None,
                        name: str = "lane", project: Any = None, model: Any = None,
                        extra_tools: Optional[Iterable[Any]] = None,
                        work_key: str = "work", exit_key: str = "exit",
                        findings_key: str = "findings",
                        attempts_key: str = "attempts") -> Any:
    """Assemble a linear lane of CircuitFlow steps as a LlamaIndex
    Workflow.

    `steps` in order; `loopbacks={"validate": "build"}` (or
    `{"validate": ("build", 2)}`) becomes a step returning the target
    station's event on a within-bound `send_back` — the same shape the
    shortform pipeline runs. Returns a workflow instance; invoke it via
    `run_lane_workflow`."""
    Workflow, step, _Event, StartEvent, StopEvent = _framework()
    from .langgraph import _step_key

    step_list = list(steps)
    keys = [_step_key(s) for s in step_list]
    if len(set(keys)) != len(keys):
        raise CircuitFlowError("lane workflow station names must be unique: %s" % (keys,))
    edges_map: Dict[str, Tuple[str, int]] = {}
    for src, spec in (loopbacks or {}).items():
        edges_map[src] = (spec[0], int(spec[1])) if isinstance(spec, tuple) else (spec, 3)
    events = {k: lane_event_cls(k, work_key=work_key, exit_key=exit_key,
                                findings_key=findings_key, attempts_key=attempts_key)
              for k in keys}
    class_name = "".join(p.capitalize() for p in name.replace("-", "_").split("_") if p) or "Lane"
    if not class_name[0].isalpha():
        class_name = "Lane%s" % class_name
    ns: Dict[str, Any] = {}
    loop_targets = {t for t, _r in edges_map.values()}
    for idx, (step_obj, key) in enumerate(zip(step_list, keys)):
        nxt = keys[idx + 1] if idx + 1 < len(keys) else None
        if idx == 0:
            # A first station that is also a loop-back target must consume
            # its own event too, or validation rejects the produced event
            # as never consumed.
            in_cls = _union([StartEvent, events[key]]) if key in loop_targets else StartEvent
        else:
            in_cls = events[key]
        outs: list = []
        if nxt is not None:
            outs.append(events[nxt])
        lb = edges_map.get(key)
        if lb is not None and lb[0] in events:
            outs.append(events[lb[0]])
        outs.append(StopEvent)
        out_ann = outs[0] if len(outs) == 1 else _union(outs)
        fn = station_step(step_obj, events=events, station=key, in_event=in_cls,
                          out_event=out_ann, project=project, model=model,
                          extra_tools=extra_tools, loopback=edges_map.get(key),
                          next_name=nxt, work_key=work_key, exit_key=exit_key,
                          findings_key=findings_key, attempts_key=attempts_key)
        # workflows 2.x rejects @step on free functions: qualify the
        # closure as a method of the class being built before decorating.
        fn.__qualname__ = "%sWorkflow.step_%s" % (class_name, key)
        ns["step_%s" % key] = step(fn)
    flow_cls = type("%sWorkflow" % class_name, (Workflow,), ns)
    return flow_cls()


def _union(classes: list) -> Any:
    out = classes[0]
    for cls in classes[1:]:
        out = out | cls
    return out


def _fresh(workflow: Any) -> Any:
    try:
        return type(workflow)()
    except Exception:  # noqa: BLE001 - a workflow needing constructor args runs as handed
        return workflow


async def _run_workflow_async(workflow: Any, ticket: Dict[str, Any], *,
                              on_event: Optional[Callable[[Dict[str, Any]], Any]],
                              work_key: str, exit_key: str,
                              findings_key: str, attempts_key: str) -> Dict[str, Any]:
    _framework()
    from .graphrunner import _board_trail

    wf = _fresh(workflow)
    handler = wf.run(**{work_key: dict(ticket), exit_key: "",
                        findings_key: "", attempts_key: {}})
    result = await handler
    final = result if isinstance(result, dict) else {}
    if not final and result is not None and hasattr(result, work_key):
        final = {k: getattr(result, k) for k in (work_key, exit_key, findings_key, attempts_key)
                 if hasattr(result, k)}
    record = {"event": "node", "node": "", "exit": str(final.get(exit_key, "") or ""),
              "type": "llama", "at": time.time()}
    _board_trail(record, ticket.get("id") if isinstance(ticket, dict) else None)
    if on_event is not None:
        on_event({**record, "raw": final})
    return final


async def arun_lane_workflow(workflow: Any, ticket: Dict[str, Any], *,
                             on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                             work_key: str = "work", exit_key: str = "exit",
                             findings_key: str = "findings",
                             attempts_key: str = "attempts") -> Dict[str, Any]:
    """Await a LlamaIndex workflow over one envelope (the async caller's form)."""
    from .graphrunner import default_from_state

    final = await _run_workflow_async(
        workflow, ticket, on_event=on_event, work_key=work_key,
        exit_key=exit_key, findings_key=findings_key, attempts_key=attempts_key)
    return default_from_state(final, ticket, work_key=work_key, exit_key=exit_key,
                              findings_key=findings_key, attempts_key=attempts_key)


def run_lane_workflow(workflow: Any, ticket: Dict[str, Any], *,
                      on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                      work_key: str = "work", exit_key: str = "exit",
                      findings_key: str = "findings",
                      attempts_key: str = "attempts") -> Dict[str, Any]:
    """Run a LlamaIndex workflow over one ticket envelope; return the
    final envelope WITH its exit restored (the plant routes on it). The
    longform-lane one-liner:

        @factory(board="local", gate="human")
        def release(ticket):
            return run_lane_workflow(workflow, ticket)
    """
    from .graphrunner import run_graph

    async def invoke(state: Dict[str, Any]) -> Dict[str, Any]:
        work = state.get(work_key) if isinstance(state, dict) else None
        return await _run_workflow_async(
            workflow, work if isinstance(work, dict) else ticket,
            on_event=on_event, work_key=work_key, exit_key=exit_key,
            findings_key=findings_key, attempts_key=attempts_key)

    return run_graph(workflow, ticket, invoke=invoke, work_key=work_key,
                     exit_key=exit_key, findings_key=findings_key,
                     attempts_key=attempts_key)


__all__ = ["station_step", "apply_station_result", "route_for_exit",
           "build_lane_workflow", "run_lane_workflow", "arun_lane_workflow",
           "lane_event_cls", "LaneEvent", "END"]
