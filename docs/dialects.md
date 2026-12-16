# Framework dialects

CircuitFlow runs plain Python natively, and also interoperates with major workflow and agent frameworks. You can:

1. **Drop any external graph into a factory lane** using `run_graph(...)` or a dialect bridge
2. **Use CircuitFlow stations (`@station`, `@harness`, CLI coding agents) as nodes** inside your existing framework graph
3. **Export Studio designs** directly into your preferred framework dialect with two-way sync

Every dialect keeps CircuitFlow's board, intake, manager, worktrees, human gate, and post-gate steps around the lane while letting the framework run the lane body.

---

## Generic graph runner (`run_graph`)

For any graph object exposing `invoke`, `ainvoke`, `run`, `run_async`, or a streaming interface, wrap it with `run_graph`:

```python
from circuitflow import factory, run_graph


@factory(board="local", gate="human", name="release")
def release_lane(ticket):
    return run_graph(my_graph, ticket)


release = release_lane   # call release.serve()
```

`run_graph` bridges sync lanes and async graphs, maps ticket envelopes in and out (customize with `to_state=`, `from_state=`, `invoke=`), and forwards streaming chunks to `on_event=` and the ticket's board trail.

---

## LangGraph

Install the extra: `pip install circuitflow[langgraph]`

- **Short form:** `build_lane_graph` and `run_lane_graph` assemble the `StateGraph` automatically from station names and `loopbacks`.
- **Long form (hand-written):** Mix custom LangGraph nodes, checkpointers, and `Send` fan-out freely with `station_node` and `route_loopback`:

```python
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from circuitflow import factory, merge_station_result, stations
from circuitflow.langgraph import route_loopback, station_node


class ReleaseState(TypedDict, total=False):
    work: dict
    exit: str
    findings: str
    attempts: dict


def score_risk(state):
    return {"work": {**state["work"], "risk": "high"}}


def step_build(state):
    result = stations.build(state["work"])
    return {
        "work": merge_station_result(state["work"], result, "build"),
        "exit": result.get("exit", "complete"),
        "findings": result.get("findings", ""),
    }


def step_validate(state):
    result = stations.validate(state["work"])
    attempts = dict(state["attempts"])
    if result.get("exit") == "send_back":
        attempts["validate->build"] = attempts.get("validate->build", 0) + 1
    return {
        "work": merge_station_result(state["work"], result, "validate"),
        "exit": result.get("exit", "complete"),
        "findings": result.get("findings", ""),
        "attempts": attempts,
    }


builder = StateGraph(ReleaseState)
builder.add_node("plan", station_node("plan"))
builder.add_node("risk", score_risk)
builder.add_node("build", step_build)
builder.add_node("validate", step_validate)
builder.add_edge(START, "plan")
builder.add_edge("plan", "risk")
builder.add_edge("risk", "build")
builder.add_conditional_edges(
    "validate",
    route_loopback("validate", "build", retries=3, next_node=END),
    ["build", END],
)
lane_graph = builder.compile()


@factory(board="local", gate="human", name="release")
def release_lane(ticket, stations):
    final = lane_graph.invoke({"work": ticket, "exit": "", "findings": "", "attempts": {}})
    return {**final["work"], "exit": final["exit"] or "complete"}


release = release_lane
```

Outside a factory lane, pass `project=` and `model=` directly to `station_node(...)` to run a CLI coding harness as a standalone LangGraph node.

---

## Google ADK

Install the extra: `pip install circuitflow[adk]`

Short form uses `build_lane_workflow` and `run_lane_workflow`. Long form uses `@node` functions over `ctx.state` with `station_event`:

```python
from google.adk.workflow import DEFAULT_ROUTE, START, Edge, Workflow, node

from circuitflow import stations
from circuitflow.adk import END_ROUTE, end_node, station_event


@node(name="validate")
async def step_validate(ctx):
    result = stations.validate(ctx.state["work"])
    return station_event(ctx, result, "validate", loopback=("build", 3))


end = end_node()

lane_workflow = Workflow(
    name="release",
    edges=[
        (START, step_build),
        Edge(from_node=step_build, to_node=step_validate, route=DEFAULT_ROUTE),
        Edge(from_node=step_build, to_node=end, route=END_ROUTE),
        Edge(from_node=step_validate, to_node=step_build, route="build"),
        Edge(from_node=step_validate, to_node=end, route=END_ROUTE),
    ],
)
```

`run_lane_workflow(lane_workflow, ticket)` executes the workflow inside an in-memory ADK session per ticket.

---

## Microsoft Agent Framework

Install the extra: `pip install circuitflow[maf]`

Short form uses `build_lane_workflow` and `run_lane_workflow`. Long form subclasses `Executor` with `@handler` methods that thread a `LaneMessage` through `station_message` and `station_should_send`:

```python
from agent_framework import Executor, WorkflowContext, handler

from circuitflow import factory, stations
from circuitflow.maf import LaneMessage, run_lane_workflow, station_message, station_should_send


class ValidateExecutor(Executor):
    @handler
    async def validate(self, msg: LaneMessage, ctx: WorkflowContext[LaneMessage, LaneMessage]) -> None:
        result = stations.validate(msg.work)
        out = station_message(msg, result, "validate", loopback=("build", 3))
        if station_should_send(out, loopback=("build", 3)):
            await ctx.send_message(out)
        else:
            await ctx.yield_output(out)
```

The short form wires the executors and switch-case loop-back edges for you:

```python
from circuitflow import factory
from circuitflow.maf import build_lane_workflow, run_lane_workflow

lane_workflow = build_lane_workflow(["build", "validate"], loopbacks={"validate": ("build", 3)})


@factory(board="local", gate="human", name="release")
def release_lane(ticket):
    return run_lane_workflow(lane_workflow, ticket)
```

`LaneMessage` carries the envelope, exit, findings, and loop-back attempt counts across the graph.

---

## OpenAI Agents SDK

Install the extra: `pip install circuitflow[openai]`

Short form uses `build_lane_agents` and `run_lane_agents`. Long form defines one `station_agent` per step — its tool runs the station, and the stations are sequenced in code through `run_lane_agents` (no handoffs):

```python
from circuitflow import factory
from circuitflow.openai_agents import run_lane_agents, station_agent

build_agent = station_agent("build")
validate_agent = station_agent(
    "validate",
    instructions="You are the validate station. Call run_validate exactly "
                 "once, then reply with only its JSON.",
)
lane_agents = [build_agent, validate_agent]


@factory(board="local", gate="human", name="release")
def release_lane(ticket):
    return run_lane_agents(lane_agents, ticket,
                           loopbacks={"validate": ("build", 3)})
```

The short form assembles the same agents from station names:

```python
from circuitflow.openai_agents import build_lane_agents, run_lane_agents

lane_agents = build_lane_agents(["build", "validate"])
```

Agents run on an SDK model (`OPENAI_API_KEY`, `agent_model=`, or `set_default_model(...)`); the stations still run on their CircuitFlow model bindings.

---

## IBM BeeAI

Install the extra: `pip install circuitflow[beeai]` (requires Python `>=3.11,<3.14`)

Short form uses `build_lane_workflow` and `run_lane_workflow`. Long form uses step functions routing by returned step name via `apply_station_result`:

```python
from beeai_framework.workflows import Workflow

from circuitflow import stations
from circuitflow.beeai import LaneState, apply_station_result


def step_validate(state):
    result = stations.validate(state.work)
    return apply_station_result(state, result, "validate", loopback=("build", 3))


lane_workflow = Workflow(schema=LaneState, name="release")
lane_workflow.add_step("build", step_build)
lane_workflow.add_step("validate", step_validate)
```

---

## CrewAI

Install the extra: `pip install circuitflow[crewai]` (requires Python `>=3.10,<3.14`)

Short form uses `build_lane_workflow` and `run_lane_workflow`. Long form subclasses `Flow[LaneState]` with `@router` methods:

```python
from crewai.flow.flow import Flow, router, start

from circuitflow import stations
from circuitflow.crewai import LaneState, apply_station_result


class ReleaseFlow(Flow[LaneState]):
    @start()
    @router("to_build")
    def build(self):
        result = stations.build(self.state.work)
        return apply_station_result(self.state, result, "build", next_name="validate")

    @router("to_validate")
    def validate(self):
        result = stations.validate(self.state.work)
        return apply_station_result(self.state, result, "validate", loopback=("build", 3))


lane_flow = ReleaseFlow()
```

---

## LlamaIndex Workflows

Install the extra: `pip install circuitflow[llama]`

Short form uses `build_lane_workflow` and `run_lane_workflow`. Long form subclasses `Workflow` with `@step` methods routing by event type:

```python
from workflows import Workflow, step
from workflows.events import StopEvent

from circuitflow import stations
from circuitflow.llama import apply_station_result, lane_event_cls

BuildEvent = lane_event_cls("build")
ValidateEvent = lane_event_cls("validate")
EVENTS = {"build": BuildEvent, "validate": ValidateEvent}


class ReleaseWorkflow(Workflow):
    @step
    async def step_validate(self, ev: ValidateEvent) -> BuildEvent | StopEvent:
        result = stations.validate(ev.work)
        return apply_station_result(ev, result, "validate", events=EVENTS, loopback=("build", 3))
```

---

## Strands

Install the extra: `pip install circuitflow[strands]`

Short form uses `build_lane_workflow` and `run_lane_workflow`. Long form wires `StationExecutor` subclasses onto a `GraphBuilder`:

```python
from strands.multiagent.graph import GraphBuilder

from circuitflow import stations
from circuitflow.strands import StationExecutor, station_looped_back, station_proceeds


class ValidateNode(StationExecutor):
    def __init__(self):
        super().__init__("validate", loopback=("build", 3))

    def run_station(self, work):
        return stations.validate(work)


builder = GraphBuilder()
builder.add_node(ValidateNode(), node_id="validate")
builder.set_entry_point("build")
builder.add_edge("validate", "build", condition=station_looped_back("validate", "build", 3))
builder.add_edge("validate", "review", condition=station_proceeds("validate", has_loopback=True))
lane_graph = builder.build()
```

See [Coming from other frameworks](migration.md) for concept-by-concept mapping into plain CircuitFlow Python.
