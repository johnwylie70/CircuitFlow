"""The OpenAI Agents SDK bridge: CircuitFlow stations as SDK agents'
tools, sequenced by code — the code-orchestrated form of the SDK.

How the pieces compare:

- **OpenAI Agents SDK** primitives are *agents* (an LLM loop with
  instructions/tools/handoffs) and *tools* (functions the LLM calls).
  Its default composition is LLM-routed (handoffs), where the model
  decides the walk — the opposite of a factory lane's deterministic
  pipeline, so this bridge generates only the SDK's code-orchestrated
  form: your code sequences `Runner.run` calls, nothing is handed off.
- **CircuitFlow** runs *inside* the tool: a station is a
  `work -> result` callable, exposed as a zero-argument function tool
  (`run_<station>`) that reads the envelope from the run context,
  calls the station (through the plant's proxy inside a lane), stashes
  the result in the context, and returns it as JSON. The bridge runner
  reads the result from the context — the LLM's paraphrase never
  decides the factory's routing.

```python
from circuitflow.openai_agents import run_lane_agents, station_agent

build_agent = station_agent("build")
validate_agent = station_agent(
    "validate",
    instructions="You are the validate station. Call run_validate exactly "
                 "once, then reply with only its JSON.",   # yours to edit
)
lane_agents = [build_agent, validate_agent]

@factory(board="local", gate="human", name="release")
def release_lane(ticket):
    return run_lane_agents(lane_agents, ticket,
                           loopbacks={"validate": ("build", 3)})
```

The short form is `build_lane_agents([...])` — the same agents assembled
for you. Models: the agents need an SDK model (the SDK default —
`OPENAI_API_KEY` — or one you pass as `agent_model=`/`model=`, or set
once with `set_default_model(...)`); the STATIONS themselves always run
on their CircuitFlow models (the tool calls the station, not an LLM).

Loop-back semantics are the shared ones: within-bound `send_back`
routes to the target agent, exhaustion and `give_up`/`error` end the
lane with the exit restored for the plant to triage.

`openai-agents` is an optional extra (`pip install
circuitflow[openai]`): importing this module never requires it;
building or running agents does.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("openai_agents")

_DEFAULT_MODEL: Any = None


def _framework() -> Any:
    try:
        import agents  # noqa: F401

        return agents
    except Exception as exc:
        raise CircuitFlowError(
            "openai-agents is not installed: pip install 'circuitflow[openai]' "
            "(or pip install openai-agents)") from exc


def set_default_model(model: Any) -> None:
    """Set the SDK model every station agent runs under when none is
    passed per-call (e.g. a LiteLLM/custom model, or a test fake).
    `None` clears it (the SDK's own default resolution applies)."""
    global _DEFAULT_MODEL
    _DEFAULT_MODEL = model


def _parse_loopback(loopback: Optional[Union[str, Tuple[str, int]]],
                    station: str) -> Tuple[Optional[str], Optional[str], int]:
    if loopback is None:
        return None, None, 0
    target = loopback[0] if isinstance(loopback, tuple) else loopback
    retries = int(loopback[1]) if isinstance(loopback, tuple) and len(loopback) > 1 else 3
    return str(target), "%s->%s" % (station, target), retries


def stash_result(ctx: Any, result: Any) -> str:
    """Record a station result on the run context and return it as the
    tool's JSON text. The editable tool functions in generated longform
    code call this after their station call — one line, so the body
    stays a readable station call the user can customize around."""
    if not isinstance(result, dict):
        result = {"exit": "complete", "result": result}
    context = ctx.context if isinstance(getattr(ctx, "context", None), dict) else {}
    context["last_result"] = result
    return json.dumps(result, default=str)


def station_tool(step: Any, *, project: Any = None, model: Any = None,
                 extra_tools: Optional[Iterable[Any]] = None,
                 key: Optional[str] = None) -> Any:
    """Adapt one CircuitFlow step into an Agents SDK function tool.

    The tool takes no arguments (the envelope rides the run context, so
    the model cannot distort it): it runs the station on
    `ctx.context["work"]`, stashes the result dict at
    `ctx.context["last_result"]` for the bridge runner, and returns it
    as JSON text for the agent."""
    agents = _framework()
    from .langgraph import _call_step, _step_key

    station_key = key or _step_key(step)

    async def _run_station(ctx: Any) -> str:
        context = ctx.context if isinstance(getattr(ctx, "context", None), dict) else {}
        work: Dict[str, Any] = dict(context.get("work") or {})
        result = _call_step(step, station_key, work, project, model, extra_tools)
        return stash_result(ctx, result)

    # The SDK recognizes the context parameter by its RunContextWrapper
    # annotation; under `from __future__ import annotations` the string
    # form would misread `ctx` as a tool argument, so set the real type.
    _run_station.__annotations__["ctx"] = agents.RunContextWrapper[Any]
    _run_station.__name__ = "run_%s" % station_key
    _run_station.__doc__ = (
        "Run the %s station on the current ticket envelope exactly once "
        "and return its result JSON." % station_key)
    return agents.function_tool(
        _run_station,
        name_override="run_%s" % station_key,
        description_override=(
            "Run the %s station on the current ticket envelope exactly "
            "once and return its result JSON." % station_key))


def station_agent(step: Any, *, key: Optional[str] = None,
                  instructions: Optional[str] = None,
                  agent_model: Any = None, project: Any = None,
                  station_model: Any = None,
                  extra_tools: Optional[Iterable[Any]] = None) -> Any:
    """Build the SDK Agent for one station: its only tool is the station
    itself, its instructions say to call that tool once and reply with
    only the JSON. `agent_model` is the SDK model for the agent loop
    (falls back to `set_default_model(...)`, else the SDK default);
    `station_model` is the CircuitFlow model the station runs on."""
    agents = _framework()
    from .langgraph import _step_key

    station_key = key or _step_key(step)
    if instructions is None:
        instructions = (
            "You are the %s station. Call run_%s exactly once, then reply "
            "with only the JSON object it returns." % (station_key, station_key))
    return agents.Agent(
        name=station_key,
        instructions=instructions,
        tools=[station_tool(step, project=project, model=station_model,
                            extra_tools=extra_tools, key=station_key)],
        model=agent_model if agent_model is not None else _DEFAULT_MODEL)


def build_lane_agents(steps: Iterable[Any], *, project: Any = None,
                      station_model: Any = None, agent_model: Any = None,
                      extra_tools: Optional[Iterable[Any]] = None) -> List[Any]:
    """Assemble a linear lane of CircuitFlow steps as SDK agents — one
    `station_agent` per step, in order. Sequence them with
    `run_lane_agents` (the loop-back bounds live there)."""
    from .langgraph import _step_key

    step_list = list(steps)
    keys = [_step_key(s) for s in step_list]
    if len(set(keys)) != len(keys):
        raise CircuitFlowError("lane agent names must be unique: %s" % (keys,))
    return [station_agent(step, key=key, project=project,
                          station_model=station_model, agent_model=agent_model,
                          extra_tools=extra_tools)
            for step, key in zip(step_list, keys)]


def _result_from_output(final_output: Any, context: Dict[str, Any]) -> Dict[str, Any]:
    result = context.get("last_result")
    if isinstance(result, dict):
        return result
    if isinstance(final_output, dict):
        return final_output
    if isinstance(final_output, str) and final_output.strip():
        try:
            parsed = json.loads(final_output)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return {"exit": "error", "reason": "station agent produced no result"}


async def _run_lane_async(agents_list: List[Any], ticket: Dict[str, Any], *,
                          loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]],
                          model: Any,
                          on_event: Optional[Callable[[Dict[str, Any]], Any]]) -> Dict[str, Any]:
    sdk = _framework()
    from .factory import merge_station_result
    from .graphrunner import _board_trail

    edges: Dict[str, Tuple[str, int]] = {}
    for src, spec in (loopbacks or {}).items():
        edges[src] = (spec[0], int(spec[1])) if isinstance(spec, tuple) else (spec, 3)
    index = {getattr(a, "name", str(i)): i for i, a in enumerate(agents_list)}
    work: Dict[str, Any] = dict(ticket)
    attempts: Dict[str, Any] = {}
    exit_name = "complete"
    findings = ""
    idx = 0
    run_model = model if model is not None else _DEFAULT_MODEL
    while idx < len(agents_list):
        agent = agents_list[idx]
        key = str(getattr(agent, "name", "step_%d" % idx))
        context: Dict[str, Any] = {"work": work, "last_result": None}
        try:
            run_kwargs: Dict[str, Any] = {"context": context, "max_turns": 6}
            if run_model is not None:
                run_kwargs["run_config"] = sdk.RunConfig(model=run_model)
            sdk_result = await sdk.Runner.run(agent, "Run the station now.", **run_kwargs)
            result = _result_from_output(getattr(sdk_result, "final_output", None), context)
        except Exception as exc:  # noqa: BLE001 - a failed station is an error exit, not a lost ticket
            _log.debug("station agent %s failed: %s", key, exc)
            result = {"exit": "error", "reason": "%s: %s" % (type(exc).__name__, exc)}
        if not isinstance(result, dict):
            result = {"exit": "complete", "result": result}
        exit_name = str(result.get("exit", "complete"))
        findings = str(result.get("findings", "") or "")
        work = merge_station_result(work, result, key)
        target, edge, retries = _parse_loopback(
            (edges[key][0], edges[key][1]) if key in edges else None, key)
        if edge is not None and exit_name == "send_back":
            attempts[edge] = int(attempts.get(edge, 0)) + 1
        record = {"event": "node", "node": key, "exit": exit_name,
                  "type": "", "at": time.time()}
        _board_trail(record, ticket.get("id") if isinstance(ticket, dict) else None)
        if on_event is not None:
            on_event({**record, "raw": result})
        if exit_name in ("give_up", "error"):
            break
        if exit_name == "send_back":
            if target is not None and int(attempts.get(edge or "", 0)) <= retries and target in index:
                idx = index[target]
                continue
            break  # exhausted or no loop-back: the plant triages on this exit
        idx += 1
    return {"work": work, "exit": exit_name, "findings": findings, "attempts": attempts}


async def arun_lane_agents(agents: Iterable[Any], ticket: Dict[str, Any], *,
                           loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None,
                           model: Any = None,
                           on_event: Optional[Callable[[Dict[str, Any]], Any]] = None) -> Dict[str, Any]:
    """Await a lane of station agents over one envelope (async caller's form)."""
    from .graphrunner import default_from_state

    final = await _run_lane_async(list(agents), ticket, loopbacks=loopbacks,
                                  model=model, on_event=on_event)
    return default_from_state(final, ticket)


def run_lane_agents(agents: Iterable[Any], ticket: Dict[str, Any], *,
                    loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None,
                    model: Any = None,
                    on_event: Optional[Callable[[Dict[str, Any]], Any]] = None) -> Dict[str, Any]:
    """Sequence station agents over one ticket envelope, code-orchestrated:
    each agent runs in turn (its tool result rides the run context, never
    the model's paraphrase), `send_back` routes within its loop-back
    bound, exhaustion/`give_up`/`error` end the lane with the exit
    restored. The longform-lane one-liner:

        @factory(board="local", gate="human")
        def release(ticket):
            return run_lane_agents(lane_agents, ticket,
                                   loopbacks={"validate": ("build", 3)})
    """
    from .graphrunner import run_graph

    agents_list = list(agents)

    async def invoke(state: Dict[str, Any]) -> Dict[str, Any]:
        work = state.get("work") if isinstance(state, dict) else None
        return await _run_lane_async(
            agents_list, work if isinstance(work, dict) else ticket,
            loopbacks=loopbacks, model=model, on_event=on_event)

    return run_graph(agents_list, ticket, invoke=invoke)


__all__ = ["station_tool", "station_agent", "build_lane_agents",
           "run_lane_agents", "arun_lane_agents", "set_default_model", "stash_result"]
