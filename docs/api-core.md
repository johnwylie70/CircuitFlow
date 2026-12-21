# API Reference — Core

Agents, harnesses, flows, factories, tools, procedures, dialects. Part of the [API Reference](api.md).

## circuitflow.adk

The Google ADK bridge: CircuitFlow stations as ADK workflow nodes, and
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

### adk_station_node

```python
def adk_station_node(step: Any, *, project: Any = None, model: Any = None, loopback: Optional[Union[str, Tuple[str, int]]] = None, extra_tools: Optional[Iterable[Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Callable[[Any], Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any |  | positional or keyword |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Adapt one CircuitFlow step into an async ADK node function
(`ctx -> Event`). Wrap it with ADK's `node(fn, name=...)` to place it
in a workflow, or use it through `build_lane_workflow`.

### arun_lane_workflow (circuitflow.adk, coroutine)

```python
async def arun_lane_workflow(workflow: Any, ticket: Dict[str, Any], *, app_name: str = 'circuitflow-lane', on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `workflow` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `app_name` | str | 'circuitflow-lane' | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Await an ADK workflow over one envelope (the async caller's form).

### build_lane_workflow (circuitflow.adk, function)

```python
def build_lane_workflow(steps: Iterable[Any], *, loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None, name: str = 'lane', project: Any = None, model: Any = None, extra_tools: Optional[Iterable[Any]] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `steps` | Iterable[Any] |  | positional or keyword |
| `loopbacks` | Optional[Dict[str, Union[str, Tuple[str, int]]]] | None | keyword only |
| `name` | str | 'lane' | keyword only |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |

Assemble a linear lane of CircuitFlow steps as an ADK Workflow.

`steps` in order; `loopbacks={"validate": "build"}` (or
`{"validate": ("build", 2)}`) becomes routed edges with attempts
counters — the same shape the shortform pipeline runs. Returns the
workflow; invoke it via `run_lane_workflow`.

### end_node

```python
def end_node() -> Any
```

The terminal node hand-written graphs route END_ROUTE to: it runs
nothing, writes nothing, and has no outgoing edges, so the branch
ends with the exit the stopping station left in state.

### route_for_exit (circuitflow.adk, function)

```python
def route_for_exit(exit_name: str, *, loopback_target: Optional[str] = None, within_bound: bool = True) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `exit_name` | str |  | positional or keyword |
| `loopback_target` | Optional[str] | None | keyword only |
| `within_bound` | bool | True | keyword only |

The ADK route one station's exit emits — the loop-back semantics
every bridge shares: within-bound `send_back` routes back, exhaustion
and give_up/error end the branch, anything else goes forward.

### run_lane_workflow (circuitflow.adk, function)

```python
def run_lane_workflow(workflow: Any, ticket: Dict[str, Any], *, app_name: str = 'circuitflow-lane', on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `workflow` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `app_name` | str | 'circuitflow-lane' | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Run an ADK workflow over one ticket envelope; return the final
envelope WITH its exit restored (the plant routes on it). The
longform-lane one-liner:

    @factory(board="local", gate="human")
    def release(ticket):
        return run_lane_workflow(workflow, ticket)

### station_event

```python
def station_event(ctx: Any, result: Any, station: str, *, loopback: Optional[Union[str, Tuple[str, int]]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ctx` | Any |  | positional or keyword |
| `result` | Any |  | positional or keyword |
| `station` | str |  | positional or keyword |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Thread one station result through ADK state and return its Event.

The editable-node companion to `merge_station_result`: merges the
envelope (artifacts keyed by station, trail appended), counts the
loop-back attempt, writes `work`/`exit`/`findings`/`attempts` onto
`ctx.state`, and returns the ADK Event carrying the route the graph's
edges match. Generated longform node functions call this so their
bodies stay a readable station call plus one line; the merge/attempts
semantics stay lib-owned, identical across dialects.

### station_node (circuitflow.adk, function)

```python
def station_node(step: Any, *, project: Any = None, model: Any = None, loopback: Optional[Union[str, Tuple[str, int]]] = None, extra_tools: Optional[Iterable[Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Callable[[Any], Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any |  | positional or keyword |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Adapt one CircuitFlow step into an async ADK node function
(`ctx -> Event`). Wrap it with ADK's `node(fn, name=...)` to place it
in a workflow, or use it through `build_lane_workflow`.

### Constants (circuitflow.adk)

| Name | Value |
|---|---|
| `DEFAULT_ROUTE` | `'__DEFAULT__'` |
| `END_NODE` | `'__end__'` |
| `END_ROUTE` | `'__END__'` |

---

## circuitflow.agent

`@agent` — one step that asks a model.

The docstring is the prompt; the arguments are the material; the return
annotation says what shape the answer takes. Tools are plain functions, and
the schema is read from their signatures, so there is nothing to declare twice.

    @agent(model="fast", tools=[search])
    def classify(ticket: dict) -> str:
        'Is this ticket urgent, normal or spam?'

Calling `classify(ticket)` runs the loop: ask, run the tools it asks for, feed
the results back, stop when it answers. Nothing here is a flow construct —
this is the single step the flow, the harness and the factory all build on.

### agent

```python
def agent(_fn: Optional[F] = None, *, model: Any = 'default', tools: Optional[Sequence[Any]] = None, knowledge: Optional[Sequence[Any]] = None, procs: bool = True, max_steps: int = 20, output_type: Any = None, system: Optional[str] = None, prompt_file: Optional[str] = None, input_guards: Any = None, output_guards: Any = None, on_token: Any = None, skills: Any = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `_fn` | Optional[F] | None | positional or keyword |
| `model` | Any | 'default' | keyword only |
| `tools` | Optional[Sequence[Any]] | None | keyword only |
| `knowledge` | Optional[Sequence[Any]] | None | keyword only |
| `procs` | bool | True | keyword only |
| `max_steps` | int | 20 | keyword only |
| `output_type` | Any | None | keyword only |
| `system` | Optional[str] | None | keyword only |
| `prompt_file` | Optional[str] | None | keyword only |
| `input_guards` | Any | None | keyword only |
| `output_guards` | Any | None | keyword only |
| `on_token` | Any | None | keyword only |
| `skills` | Any | None | keyword only |

Decorator: a function that is one model step.

`tools` takes functions, `Tool` specs (an explicit schema), or a toolset
object with `.tools()`. `knowledge` takes stores or store names from
CONFIG; each becomes a `search_<store>` tool and a note in the prompt, and
models that cannot call tools get the top passages pre-fetched. `@proc`
functions in the same module are exposed automatically as `proc_<name>`.
`input_guards=`/`output_guards=` are callables run on the material
going in and the coerced result coming out (`circuitflow.guardrails`):
None/True passes, False or a reason string blocks with GuardBlocked.
`prompt_file=` reads the prompt from a file beside the function
(e.g. a versioned `prompts/classify.md`); precedence is prompt_file,
then `system=`, then the docstring.

### schema_for_tool

```python
def schema_for_tool(tool: Tool) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `tool` | Tool |  | positional or keyword |

A Tool's contract as the model sees it: explicit schema first, else signature.

---

## circuitflow.beeai

The IBM BeeAI bridge: CircuitFlow stations as BeeAI workflow steps, and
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

### LaneState (circuitflow.beeai, class)

**class** — base: BaseModel

```python
class LaneState(*, work: dict = <factory>, exit: str = '', findings: str = '', attempts: dict = <factory>) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `work` | dict | <factory> | keyword only |
| `exit` | str | '' | keyword only |
| `findings` | str | '' | keyword only |
| `attempts` | dict | <factory> | keyword only |

!!! abstract "Usage Documentation"
    [Models](../concepts/models.md)

A base class for creating Pydantic models.

Attributes:
    __class_vars__: The names of the class variables defined on the model.
    __private_attributes__: Metadata about the private attributes of the model.
    __signature__: The synthesized `__init__` [`Signature`][inspect.Signature] of the model.

    __pydantic_complete__: Whether model building is completed, or if there are still undefined fields.
    __pydantic_core_schema__: The core schema of the model.
    __pydantic_custom_init__: Whether the model has a custom `__init__` function.
    __pydantic_decorators__: Metadata containing the decorators defined on the model.
        This replaces `Model.__validators__` and `Model.__root_validators__` from Pydantic V1.
    __pydantic_generic_metadata__: A dictionary containing metadata about generic Pydantic models.
        The `origin` and `args` items map to the [`__origin__`][genericalias.__origin__]
        and [`__args__`][genericalias.__args__] attributes of [generic aliases][types-genericalias],
        and the `parameter` item maps to the `__parameter__` attribute of generic classes.
    __pydantic_parent_namespace__: Parent namespace of the model, used for automatic rebuilding of models.
    __pydantic_post_init__: The name of the post-init method for the model, if defined.
    __pydantic_root_model__: Whether the model is a [`RootModel`][pydantic.root_model.RootModel].
    __pydantic_serializer__: The `pydantic-core` `SchemaSerializer` used to dump instances of the model.
    __pydantic_validator__: The `pydantic-core` `SchemaValidator` used to validate instances of the model.

    __pydantic_fields__: A dictionary of field names and their corresponding [`FieldInfo`][pydantic.fields.FieldInfo] objects.
    __pydantic_computed_fields__: A dictionary of computed field names and their corresponding [`ComputedFieldInfo`][pydantic.fields.ComputedFieldInfo] objects.

    __pydantic_extra__: A dictionary containing extra values, if [`extra`][pydantic.config.ConfigDict.extra]
        is set to `'allow'`.
    __pydantic_fields_set__: The names of fields explicitly set during instantiation.
    __pydantic_private__: Values of private attributes set on the model instance.

### apply_station_result (circuitflow.beeai, function)

```python
def apply_station_result(state: Any, result: Any, station: str, *, loopback: Optional[Union[str, Tuple[str, int]]] = None, next_name: Optional[str] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `state` | Any |  | positional or keyword |
| `result` | Any |  | positional or keyword |
| `station` | str |  | positional or keyword |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `next_name` | Optional[str] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Thread one station result through a BeeAI state and return the
step's route (the next step's name, the loop-back target, or END).

The editable-step companion to `merge_station_result`: merges the
envelope (artifacts keyed by station, trail appended), counts the
loop-back attempt, writes `work`/`exit`/`findings`/`attempts` onto
the state, and returns the route the step function should return.
Generated longform step functions call this so their bodies stay a
readable station call plus one line; the merge/attempts semantics
stay lib-owned, identical across dialects.

### arun_lane_workflow (circuitflow.beeai, coroutine)

```python
async def arun_lane_workflow(workflow: Any, ticket: Dict[str, Any], *, state_cls: Any = None, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `workflow` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `state_cls` | Any | None | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Await a BeeAI workflow over one envelope (the async caller's form).

### build_lane_workflow (circuitflow.beeai, function)

```python
def build_lane_workflow(steps: Iterable[Any], *, loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None, name: str = 'lane', project: Any = None, model: Any = None, extra_tools: Optional[Iterable[Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `steps` | Iterable[Any] |  | positional or keyword |
| `loopbacks` | Optional[Dict[str, Union[str, Tuple[str, int]]]] | None | keyword only |
| `name` | str | 'lane' | keyword only |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Assemble a linear lane of CircuitFlow steps as a BeeAI Workflow.

`steps` in order; `loopbacks={"validate": "build"}` (or
`{"validate": ("build", 2)}`) becomes a step that returns the target's
name on a within-bound `send_back` — the same shape the shortform
pipeline runs. Returns the workflow; invoke it via
`run_lane_workflow`.

### lane_state_cls (circuitflow.beeai, function)

```python
def lane_state_cls(work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `work_key` | str | 'work' | positional or keyword |
| `exit_key` | str | 'exit' | positional or keyword |
| `findings_key` | str | 'findings' | positional or keyword |
| `attempts_key` | str | 'attempts' | positional or keyword |

The BeeAI state class for a lane: a pydantic model with the envelope
in `work` and `exit`/`findings`/`attempts` beside it (the key names are
parameters, so a graph with its own state shape keeps its names).

### route_for_exit (circuitflow.beeai, function)

```python
def route_for_exit(exit_name: str, *, loopback_target: Optional[str] = None, within_bound: bool = True, next_name: Optional[str] = None) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `exit_name` | str |  | positional or keyword |
| `loopback_target` | Optional[str] | None | keyword only |
| `within_bound` | bool | True | keyword only |
| `next_name` | Optional[str] | None | keyword only |

The BeeAI route one station's exit returns — the loop-back semantics
every bridge shares: within-bound `send_back` names the loop-back
target, exhaustion and give_up/error return END, anything else names
the next step (or NEXT when none is known).

### run_lane_workflow (circuitflow.beeai, function)

```python
def run_lane_workflow(workflow: Any, ticket: Dict[str, Any], *, state_cls: Any = None, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `workflow` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `state_cls` | Any | None | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Run a BeeAI workflow over one ticket envelope; return the final
envelope WITH its exit restored (the plant routes on it). The
longform-lane one-liner:

    @factory(board="local", gate="human")
    def release(ticket):
        return run_lane_workflow(workflow, ticket)

### station_step (circuitflow.beeai, function)

```python
def station_step(step: Any, *, project: Any = None, model: Any = None, loopback: Optional[Union[str, Tuple[str, int]]] = None, next_name: Optional[str] = None, extra_tools: Optional[Iterable[Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Callable[[Any], str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any |  | positional or keyword |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `next_name` | Optional[str] | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Adapt one CircuitFlow step into a BeeAI step function
(`state -> next-step-name`). Add it with `workflow.add_step(name, fn)`,
or use it through `build_lane_workflow`.

### Constants (circuitflow.beeai)

| Name | Value |
|---|---|
| `END` | `'__end__'` |
| `NEXT` | `'__next__'` |
| `PREV` | `'__prev__'` |
| `SELF` | `'__self__'` |

---

## circuitflow.crewai

The CrewAI bridge: CircuitFlow stations as CrewAI Flow methods, and a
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

### LaneState (circuitflow.crewai, class)

**class** — base: BaseModel

```python
class LaneState(*, work: dict = <factory>, exit: str = '', findings: str = '', attempts: dict = <factory>) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `work` | dict | <factory> | keyword only |
| `exit` | str | '' | keyword only |
| `findings` | str | '' | keyword only |
| `attempts` | dict | <factory> | keyword only |

!!! abstract "Usage Documentation"
    [Models](../concepts/models.md)

A base class for creating Pydantic models.

Attributes:
    __class_vars__: The names of the class variables defined on the model.
    __private_attributes__: Metadata about the private attributes of the model.
    __signature__: The synthesized `__init__` [`Signature`][inspect.Signature] of the model.

    __pydantic_complete__: Whether model building is completed, or if there are still undefined fields.
    __pydantic_core_schema__: The core schema of the model.
    __pydantic_custom_init__: Whether the model has a custom `__init__` function.
    __pydantic_decorators__: Metadata containing the decorators defined on the model.
        This replaces `Model.__validators__` and `Model.__root_validators__` from Pydantic V1.
    __pydantic_generic_metadata__: A dictionary containing metadata about generic Pydantic models.
        The `origin` and `args` items map to the [`__origin__`][genericalias.__origin__]
        and [`__args__`][genericalias.__args__] attributes of [generic aliases][types-genericalias],
        and the `parameter` item maps to the `__parameter__` attribute of generic classes.
    __pydantic_parent_namespace__: Parent namespace of the model, used for automatic rebuilding of models.
    __pydantic_post_init__: The name of the post-init method for the model, if defined.
    __pydantic_root_model__: Whether the model is a [`RootModel`][pydantic.root_model.RootModel].
    __pydantic_serializer__: The `pydantic-core` `SchemaSerializer` used to dump instances of the model.
    __pydantic_validator__: The `pydantic-core` `SchemaValidator` used to validate instances of the model.

    __pydantic_fields__: A dictionary of field names and their corresponding [`FieldInfo`][pydantic.fields.FieldInfo] objects.
    __pydantic_computed_fields__: A dictionary of computed field names and their corresponding [`ComputedFieldInfo`][pydantic.fields.ComputedFieldInfo] objects.

    __pydantic_extra__: A dictionary containing extra values, if [`extra`][pydantic.config.ConfigDict.extra]
        is set to `'allow'`.
    __pydantic_fields_set__: The names of fields explicitly set during instantiation.
    __pydantic_private__: Values of private attributes set on the model instance.

### apply_station_result (circuitflow.crewai, function)

```python
def apply_station_result(state: Any, result: Any, station: str, *, loopback: Optional[Union[str, Tuple[str, int]]] = None, next_name: Optional[str] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `state` | Any |  | positional or keyword |
| `result` | Any |  | positional or keyword |
| `station` | str |  | positional or keyword |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `next_name` | Optional[str] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Thread one station result through a CrewAI state and return the
method's route label (`to_<next>`, `to_<loopback>`, or `to_end`).

The editable-method companion to `merge_station_result`: merges the
envelope (artifacts keyed by station, trail appended), counts the
loop-back attempt, writes `work`/`exit`/`findings`/`attempts` onto
the state, and returns the label the router method should return.
Generated longform methods call this so their bodies stay a readable
station call plus one line; the merge/attempts semantics stay
lib-owned, identical across dialects.

### arun_lane_workflow (circuitflow.crewai, coroutine)

```python
async def arun_lane_workflow(flow_obj: Any, ticket: Dict[str, Any], *, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `flow_obj` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Await a CrewAI flow over one envelope (the async caller's form).

### build_lane_workflow (circuitflow.crewai, function)

```python
def build_lane_workflow(steps: Iterable[Any], *, loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None, name: str = 'lane', project: Any = None, model: Any = None, extra_tools: Optional[Iterable[Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `steps` | Iterable[Any] |  | positional or keyword |
| `loopbacks` | Optional[Dict[str, Union[str, Tuple[str, int]]]] | None | keyword only |
| `name` | str | 'lane' | keyword only |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Assemble a linear lane of CircuitFlow steps as a CrewAI Flow.

`steps` in order; `loopbacks={"validate": "build"}` (or
`{"validate": ("build", 2)}`) becomes a router label with attempts
counters — the same shape the shortform pipeline runs. Returns a
flow instance; invoke it via `run_lane_workflow`.

### lane_state_cls (circuitflow.crewai, function)

```python
def lane_state_cls(work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `work_key` | str | 'work' | positional or keyword |
| `exit_key` | str | 'exit' | positional or keyword |
| `findings_key` | str | 'findings' | positional or keyword |
| `attempts_key` | str | 'attempts' | positional or keyword |

The CrewAI state class for a lane: a pydantic model with the envelope
in `work` and `exit`/`findings`/`attempts` beside it (the key names are
parameters, so a flow with its own state shape keeps its names).

### route_for_exit (circuitflow.crewai, function)

```python
def route_for_exit(exit_name: str, *, loopback_target: Optional[str] = None, within_bound: bool = True, next_name: Optional[str] = None) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `exit_name` | str |  | positional or keyword |
| `loopback_target` | Optional[str] | None | keyword only |
| `within_bound` | bool | True | keyword only |
| `next_name` | Optional[str] | None | keyword only |

The CrewAI label one station's exit returns — the loop-back
semantics every bridge shares: within-bound `send_back` names the
loop-back target, exhaustion and give_up/error return END_LABEL,
anything else names the next station (`to_end` when none).

### run_lane_workflow (circuitflow.crewai, function)

```python
def run_lane_workflow(flow_obj: Any, ticket: Dict[str, Any], *, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `flow_obj` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Run a CrewAI flow over one ticket envelope; return the final
envelope WITH its exit restored (the plant routes on it). The
longform-lane one-liner:

    @factory(board="local", gate="human")
    def release(ticket):
        return run_lane_workflow(lane_flow, ticket)

### station_method

```python
def station_method(step: Any, *, project: Any = None, model: Any = None, loopback: Optional[Union[str, Tuple[str, int]]] = None, next_name: Optional[str] = None, extra_tools: Optional[Iterable[Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Callable[[Any], str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any |  | positional or keyword |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `next_name` | Optional[str] | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Adapt one CircuitFlow step into a CrewAI flow method body
(`self -> route label`). `build_lane_workflow` decorates it with
`@router("to_<station>")` (and `@start()` for the first station);
hand-written flows call the same shape directly.

### Constants (circuitflow.crewai)

| Name | Value |
|---|---|
| `END_LABEL` | `'to_end'` |

---

## circuitflow.factory

The factory: a plant that works a board through stations, exactly as the
Circuitry factory does.

    release_factory = factory(
        board="local", queue={"status": "Ready for Factory", "label": "factory-ready"},
        lanes=3, worktrees=True,
        pipeline=["plan", "build", "validate", review],
        loopbacks={"validate": "build", "review": "build"},
        gate="human",
        then=["integrate", "deploy", "release-pr"],
    )
    release_factory.serve()      # or .once() for one batch (CI)

`serve()` is the plant loop: watch the board, claim ready tickets, let the
manager allocate them to lanes, run each ticket's lane (the station loop —
the pipeline, or your own longform body) in its lane, park finished tickets
at the human gate, and KEEP CLAIMING while a pass waits there. A pass holds
before its `then` steps until a person drains the gate; the plant never
does. Gate dispositions arrive by board update (the served board / an
external tool) or by a `gate_handler` callable in tests and embedding.

The longform is the same plant with a custom lane subflow:

    @factory(board="local", queue={...}, gate="human", lanes=3, name="release")
    def release_lane(ticket, stations):
        built = stations.build(ticket)
        if not stations.validate(built)["passed"]:
            built = stations.build(built)
        return built

    release = release_lane  # the plant (the decorator rebound the name)

The decorator rebinds the function name to the plant itself
(`release.serve()`), not to the function — hence the alias: the lane
function keeps its own name, the plant carries the plant name.
`serve()` is the plant loop — watcher claims ready
tickets from the queue (intake), the manager allocates them to lanes and
worktrees, each lane thread runs this body once per ticket, finished
passes park at the gate, then-steps run, and the watcher keeps claiming
while a pass waits. The runtime owns intake, manager, lanes, worktrees,
gate and report around the lane interior; only the interior is yours.

### Factory (circuitflow.factory, class)

**class**

```python
class Factory(*, board: Any = 'local', project: str = '.', queue: Optional[Dict[str, Any]] = None, manager: Any = None, lanes: int = 3, worktrees: bool = False, pipeline: Optional[Iterable[Any]] = None, lane: Optional[Callable[..., Any]] = None, loopbacks: Optional[Dict[Any, Any]] = None, loopback_retries: Optional[int] = None, gate: Optional[str] = None, then: Optional[Iterable[Any]] = None, stations: Optional[Iterable[Any]] = None, gate_handler: Optional[Callable[[List[Dict[str, Any]]], Dict[str, str]]] = None, name: Optional[str] = None, board_name: Optional[str] = None, board_username: Optional[str] = None, board_project: Optional[str] = None, model: Any = None, utility_model: Any = None, fallback_model: Any = None, max_steps: Optional[int] = None, max_duration: Optional[float] = None, maximize_throughput: Optional[bool] = None, house_rules: Optional[str] = None, local_test_strategy: Optional[str] = None, cloud_test_strategy: Optional[str] = None, environment: Optional[str] = None, worktree_scope: str = 'ticket', worktree_onboard: str = 'symlink', max_worktrees: Optional[int] = None, max_threads: Optional[int] = None, station_trace: Optional[bool] = None, show_token_usage: Optional[bool] = None, budget_tokens: Optional[int] = None, lane_names: Optional[Dict[str, str]] = None, github: Optional[Dict[str, Any]] = None, jira: Optional[Dict[str, Any]] = None, splitter: Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] = None, spec_split_brief_file: Optional[str] = None, config: Optional[Dict[str, Any]] = None, fleet: Optional[Dict[str, Any]] = None, triggers: Optional[List[Dict[str, Any]]] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any | 'local' | keyword only |
| `project` | str | '.' | keyword only |
| `queue` | Optional[Dict[str, Any]] | None | keyword only |
| `manager` | Any | None | keyword only |
| `lanes` | int | 3 | keyword only |
| `worktrees` | bool | False | keyword only |
| `pipeline` | Optional[Iterable[Any]] | None | keyword only |
| `lane` | Optional[Callable[..., Any]] | None | keyword only |
| `loopbacks` | Optional[Dict[Any, Any]] | None | keyword only |
| `loopback_retries` | Optional[int] | None | keyword only |
| `gate` | Optional[str] | None | keyword only |
| `then` | Optional[Iterable[Any]] | None | keyword only |
| `stations` | Optional[Iterable[Any]] | None | keyword only |
| `gate_handler` | Optional[Callable[[List[Dict[str, Any]]], Dict[str, str]]] | None | keyword only |
| `name` | Optional[str] | None | keyword only |
| `board_name` | Optional[str] | None | keyword only |
| `board_username` | Optional[str] | None | keyword only |
| `board_project` | Optional[str] | None | keyword only |
| `model` | Any | None | keyword only |
| `utility_model` | Any | None | keyword only |
| `fallback_model` | Any | None | keyword only |
| `max_steps` | Optional[int] | None | keyword only |
| `max_duration` | Optional[float] | None | keyword only |
| `maximize_throughput` | Optional[bool] | None | keyword only |
| `house_rules` | Optional[str] | None | keyword only |
| `local_test_strategy` | Optional[str] | None | keyword only |
| `cloud_test_strategy` | Optional[str] | None | keyword only |
| `environment` | Optional[str] | None | keyword only |
| `worktree_scope` | str | 'ticket' | keyword only |
| `worktree_onboard` | str | 'symlink' | keyword only |
| `max_worktrees` | Optional[int] | None | keyword only |
| `max_threads` | Optional[int] | None | keyword only |
| `station_trace` | Optional[bool] | None | keyword only |
| `show_token_usage` | Optional[bool] | None | keyword only |
| `budget_tokens` | Optional[int] | None | keyword only |
| `lane_names` | Optional[Dict[str, str]] | None | keyword only |
| `github` | Optional[Dict[str, Any]] | None | keyword only |
| `jira` | Optional[Dict[str, Any]] | None | keyword only |
| `splitter` | Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] | None | keyword only |
| `spec_split_brief_file` | Optional[str] | None | keyword only |
| `config` | Optional[Dict[str, Any]] | None | keyword only |
| `fleet` | Optional[Dict[str, Any]] | None | keyword only |
| `triggers` | Optional[List[Dict[str, Any]]] | None | keyword only |

A plant. Declare it with `factory(...)`; start it with serve()/once().

#### gate_state `property`

The in-memory `Gate` tracking this plant's holds and decisions.

#### pending_approvals (method)

```python
def pending_approvals() -> List[Dict[str, Any]]
```

Board-backed view: tickets currently parked in Review at the gate.

#### approve (method)

```python
def approve(ticket_id: str, *, note: str = '') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `note` | str | '' | keyword only |

Approve a ticket parked in Review (state -> done).

#### reject (method)

```python
def reject(ticket_id: str, *, reason: str = '', note: str = '') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `reason` | str | '' | keyword only |
| `note` | str | '' | keyword only |

Reject a ticket parked in Review (state -> triage).

#### capabilities (method)

```python
def capabilities() -> Dict[str, Any]
```

Startup capability inventory: what this plant's stations can
actually use here (browser tooling today; the board agent's tool
list is the natural extension). Surfaced in describe() and logged
at start so a deployed plant never silently assumes a browser.

#### describe (method)

```python
def describe() -> Dict[str, Any]
```

#### budget_tokens `property`

#### token_usage (method)

```python
def token_usage() -> Dict[str, int]
```

The cumulative tokens in/out this factory has spent.

#### run_spec_split (method)

```python
def run_spec_split(spec_id: str) -> List[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `spec_id` | str |  | positional or keyword |

The board's "Create backlog tickets" run, on demand.

A custom `splitter=` supplies the drafts; otherwise the plant's
model plans the split (one model call, JSON jobs out). Jobs file
to Backlog as children of the spec — the gate path's filing, at
human request, with nothing scheduled.

#### fleet_event (method)

```python
def fleet_event(kind: str, ticket_id: Optional[str] = None, *, **payload: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `kind` | str |  | positional or keyword |
| `ticket_id` | Optional[str] | None | positional or keyword |
| `payload` | Any |  | var keyword |

Record a lifecycle event for the Fleet Manager (then-steps and
hooks call this; the plant's own seams emit claimed/done/review/
triage/pass events automatically).

#### report_release (method)

```python
def report_release(kind: str = 'pr_opened', *, release_train: str = '', branch: str = '', pr_url: str = '', commit: str = '', ticket_id: Optional[str] = None, **extra: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `kind` | str | 'pr_opened' | positional or keyword |
| `release_train` | str | '' | keyword only |
| `branch` | str | '' | keyword only |
| `pr_url` | str | '' | keyword only |
| `commit` | str | '' | keyword only |
| `ticket_id` | Optional[str] | None | keyword only |
| `extra` | Any |  | var keyword |

The post-gate release signal a Notify Fleet step sends: the
branch pushed and/or the PR opened, for a named release train.

#### once (method)

```python
def once() -> Dict[str, Any]
```

One batch, end to end, then return its report (the CI mode).

#### serve (method)

```python
def serve(*, poll_interval: float = 0.5, stop_event: Optional[threading.Event] = None, host: str = '127.0.0.1', port: Optional[int] = None, password: Optional[str] = None, users: Optional[Dict[str, Any]] = None, oidc: Optional[Dict[str, Any]] = None, board_ui: Optional[bool] = None, start_paused: bool = False, fleet_token: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `poll_interval` | float | 0.5 | keyword only |
| `stop_event` | Optional[threading.Event] | None | keyword only |
| `host` | str | '127.0.0.1' | keyword only |
| `port` | Optional[int] | None | keyword only |
| `password` | Optional[str] | None | keyword only |
| `users` | Optional[Dict[str, Any]] | None | keyword only |
| `oidc` | Optional[Dict[str, Any]] | None | keyword only |
| `board_ui` | Optional[bool] | None | keyword only |
| `start_paused` | bool | False | keyword only |
| `fleet_token` | Optional[str] | None | keyword only |

Run the plant until stopped: watch, claim, allocate, walk, gate.

Keeps claiming while passes wait at the gate. Stops on Ctrl-C or
when `stop_event` is set; a stop releases held passes without a
drain (parked tickets stay parked, restartable from the board).
The served board's Stop button stops claiming only (running
walks finish to the gate) and Run resumes — the board stays up.
`start_paused=True` comes up paused the same way.

With a lib-owned board this also serves the board in the browser
(the plant's own board, §26.12) at `http://host:port` — see
`self.board_url` while running. `board_ui` overrides the derived
default; `password` (or CIRCUITFLOW_BOARD_PASSWORD) puts the
served board behind a login.

### Manager (circuitflow.factory, class)

**class**

```python
class Manager(fn: Callable[..., Any], *, model: Any = 'default', brief_file: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Callable[..., Any] |  | positional or keyword |
| `model` | Any | 'default' | keyword only |
| `brief_file` | Optional[str] | None | keyword only |

A declared manager: a callable the plant asks for an allocation plan.

The callable receives the ready tickets (dicts) and returns ids,
tickets, or assignment dicts — the plant validates the plan before
acting on it, whoever made it.

#### plan (method)

```python
def plan(ready: List[Dict[str, Any]], free_lanes: int, done_ids: frozenset = frozenset()) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ready` | List[Dict[str, Any]] |  | positional or keyword |
| `free_lanes` | int |  | positional or keyword |
| `done_ids` | frozenset | frozenset() | positional or keyword |

### StationsProxy

**class**

```python
class StationsProxy()
```

`stations.plan(work)`, `stations.build(work)`, … inside a lane.

Bound to the lane that is running: each call runs that station with the
lane's project folder. Outside a lane there is no station to call.

### factory (circuitflow.factory, function)

```python
def factory(_fn: Optional[Callable[..., Any]] = None, *, board: Any = 'local', project: str = '.', queue: Optional[Dict[str, Any]] = None, manager: Any = None, lanes: int = 3, worktrees: bool = False, pipeline: Optional[Iterable[Any]] = None, lane: Optional[Callable[..., Any]] = None, loopbacks: Optional[Dict[Any, Any]] = None, loopback_retries: Optional[int] = None, gate: Optional[str] = None, then: Optional[Iterable[Any]] = None, stations: Optional[Iterable[Any]] = None, gate_handler: Optional[Callable[[List[Dict[str, Any]]], Dict[str, str]]] = None, name: Optional[str] = None, board_name: Optional[str] = None, board_username: Optional[str] = None, board_project: Optional[str] = None, model: Any = None, utility_model: Any = None, fallback_model: Any = None, max_steps: Optional[int] = None, max_duration: Optional[float] = None, maximize_throughput: Optional[bool] = None, house_rules: Optional[str] = None, local_test_strategy: Optional[str] = None, cloud_test_strategy: Optional[str] = None, environment: Optional[str] = None, worktree_scope: str = 'ticket', worktree_onboard: str = 'symlink', max_worktrees: Optional[int] = None, max_threads: Optional[int] = None, station_trace: Optional[bool] = None, show_token_usage: Optional[bool] = None, lane_names: Optional[Dict[str, str]] = None, github: Optional[Dict[str, Any]] = None, jira: Optional[Dict[str, Any]] = None, splitter: Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] = None, spec_split_brief_file: Optional[str] = None, config: Optional[Dict[str, Any]] = None, fleet: Optional[Dict[str, Any]] = None, triggers: Optional[List[Dict[str, Any]]] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `_fn` | Optional[Callable[..., Any]] | None | positional or keyword |
| `board` | Any | 'local' | keyword only |
| `project` | str | '.' | keyword only |
| `queue` | Optional[Dict[str, Any]] | None | keyword only |
| `manager` | Any | None | keyword only |
| `lanes` | int | 3 | keyword only |
| `worktrees` | bool | False | keyword only |
| `pipeline` | Optional[Iterable[Any]] | None | keyword only |
| `lane` | Optional[Callable[..., Any]] | None | keyword only |
| `loopbacks` | Optional[Dict[Any, Any]] | None | keyword only |
| `loopback_retries` | Optional[int] | None | keyword only |
| `gate` | Optional[str] | None | keyword only |
| `then` | Optional[Iterable[Any]] | None | keyword only |
| `stations` | Optional[Iterable[Any]] | None | keyword only |
| `gate_handler` | Optional[Callable[[List[Dict[str, Any]]], Dict[str, str]]] | None | keyword only |
| `name` | Optional[str] | None | keyword only |
| `board_name` | Optional[str] | None | keyword only |
| `board_username` | Optional[str] | None | keyword only |
| `board_project` | Optional[str] | None | keyword only |
| `model` | Any | None | keyword only |
| `utility_model` | Any | None | keyword only |
| `fallback_model` | Any | None | keyword only |
| `max_steps` | Optional[int] | None | keyword only |
| `max_duration` | Optional[float] | None | keyword only |
| `maximize_throughput` | Optional[bool] | None | keyword only |
| `house_rules` | Optional[str] | None | keyword only |
| `local_test_strategy` | Optional[str] | None | keyword only |
| `cloud_test_strategy` | Optional[str] | None | keyword only |
| `environment` | Optional[str] | None | keyword only |
| `worktree_scope` | str | 'ticket' | keyword only |
| `worktree_onboard` | str | 'symlink' | keyword only |
| `max_worktrees` | Optional[int] | None | keyword only |
| `max_threads` | Optional[int] | None | keyword only |
| `station_trace` | Optional[bool] | None | keyword only |
| `show_token_usage` | Optional[bool] | None | keyword only |
| `lane_names` | Optional[Dict[str, str]] | None | keyword only |
| `github` | Optional[Dict[str, Any]] | None | keyword only |
| `jira` | Optional[Dict[str, Any]] | None | keyword only |
| `splitter` | Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] | None | keyword only |
| `spec_split_brief_file` | Optional[str] | None | keyword only |
| `config` | Optional[Dict[str, Any]] | None | keyword only |
| `fleet` | Optional[Dict[str, Any]] | None | keyword only |
| `triggers` | Optional[List[Dict[str, Any]]] | None | keyword only |

Declare a plant (shortform), or decorate a lane subflow (longform).

Shortform: `release_factory = factory(board="local", pipeline=[...])`.
Longform:  `@factory(board="local", gate="human")` over a function whose
body is the per-ticket lane the manager's streams run.

Model names (`model=`, `utility_model=`, `fallback_model=`) resolve
against CONFIG — this file's CONFIG by default, or `config=` given.

### manager (circuitflow.factory, function)

```python
def manager(_fn: Optional[Callable[..., Any]] = None, *, model: Any = 'default', brief_file: Optional[str] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `_fn` | Optional[Callable[..., Any]] | None | positional or keyword |
| `model` | Any | 'default' | keyword only |
| `brief_file` | Optional[str] | None | keyword only |

Declare a factory's manager when the default allocation is not enough.

### merge_station_result

```python
def merge_station_result(work: Dict[str, Any], result: Dict[str, Any], station: str) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `work` | Dict[str, Any] |  | positional or keyword |
| `result` | Dict[str, Any] |  | positional or keyword |
| `station` | str |  | positional or keyword |

Thread the ticket envelope through one station call.

A station returns only its exit payload; the next station needs the
whole envelope. This is the merge the compact runtime applies per
station, exposed for longform/LangGraph lane bodies (and the
LangGraph bridge) so hand-written bodies thread identically:

- result fields ride on top of the envelope (reserved session keys —
  exit/steps/usage/trace/compacted — never merge);
- the result is kept keyed as `artifacts[station]`;
- a trail entry for the station is appended;
- Plan's sections are handed on as `plan_for_build`/`plan_for_check`.

Library machinery — bodies call it, they don't edit it.

### Constants (circuitflow.factory)

| Name | Value |
|---|---|
| `LANDS_AS_VALUES` | `('shared', 'branch', 'experimental')` |
| `LINE_MANAGER_BRIEF` | `'You are the factory\'s LINE MANAGER. A station has reported a roadblock. Classify it into exactly one class:\n- "allocation": the work is f…` |
| `MANAGER_BRIEF` | `'You are the factory\'s WORK MANAGER — the stations\' boss. You sequence the plant: which tickets form one feature, what must be done in ord…` |
| `MANAGER_INSTRUCTIONS` | `'THE INPUT: the claimable batch (ticket id, title, notes, depends_on rows), each ticket\'s trail excerpt (what happened on the floor before)…` |
| `ROLES` | `{'plan': {'title': 'Plan', 'exits': ('complete', 'give_up', 'file_ticket', 'notify', 'error'), 'tools': ('read', 'list', 'search', 'web'), '…` |
| `SPEC_SPLIT_BRIEF` | `'You plan work for a software factory. You read a spec and break it down into logical chunks of work — each chunk something we could verify …` |
| `SPEC_SPLIT_INSTRUCTIONS` | `'Your tools (the only board writes this run has):\n- board_overview / board_search / board_fetch — read the board (specs, backlog titles, re…` |

---

## circuitflow.flow

`@flow` — the workflow marker.

A flow is an ordinary Python function: its calls are steps, its `if` is a
branch, its `return` is the end. The decorator adds nothing at run time, so
`python triage.py` behaves exactly like the function it looks like. Tools that
want to read the structure (an editor, a runner, a diagram export) attach to
the marker attribute instead of guessing.

### RetryExhausted

**class** — base: Exception

```python
class RetryExhausted(result: Any, attempts: int, findings: str = '') -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `result` | Any |  | positional or keyword |
| `attempts` | int |  | positional or keyword |
| `findings` | str | '' | positional or keyword |

A retry edge used up its attempts without the judge passing it.

Carries the last result and how many attempts ran, so the caller decides
where exhaustion goes (escalate, file a ticket, fall back) — the edge
never silently drops the work.

### flow

```python
def flow(fn: Optional[F] = None, *, name: Optional[str] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Optional[F] | None | positional or keyword |
| `name` | Optional[str] | None | keyword only |

Mark a function as a flow. Usable as `@flow` or `@flow(name="triage")`.

### retry

```python
def retry(step: Any, judge: Any, work: Any, *, max_attempts: int = 3, feedback_key: str = 'feedback') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any |  | positional or keyword |
| `judge` | Any |  | positional or keyword |
| `work` | Any |  | positional or keyword |
| `max_attempts` | int | 3 | keyword only |
| `feedback_key` | str | 'feedback' | keyword only |

The retry edge: produce, judge, and loop back with the findings.

`step(work)` produces a result; `judge(result)` returns either a bool or
``{"passed": bool, "findings": str}``. The verdict is checked FIRST each
lap, then the cap (default 3). On rejection the findings ride forward
into the next lap's work under `feedback_key` — a blind retry is never
performed. Exhaustion raises `RetryExhausted` with the last result.

This is the one loop-back mechanism: a flow writes it inline as the
bounded `for` it compiles to, and a factory's `loopbacks` run on the
same attempts/findings contract inside a lane.

---

## circuitflow.graphrunner

The generic graph runner: any framework's graph as a factory lane body.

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

### GraphRunner

**class**

```python
class GraphRunner(*, to_state: Optional[Callable[..., Any]] = None, from_state: Optional[Callable[..., Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts', on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, invoke: Optional[Callable[..., Any]] = None, method: Optional[str] = None, stream: bool = False) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `to_state` | Optional[Callable[..., Any]] | None | keyword only |
| `from_state` | Optional[Callable[..., Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `invoke` | Optional[Callable[..., Any]] | None | keyword only |
| `method` | Optional[str] | None | keyword only |
| `stream` | bool | False | keyword only |

A graph invocation with its mapping and event policy bound once.

```python
runner = GraphRunner(on_event=lambda e: print(e["event"], e.get("node", "")))
def release(ticket):
    return runner.run(graph, ticket)
```

#### arun (method)

```python
def arun(graph: Any, ticket: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `graph` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |

Run the graph over one envelope, awaiting it in the caller's loop.

#### run (method)

```python
def run(graph: Any, ticket: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `graph` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |

Run the graph over one envelope from a sync thread (a lane).

#### __call__ (method)

```python
def __call__(graph: Any, ticket: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `graph` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |

Run the graph over one envelope from a sync thread (a lane).

### arun_graph

```python
async def arun_graph(graph: Any, ticket: Dict[str, Any], *, **kwargs: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `graph` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `kwargs` | Any |  | var keyword |

`run_graph` for an async caller: awaits the graph in the current loop.

### async_station_node

```python
def async_station_node(step: Any, *, **kwargs: Any) -> Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any |  | positional or keyword |
| `kwargs` | Any |  | var keyword |

Adapt one CircuitFlow step into an async node function, for
async-first frameworks whose nodes are coroutines. The station call
itself stays the synchronous one (stations drive CLIs/models
synchronously); the wrapper is async so the framework can await it,
and the merge is the same `merge_station_result` semantics the sync
`station_node` applies.

### default_from_state

```python
def default_from_state(state: Any, ticket: Dict[str, Any], *, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `state` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Final state -> envelope, with the exit restored (the plant routes on
it — give_up/error/send_back-exhausted must survive the lane boundary).

Works for dict states (the envelope under `work_key`, or the envelope
itself) and object states (the envelope under a `work`/`ticket`/
`envelope` attribute, or the object's fields over the ticket).

### default_to_state

```python
def default_to_state(ticket: Dict[str, Any], *, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Envelope -> the default LaneState-shaped state dict.

### run_graph

```python
def run_graph(graph: Any, ticket: Dict[str, Any], *, to_state: Optional[Callable[..., Any]] = None, from_state: Optional[Callable[..., Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts', on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, invoke: Optional[Callable[..., Any]] = None, method: Optional[str] = None, stream: bool = False) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `graph` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `to_state` | Optional[Callable[..., Any]] | None | keyword only |
| `from_state` | Optional[Callable[..., Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `invoke` | Optional[Callable[..., Any]] | None | keyword only |
| `method` | Optional[str] | None | keyword only |
| `stream` | bool | False | keyword only |

Run any framework graph over one ticket envelope; return the final
envelope with its exit restored. The lane-body one-liner for graphs
that are not LangGraph's:

    @factory(board="local", gate="human", name="release")
    def release(ticket):
        return run_graph(workflow, ticket)

`invoke=` overrides entry-point detection with your own callable
(state -> final state, sync or async — the escape hatch for runners
whose signature is not state-in/state-out). `stream=True` prefers the
graph's streaming entry point and reports each chunk to `on_event=`
(and to the board trail inside a lane).

---

## circuitflow.harness

The harness layer: a session's context economics.

Pure decisions, no I/O and no model calls — the loop above this package asks
the questions (should we compact? where do we cut? is this summary usable?)
and performs the work. That split is what lets every rule here be unit-tested
in milliseconds and shared with the editor's own harness.

### Compaction

**dataclass**

```python
class Compaction(summary: str, cut: int, keep_head: int = 0, generation: int = 1, before_tokens: int = 0, after_tokens: int = 0, ledger: str = '', requests: str = '', at: float = <factory>) -> None
```

| Field | Type | Default |
|---|---|---|
| `summary` | str |  |
| `cut` | int |  |
| `keep_head` | int | 0 |
| `generation` | int | 1 |
| `before_tokens` | int | 0 |
| `after_tokens` | int | 0 |
| `ledger` | str | '' |
| `requests` | str | '' |
| `at` | float | default_factory=<built-in function time> |

### Exit

**dataclass**

```python
class Exit(name: str, payload: Dict[str, Any] = <factory>) -> None
```

| Field | Type | Default |
|---|---|---|
| `name` | str |  |
| `payload` | Dict[str, Any] | default_factory=<class 'dict'> |

A finished session's ending.

#### ok `property`

#### text `property`

### ExitDefinition

**dataclass**

```python
class ExitDefinition(name: str, description: str, properties: Dict[str, Dict[str, Any]], required: Tuple[str, ...] = ()) -> None
```

| Field | Type | Default |
|---|---|---|
| `name` | str |  |
| `description` | str |  |
| `properties` | Dict[str, Dict[str, Any]] |  |
| `required` | Tuple[str, ...] | () |

#### when `property`

#### schema (method)

```python
def schema() -> Dict[str, Any]
```

### MissingExit (circuitflow.harness, class)

**class** — base: CircuitFlowError

```python
class MissingExit
```

A session that must end by calling an operation answered in prose instead.

### Plan

**dataclass**

```python
class Plan(cut: int, cover: List[Dict[str, Any]], tail: List[Dict[str, Any]], replaced_tokens: int, keep_head: int = 0) -> None
```

| Field | Type | Default |
|---|---|---|
| `cut` | int |  |
| `cover` | List[Dict[str, Any]] |  |
| `tail` | List[Dict[str, Any]] |  |
| `replaced_tokens` | int |  |
| `keep_head` | int | 0 |

What a compaction would replace, and what it would keep verbatim.

### Session (circuitflow.harness, class)

**class**

```python
class Session(model: Model, brief: str, context: Optional[str] = None, tools: Optional[Mapping[str, Callable[..., Any]]] = None, extra_tools: Optional[Sequence[Tool]] = None, knowledge: Optional[Sequence[knowledge_api.Knowledge]] = None, workspace: Optional[Workspace] = None, exits: Optional[Sequence[ExitDefinition]] = None, max_steps: int = 20, max_nudges: int = 2, context_share: float = 0.55, sleep: Callable[[float], None] = <built-in function sleep>, duration: Optional[float] = None, clock: Callable[[], float] = <built-in function monotonic>) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `model` | Model |  | positional or keyword |
| `brief` | str |  | positional or keyword |
| `context` | Optional[str] | None | positional or keyword |
| `tools` | Optional[Mapping[str, Callable[..., Any]]] | None | positional or keyword |
| `extra_tools` | Optional[Sequence[Tool]] | None | positional or keyword |
| `knowledge` | Optional[Sequence[knowledge_api.Knowledge]] | None | positional or keyword |
| `workspace` | Optional[Workspace] | None | positional or keyword |
| `exits` | Optional[Sequence[ExitDefinition]] | None | positional or keyword |
| `max_steps` | int | 20 | positional or keyword |
| `max_nudges` | int | 2 | positional or keyword |
| `context_share` | float | 0.55 | positional or keyword |
| `sleep` | Callable[[float], None] | <built-in function sleep> | positional or keyword |
| `duration` | Optional[float] | None | positional or keyword |
| `clock` | Callable[[], float] | <built-in function monotonic> | positional or keyword |

A single run of a harness: one brief, one piece of work, one exit.

#### run (method)

```python
def run(material: Any) -> SessionResult
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `material` | Any |  | positional or keyword |

#### compact (method)

```python
def compact(force: bool = False) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `force` | bool | False | positional or keyword |

Compact when the trigger fires (or now, when forced). Returns whether it did.

### SessionResult (circuitflow.harness, class)

**dataclass**

```python
class SessionResult(exit: Exit, messages: List[Dict[str, Any]] = <factory>, trace: List[Dict[str, Any]] = <factory>, steps: int = 0, usage: Usage = <factory>, compacted: int = 0) -> None
```

| Field | Type | Default |
|---|---|---|
| `exit` | Exit |  |
| `messages` | List[Dict[str, Any]] | default_factory=<class 'list'> |
| `trace` | List[Dict[str, Any]] | default_factory=<class 'list'> |
| `steps` | int | 0 |
| `usage` | Usage | default_factory=<class 'circuitflow.models.base.Usage'> |
| `compacted` | int | 0 |

What one finished session produced.

#### as_dict (method)

```python
def as_dict() -> Dict[str, Any]
```

A flow-friendly shape: the payload, plus what ended it and its trace.

### Verdict

**dataclass**

```python
class Verdict(ok: bool, why: str = '') -> None
```

| Field | Type | Default |
|---|---|---|
| `ok` | bool |  |
| `why` | str | '' |

### Window

**dataclass**

```python
class Window(tokens: int, source: str) -> None
```

| Field | Type | Default |
|---|---|---|
| `tokens` | int |  |
| `source` | str |  |

A context window and where the number came from.

#### assumed `property`

### Workspace

**class**

```python
class Workspace(root: str | Path) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `root` | str \| Path |  | positional or keyword |

The project folder a harness is bound to.

#### resolve (method)

```python
def resolve(path: str) -> Path
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | str |  | positional or keyword |

#### relative (method)

```python
def relative(path: Path) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | Path |  | positional or keyword |

### apply_compaction

```python
def apply_compaction(messages: Sequence[Dict[str, Any]], compaction: Compaction) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `messages` | Sequence[Dict[str, Any]] |  | positional or keyword |
| `compaction` | Compaction |  | positional or keyword |

The conversation with the covered prefix replaced by the snapshot.

Messages the plan protected (`keep_head`) stay in place after the snapshot,
so a session keeps its original request in front of the remaining rounds.

### assumed_window

```python
def assumed_window(provider: str) -> int
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `provider` | str |  | positional or keyword |

### build_compaction

```python
def build_compaction(messages: Sequence[Dict[str, Any]], plan: Plan, summary: str, generation: int = 1) -> Compaction
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `messages` | Sequence[Dict[str, Any]] |  | positional or keyword |
| `plan` | Plan |  | positional or keyword |
| `summary` | str |  | positional or keyword |
| `generation` | int | 1 | positional or keyword |

Assemble the record the caller keeps after a summary was accepted.

### build_ledger

```python
def build_ledger(messages: Sequence[Dict[str, Any]]) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `messages` | Sequence[Dict[str, Any]] |  | positional or keyword |

What was done, from the tool calls alone — no model involved.

Deterministic and honest about the limitation: with user-defined tools the
lib cannot know what a call MEANS, so it records what was called and how
it ended, deduplicated, newest last.

### build_requests

```python
def build_requests(messages: Sequence[Dict[str, Any]]) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `messages` | Sequence[Dict[str, Any]] |  | positional or keyword |

Every user request, verbatim, newest kept when the list must be cut.

### build_tools

```python
def build_tools(workspace: Workspace, granted: Iterable[str], config: Optional[Dict[str, Any]] = None, sandbox: Any = None, tool_guards: Any = None) -> Dict[str, Callable[..., Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `workspace` | Workspace |  | positional or keyword |
| `granted` | Iterable[str] |  | positional or keyword |
| `config` | Optional[Dict[str, Any]] | None | positional or keyword |
| `sandbox` | Any | None | positional or keyword |
| `tool_guards` | Any | None | positional or keyword |

Named grants (group or tool) -> callables bound to this project.

The tool's NAME and DOCSTRING are what the model sees, so each one is a
real function with its own signature and description — not a lambda the
schema would label `<lambda>`.

### cap_result

```python
def cap_result(result: str, maximum: int = 20000) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `result` | str |  | positional or keyword |
| `maximum` | int | 20000 | positional or keyword |

Keep the head of a long result and say how much was dropped.

### estimate_text

```python
def estimate_text(text: str) -> int
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `text` | str |  | positional or keyword |

### estimate_tokens

```python
def estimate_tokens(chars: int) -> int
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `chars` | int |  | positional or keyword |

Tokens for a character count (never negative, never zero for text).

### exit_contract

```python
def exit_contract(definitions: Sequence[ExitDefinition]) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `definitions` | Sequence[ExitDefinition] |  | positional or keyword |

The paragraph in the brief that says how this session must finish.

### expand_grants

```python
def expand_grants(granted: Iterable[str]) -> List[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `granted` | Iterable[str] |  | positional or keyword |

Expand group names (`files`, `shell`) and drop duplicates, keeping order.

### harness (circuitflow.harness, function)

```python
def harness(_fn: Optional[F] = None, *, model: Any = 'default', brief: Optional[str] = None, brief_file: Optional[str] = None, context: Optional[str] = None, tools: Iterable[Any] = ('files', 'shell'), knowledge: Optional[Sequence[Any]] = None, procs: bool = True, project: str = '.', exits: Optional[Sequence[str]] = None, max_steps: int = 20, duration: Optional[float] = None, max_nudges: int = 2, context_share: float = 0.55, sandbox: Any = None, tool_guards: Any = None, skills: Any = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `_fn` | Optional[F] | None | positional or keyword |
| `model` | Any | 'default' | keyword only |
| `brief` | Optional[str] | None | keyword only |
| `brief_file` | Optional[str] | None | keyword only |
| `context` | Optional[str] | None | keyword only |
| `tools` | Iterable[Any] | ('files', 'shell') | keyword only |
| `knowledge` | Optional[Sequence[Any]] | None | keyword only |
| `procs` | bool | True | keyword only |
| `project` | str | '.' | keyword only |
| `exits` | Optional[Sequence[str]] | None | keyword only |
| `max_steps` | int | 20 | keyword only |
| `duration` | Optional[float] | None | keyword only |
| `max_nudges` | int | 2 | keyword only |
| `context_share` | float | 0.55 | keyword only |
| `sandbox` | Any | None | keyword only |
| `tool_guards` | Any | None | keyword only |
| `skills` | Any | None | keyword only |

Decorator: a function that runs a headless coding-harness session.

### headings_filled

```python
def headings_filled(summary: str) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `summary` | str |  | positional or keyword |

### history_budget

```python
def history_budget(window_tokens: int, share: float = 0.55) -> int
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `window_tokens` | int |  | positional or keyword |
| `share` | float | 0.55 | positional or keyword |

How much of the window the replayed conversation may take.

The rest is room for the system brief, the tool schemas and the turn being
added — the fixed overhead a compaction trigger must not spend.

### messages_tokens

```python
def messages_tokens(messages: Sequence[Mapping[str, Any]]) -> int
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `messages` | Sequence[Mapping[str, Any]] |  | positional or keyword |

The wire size of a message list, estimated.

Whole messages are measured as JSON because tool arguments, names and
role markers are on the wire too; ignoring them is how an estimate runs
two times low on a real prompt.

### plan_compaction

```python
def plan_compaction(messages: Sequence[Dict[str, Any]], tail_tokens: int, boundaries: str = 'user', keep_head: int = 0) -> Optional[Plan]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `messages` | Sequence[Dict[str, Any]] |  | positional or keyword |
| `tail_tokens` | int |  | positional or keyword |
| `boundaries` | str | 'user' | positional or keyword |
| `keep_head` | int | 0 | positional or keyword |

Cut at a safe boundary, keeping the newest units that fit `tail_tokens`.

`boundaries="user"` cuts between turns (a chat). `boundaries="assistant"`
cuts between tool rounds — the shape of a harness session, which has ONE
user request and many rounds, so turn boundaries would never allow a
compaction at all.

`keep_head` protects the first messages (a session keeps its original
request) from being replaced, though they are still shown to the
summariser.

The conversation carries no system brief (the harness keeps that apart); a
leading system message is a PREVIOUS summary and is replaced by the new one
when this plan is applied.

Returns None when there is nothing worth compacting.

### render_snapshot

```python
def render_snapshot(summary: str) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `summary` | str |  | positional or keyword |

The one message that stands in for everything older.

A system message, not a user turn: the summary is context the runtime
added, and replaying it as a user message invites the model to answer it.

### resolve_definitions

```python
def resolve_definitions(names: Optional[Iterable[str]] = None) -> List[ExitDefinition]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `names` | Optional[Iterable[str]] | None | positional or keyword |

The operations this session may end with (defaults: the three core ones).

### resolve_window

```python
def resolve_window(model: Any) -> Window
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `model` | Any |  | positional or keyword |

The model's own number when it has one, else the provider's assumption.

### should_compact

```python
def should_compact(history_tokens: int, room_tokens: int, failures: int = 0, growth_since_last: Optional[int] = None, trigger_tokens: Optional[int] = None) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `history_tokens` | int |  | positional or keyword |
| `room_tokens` | int |  | positional or keyword |
| `failures` | int | 0 | positional or keyword |
| `growth_since_last` | Optional[int] | None | positional or keyword |
| `trigger_tokens` | Optional[int] | None | positional or keyword |

Is it time to compact?

`room_tokens` is what the conversation may take; `trigger_tokens`, when
the window is known, is the provider-relative ceiling (window minus the
reserve the working implementation uses).

### summary_instruction

```python
def summary_instruction(previous: Optional[str] = None, previous_is_above: bool = False) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `previous` | Optional[str] | None | positional or keyword |
| `previous_is_above` | bool | False | positional or keyword |

### trigger_for_window

```python
def trigger_for_window(window_tokens: int, room_tokens: int, overhead_tokens: int = 0) -> int
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `window_tokens` | int |  | positional or keyword |
| `room_tokens` | int |  | positional or keyword |
| `overhead_tokens` | int | 0 | positional or keyword |

The history ceiling implied by a known window.

Reserve the larger of 15% of the window and 16k for the system brief, tool
schemas and the incoming turn — the same reserve the working
implementation uses — then subtract the overhead already accounted for.

### trim_results

```python
def trim_results(messages: MutableSequence[Dict[str, Any]], trigger_tokens: int, target_tokens: int, keep_last: int = 6, extra_tokens: int = 0) -> int
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `messages` | MutableSequence[Dict[str, Any]] |  | positional or keyword |
| `trigger_tokens` | int |  | positional or keyword |
| `target_tokens` | int |  | positional or keyword |
| `keep_last` | int | 6 | positional or keyword |
| `extra_tokens` | int | 0 | positional or keyword |

Shorten the oldest large results until the messages fit under the target.

Mutates `messages` (the caller owns the transcript) and returns how many
results were shortened. `extra_tokens` is the overhead not in the message
list — the system brief, the tool schemas, the reply being generated.

### validate_summary

```python
def validate_summary(summary: str, replaced_tokens: int) -> Verdict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `summary` | str |  | positional or keyword |
| `replaced_tokens` | int |  | positional or keyword |

Non-empty, in the asked shape, and meaningfully shorter than what it replaces.

### Constants (circuitflow.harness)

| Name | Value |
|---|---|
| `ASSUMED_APPLE` | `4096` |
| `ASSUMED_CLOUD` | `{'anthropic': 200000, 'openai': 128000, 'google': 1000000}` |
| `ASSUMED_LOCAL` | `32768` |
| `CHARS_PER_TOKEN` | `3.3` |
| `COMPACT_AT` | `0.75` |
| `COMPACT_TO` | `0.4` |
| `DEFAULT_EXITS` | `('complete', 'send_back', 'give_up')` |
| `EXIT_OPERATIONS` | `{'complete': ExitDefinition(name='complete', description='Finish the work and report what you did. The only exit that means the job is done.…` |
| `GROUPS` | `{'files': ('read', 'write', 'list', 'search'), 'shell': ('shell',), 'web': ('web_search', 'web_read')}` |
| `KEEP_LAST_RESULTS` | `6` |
| `MAX_FAILURES` | `3` |
| `MAX_RESULT_CHARS` | `20000` |
| `MAX_TRACE_CHARS` | `150000` |
| `MIN_TAIL_TURNS` | `2` |
| `NUDGE` | `'The previous response did not fill in the required summary template. Do not call tools. Return the summary as text using the exact section …` |
| `REQUIRED_HEADINGS` | `('Objective', 'Requirements', 'Decisions', 'Work State', 'Next Move')` |
| `SMALL_RESULT_CHARS` | `400` |
| `SUMMARY_RULES` | `'Rules: keep each section concise, with terse single-line bullets, not paragraphs. The whole summary under 250 words.\nPrefer short referenc…` |
| `SUMMARY_TEMPLATE` | `'## Objective\n- [one or two brief sentences: what the user is trying to accomplish]\n\n## Requirements\n- [constraints, preferences and sco…` |

---

## circuitflow.langgraph

The LangGraph bridge: CircuitFlow stations as LangGraph nodes, and a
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

### LaneState (circuitflow.langgraph, class)

**class** — base: dict

```python
class LaneState
```

The lane state shape: envelope, last verdict, loop-back counters.

### build_lane_graph

```python
def build_lane_graph(steps: Iterable[StepLike], *, loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None, state_cls: Any = None, project: Any = None, model: Any = None, extra_tools: Optional[Iterable[Any]] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `steps` | Iterable[StepLike] |  | positional or keyword |
| `loopbacks` | Optional[Dict[str, Union[str, Tuple[str, int]]]] | None | keyword only |
| `state_cls` | Any | None | keyword only |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |

Compile a linear lane of CircuitFlow steps as a LangGraph graph.

`steps` in order; `loopbacks={"validate": "build"}` (or
`{"validate": ("build", 2)}` for a per-edge bound) becomes conditional
edges with attempts counters — the same shape the shortform pipeline
runs. Returns the compiled graph; invoke it via `run_lane_graph` or
`graph.invoke(state)` with the LaneState keys.

### route_loopback

```python
def route_loopback(from_key: str, to_key: str, *, retries: int = 3, next_node: Any = None, exit_key: str = 'exit', attempts_key: str = 'attempts') -> Callable[[Dict[str, Any]], Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `from_key` | str |  | positional or keyword |
| `to_key` | str |  | positional or keyword |
| `retries` | int | 3 | keyword only |
| `next_node` | Any | None | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

The conditional router for one loop-back edge (LangGraph's way).

Returns `to_key` while the last station exited `send_back` and the
edge's attempts are within the bound; `END` when the bound is
exhausted or the exit is `give_up`/`error` (the plant triages those,
as compact does); else `next_node` (END when omitted). Pair with
`add_conditional_edges(src, route, [to, next])`.

### run_lane_graph

```python
def run_lane_graph(graph: Any, ticket: Dict[str, Any], *, work_key: str = 'work') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `graph` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `work_key` | str | 'work' | keyword only |

Run a compiled lane graph over one ticket envelope; return the
final envelope WITH its exit restored (the merged work excludes it,
but the plant routes on it — give_up/error/send_back-exhausted must
survive the lane boundary to Triage). The longform-lane one-liner:

    @factory(board="local", gate="human")
    def release(ticket, stations):
        return run_lane_graph(lane_graph, ticket)

### station_node (circuitflow.langgraph, function)

```python
def station_node(step: StepLike, *, project: Any = None, model: Any = None, loopback: Optional[Union[str, Tuple[str, int]]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts', extra_tools: Optional[Iterable[Any]] = None) -> Callable[[Dict[str, Any]], Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | StepLike |  | positional or keyword |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |

Adapt one CircuitFlow step into a LangGraph node function.

The node reads the envelope from `state[work_key]`, runs the station,
and returns state updates: the envelope merged with the result
(factory merge semantics — artifacts keyed by station, trail appended,
reserved keys kept out), the exit op, the findings, and — when
`loopback=("build", 3)` is given and the exit is `send_back` — the
incremented `attempts["<key>->build"]` counter the router reads.

### stop_or_next

```python
def stop_or_next(next_node: Any, *, exit_key: str = 'exit') -> Callable[[Dict[str, Any]], Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `next_node` | Any |  | positional or keyword |
| `exit_key` | str | 'exit' | keyword only |

Route for a station with no loop-back: END on give_up/error (the
plant triages), else the next node — compact's stop semantics. The
plain-station counterpart to `route_loopback`, for hand-written graphs.

---

## circuitflow.llama

The LlamaIndex Workflows bridge: CircuitFlow stations as workflow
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

### LaneEvent

**class**

```python
class LaneEvent()
```

Placeholder for docs/type hints only — the runtime event classes
are built by `lane_event_cls` (pydantic rides with the extra).

### apply_station_result (circuitflow.llama, function)

```python
def apply_station_result(ev: Any, result: Any, station: str, *, events: Optional[Dict[str, Any]] = None, loopback: Optional[Union[str, Tuple[str, int]]] = None, next_name: Optional[str] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ev` | Any |  | positional or keyword |
| `result` | Any |  | positional or keyword |
| `station` | str |  | positional or keyword |
| `events` | Optional[Dict[str, Any]] | None | keyword only |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `next_name` | Optional[str] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Thread one station result through a LlamaIndex event and return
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
wrapped in a StopEvent / a fresh lane event for the target).

### arun_lane_workflow (circuitflow.llama, coroutine)

```python
async def arun_lane_workflow(workflow: Any, ticket: Dict[str, Any], *, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `workflow` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Await a LlamaIndex workflow over one envelope (the async caller's form).

### build_lane_workflow (circuitflow.llama, function)

```python
def build_lane_workflow(steps: Iterable[Any], *, loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None, name: str = 'lane', project: Any = None, model: Any = None, extra_tools: Optional[Iterable[Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `steps` | Iterable[Any] |  | positional or keyword |
| `loopbacks` | Optional[Dict[str, Union[str, Tuple[str, int]]]] | None | keyword only |
| `name` | str | 'lane' | keyword only |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Assemble a linear lane of CircuitFlow steps as a LlamaIndex
Workflow.

`steps` in order; `loopbacks={"validate": "build"}` (or
`{"validate": ("build", 2)}`) becomes a step returning the target
station's event on a within-bound `send_back` — the same shape the
shortform pipeline runs. Returns a workflow instance; invoke it via
`run_lane_workflow`.

### lane_event_cls

```python
def lane_event_cls(station: str = 'lane', *, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `station` | str | 'lane' | positional or keyword |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

One station's event class: an `Event` carrying the lane state
(`work` envelope + `exit`/`findings`/`attempts`). Routing is by
event type, so each station in a lane has its own class.

### route_for_exit (circuitflow.llama, function)

```python
def route_for_exit(exit_name: str, *, loopback_target: Optional[str] = None, within_bound: bool = True, next_name: Optional[str] = None) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `exit_name` | str |  | positional or keyword |
| `loopback_target` | Optional[str] | None | keyword only |
| `within_bound` | bool | True | keyword only |
| `next_name` | Optional[str] | None | keyword only |

The event one station's exit returns — the loop-back semantics
every bridge shares: within-bound `send_back` names the loop-back
target's event, exhaustion and give_up/error end the run, anything
else names the next station's event (END when none).

### run_lane_workflow (circuitflow.llama, function)

```python
def run_lane_workflow(workflow: Any, ticket: Dict[str, Any], *, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `workflow` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Run a LlamaIndex workflow over one ticket envelope; return the
final envelope WITH its exit restored (the plant routes on it). The
longform-lane one-liner:

    @factory(board="local", gate="human")
    def release(ticket):
        return run_lane_workflow(workflow, ticket)

### station_step (circuitflow.llama, function)

```python
def station_step(step: Any, *, events: Dict[str, Any], station: str, in_event: Any, out_event: Any, project: Any = None, model: Any = None, loopback: Optional[Union[str, Tuple[str, int]]] = None, next_name: Optional[str] = None, extra_tools: Optional[Iterable[Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Callable[..., Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any |  | positional or keyword |
| `events` | Dict[str, Any] |  | keyword only |
| `station` | str |  | keyword only |
| `in_event` | Any |  | keyword only |
| `out_event` | Any |  | keyword only |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `next_name` | Optional[str] | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Adapt one CircuitFlow step into an async LlamaIndex step method
(`(self, ev) -> next event`). `build_lane_workflow` supplies the
event classes and annotations; the returned function is undecorated
(apply `@step` yourself for hand-written flows).

### Constants (circuitflow.llama)

| Name | Value |
|---|---|
| `END` | `'__end__'` |

---

## circuitflow.maf

The Microsoft Agent Framework bridge: CircuitFlow stations as MAF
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

### StationExecutor

**class** — base: Executor

```python
class StationExecutor(step: Any = None, *, id: Optional[str] = None, loopback: Optional[Union[str, Tuple[str, int]]] = None, terminal: bool = False, project: Any = None, model: Any = None, extra_tools: Optional[Iterable[Any]] = None, key: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any | None | positional or keyword |
| `id` | Optional[str] | None | keyword only |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `terminal` | bool | False | keyword only |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `key` | Optional[str] | None | keyword only |

One CircuitFlow station as a MAF executor: run the station,
merge its result into the lane message, then send or yield by
`station_should_send`.

#### handle (method)

```python
def handle(msg: LaneMessage, ctx: WorkflowContext[LaneMessage, LaneMessage]) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `msg` | LaneMessage |  | positional or keyword |
| `ctx` | WorkflowContext[LaneMessage, LaneMessage] |  | positional or keyword |

### arun_lane_workflow (circuitflow.maf, coroutine)

```python
async def arun_lane_workflow(workflow: Any, ticket: Dict[str, Any], *, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, stream: bool = False) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `workflow` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `stream` | bool | False | keyword only |

Await a MAF workflow over one envelope (the async caller's form).

### build_lane_workflow (circuitflow.maf, function)

```python
def build_lane_workflow(steps: Iterable[Any], *, loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None, project: Any = None, model: Any = None, extra_tools: Optional[Iterable[Any]] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `steps` | Iterable[Any] |  | positional or keyword |
| `loopbacks` | Optional[Dict[str, Union[str, Tuple[str, int]]]] | None | keyword only |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |

Assemble a linear lane of CircuitFlow steps as a MAF workflow.

`steps` in order; `loopbacks={"validate": "build"}` (or
`{"validate": ("build", 2)}`) becomes a switch-case edge group —
within-bound `send_back` routes to the target, everything else takes
the default edge to the next station. Returns the workflow; invoke
it via `run_lane_workflow`.

### run_lane_workflow (circuitflow.maf, function)

```python
def run_lane_workflow(workflow: Any, ticket: Dict[str, Any], *, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, stream: bool = False) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `workflow` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `stream` | bool | False | keyword only |

Run a MAF workflow over one ticket envelope; return the final
envelope WITH its exit restored (the plant routes on it). The
longform-lane one-liner:

    @factory(board="local", gate="human")
    def release(ticket):
        return run_lane_workflow(workflow, ticket)

With `on_event=` (or `stream=True`) the workflow runs streamed and
each executor event is reported (and trailed on the board inside a
lane); the final message is reconstructed from the streamed outputs.

### station_executor (circuitflow.maf, function)

```python
def station_executor(step: Any = None, *, **kwargs: Any) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any | None | positional or keyword |
| `kwargs` | Any |  | var keyword |

Build one `StationExecutor` (the short-form building block).

### station_message

```python
def station_message(msg: Any, result: Any, station: str, *, loopback: Optional[Union[str, Tuple[str, int]]] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `msg` | Any |  | positional or keyword |
| `result` | Any |  | positional or keyword |
| `station` | str |  | positional or keyword |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |

Thread one station result into the lane message.

The editable-handler companion to `merge_station_result`: merges the
envelope (artifacts keyed by station, trail appended), counts the
loop-back attempt on `send_back`, and returns the next `LaneMessage`.
The send-vs-yield decision is `station_should_send`'s; the routing
back itself is the switch-case edge's.

### station_should_send

```python
def station_should_send(msg: Any, *, loopback: Optional[Union[str, Tuple[str, int]]] = None, terminal: bool = False) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `msg` | Any |  | positional or keyword |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `terminal` | bool | False | keyword only |

Send the message onward (True) or yield it as the output (False).

The shared semantics: the last station always yields; `give_up`/
`error` yield (the plant triages); `send_back` forwards only within
its loop-back bound (the switch-case edge then routes it to the
target); everything else forwards.

---

## circuitflow.nodefns

The node functions — what Circuitry's canvas nodes compile to in Python.

The workflow writer emits plain, idiomatic Python. Most nodes need no
library help at all: a code node is a function, a branch is an `if`, a loop
is a `for`, a Set Variable is a local, a Database node is inline `sqlite3`
(the writer's choice), a Text or Sheet node is a literal. The nodes that
DO need a runtime surface are the ones with side effects or a pause in
them, and they are exactly the family names the writer imports:

    http.post(url, method="GET", body=...)     action node
    gather(branch_fn(input), ...)               fork/join
    wait.seconds(n) / wait.until(iso)           wait node
    file.read(path) / file.write(path, data)    file node
    files.iterate(dir) / files.collect(d, xs)   files node
    save.files(dest, items)                     save node
    ui.confirm() / ui.choice([...]) / ...       ui_* pause nodes
    vectorstore.search(store, query=, top_k=)   vectorstore node
    mcp.tools(server, filter=[...])             mcp node

Everything here is standard library, so a generated file runs anywhere
Python does — `pip install circuitflow` and nothing else. Two honest
divergences from the canvas, both the writer's to close later:

- `wait.seconds(n)` cannot pass the canvas's input through (the emitted
  call carries no value), so it returns the seconds slept. Pass a value:
  `wait.seconds(n, value)` returns it unchanged, canvas-style.
- `gather(...)` collects already-evaluated branch results (the writer
  emits `gather(branch_fn(input), ...)`), so it cannot parallelise after
  the fact. It returns the list, in branch order — the join's output.

Tier-2 node families (image ops, other database engines, messaging,
vision, vectorisation, PDF) live in their own modules — `imgops`,
`database`, `notify`, `vision`, `tovec`, `pdf` — each importing its
backend lazily behind an extra (`circuitflow[images]`, `[db]`, `[docs]`,
`[vision]`, `[tovec]`) and failing with a named error when it is absent.
Display-only canvas nodes (chart, web, 3D, notes…) have no Python
execution meaning and deliberately have no function here.

### env

```python
def env(name: str, default: Optional[str] = None) -> Optional[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `default` | Optional[str] | None | positional or keyword |

An environment variable's value, or `default` when unset.

### gather

```python
def gather(*values: Any) -> List[Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `values` | Any |  | var positional |

Collect fork branch results, in branch order (the join's output).

The writer emits already-evaluated results — `gather(a_fn(input),
b_fn(input))` — so this is a collector, not a scheduler. A coroutine
reaching here means hand-written code expected asyncio semantics;
say so instead of silently discarding it.

### next_run

```python
def next_run(spec_or_fn: Any, after: Optional[_dt.datetime] = None) -> _dt.datetime
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `spec_or_fn` | Any |  | positional or keyword |
| `after` | Optional[_dt.datetime] | None | positional or keyword |

The next fire time strictly after `after` (default: now).

`every` specs are phase-less (after + interval). Cron supports the
`*`, list, range and step forms; day-of-month and day-of-week both
must match (AND semantics), dow 0=Sunday.

### schedule

```python
def schedule(fn: Optional[Callable] = None, *, cron: Optional[str] = None, every: Optional[float] = None, daily: Optional[str] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Optional[Callable] | None | positional or keyword |
| `cron` | Optional[str] | None | keyword only |
| `every` | Optional[float] | None | keyword only |
| `daily` | Optional[str] | None | keyword only |

Mark a function as timer-triggered: `@schedule(cron="0 9 * * *")`,
`@schedule(every=60)` (seconds), or `@schedule(daily="09:30")`.

### store

```python
def store(fn: Optional[Callable] = None, *, name: Optional[str] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Optional[Callable] | None | positional or keyword |
| `name` | Optional[str] | None | keyword only |

Mark a function as a store-shaped branch head.

The writer emits `@store` over a fork branch whose head is a
vectorstore node, so the parse can re-type the gather call site from
the decorator. Inert marker, like @flow: the body (a vectorstore
search) is the behaviour; the decorator is the editor's signal.

### Constants (circuitflow.nodefns)

| Name | Value |
|---|---|
| `file` | `<circuitflow.nodefns._File object at 0x106b123c0>` |
| `files` | `<circuitflow.nodefns._Files object at 0x106b12510>` |
| `http` | `<circuitflow.nodefns._Http object at 0x106b11160>` |
| `mcp` | `<circuitflow.nodefns._Mcp object at 0x106b12a50>` |
| `save` | `<circuitflow.nodefns._Save object at 0x106b12660>` |
| `ui` | `<circuitflow.nodefns._Ui object at 0x106b127b0>` |
| `vectorstore` | `<circuitflow.nodefns._Vectorstore object at 0x106b12900>` |
| `wait` | `<circuitflow.nodefns._Wait object at 0x106b12270>` |

---

## circuitflow.openai_agents

The OpenAI Agents SDK bridge: CircuitFlow stations as SDK agents'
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

### arun_lane_agents

```python
async def arun_lane_agents(agents: Iterable[Any], ticket: Dict[str, Any], *, loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None, model: Any = None, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `agents` | Iterable[Any] |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `loopbacks` | Optional[Dict[str, Union[str, Tuple[str, int]]]] | None | keyword only |
| `model` | Any | None | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |

Await a lane of station agents over one envelope (async caller's form).

### build_lane_agents

```python
def build_lane_agents(steps: Iterable[Any], *, project: Any = None, station_model: Any = None, agent_model: Any = None, extra_tools: Optional[Iterable[Any]] = None) -> List[Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `steps` | Iterable[Any] |  | positional or keyword |
| `project` | Any | None | keyword only |
| `station_model` | Any | None | keyword only |
| `agent_model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |

Assemble a linear lane of CircuitFlow steps as SDK agents — one
`station_agent` per step, in order. Sequence them with
`run_lane_agents` (the loop-back bounds live there).

### run_lane_agents

```python
def run_lane_agents(agents: Iterable[Any], ticket: Dict[str, Any], *, loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None, model: Any = None, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `agents` | Iterable[Any] |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `loopbacks` | Optional[Dict[str, Union[str, Tuple[str, int]]]] | None | keyword only |
| `model` | Any | None | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |

Sequence station agents over one ticket envelope, code-orchestrated:
each agent runs in turn (its tool result rides the run context, never
the model's paraphrase), `send_back` routes within its loop-back
bound, exhaustion/`give_up`/`error` end the lane with the exit
restored. The longform-lane one-liner:

    @factory(board="local", gate="human")
    def release(ticket):
        return run_lane_agents(lane_agents, ticket,
                               loopbacks={"validate": ("build", 3)})

### set_default_model

```python
def set_default_model(model: Any) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `model` | Any |  | positional or keyword |

Set the SDK model every station agent runs under when none is
passed per-call (e.g. a LiteLLM/custom model, or a test fake).
`None` clears it (the SDK's own default resolution applies).

### stash_result

```python
def stash_result(ctx: Any, result: Any) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ctx` | Any |  | positional or keyword |
| `result` | Any |  | positional or keyword |

Record a station result on the run context and return it as the
tool's JSON text. The editable tool functions in generated longform
code call this after their station call — one line, so the body
stays a readable station call the user can customize around.

### station_agent

```python
def station_agent(step: Any, *, key: Optional[str] = None, instructions: Optional[str] = None, agent_model: Any = None, project: Any = None, station_model: Any = None, extra_tools: Optional[Iterable[Any]] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any |  | positional or keyword |
| `key` | Optional[str] | None | keyword only |
| `instructions` | Optional[str] | None | keyword only |
| `agent_model` | Any | None | keyword only |
| `project` | Any | None | keyword only |
| `station_model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |

Build the SDK Agent for one station: its only tool is the station
itself, its instructions say to call that tool once and reply with
only the JSON. `agent_model` is the SDK model for the agent loop
(falls back to `set_default_model(...)`, else the SDK default);
`station_model` is the CircuitFlow model the station runs on.

### station_tool

```python
def station_tool(step: Any, *, project: Any = None, model: Any = None, extra_tools: Optional[Iterable[Any]] = None, key: Optional[str] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any |  | positional or keyword |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `key` | Optional[str] | None | keyword only |

Adapt one CircuitFlow step into an Agents SDK function tool.

The tool takes no arguments (the envelope rides the run context, so
the model cannot distort it): it runs the station on
`ctx.context["work"]`, stashes the result dict at
`ctx.context["last_result"]` for the bridge runner, and returns it
as JSON text for the agent.

---

## circuitflow.procs

Procedures: a named sub-flow an agent can call, with no wiring.

On the canvas a Procedure is a named Start; every agent in the workflow gets
`proc_<name>` automatically. In a file the same thing is a plain function
marked `@proc` in the agent's module — the agent finds it, the model calls it,
and the result comes back as a tool result.

    @proc(description="Look up an order by its ID. Use when the user mentions one.")
    def lookup_order(orderId: str) -> dict:
            ...

The description is what the model reads, so it says WHEN to call, not how it
works. Parameters come from the signature, or from an explicit JSON Schema
when the procedure has one (the canvas's Parameters Schema maps onto this).

### ProcSpec

**dataclass**

```python
class ProcSpec(name: str, description: str, parameters: Optional[Dict[str, Any]] = None) -> None
```

| Field | Type | Default |
|---|---|---|
| `name` | str |  |
| `description` | str |  |
| `parameters` | Optional[Dict[str, Any]] | None |

### discover

```python
def discover(module_globals: Mapping[str, Any]) -> List[Tool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `module_globals` | Mapping[str, Any] |  | positional or keyword |

Every @proc defined in the agent's module, as `proc_<name>` tools.

### proc

```python
def proc(fn: Optional[F] = None, *, name: Optional[str] = None, description: Optional[str] = None, parameters: Optional[Dict[str, Any]] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Optional[F] | None | positional or keyword |
| `name` | Optional[str] | None | keyword only |
| `description` | Optional[str] | None | keyword only |
| `parameters` | Optional[Dict[str, Any]] | None | keyword only |

Mark a function as a procedure (a callable sub-flow).

---

## circuitflow.schema

A function's signature as the JSON Schema a model sees.

Kept apart from @agent because procedures and tools need the same reader, and
neither should import the other's decorator to get it.

### is_union

```python
def is_union(origin: Any) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `origin` | Any |  | positional or keyword |

### json_type

```python
def json_type(annotation: Any) -> Optional[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `annotation` | Any |  | positional or keyword |

### param_docs

```python
def param_docs(fn: Callable[..., Any]) -> Dict[str, str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Callable[..., Any] |  | positional or keyword |

`name: what it is` lines from the docstring (Google/Sphinx tolerant).

### parameters_of

```python
def parameters_of(fn: Callable[..., Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Callable[..., Any] |  | positional or keyword |

Just the parameters object, for callers that build the rest themselves.

### tool_schema

```python
def tool_schema(fn: Callable[..., Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Callable[..., Any] |  | positional or keyword |

The function's signature as an OpenAI-style tool schema.

---

## circuitflow.skills

Skills — filesystem packages of standing instructions for a step.

A skill is a folder (conventionally `skills/<name>/SKILL.md`) whose
markdown carries frontmatter `name`/`description` and a body of
domain instructions. `load_skills` reads them; `@agent(skills=...)`
and `@harness(skills=...)` append the bodies to the prompt/brief:

    @agent(model="fast", skills=["skills/billing", "skills/tone"])
    def support(ticket: dict) -> str: ...

Skills are files, versioned with the project like briefs — editing
expertise never touches flow code. Frontmatter is the tiny
`key: value` subset every SKILL.md uses; a file without it falls back
to its first heading as the name and its first paragraph as the
description.

### Skill

**dataclass**

```python
class Skill(name: str, description: str, body: str, path: str = '') -> None
```

| Field | Type | Default |
|---|---|---|
| `name` | str |  |
| `description` | str |  |
| `body` | str |  |
| `path` | str | '' |

### load_skills

```python
def load_skills(*paths: Union[str, Path]) -> List[Skill]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `paths` | Union[str, Path] |  | var positional |

Load skills from files or folders (each folder's SKILL.md).

### render_skills

```python
def render_skills(skills: Sequence[Skill]) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `skills` | Sequence[Skill] |  | positional or keyword |

The prompt section for a set of skills (empty string when none).

---

## circuitflow.stations

Stations: a harness session with a role.

A station is one step of a factory lane — research, build, validate, review.
The ROLE is the preset: it supplies the exit operations (how the station may
finish), the tool grants (what it may touch) and the standing brief. A brief
or docstring can add instructions; it can never remove the role's powers.

    # Extra instructions to the review station
    @station(role="review")
    def review(work: dict) -> dict:
        'Use headless Playwright for visual review.'

is a review station tuned with one extra instruction. A station with nothing
extra needs no function at all — name the role in the pipeline and its
default station runs. The function body is the docstring, never code: code
around a session goes in the optional `before=`/`after=` hooks.

### Station (circuitflow.stations, class)

**class**

```python
class Station(fn: Optional[Callable[..., Any]] = None, *, role: str, name: Optional[str] = None, model: Any = 'default', brief_file: Optional[str] = None, tools: Optional[Iterable[Any]] = None, exits: Optional[Iterable[str]] = None, project: str = '.', before: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None, after: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None, max_steps: Optional[int] = None, max_duration: Optional[float] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Optional[Callable[..., Any]] | None | positional or keyword |
| `role` | str |  | keyword only |
| `name` | Optional[str] | None | keyword only |
| `model` | Any | 'default' | keyword only |
| `brief_file` | Optional[str] | None | keyword only |
| `tools` | Optional[Iterable[Any]] | None | keyword only |
| `exits` | Optional[Iterable[str]] | None | keyword only |
| `project` | str | '.' | keyword only |
| `before` | Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] | None | keyword only |
| `after` | Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] | None | keyword only |
| `max_steps` | Optional[int] | None | keyword only |
| `max_duration` | Optional[float] | None | keyword only |

A tuned (or default) station: a callable step, `work -> result dict`.

Calling it runs one harness session — the role's brief (from the project's
`briefs/<role>.md` when present, else the built-in standing brief), the
extra instructions from the decorating function's docstring, the role's
exits and tools. The result is the harness dict: the exit payload plus
``exit``, ``steps``, ``usage`` and ``trace``.

#### __call__ (method)

```python
def __call__(work: Dict[str, Any], *, project: Optional[Any] = None, brief_root: Optional[Any] = None, model: Any = None, max_steps: Optional[int] = None, max_duration: Optional[float] = None, extra_tools: Optional[Iterable[Any]] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `work` | Dict[str, Any] |  | positional or keyword |
| `project` | Optional[Any] | None | keyword only |
| `brief_root` | Optional[Any] | None | keyword only |
| `model` | Any | None | keyword only |
| `max_steps` | Optional[int] | None | keyword only |
| `max_duration` | Optional[float] | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |

Call self as a function.

#### spec (method)

```python
def spec() -> Dict[str, Any]
```

### make_station

```python
def make_station(role: str, *, **overrides: Any) -> Station
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `role` | str |  | positional or keyword |
| `overrides` | Any |  | var keyword |

The default station for a role (what a role name in a pipeline means).

### move_to_lane_station

```python
def move_to_lane_station(to_list: str = '') -> Callable[[Dict[str, Any]], Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `to_list` | str | '' | positional or keyword |

A station whose completion parks the ticket in a named lane: the plant
hears ``exit: "route"``, moves the ticket onto ``to_list`` and ends the
pass — explicit parking without work (owner, 2026-12-16: a custom lane
becomes part of the pipeline). The canvas's Route-to-lane node compiles
to this; the audit trail carries the hop row the plant appends.

### resolve_station

```python
def resolve_station(item: Any) -> Callable[..., Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item` | Any |  | positional or keyword |

A pipeline entry -> the callable that runs one step of a lane.

A role name uses that role's default station; a `Station` is itself; any
other callable is used as-is (a plain function is a station whose work is
the function — the factory's tests and escape hatches rely on this).

### station (circuitflow.stations, function)

```python
def station(_fn: Optional[Callable[..., Any]] = None, *, role: str, name: Optional[str] = None, model: Any = 'default', brief_file: Optional[str] = None, tools: Optional[Iterable[Any]] = None, exits: Optional[Iterable[str]] = None, project: str = '.', before: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None, after: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None, max_steps: Optional[int] = None, max_duration: Optional[float] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `_fn` | Optional[Callable[..., Any]] | None | positional or keyword |
| `role` | str |  | keyword only |
| `name` | Optional[str] | None | keyword only |
| `model` | Any | 'default' | keyword only |
| `brief_file` | Optional[str] | None | keyword only |
| `tools` | Optional[Iterable[Any]] | None | keyword only |
| `exits` | Optional[Iterable[str]] | None | keyword only |
| `project` | str | '.' | keyword only |
| `before` | Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] | None | keyword only |
| `after` | Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] | None | keyword only |
| `max_steps` | Optional[int] | None | keyword only |
| `max_duration` | Optional[float] | None | keyword only |

Declare a tuned station. `role=` selects the powers; the function name
is the station's name; its docstring is the extra instructions.

### station_key

```python
def station_key(item: Any, resolved: Callable[..., Any]) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item` | Any |  | positional or keyword |
| `resolved` | Callable[..., Any] |  | positional or keyword |

The name loopbacks and the trail refer to a pipeline entry by.

### Constants (circuitflow.stations)

| Name | Value |
|---|---|
| `ROLES` | `{'plan': {'title': 'Plan', 'exits': ('complete', 'give_up', 'file_ticket', 'notify', 'error'), 'tools': ('read', 'list', 'search', 'web'), '…` |

---

## circuitflow.strands

The Strands bridge: CircuitFlow stations as Strands graph nodes, and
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

### apply_station_result (circuitflow.strands, function)

```python
def apply_station_result(state: Dict[str, Any], result: Any, station: str, *, loopback: Optional[Union[str, Tuple[str, int]]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `state` | Dict[str, Any] |  | positional or keyword |
| `result` | Any |  | positional or keyword |
| `station` | str |  | positional or keyword |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Thread one station result through the lane state dict (in place)
and return the exit name.

The editable-executor companion to `merge_station_result`: merges
the envelope (artifacts keyed by station, trail appended), counts
the loop-back attempt, and writes `work`/`exit`/`findings`/
`attempts` onto the state the edge conditions read. Generated
longform executors call this from `run_station`'s result handling
(the base `StationExecutor.invoke_async` does it for you); the
merge/attempts semantics stay lib-owned, identical across dialects.

### arun_lane_workflow (circuitflow.strands, coroutine)

```python
async def arun_lane_workflow(graph: Any, ticket: Dict[str, Any], *, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `graph` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Await a Strands graph over one envelope (the async caller's form).

### build_lane_workflow (circuitflow.strands, function)

```python
def build_lane_workflow(steps: Iterable[Any], *, loopbacks: Optional[Dict[str, Union[str, Tuple[str, int]]]] = None, name: str = 'lane', project: Any = None, model: Any = None, extra_tools: Optional[Iterable[Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `steps` | Iterable[Any] |  | positional or keyword |
| `loopbacks` | Optional[Dict[str, Union[str, Tuple[str, int]]]] | None | keyword only |
| `name` | str | 'lane' | keyword only |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Assemble a linear lane of CircuitFlow steps as a Strands Graph.

`steps` in order; `loopbacks={"validate": "build"}` (or
`{"validate": ("build", 2)}`) becomes a conditioned loop-back edge
with attempts counters — the same shape the shortform pipeline
runs. Returns the graph; invoke it via `run_lane_workflow`.

### route_for_exit (circuitflow.strands, function)

```python
def route_for_exit(exit_name: str, *, loopback_target: Optional[str] = None, within_bound: bool = True, next_name: Optional[str] = None) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `exit_name` | str |  | positional or keyword |
| `loopback_target` | Optional[str] | None | keyword only |
| `within_bound` | bool | True | keyword only |
| `next_name` | Optional[str] | None | keyword only |

The route one station's exit takes — the loop-back semantics
every bridge shares: within-bound `send_back` names the loop-back
target, exhaustion and give_up/error end the walk, anything else
names the next station (END when none).

### routed_to

```python
def routed_to(label: str, *, key: str = 'route') -> Callable[..., bool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `label` | str |  | positional or keyword |
| `key` | str | 'route' | keyword only |

An edge condition for workflow graphs: traverse when the source
executor left `invocation_state[key] == label` (condition/switch
steps set their route there). The workflow-writer's condition
edges use this; factory lanes use station_proceeds/station_looped_back.

### run_lane_workflow (circuitflow.strands, function)

```python
def run_lane_workflow(graph: Any, ticket: Dict[str, Any], *, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `graph` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Run a Strands graph over one ticket envelope; return the final
envelope WITH its exit restored (the plant routes on it). The
longform-lane one-liner:

    @factory(board="local", gate="human")
    def release(ticket):
        return run_lane_workflow(lane_graph, ticket)

### station_executor (circuitflow.strands, function)

```python
def station_executor(step: Any, *, project: Any = None, model: Any = None, loopback: Optional[Union[str, Tuple[str, int]]] = None, extra_tools: Optional[Iterable[Any]] = None, work_key: str = 'work', exit_key: str = 'exit', findings_key: str = 'findings', attempts_key: str = 'attempts') -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `step` | Any |  | positional or keyword |
| `project` | Any | None | keyword only |
| `model` | Any | None | keyword only |
| `loopback` | Optional[Union[str, Tuple[str, int]]] | None | keyword only |
| `extra_tools` | Optional[Iterable[Any]] | None | keyword only |
| `work_key` | str | 'work' | keyword only |
| `exit_key` | str | 'exit' | keyword only |
| `findings_key` | str | 'findings' | keyword only |
| `attempts_key` | str | 'attempts' | keyword only |

Adapt one CircuitFlow step into a Strands graph node executor.

### station_looped_back

```python
def station_looped_back(station: str, target: str, retries: int = 3, *, attempts_key: str = 'attempts', exit_key: str = 'exit') -> Callable[..., bool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `station` | str |  | positional or keyword |
| `target` | str |  | positional or keyword |
| `retries` | int | 3 | positional or keyword |
| `attempts_key` | str | 'attempts' | keyword only |
| `exit_key` | str | 'exit' | keyword only |

The edge condition for a loop-back: the station exited send_back
and the attempt count for `<station>-><target>` is within bound.

### station_proceeds

```python
def station_proceeds(station: str, *, has_loopback: bool = False, exit_key: str = 'exit') -> Callable[..., bool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `station` | str |  | positional or keyword |
| `has_loopback` | bool | False | keyword only |
| `exit_key` | str | 'exit' | keyword only |

The edge condition for "this station finished and the walk moves
on": the exit is not give_up/error, and — when the station has a
loop-back — not send_back (that exit belongs to the loop-back edge,
or ends the walk when exhausted).

### Constants (circuitflow.strands)

| Name | Value |
|---|---|
| `END` | `'__end__'` |

---

## circuitflow.tools

`@tool` — mark a function an agent may call.

The decorator is documentation for the reader and a hook for the editor; the
agent builds its schema from the signature, so marking a function is optional
when it is already listed in `tools=[...]`.

### Tool (circuitflow.tools, class)

**dataclass**

```python
class Tool(fn: Callable[..., Any], name: Optional[str] = None, description: Optional[str] = None, parameters: Optional[Dict[str, Any]] = None) -> None
```

| Field | Type | Default |
|---|---|---|
| `fn` | Callable[..., Any] |  |
| `name` | Optional[str] | None |
| `description` | Optional[str] | None |
| `parameters` | Optional[Dict[str, Any]] | None |

A callable with an explicit name, description and JSON Schema.

#### tool_name `property`

### as_tool

```python
def as_tool(item: Any) -> Tool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item` | Any |  | positional or keyword |

Normalise a function, a Tool, or a toolset object into Tools.

### as_tools

```python
def as_tools(items: Optional[Sequence[Any]]) -> List[Tool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `items` | Optional[Sequence[Any]] |  | positional or keyword |

Flatten functions, Tool specs and toolset objects into a list of Tools.

### define_tool

```python
def define_tool(fn: Callable[..., Any], *, name: Optional[str] = None, description: Optional[str] = None, parameters: Optional[Dict[str, Any]] = None) -> Tool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Callable[..., Any] |  | positional or keyword |
| `name` | Optional[str] | None | keyword only |
| `description` | Optional[str] | None | keyword only |
| `parameters` | Optional[Dict[str, Any]] | None | keyword only |

### tool (circuitflow.tools, function)

```python
def tool(fn: Optional[F] = None, *, name: Optional[str] = None, description: Optional[str] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Optional[F] | None | positional or keyword |
| `name` | Optional[str] | None | keyword only |
| `description` | Optional[str] | None | keyword only |

Mark a function as callable by an agent.

---

## circuitflow.harness.api

`@harness` — a coding agent as one step.

A harness is a step with a standing brief, a project folder, a curated tool
set and named ways to finish. Unlike `@agent`, it does not answer a question:
it does work, and it ends by calling one of its exit operations.

    @harness(brief_file="briefs/build.md", tools=["files", "shell"], project="/path/to/your-project")
    def build(ticket: dict) -> dict: ...

The decorator resolves the brief (file first), binds the tools to the project
folder, and returns the exit payload as a dict with `exit`, `steps`, `usage`,
`compacted` and `trace` alongside it. Nothing is printed: a harness is
headless, and whatever calls it decides how to show the trace.

### harness (circuitflow.harness.api, function)

```python
def harness(_fn: Optional[F] = None, *, model: Any = 'default', brief: Optional[str] = None, brief_file: Optional[str] = None, context: Optional[str] = None, tools: Iterable[Any] = ('files', 'shell'), knowledge: Optional[Sequence[Any]] = None, procs: bool = True, project: str = '.', exits: Optional[Sequence[str]] = None, max_steps: int = 20, duration: Optional[float] = None, max_nudges: int = 2, context_share: float = 0.55, sandbox: Any = None, tool_guards: Any = None, skills: Any = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `_fn` | Optional[F] | None | positional or keyword |
| `model` | Any | 'default' | keyword only |
| `brief` | Optional[str] | None | keyword only |
| `brief_file` | Optional[str] | None | keyword only |
| `context` | Optional[str] | None | keyword only |
| `tools` | Iterable[Any] | ('files', 'shell') | keyword only |
| `knowledge` | Optional[Sequence[Any]] | None | keyword only |
| `procs` | bool | True | keyword only |
| `project` | str | '.' | keyword only |
| `exits` | Optional[Sequence[str]] | None | keyword only |
| `max_steps` | int | 20 | keyword only |
| `duration` | Optional[float] | None | keyword only |
| `max_nudges` | int | 2 | keyword only |
| `context_share` | float | 0.55 | keyword only |
| `sandbox` | Any | None | keyword only |
| `tool_guards` | Any | None | keyword only |
| `skills` | Any | None | keyword only |

Decorator: a function that runs a headless coding-harness session.

---

## circuitflow.harness.session

One headless harness session: brief in, exit operation out.

The session owns the conversation and the loop — ask, run the tools, feed the
results back, compact when the window fills, stop when the model calls an exit
op. It renders nothing and prints nothing: the result is a structured object
and a trace, which is what a terminal, an editor or a factory board formats.

Two ways a model finishes, one vocabulary: an in-process model calls the exit
tool; a CLI agent (which cannot call our functions) answers in text and the
session records that as `complete` after validating the answer is non-empty.

### MissingExit (circuitflow.harness.session, class)

**class** — base: CircuitFlowError

```python
class MissingExit
```

A session that must end by calling an operation answered in prose instead.

### Session (circuitflow.harness.session, class)

**class**

```python
class Session(model: Model, brief: str, context: Optional[str] = None, tools: Optional[Mapping[str, Callable[..., Any]]] = None, extra_tools: Optional[Sequence[Tool]] = None, knowledge: Optional[Sequence[knowledge_api.Knowledge]] = None, workspace: Optional[Workspace] = None, exits: Optional[Sequence[ExitDefinition]] = None, max_steps: int = 20, max_nudges: int = 2, context_share: float = 0.55, sleep: Callable[[float], None] = <built-in function sleep>, duration: Optional[float] = None, clock: Callable[[], float] = <built-in function monotonic>) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `model` | Model |  | positional or keyword |
| `brief` | str |  | positional or keyword |
| `context` | Optional[str] | None | positional or keyword |
| `tools` | Optional[Mapping[str, Callable[..., Any]]] | None | positional or keyword |
| `extra_tools` | Optional[Sequence[Tool]] | None | positional or keyword |
| `knowledge` | Optional[Sequence[knowledge_api.Knowledge]] | None | positional or keyword |
| `workspace` | Optional[Workspace] | None | positional or keyword |
| `exits` | Optional[Sequence[ExitDefinition]] | None | positional or keyword |
| `max_steps` | int | 20 | positional or keyword |
| `max_nudges` | int | 2 | positional or keyword |
| `context_share` | float | 0.55 | positional or keyword |
| `sleep` | Callable[[float], None] | <built-in function sleep> | positional or keyword |
| `duration` | Optional[float] | None | positional or keyword |
| `clock` | Callable[[], float] | <built-in function monotonic> | positional or keyword |

A single run of a harness: one brief, one piece of work, one exit.

#### run (method)

```python
def run(material: Any) -> SessionResult
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `material` | Any |  | positional or keyword |

#### compact (method)

```python
def compact(force: bool = False) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `force` | bool | False | positional or keyword |

Compact when the trigger fires (or now, when forced). Returns whether it did.

### SessionResult (circuitflow.harness.session, class)

**dataclass**

```python
class SessionResult(exit: Exit, messages: List[Dict[str, Any]] = <factory>, trace: List[Dict[str, Any]] = <factory>, steps: int = 0, usage: Usage = <factory>, compacted: int = 0) -> None
```

| Field | Type | Default |
|---|---|---|
| `exit` | Exit |  |
| `messages` | List[Dict[str, Any]] | default_factory=<class 'list'> |
| `trace` | List[Dict[str, Any]] | default_factory=<class 'list'> |
| `steps` | int | 0 |
| `usage` | Usage | default_factory=<class 'circuitflow.models.base.Usage'> |
| `compacted` | int | 0 |

What one finished session produced.

#### as_dict (method)

```python
def as_dict() -> Dict[str, Any]
```

A flow-friendly shape: the payload, plus what ended it and its trace.

### SessionTimeout

**class** — base: CircuitFlowError

```python
class SessionTimeout
```

A session ran past its wall-clock cap (the factory's max duration).

### material_text

```python
def material_text(args: Sequence[Any], kwargs: Mapping[str, Any]) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `args` | Sequence[Any] |  | positional or keyword |
| `kwargs` | Mapping[str, Any] |  | positional or keyword |

### Constants (circuitflow.harness.session)

| Name | Value |
|---|---|
| `MAX_FAILURES` | `3` |
| `NUDGE` | `'The previous response did not fill in the required summary template. Do not call tools. Return the summary as text using the exact section …` |

---

Generated by `scripts/build_api_reference.py`; re-run it when public
signatures or docstrings change.
