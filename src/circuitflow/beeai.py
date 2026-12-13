"""The IBM BeeAI bridge: CircuitFlow stations as BeeAI workflow steps, and
a BeeAI workflow as a factory lane body. The ADK bridge's sibling — same
seam, BeeAI's idiom.

How the pieces compare:

- **BeeAI workflows** are step graphs over a pydantic state object:
  `Workflow(schema=State)`, `add_step(name, fn)` where `fn(state)` returns
  the next step's name (or `Workflow.NEXT`/`SELF`/`END`/`PREV`, or `None`
  for next), and `await workflow.run(state)` returns the final state.
  Steps mutate the state in place — there are no per-node update dicts,
  no edges to declare: the return value IS the routing.
- **CircuitFlow** runs *inside* the step, exactly as with the other
  bridges: a station is a `work -> result` callable. This module adapts
  between them.

```python
from beeai_framework.workflows import Workflow

from circuitflow.beeai import LaneState, apply_station_result, run_lane_workflow

def step_build(state):                    # your editable step function
    result = stations.build(state.work)
    return apply_station_result(state, result, "build", next_name="validate")

def step_validate(state):
    result = stations.validate(state.work)
    return apply_station_result(state, result, "validate",
                                loopback=("build", 3))

workflow = Workflow(schema=LaneState, name="release")
workflow.add_step("build", step_build)
workflow.add_step("validate", step_validate)
```

The short form is `build_lane_workflow([...], loopbacks={...})` — the same
workflow assembled for you. Either way the workflow drops into a factory
lane unchanged (`run_lane_workflow(workflow, ticket)` in an `@factory`
body): inside a lane the step adapters call through the plant's station
proxy, so worktrees, the connection cycle and station memory behave as
in the shortform pipeline.

State convention (the LaneState shape): the envelope rides in `work`;
`exit`/`findings`/`attempts` sit beside it on the state object. Loop-back
routing mirrors the other bridges: `send_back` within the bound returns
the loop-back target's name, exhaustion and `give_up`/`error` return
`Workflow.END` (the plant triages on the restored exit), everything
else returns the next step's name.

`beeai-framework` is an optional extra (`pip install circuitflow[beeai]`;
it requires Python >=3.11,<3.14): importing this module never requires
it; building or running a workflow does.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterable, Optional, Tuple, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("beeai")

#: The route strings BeeAI's `Workflow` understands (its own sentinels are
#: these literals). A step returning END finishes the workflow; NEXT moves
#: to the following step in add order; SELF re-runs the same step.
END = "__end__"
NEXT = "__next__"
SELF = "__self__"
PREV = "__prev__"


def _framework() -> Any:
    try:
        from beeai_framework.workflows import Workflow
    except Exception as exc:
        raise CircuitFlowError(
            "beeai-framework is not installed: pip install 'circuitflow[beeai]' "
            "(or pip install beeai-framework; note it needs Python >=3.11,<3.14)") from exc
    return Workflow


def _pydantic() -> Any:
    try:
        import pydantic
    except Exception as exc:
        raise CircuitFlowError(
            "pydantic is not installed: pip install 'circuitflow[beeai]' "
            "(it arrives with beeai-framework)") from exc
    return pydantic


def lane_state_cls(work_key: str = "work", exit_key: str = "exit",
                   findings_key: str = "findings",
                   attempts_key: str = "attempts") -> Any:
    """The BeeAI state class for a lane: a pydantic model with the envelope
    in `work` and `exit`/`findings`/`attempts` beside it (the key names are
    parameters, so a graph with its own state shape keeps its names)."""
    pydantic = _pydantic()
    fields = {
        work_key: (dict, pydantic.Field(default_factory=dict)),
        exit_key: (str, ""),
        findings_key: (str, ""),
        attempts_key: (dict, pydantic.Field(default_factory=dict)),
    }
    return pydantic.create_model("LaneState", **fields)


def __getattr__(name: str) -> Any:
    # `LaneState` is a real class for hand-written workflows
    # (`Workflow(schema=LaneState)`), built lazily: pydantic rides with
    # the extra, so the class cannot exist at import time.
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
    """The BeeAI route one station's exit returns — the loop-back semantics
    every bridge shares: within-bound `send_back` names the loop-back
    target, exhaustion and give_up/error return END, anything else names
    the next step (or NEXT when none is known)."""
    if exit_name in ("give_up", "error"):
        return END
    if exit_name == "send_back":
        return loopback_target if (loopback_target and within_bound) else END
    return next_name or NEXT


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
    """Thread one station result through a BeeAI state and return the
    step's route (the next step's name, the loop-back target, or END).

    The editable-step companion to `merge_station_result`: merges the
    envelope (artifacts keyed by station, trail appended), counts the
    loop-back attempt, writes `work`/`exit`/`findings`/`attempts` onto
    the state, and returns the route the step function should return.
    Generated longform step functions call this so their bodies stay a
    readable station call plus one line; the merge/attempts semantics
    stay lib-owned, identical across dialects."""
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


def station_step(step: Any, *, project: Any = None, model: Any = None,
                 loopback: Optional[Union[str, Tuple[str, int]]] = None,
                 next_name: Optional[str] = None,
                 extra_tools: Optional[Iterable[Any]] = None,
                 work_key: str = "work", exit_key: str = "exit",
                 findings_key: str = "findings",
                 attempts_key: str = "attempts") -> Callable[[Any], str]:
    """Adapt one CircuitFlow step into a BeeAI step function
    (`state -> next-step-name`). Add it with `workflow.add_step(name, fn)`,
    or use it through `build_lane_workflow`."""
    from .langgraph import _call_step, _step_key

    key = _step_key(step)

    def beeai_step(state: Any) -> str:
        work: Dict[str, Any] = dict(_get(state, work_key) or {})
        result = _call_step(step, key, work, project, model, extra_tools)
        return apply_station_result(state, result, key, loopback=loopback,
                                    next_name=next_name, work_key=work_key,
                                    exit_key=exit_key, findings_key=findings_key,
                                    attempts_key=attempts_key)

    beeai_step.__name__ = "station_%s" % key
    return beeai_step


def build_lane_workflow(steps: Iterable[Any], *,
                        loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None,
                        name: str = "lane", project: Any = None, model: Any = None,
                        extra_tools: Optional[Iterable[Any]] = None,
                        work_key: str = "work", exit_key: str = "exit",
                        findings_key: str = "findings",
                        attempts_key: str = "attempts") -> Any:
    """Assemble a linear lane of CircuitFlow steps as a BeeAI Workflow.

    `steps` in order; `loopbacks={"validate": "build"}` (or
    `{"validate": ("build", 2)}`) becomes a step that returns the target's
    name on a within-bound `send_back` — the same shape the shortform
    pipeline runs. Returns the workflow; invoke it via
    `run_lane_workflow`."""
    Workflow = _framework()
    from .langgraph import _step_key

    step_list = list(steps)
    keys = [_step_key(s) for s in step_list]
    if len(set(keys)) != len(keys):
        raise CircuitFlowError("lane workflow station names must be unique: %s" % (keys,))
    edges_map: Dict[str, Tuple[str, int]] = {}
    for src, spec in (loopbacks or {}).items():
        edges_map[src] = (spec[0], int(spec[1])) if isinstance(spec, tuple) else (spec, 3)
    schema = lane_state_cls(work_key, exit_key, findings_key, attempts_key)
    workflow = Workflow(schema=schema, name=name)
    for idx, (step, key) in enumerate(zip(step_list, keys)):
        nxt = keys[idx + 1] if idx + 1 < len(keys) else None
        workflow.add_step(key, station_step(
            step, project=project, model=model, extra_tools=extra_tools,
            loopback=edges_map.get(key), next_name=nxt,
            work_key=work_key, exit_key=exit_key,
            findings_key=findings_key, attempts_key=attempts_key))
    return workflow


def _initial_state(workflow: Any, ticket: Dict[str, Any], *,
                   state_cls: Any, work_key: str, exit_key: str,
                   findings_key: str, attempts_key: str) -> Any:
    schema = state_cls or getattr(workflow, "schema", None) or lane_state_cls(
        work_key, exit_key, findings_key, attempts_key)
    values = {work_key: dict(ticket), exit_key: "", findings_key: "",
              attempts_key: {}}
    # Only fields the schema actually has (a hand-written state may name
    # its envelope differently via the *_key params, or carry extras with
    # their own defaults).
    try:
        fields = getattr(schema, "model_fields", None) or {}
        if fields:
            values = {k: v for k, v in values.items() if k in fields}
    except Exception:  # noqa: BLE001 - fall through with the full dict
        pass
    return schema(**values)


async def _run_workflow_async(workflow: Any, ticket: Dict[str, Any], *,
                              state_cls: Any, on_event: Optional[Callable[[Dict[str, Any]], Any]],
                              work_key: str, exit_key: str,
                              findings_key: str, attempts_key: str) -> Dict[str, Any]:
    _framework()
    from .graphrunner import _board_trail

    keys = {"work_key": work_key, "exit_key": exit_key,
            "findings_key": findings_key, "attempts_key": attempts_key}
    state = _initial_state(workflow, ticket, state_cls=state_cls, **keys)
    response = workflow.run(state)
    final = await response if _is_awaitable(response) else response
    final_state = getattr(final, "state", final)
    if on_event is not None:
        on_event({"event": "node", "node": "",
                  "exit": str(_get(final_state, exit_key, "") or ""),
                  "type": "beeai", "at": time.time(), "raw": final_state})
    _board_trail({"event": "node", "node": "",
                  "exit": str(_get(final_state, exit_key, "") or ""),
                  "type": "beeai", "at": time.time()},
                 ticket.get("id") if isinstance(ticket, dict) else None)
    # Normalize object state to the dict shape the runner maps back.
    if isinstance(final_state, dict):
        return final_state
    items = {k: v for k, v in vars(final_state).items() if not k.startswith("_")}
    if not items and hasattr(final_state, "model_dump"):
        items = dict(final_state.model_dump())
    return items


def _is_awaitable(value: Any) -> bool:
    import inspect

    return inspect.isawaitable(value)


async def arun_lane_workflow(workflow: Any, ticket: Dict[str, Any], *,
                             state_cls: Any = None,
                             on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                             work_key: str = "work", exit_key: str = "exit",
                             findings_key: str = "findings",
                             attempts_key: str = "attempts") -> Dict[str, Any]:
    """Await a BeeAI workflow over one envelope (the async caller's form)."""
    from .graphrunner import default_from_state

    final = await _run_workflow_async(
        workflow, ticket, state_cls=state_cls, on_event=on_event,
        work_key=work_key, exit_key=exit_key,
        findings_key=findings_key, attempts_key=attempts_key)
    return default_from_state(final, ticket, work_key=work_key, exit_key=exit_key,
                              findings_key=findings_key, attempts_key=attempts_key)


def run_lane_workflow(workflow: Any, ticket: Dict[str, Any], *,
                      state_cls: Any = None,
                      on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                      work_key: str = "work", exit_key: str = "exit",
                      findings_key: str = "findings",
                      attempts_key: str = "attempts") -> Dict[str, Any]:
    """Run a BeeAI workflow over one ticket envelope; return the final
    envelope WITH its exit restored (the plant routes on it). The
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
            state_cls=state_cls, on_event=on_event,
            work_key=work_key, exit_key=exit_key,
            findings_key=findings_key, attempts_key=attempts_key)

    return run_graph(workflow, ticket, invoke=invoke, work_key=work_key,
                     exit_key=exit_key, findings_key=findings_key,
                     attempts_key=attempts_key)


__all__ = ["station_step", "apply_station_result", "route_for_exit",
           "build_lane_workflow", "run_lane_workflow", "arun_lane_workflow",
           "lane_state_cls", "LaneState", "END", "NEXT", "SELF", "PREV"]
