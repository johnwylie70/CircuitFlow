"""The LangGraph bridge: CircuitFlow stations as LangGraph nodes, and a
LangGraph lane as a factory lane body. The two frameworks meet at one seam.

How the pieces compare:

- **LangGraph** is a graph *runtime*: typed state, nodes (plain functions),
  edges, conditional routing, checkpointing/interrupts. It says nothing
  about what a node *does* — a node is any `state -> updates` callable.
- **CircuitFlow** is what runs *inside* the node: a model client (hosted,
  local, or a CLI coding harness like Claude Code/OpenCode/Codex driven as
  a subprocess), an agent loop, a harness session with brief/tools/exits,
  and a station — a harness session with a role preset (plan/build/
  validate/review…). It says nothing about graph topology.

So the interchange point is exact: a station IS a `work -> result`
callable, and a LangGraph node IS a `state -> updates` callable. This
module adapts between them:

```python
from langgraph.graph import StateGraph, START, END
from circuitflow.langgraph import LaneState, station_node, route_loopback

builder = StateGraph(LaneState)
builder.add_node("build", station_node("build", project="/path/to/repo"))
builder.add_node("validate", station_node("validate", project="/path/to/repo",
                                          loopback=("build", 3)))
builder.add_edge(START, "build")
builder.add_conditional_edges("validate",
                              route_loopback("validate", "build", retries=3,
                                             next_node=END),
                              ["build", END])
builder.add_edge("build", END)
graph = builder.compile()
```

The same graph drops into a factory longform lane unchanged
(`run_lane_graph(graph, ticket)` in an `@factory` body): inside a lane the
node adapters call through the lane's station proxy, so worktrees,
the connection cycle and station memory behave exactly as in the
shortform pipeline. Outside a lane they call the station directly with
the project/model you pass — programming a CLI coding harness as a
LangGraph node is one `station_node("build", model=…)` with a CLI-backed
model behind it.

State convention (the shape the Circuitry factory writer emits): the
ticket envelope rides in `work`; `exit` and `findings` carry the last
station's verdict; `attempts` counts loop-back edges ("validate->build").
All keys are parameters — a graph with its own state shape keeps its
names via `work_key=`/`exit_key=`/….

`langgraph` is an optional extra (`pip install circuitflow[langgraph]`):
importing this module never requires it; building a graph does.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple, Union
from typing import TypedDict

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("langgraph")

class LaneState(TypedDict, total=False):
    """The lane state shape: envelope, last verdict, loop-back counters."""

    work: dict
    exit: str
    findings: str
    attempts: dict


def _end() -> Any:
    try:
        from langgraph.graph import END

        return END
    except Exception:
        return "__end__"


def _state_graph_cls() -> Any:
    try:
        from langgraph.graph import StateGraph
    except ImportError as exc:
        raise CircuitFlowError(
            "langgraph is not installed: pip install 'circuitflow[langgraph]' "
            "(or pip install langgraph)") from exc
    return StateGraph


#: Anything `station_node`/`build_lane_graph` accepts as one step: a role
#: name, a Station (tuned or default), the stations proxy's callable, or
#: any plain `work -> result` function (an @agent/@harness callable, your
#: own code) — the seam is the same.
StepLike = Union[str, Callable[..., Any]]


def _step_key(step: StepLike) -> str:
    role = getattr(step, "role", None)
    if isinstance(role, str) and role:
        return role
    if isinstance(step, str):
        return step
    return getattr(step, "__name__", "step")


def _call_step(step: StepLike, key: str, work: Dict[str, Any],
               project: Optional[Any], model: Any,
               extra_tools: Optional[Iterable[Any]]) -> Any:
    # Inside a factory lane the plant's proxy wins: worktrees, the
    # connection cycle, dispatch and station memory all come with it, and
    # a tuned station resolves by name. Outside a lane the proxy raises
    # and the step runs directly.
    try:
        from .factory import stations as _proxy

        return getattr(_proxy, key)(work)
    except (RuntimeError, AttributeError):
        pass
    if isinstance(step, str):
        from .stations import make_station

        return make_station(step)(work, project=project, model=model,
                                   extra_tools=extra_tools)
    # A Station takes project/model kwargs; a plain callable takes work.
    from .stations import Station

    if isinstance(step, Station):
        return step(work, project=project, model=model, extra_tools=extra_tools)
    return step(work)


def station_node(
    step: StepLike,
    *,
    project: Any = None,
    model: Any = None,
    loopback: Optional[Union[str, Tuple[str, int]]] = None,
    work_key: str = "work",
    exit_key: str = "exit",
    findings_key: str = "findings",
    attempts_key: str = "attempts",
    extra_tools: Optional[Iterable[Any]] = None,
) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    """Adapt one CircuitFlow step into a LangGraph node function.

    The node reads the envelope from `state[work_key]`, runs the station,
    and returns state updates: the envelope merged with the result
    (factory merge semantics — artifacts keyed by station, trail appended,
    reserved keys kept out), the exit op, the findings, and — when
    `loopback=("build", 3)` is given and the exit is `send_back` — the
    incremented `attempts["<key>->build"]` counter the router reads.
    """
    key = _step_key(step)
    edge: Optional[str] = None
    if loopback is not None:
        target = loopback[0] if isinstance(loopback, tuple) else loopback
        edge = "%s->%s" % (key, target)

    def node(state: Dict[str, Any]) -> Dict[str, Any]:
        work: Dict[str, Any] = dict(state.get(work_key) or {})
        result = _call_step(step, key, work, project, model, extra_tools)
        if not isinstance(result, dict):
            result = {"exit": "complete", "result": result}
        exit_name = str(result.get("exit", "complete"))
        attempts: Dict[str, Any] = dict(state.get(attempts_key) or {})
        if edge is not None and exit_name == "send_back":
            attempts[edge] = int(attempts.get(edge, 0)) + 1
        from .factory import merge_station_result

        merged = merge_station_result(work, result, key)
        merged["attempts"] = attempts
        return {
            work_key: merged,
            exit_key: exit_name,
            findings_key: str(result.get("findings", "") or ""),
            attempts_key: attempts,
        }

    node.__name__ = "station_%s" % key
    return node


def route_loopback(
    from_key: str,
    to_key: str,
    *,
    retries: int = 3,
    next_node: Any = None,
    exit_key: str = "exit",
    attempts_key: str = "attempts",
) -> Callable[[Dict[str, Any]], Any]:
    """The conditional router for one loop-back edge (LangGraph's way).

    Returns `to_key` while the last station exited `send_back` and the
    edge's attempts are within the bound; `END` when the bound is
    exhausted or the exit is `give_up`/`error` (the plant triages those,
    as compact does); else `next_node` (END when omitted). Pair with
    `add_conditional_edges(src, route, [to, next])`.
    """
    edge = "%s->%s" % (from_key, to_key)

    def route(state: Dict[str, Any]) -> Any:
        exit_name = str(state.get(exit_key, ""))
        if exit_name in ("give_up", "error"):
            return _end()
        attempts = state.get(attempts_key) or {}
        if exit_name == "send_back":
            return to_key if int(attempts.get(edge, 0)) <= retries else _end()
        return next_node if next_node is not None else _end()

    return route


def stop_or_next(next_node: Any, *, exit_key: str = "exit") -> Callable[[Dict[str, Any]], Any]:
    """Route for a station with no loop-back: END on give_up/error (the
    plant triages), else the next node — compact's stop semantics. The
    plain-station counterpart to `route_loopback`, for hand-written graphs."""
    def route(state: Dict[str, Any]) -> Any:
        if str(state.get(exit_key, "")) in ("give_up", "error"):
            return _end()
        return next_node

    return route


_stop_or_next = stop_or_next


def build_lane_graph(
    steps: Iterable[StepLike],
    *,
    loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None,
    state_cls: Any = None,
    project: Any = None,
    model: Any = None,
    extra_tools: Optional[Iterable[Any]] = None,
) -> Any:
    """Compile a linear lane of CircuitFlow steps as a LangGraph graph.

    `steps` in order; `loopbacks={"validate": "build"}` (or
    `{"validate": ("build", 2)}` for a per-edge bound) becomes conditional
    edges with attempts counters — the same shape the shortform pipeline
    runs. Returns the compiled graph; invoke it via `run_lane_graph` or
    `graph.invoke(state)` with the LaneState keys.
    """
    StateGraph = _state_graph_cls()
    from langgraph.graph import START, END

    step_list = list(steps)
    keys = [_step_key(s) for s in step_list]
    if len(set(keys)) != len(keys):
        raise CircuitFlowError("lane graph station names must be unique: %s" % (keys,))
    builder = StateGraph(state_cls or LaneState)
    edges: Dict[str, Tuple[str, int]] = {}
    for src, spec in (loopbacks or {}).items():
        if isinstance(spec, tuple):
            edges[src] = (spec[0], int(spec[1]))
        else:
            edges[src] = (spec, 3)
    for step, key in zip(step_list, keys):
        builder.add_node(key, station_node(
            step, project=project, model=model, extra_tools=extra_tools,
            loopback=edges.get(key)))
    if keys:
        builder.add_edge(START, keys[0])
    for idx, key in enumerate(keys):
        nxt = keys[idx + 1] if idx + 1 < len(keys) else END
        if key in edges:
            target, retries = edges[key]
            builder.add_conditional_edges(
                key, route_loopback(key, target, retries=retries, next_node=nxt),
                [target, nxt])
        elif idx + 1 < len(keys):
            builder.add_conditional_edges(key, _stop_or_next(nxt), [nxt, END])
        else:
            builder.add_edge(key, nxt)
    return builder.compile()


def run_lane_graph(graph: Any, ticket: Dict[str, Any], *,
                   work_key: str = "work") -> Dict[str, Any]:
    """Run a compiled lane graph over one ticket envelope; return the
    final envelope WITH its exit restored (the merged work excludes it,
    but the plant routes on it — give_up/error/send_back-exhausted must
    survive the lane boundary to Triage). The longform-lane one-liner:

        @factory(board="local", gate="human")
        def release(ticket, stations):
            return run_lane_graph(lane_graph, ticket)
    """
    final = graph.invoke({work_key: ticket, "exit": "", "findings": "", "attempts": {}})
    if isinstance(final, dict) and isinstance(final.get(work_key), dict):
        return {**final[work_key], "exit": final.get("exit") or "complete"}
    return dict(ticket)
