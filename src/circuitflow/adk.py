"""The Google ADK bridge: CircuitFlow stations as ADK workflow nodes, and
an ADK workflow as a factory lane body. The LangGraph bridge's sibling —
same seam, ADK's idiom.

How the pieces compare:

- **ADK workflows** are graph runtimes (*Workflow* with edges; nodes are
  functions/agents/tools) plus *dynamic* nodes that call `ctx.run_node`
  imperatively. State rides on `ctx.state`; a node function returns an
  `Event` whose actions can carry a `route` the next edge matches.
- **CircuitFlow** runs *inside* the node, exactly as with LangGraph: a
  station is a `work -> result` callable, a node is a `ctx -> Event`
  callable. This module adapts between them.

```python
from google.adk.workflow import START, Edge, Workflow, node

from circuitflow.adk import END_ROUTE, end_node, station_event, station_node

@node(name="validate")
async def step_validate(ctx):          # your editable node function
    result = stations.validate(ctx.state["work"])
    return station_event(ctx, result, "validate", loopback=("build", 3))

@node(name="build")
async def build(ctx):
    return station_event(ctx, stations.build(ctx.state["work"]), "build")

end = end_node()
workflow = Workflow(name="release", edges=[
    (START, build),
    Edge(from_node=build, to_node=step_validate, route=DEFAULT_ROUTE),
    Edge(from_node=build, to_node=end, route=END_ROUTE),
    Edge(from_node=step_validate, to_node=build, route="build"),
    Edge(from_node=step_validate, to_node=end, route=END_ROUTE),
])
```

The short form is `build_lane_workflow([...], loopbacks={...})` — the same
graph assembled for you. Either way the workflow drops into a factory lane
unchanged (`run_lane_workflow(workflow, ticket)` in an `@factory` body):
inside a lane the node adapters call through the plant's station proxy, so
worktrees, the connection cycle and station memory behave as in the
shortform pipeline. A dynamic driver node (one `@node(rerun_on_resume=True)`
function looping `await ctx.run_node(step)`) works too — the step nodes are
ordinary ADK nodes.

State convention (the LaneState shape): the envelope rides in `work`;
`exit`/`findings`/`attempts` sit beside it in `ctx.state`. Loop-back
routing mirrors the other bridges: `send_back` within the bound routes to
the loop-back target, exhaustion and `give_up`/`error` end the branch (the
plant triages on the restored exit), everything else takes the default
edge onward.

`google-adk` is an optional extra (`pip install circuitflow[adk]`):
importing this module never requires it; building or running a workflow
does.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable, Dict, Iterable, Optional, Tuple, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("adk")

#: The route a completed station emits to take the default (next) edge.
DEFAULT_ROUTE = "__DEFAULT__"
#: The route that matches no edge: the branch ends, the plant triages.
END_ROUTE = "__END__"
#: The terminal node's name — routed-to by END_ROUTE edges (ADK's DEFAULT
#: edge is a fallback for unmatched routes, so ending a branch needs a
#: specific match: the end node, which does nothing and goes nowhere).
END_NODE = "__end__"


def _adk() -> Any:
    try:
        import google.adk.workflow  # noqa: F401
        import google.adk.runners  # noqa: F401
        import google.adk.sessions  # noqa: F401
    except Exception as exc:
        raise CircuitFlowError(
            "google-adk is not installed: pip install 'circuitflow[adk]' "
            "(or pip install google-adk)") from exc
    return None


def route_for_exit(exit_name: str, *, loopback_target: Optional[str] = None,
                   within_bound: bool = True) -> str:
    """The ADK route one station's exit emits — the loop-back semantics
    every bridge shares: within-bound `send_back` routes back, exhaustion
    and give_up/error end the branch, anything else goes forward."""
    if exit_name in ("give_up", "error"):
        return END_ROUTE
    if exit_name == "send_back":
        return loopback_target if (loopback_target and within_bound) else END_ROUTE
    return DEFAULT_ROUTE


def _parse_loopback(loopback: Optional[Union[str, Tuple[str, int]]],
                    station: str) -> Tuple[Optional[str], Optional[str], int]:
    if loopback is None:
        return None, None, 0
    target = loopback[0] if isinstance(loopback, tuple) else loopback
    retries = int(loopback[1]) if isinstance(loopback, tuple) and len(loopback) > 1 else 3
    return str(target), "%s->%s" % (station, target), retries


def station_event(ctx: Any, result: Any, station: str, *,
                  loopback: Optional[Union[str, Tuple[str, int]]] = None,
                  work_key: str = "work", exit_key: str = "exit",
                  findings_key: str = "findings",
                  attempts_key: str = "attempts") -> Any:
    """Thread one station result through ADK state and return its Event.

    The editable-node companion to `merge_station_result`: merges the
    envelope (artifacts keyed by station, trail appended), counts the
    loop-back attempt, writes `work`/`exit`/`findings`/`attempts` onto
    `ctx.state`, and returns the ADK Event carrying the route the graph's
    edges match. Generated longform node functions call this so their
    bodies stay a readable station call plus one line; the merge/attempts
    semantics stay lib-owned, identical across dialects.
    """
    _adk()
    from google.adk import Event
    from google.adk.events.event_actions import EventActions

    if not isinstance(result, dict):
        result = {"exit": "complete", "result": result}
    exit_name = str(result.get("exit", "complete"))
    target, edge, retries = _parse_loopback(loopback, station)
    attempts: Dict[str, Any] = dict(ctx.state.get(attempts_key) or {})
    within_bound = True
    if edge is not None and exit_name == "send_back":
        attempts[edge] = int(attempts.get(edge, 0)) + 1
        within_bound = attempts[edge] <= retries
    from .factory import merge_station_result

    work: Dict[str, Any] = dict(ctx.state.get(work_key) or {})
    ctx.state[work_key] = merge_station_result(work, result, station)
    ctx.state[exit_key] = exit_name
    ctx.state[findings_key] = str(result.get("findings", "") or "")
    ctx.state[attempts_key] = attempts
    route = route_for_exit(exit_name, loopback_target=target, within_bound=within_bound)
    return Event(output={"exit": exit_name, "station": station},
                 actions=EventActions(route=route))


def station_node(step: Any, *, project: Any = None, model: Any = None,
                 loopback: Optional[Union[str, Tuple[str, int]]] = None,
                 extra_tools: Optional[Iterable[Any]] = None,
                 work_key: str = "work", exit_key: str = "exit",
                 findings_key: str = "findings",
                 attempts_key: str = "attempts") -> Callable[[Any], Any]:
    """Adapt one CircuitFlow step into an async ADK node function
    (`ctx -> Event`). Wrap it with ADK's `node(fn, name=...)` to place it
    in a workflow, or use it through `build_lane_workflow`."""
    from .langgraph import _call_step, _step_key

    key = _step_key(step)

    async def adk_node(ctx: Any) -> Any:
        work: Dict[str, Any] = dict(ctx.state.get(work_key) or {})
        result = _call_step(step, key, work, project, model, extra_tools)
        return station_event(ctx, result, key, loopback=loopback,
                             work_key=work_key, exit_key=exit_key,
                             findings_key=findings_key, attempts_key=attempts_key)

    adk_node.__name__ = "station_%s" % key
    return adk_node


#: Alias matching the langgraph module's spelling at call sites that import
#: both bridges.
adk_station_node = station_node


def end_node() -> Any:
    """The terminal node hand-written graphs route END_ROUTE to: it runs
    nothing, writes nothing, and has no outgoing edges, so the branch
    ends with the exit the stopping station left in state."""
    _adk()
    from google.adk.workflow import node as adk_node

    async def _end(ctx: Any) -> Dict[str, Any]:
        return {"station": END_NODE, "exit": str(ctx.state.get("exit", "complete"))}

    _end.__name__ = END_NODE
    return adk_node(_end, name=END_NODE)


def _default_route() -> str:
    try:
        from google.adk.workflow import DEFAULT_ROUTE as adk_default

        return str(adk_default)
    except Exception:
        return DEFAULT_ROUTE


def build_lane_workflow(steps: Iterable[Any], *,
                        loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None,
                        name: str = "lane", project: Any = None, model: Any = None,
                        extra_tools: Optional[Iterable[Any]] = None) -> Any:
    """Assemble a linear lane of CircuitFlow steps as an ADK Workflow.

    `steps` in order; `loopbacks={"validate": "build"}` (or
    `{"validate": ("build", 2)}`) becomes routed edges with attempts
    counters — the same shape the shortform pipeline runs. Returns the
    workflow; invoke it via `run_lane_workflow`."""
    _adk()
    from google.adk.workflow import START, Edge, Workflow, node as adk_node

    from .langgraph import _step_key

    step_list = list(steps)
    keys = [_step_key(s) for s in step_list]
    if len(set(keys)) != len(keys):
        raise CircuitFlowError("lane workflow station names must be unique: %s" % (keys,))
    default_route = _default_route()
    edges_map: Dict[str, Tuple[str, int]] = {}
    for src, spec in (loopbacks or {}).items():
        edges_map[src] = (spec[0], int(spec[1])) if isinstance(spec, tuple) else (spec, 3)
    nodes = {}
    for step, key in zip(step_list, keys):
        nodes[key] = adk_node(
            station_node(step, project=project, model=model, extra_tools=extra_tools,
                         loopback=edges_map.get(key)),
            name=key)
    edges: list = []
    terminal = end_node() if len(keys) > 1 else None
    if keys:
        edges.append((START, nodes[keys[0]]))
    for idx, key in enumerate(keys):
        nxt = keys[idx + 1] if idx + 1 < len(keys) else None
        if key in edges_map:
            target, _retries = edges_map[key]
            edges.append(Edge(from_node=nodes[key], to_node=nodes[target], route=target))
            if nxt is not None:
                edges.append(Edge(from_node=nodes[key], to_node=nodes[nxt],
                                  route=default_route))
        elif nxt is not None:
            edges.append(Edge(from_node=nodes[key], to_node=nodes[nxt],
                              route=default_route))
        if terminal is not None:
            edges.append(Edge(from_node=nodes[key], to_node=terminal, route=END_ROUTE))
            if nxt is None:
                edges.append(Edge(from_node=nodes[key], to_node=terminal,
                                  route=default_route))
    return Workflow(name=name, edges=edges)


def _event_record(event: Any) -> Dict[str, Any]:
    node_name = ""
    output = getattr(event, "output", None)
    if isinstance(output, dict):
        node_name = str(output.get("station", "") or "")
    if not node_name:
        info = getattr(event, "node_info", None)
        if isinstance(info, dict):
            node_name = str(info.get("node_name") or info.get("name") or "")
        elif info is not None:
            node_name = str(getattr(info, "node_name", "") or getattr(info, "name", "") or "")
    record: Dict[str, Any] = {"event": "node", "node": node_name,
                              "exit": str(output.get("exit", "")) if isinstance(output, dict) else "",
                              "type": str(getattr(event, "author", "") or ""),
                              "at": time.time()}
    return record


async def _run_workflow_async(workflow: Any, ticket: Dict[str, Any], *,
                              app_name: str,
                              on_event: Optional[Callable[[Dict[str, Any]], Any]],
                              work_key: str, exit_key: str,
                              findings_key: str, attempts_key: str) -> Dict[str, Any]:
    _adk()
    from google.adk import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types

    from .graphrunner import _board_trail

    session_service = InMemorySessionService()
    session_id = "lane-%s" % uuid.uuid4().hex[:12]
    initial = {work_key: dict(ticket), exit_key: "", findings_key: "", attempts_key: {}}
    await session_service.create_session(app_name=app_name, user_id="circuitflow",
                                         session_id=session_id, state=dict(initial))
    runner = Runner(agent=workflow, session_service=session_service, app_name=app_name)
    final: Dict[str, Any] = dict(initial)
    records = []
    async for event in runner.run_async(
            user_id="circuitflow", session_id=session_id,
            new_message=types.Content(role="user", parts=[types.Part(text="run lane")])):
        delta = {}
        if getattr(event, "actions", None) is not None:
            delta = dict(getattr(event.actions, "state_delta", None) or {})
        final.update(delta)
        record = _event_record(event)
        if record["node"] == END_NODE:
            continue  # the terminal node's bookkeeping event is not a station step
        if record["node"] or record["exit"]:
            records.append(record)
            _board_trail(record, ticket.get("id") if isinstance(ticket, dict) else None)
            if on_event is not None:
                on_event({**record, "raw": event})
    work = final.get(work_key)
    if records and isinstance(work, dict):
        work = dict(work)
        work["trail"] = list(work.get("trail") or []) + [
            {"event": "graph", "node": r["node"], "type": r["type"],
             "exit": r["exit"], "at": r["at"]} for r in records]
        final[work_key] = work
    return final


async def arun_lane_workflow(workflow: Any, ticket: Dict[str, Any], *,
                             app_name: str = "circuitflow-lane",
                             on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                             work_key: str = "work", exit_key: str = "exit",
                             findings_key: str = "findings",
                             attempts_key: str = "attempts") -> Dict[str, Any]:
    """Await an ADK workflow over one envelope (the async caller's form)."""
    from .graphrunner import default_from_state

    final = await _run_workflow_async(
        workflow, ticket, app_name=app_name, on_event=on_event,
        work_key=work_key, exit_key=exit_key, findings_key=findings_key,
        attempts_key=attempts_key)
    return default_from_state(final, ticket, work_key=work_key, exit_key=exit_key,
                              findings_key=findings_key, attempts_key=attempts_key)


def run_lane_workflow(workflow: Any, ticket: Dict[str, Any], *,
                      app_name: str = "circuitflow-lane",
                      on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                      work_key: str = "work", exit_key: str = "exit",
                      findings_key: str = "findings",
                      attempts_key: str = "attempts") -> Dict[str, Any]:
    """Run an ADK workflow over one ticket envelope; return the final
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
            app_name=app_name, on_event=on_event,
            work_key=work_key, exit_key=exit_key,
            findings_key=findings_key, attempts_key=attempts_key)

    return run_graph(workflow, ticket, invoke=invoke, work_key=work_key,
                     exit_key=exit_key, findings_key=findings_key,
                     attempts_key=attempts_key)


__all__ = ["station_node", "adk_station_node", "station_event", "route_for_exit",
           "build_lane_workflow", "run_lane_workflow", "arun_lane_workflow", "end_node",
           "DEFAULT_ROUTE", "END_ROUTE", "END_NODE"]
