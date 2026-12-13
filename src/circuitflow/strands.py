"""The Strands bridge: CircuitFlow stations as Strands graph nodes, and
a Strands graph as a factory lane body. The BeeAI bridge's sibling —
same seam, Strands' graph idiom (graph-only, no agents involved).

How the pieces compare:

- **Strands graphs** (`GraphBuilder`) are directed graphs whose nodes
  are executors — agents or `MultiAgentBase` instances — wired with
  edges, optionally gated by conditions on the graph state / invocation
  state. Execution is dependency-driven and cyclic graphs are legal.
- **CircuitFlow** runs *inside* the node, exactly as with the other
  bridges: a station is a `work -> result` callable. This module's
  `StationExecutor` is a `MultiAgentBase` whose invocation runs one
  station on the envelope in the invocation state, merges the result
  (lib-owned `merge_station_result` semantics), and records the exit;
  edge conditions (`station_proceeds` / `station_looped_back`) route
  on it.

```python
from strands.multiagent.graph import GraphBuilder

from circuitflow import stations
from circuitflow.strands import StationExecutor, run_lane_workflow, station_looped_back, station_proceeds


class ValidateNode(StationExecutor):
    def __init__(self):
        super().__init__("validate", loopback=("build", 3))

    def run_station(self, work):
        return stations.validate(work)  # yours to customize


builder = GraphBuilder()
builder.add_node(StationExecutor("build"), node_id="build")
builder.add_node(ValidateNode(), node_id="validate")
builder.set_entry_point("build")
builder.add_edge("build", "validate", condition=station_proceeds("build"))
builder.add_edge("validate", "build", condition=station_looped_back("validate", "build", 3))
builder.add_edge("validate", "review", condition=station_proceeds("validate", has_loopback=True))
lane_graph = builder.build()  # (with a review node added likewise)
```

The short form is `build_lane_workflow([...], loopbacks={...})` — the
same graph assembled for you. Either way the graph drops into a
factory lane unchanged (`run_lane_workflow(graph, ticket)` in an
`@factory` body): inside a lane the executors call through the plant's
station proxy, so worktrees, the connection cycle and station memory
behave as in the shortform pipeline.

State convention: the lane state rides in the graph's invocation state
dict — the envelope in `work`, `exit`/`findings`/`attempts` beside it.
Loop-back routing mirrors the other bridges: `send_back` within the
bound traverses the loop-back edge, exhaustion and `give_up`/`error`
traverse no edge (the walk ends; the plant triages on the restored
exit), everything else takes the proceed edge onward.

`strands-agents` is an optional extra (`pip install
circuitflow[strands]`): importing this module never requires it;
building or running a graph does.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterable, Optional, Tuple, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("strands")

#: The route that ends the walk: no edge condition matches, so the
#: graph completes with the exit the stopping station left in state.
END = "__end__"

_EXECUTOR_CLS: Any = None


def _framework() -> Any:
    try:
        from strands.multiagent.base import MultiAgentBase, MultiAgentResult, NodeResult, Status
        from strands.multiagent.graph import GraphBuilder
    except Exception as exc:
        raise CircuitFlowError(
            "strands-agents is not installed: pip install 'circuitflow[strands]' "
            "(or pip install strands-agents)") from exc
    return GraphBuilder, MultiAgentBase, MultiAgentResult, NodeResult, Status


def route_for_exit(exit_name: str, *, loopback_target: Optional[str] = None,
                   within_bound: bool = True,
                   next_name: Optional[str] = None) -> str:
    """The route one station's exit takes — the loop-back semantics
    every bridge shares: within-bound `send_back` names the loop-back
    target, exhaustion and give_up/error end the walk, anything else
    names the next station (END when none)."""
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


def apply_station_result(state: Dict[str, Any], result: Any, station: str, *,
                         loopback: Optional[Union[str, Tuple[str, int]]] = None,
                         work_key: str = "work", exit_key: str = "exit",
                         findings_key: str = "findings",
                         attempts_key: str = "attempts") -> str:
    """Thread one station result through the lane state dict (in place)
    and return the exit name.

    The editable-executor companion to `merge_station_result`: merges
    the envelope (artifacts keyed by station, trail appended), counts
    the loop-back attempt, and writes `work`/`exit`/`findings`/
    `attempts` onto the state the edge conditions read. Generated
    longform executors call this from `run_station`'s result handling
    (the base `StationExecutor.invoke_async` does it for you); the
    merge/attempts semantics stay lib-owned, identical across dialects."""
    if not isinstance(result, dict):
        result = {"exit": "complete", "result": result}
    exit_name = str(result.get("exit", "complete"))
    _target, edge, retries = _parse_loopback(loopback, station)
    attempts: Dict[str, Any] = dict(state.get(attempts_key) or {})
    if edge is not None and exit_name == "send_back":
        attempts[edge] = int(attempts.get(edge, 0)) + 1
    from .factory import merge_station_result

    work: Dict[str, Any] = dict(state.get(work_key) or {})
    state[work_key] = merge_station_result(work, result, station)
    state[exit_key] = exit_name
    state[findings_key] = str(result.get("findings", "") or "")
    state[attempts_key] = attempts
    return exit_name


def station_proceeds(station: str, *, has_loopback: bool = False,
                     exit_key: str = "exit") -> Callable[..., bool]:
    """The edge condition for "this station finished and the walk moves
    on": the exit is not give_up/error, and — when the station has a
    loop-back — not send_back (that exit belongs to the loop-back edge,
    or ends the walk when exhausted)."""
    def proceeds(state: Any, *, invocation_state: Dict[str, Any]) -> bool:
        exit_name = str(invocation_state.get(exit_key, "") or "")
        if exit_name in ("give_up", "error"):
            return False
        if has_loopback and exit_name == "send_back":
            return False
        return True

    proceeds.__name__ = "proceeds_%s" % station
    return proceeds


def station_looped_back(station: str, target: str, retries: int = 3, *,
                        attempts_key: str = "attempts",
                        exit_key: str = "exit") -> Callable[..., bool]:
    """The edge condition for a loop-back: the station exited send_back
    and the attempt count for `<station>-><target>` is within bound."""
    edge = "%s->%s" % (station, target)

    def looped_back(state: Any, *, invocation_state: Dict[str, Any]) -> bool:
        if str(invocation_state.get(exit_key, "") or "") != "send_back":
            return False
        attempts = invocation_state.get(attempts_key) or {}
        return int(attempts.get(edge, 0)) <= retries

    looped_back.__name__ = "looped_back_%s" % station
    return looped_back


def routed_to(label: str, *, key: str = "route") -> Callable[..., bool]:
    """An edge condition for workflow graphs: traverse when the source
    executor left `invocation_state[key] == label` (condition/switch
    steps set their route there). The workflow-writer's condition
    edges use this; factory lanes use station_proceeds/station_looped_back."""
    def routed(state: Any, *, invocation_state: Dict[str, Any]) -> bool:
        return invocation_state.get(key) == label

    routed.__name__ = "routed_%s" % label
    return routed


def _executor_cls() -> Any:
    global _EXECUTOR_CLS
    if _EXECUTOR_CLS is not None:
        return _EXECUTOR_CLS
    _GraphBuilder, MultiAgentBase, MultiAgentResult, NodeResult, Status = _framework()

    class StationExecutor(MultiAgentBase):
        """A Strands graph node executor that runs one CircuitFlow
        station per invocation. Subclass it and override `run_station`
        (work -> result) to customize; the base class handles the
        invocation-state merge and the MultiAgentResult envelope."""

        def __init__(self, station: str, step: Any = None, *,
                     loopback: Optional[Union[str, Tuple[str, int]]] = None,
                     project: Any = None, model: Any = None,
                     extra_tools: Optional[Iterable[Any]] = None,
                     work_key: str = "work", exit_key: str = "exit",
                     findings_key: str = "findings",
                     attempts_key: str = "attempts") -> None:
            super().__init__()
            self.id = station
            self.station = station
            self._step = step
            self._loopback = loopback
            self._project = project
            self._model = model
            self._extra_tools = extra_tools
            self._keys = {"work_key": work_key, "exit_key": exit_key,
                          "findings_key": findings_key, "attempts_key": attempts_key}

        def run_station(self, work: Dict[str, Any]) -> Any:
            from .langgraph import _call_step

            return _call_step(self._step if self._step is not None else self.station,
                              self.station, work, self._project, self._model,
                              self._extra_tools)

        def _result(self) -> Any:
            return MultiAgentResult(
                status=Status.COMPLETED,
                results={self.station: NodeResult(
                    result=MultiAgentResult(status=Status.COMPLETED),
                    status=Status.COMPLETED)})

        async def invoke_async(self, task: Any, invocation_state: Any = None, **kwargs: Any) -> Any:
            state: Dict[str, Any] = invocation_state if isinstance(invocation_state, dict) else {}
            work: Dict[str, Any] = dict(state.get(self._keys["work_key"]) or {})
            result = self.run_station(work)
            apply_station_result(state, result, self.station,
                                 loopback=self._loopback, **self._keys)
            return self._result()

    StationExecutor.__module__ = __name__
    _EXECUTOR_CLS = StationExecutor
    return StationExecutor


def __getattr__(name: str) -> Any:
    # `StationExecutor` is a real class for hand-written graphs
    # (`class ValidateNode(StationExecutor)`), built lazily: its
    # MultiAgentBase base rides with the extra.
    if name == "StationExecutor":
        return _executor_cls()
    raise AttributeError(name)


def station_executor(step: Any, *, project: Any = None, model: Any = None,
                     loopback: Optional[Union[str, Tuple[str, int]]] = None,
                     extra_tools: Optional[Iterable[Any]] = None,
                     work_key: str = "work", exit_key: str = "exit",
                     findings_key: str = "findings",
                     attempts_key: str = "attempts") -> Any:
    """Adapt one CircuitFlow step into a Strands graph node executor."""
    from .langgraph import _step_key

    cls = _executor_cls()
    return cls(_step_key(step), step, loopback=loopback, project=project,
               model=model, extra_tools=extra_tools, work_key=work_key,
               exit_key=exit_key, findings_key=findings_key,
               attempts_key=attempts_key)


def build_lane_workflow(steps: Iterable[Any], *,
                        loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None,
                        name: str = "lane", project: Any = None, model: Any = None,
                        extra_tools: Optional[Iterable[Any]] = None,
                        work_key: str = "work", exit_key: str = "exit",
                        findings_key: str = "findings",
                        attempts_key: str = "attempts") -> Any:
    """Assemble a linear lane of CircuitFlow steps as a Strands Graph.

    `steps` in order; `loopbacks={"validate": "build"}` (or
    `{"validate": ("build", 2)}`) becomes a conditioned loop-back edge
    with attempts counters — the same shape the shortform pipeline
    runs. Returns the graph; invoke it via `run_lane_workflow`."""
    GraphBuilder, _Base, _Result, _NodeResult, _Status = _framework()
    from .langgraph import _step_key

    step_list = list(steps)
    keys = [_step_key(s) for s in step_list]
    if len(set(keys)) != len(keys):
        raise CircuitFlowError("lane workflow station names must be unique: %s" % (keys,))
    edges_map: Dict[str, Tuple[str, int]] = {}
    for src, spec in (loopbacks or {}).items():
        edges_map[src] = (spec[0], int(spec[1])) if isinstance(spec, tuple) else (spec, 3)
    builder = GraphBuilder()
    for step_obj, key in zip(step_list, keys):
        builder.add_node(
            station_executor(step_obj, project=project, model=model,
                             extra_tools=extra_tools, loopback=edges_map.get(key),
                             work_key=work_key, exit_key=exit_key,
                             findings_key=findings_key, attempts_key=attempts_key),
            node_id=key)
    if keys:
        builder.set_entry_point(keys[0])
    for idx, key in enumerate(keys):
        nxt = keys[idx + 1] if idx + 1 < len(keys) else None
        if key in edges_map:
            target, retries = edges_map[key]
            builder.add_edge(key, target,
                             condition=station_looped_back(key, target, retries,
                                                           attempts_key=attempts_key,
                                                           exit_key=exit_key))
        if nxt is not None:
            builder.add_edge(key, nxt,
                             condition=station_proceeds(key, has_loopback=key in edges_map,
                                                        exit_key=exit_key))
    try:
        builder.set_graph_id(name)
    except Exception:  # noqa: BLE001 - naming is cosmetic
        pass
    builder.set_max_node_executions(max(100, len(keys) * 20))
    return builder.build()


def _fresh_graph(graph: Any) -> Any:
    try:
        import copy

        from strands.multiagent.graph import Graph, GraphEdge, GraphNode

        nodes = {nid: GraphNode(node_id=nid, executor=copy.deepcopy(node.executor))
                 for nid, node in graph.nodes.items()}
        edges = {GraphEdge(from_node=nodes[e.from_node.node_id],
                           to_node=nodes[e.to_node.node_id],
                           condition=e.condition)
                 for e in graph.edges}
        entry = {nodes[n.node_id] for n in graph.entry_points}
        return Graph(nodes=nodes, edges=edges, entry_points=entry,
                     max_node_executions=getattr(graph, "max_node_executions", None),
                     execution_timeout=getattr(graph, "execution_timeout", None),
                     node_timeout=getattr(graph, "node_timeout", None),
                     reset_on_revisit=getattr(graph, "reset_on_revisit", False),
                     id=getattr(graph, "id", None))
    except Exception:  # noqa: BLE001 - a graph that cannot rebuild runs as handed
        return graph


async def _run_graph_async(graph: Any, ticket: Dict[str, Any], *,
                           on_event: Optional[Callable[[Dict[str, Any]], Any]],
                           work_key: str, exit_key: str,
                           findings_key: str, attempts_key: str) -> Dict[str, Any]:
    _framework()
    from .graphrunner import _board_trail

    # A Strands Graph instance carries per-invocation execution state
    # (graph state, node statuses), so concurrent lanes must never share
    # one: rebuild a fresh graph (new GraphNode wrappers around copied
    # executors) per ticket. Deepcopying the graph itself fails
    # (GraphNode.__hash__ during reconstruction) — live-caught by the
    # serve matrix, where a shared graph dropped a loop-back edge.
    graph = _fresh_graph(graph)
    state: Dict[str, Any] = {work_key: dict(ticket), exit_key: "",
                             findings_key: "", attempts_key: {}}
    result = graph.invoke_async("run lane", invocation_state=state)
    if _is_awaitable(result):
        await result
    record = {"event": "node", "node": "", "exit": str(state.get(exit_key, "") or ""),
              "type": "strands", "at": time.time()}
    _board_trail(record, ticket.get("id") if isinstance(ticket, dict) else None)
    if on_event is not None:
        on_event({**record, "raw": state})
    return state


def _is_awaitable(value: Any) -> bool:
    import inspect

    return inspect.isawaitable(value)


async def arun_lane_workflow(graph: Any, ticket: Dict[str, Any], *,
                             on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                             work_key: str = "work", exit_key: str = "exit",
                             findings_key: str = "findings",
                             attempts_key: str = "attempts") -> Dict[str, Any]:
    """Await a Strands graph over one envelope (the async caller's form)."""
    from .graphrunner import default_from_state

    final = await _run_graph_async(
        graph, ticket, on_event=on_event, work_key=work_key, exit_key=exit_key,
        findings_key=findings_key, attempts_key=attempts_key)
    return default_from_state(final, ticket, work_key=work_key, exit_key=exit_key,
                              findings_key=findings_key, attempts_key=attempts_key)


def run_lane_workflow(graph: Any, ticket: Dict[str, Any], *,
                      on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                      work_key: str = "work", exit_key: str = "exit",
                      findings_key: str = "findings",
                      attempts_key: str = "attempts") -> Dict[str, Any]:
    """Run a Strands graph over one ticket envelope; return the final
    envelope WITH its exit restored (the plant routes on it). The
    longform-lane one-liner:

        @factory(board="local", gate="human")
        def release(ticket):
            return run_lane_workflow(lane_graph, ticket)
    """
    from .graphrunner import run_graph

    async def invoke(state: Dict[str, Any]) -> Dict[str, Any]:
        work = state.get(work_key) if isinstance(state, dict) else None
        return await _run_graph_async(
            graph, work if isinstance(work, dict) else ticket, on_event=on_event,
            work_key=work_key, exit_key=exit_key, findings_key=findings_key,
            attempts_key=attempts_key)

    return run_graph(graph, ticket, invoke=invoke, work_key=work_key,
                     exit_key=exit_key, findings_key=findings_key,
                     attempts_key=attempts_key)


__all__ = ["station_executor", "StationExecutor", "apply_station_result",
           "station_proceeds", "station_looped_back", "routed_to", "route_for_exit",
           "build_lane_workflow", "run_lane_workflow", "arun_lane_workflow", "END"]
