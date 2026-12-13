# Flows

> [Docs](README.md) · [Tutorial](tutorial.md) · [API](api.md) · [Models](models.md) · [Agents](agents.md) · [Harness](harness.md) · [Knowledge](knowledge.md) · [Procedures](procedures.md) · [Flows](flows.md) · [Factory](factory.md) · [Board](board.md) · [Issues](issues.md)


A flow is a Python function. Its calls are steps, its `if` is a branch, its
`return` is the end. `@flow` marks it; the decorator adds nothing at run time,
so `python triage.py` runs exactly the code you see.

```python
from circuitflow import agent, flow

@agent(model="fast")
def classify(ticket: dict) -> str:
    'Is this ticket urgent, normal or spam?'

@flow
def triage(ticket_id: str) -> dict:
    ticket = load_ticket(ticket_id)
    severity = classify(ticket)
    if severity == "urgent":
        page_oncall(ticket)
    else:
        queue(ticket)
    return {**ticket, "severity": severity}
```

## Control is Python

- a **step** is a call;
- a **branch** is an `if`/`elif`/`else`;
- a **loop** is a `for` over a collection;
- a **fork** is `gather(...)` when you want the branches to run at the same
  time;
- a **return** is the end of the flow.

There is no second language to learn and no graph builder to keep in sync.

## Steps that are not modelled

Nothing is hidden: a statement that is not a call to a decorated function is
still a step the reader can see (a function call, an assignment, a piece of
code). In the editor it is shown as opaque code, which is the honest rendering
— the file is the source of truth, and the diagram is a view of it.

## Reuse

A flow is an ordinary function, so another flow can call it:

```python
@flow
def nightly() -> None:
    for ticket in load_open_tickets():
        triage(ticket["id"])
```

For an agent to call a flow, mark it with `@proc` instead (see
[Procedures](procedures.md)) — that is what makes it a tool.

## Workflow dialects in the editor

In Circuitry Studio, a workflow's generated Python has a dialect picker
(the same picker the factory code view carries): CircuitFlow, LangGraph,
Google ADK, Microsoft Agent Framework, OpenAI Agents SDK, or IBM
BeeAI, CrewAI, LlamaIndex, or Strands. Every
dialect is two-way —
clicking a canvas node highlights its step in the code, placing the
cursor in a step selects its canvas node, and editing a step (or the
wiring) and applying updates the matching canvas node: code bodies,
condition expressions, switch cases, agent prompts and edges all
recover from the code.

- LangGraph: a `StateGraph` with node functions and conditional edges.
- Google ADK: one `@node` function per step over `ctx.state`, a
  `Workflow` with explicit `Edge`s (`pip install circuitflow[adk]` to
  run the generated file standalone beyond the editor).
- Microsoft Agent Framework: one `Executor` per step transforming a
  typed message, a `WorkflowBuilder` with switch-case routing
  (`pip install circuitflow[maf]`).
- OpenAI Agents SDK: one agent per step whose tool runs the step,
  sequenced in code by `run()` — no handoffs
  (`pip install circuitflow[openai]`, plus a model for the agents).
- IBM BeeAI: one step function per step over a pydantic `State`,
  routing by the returned step name (`Workflow.END` finishes)
  (`pip install circuitflow[beeai]`; Python >=3.11,<3.14).
- CrewAI: one router method per step on a `Flow[State]` subclass,
  routing by the returned label (`to_end` finishes)
  (`pip install circuitflow[crewai]`; Python >=3.10,<3.14).
- LlamaIndex: one `@step` method per step, routing by the returned
  event type (`StopEvent` finishes); the state rides on the events
  (`pip install circuitflow[llama]`).
- Strands: one executor class per step on a `GraphBuilder`, edges
  conditioned on the route the step left in the invocation state
  (`pip install circuitflow[strands]`).

Loops iterate for real in every graph dialect, each in its runtime's
own mechanism (ADK's dynamic driver, MAF's advance cycle, the Agents
SDK's for-block in `run()`, BeeAI's driver step calling the body
steps, CrewAI's driver method calling the body methods, LlamaIndex's
driver step with the body tail returning a back-event, Strands'
driver executor invoking the body executors); agent steps are real `@agent` functions wired to CONFIG
stores.

## What is not built yet

- `circuitflow run` (tracing, breakpoints, the event stream) — the file runs as
  plain Python today. Visual testing and Python breakpoint debugging of
  flows and factories live in Circuitry Studio (see
  [Logging & debugging](api.md#logging--debugging-opt-in)); the lib's
  standalone runner is still pending.

The retry edge is a helper, `circuitflow.retry(step, judge, work)`: the
verdict is checked first, then the cap (default 3 attempts), and the
findings ride forward into the next lap's work. Exhaustion raises
`RetryExhausted` carrying the last result — the caller decides where it
goes. Written out longhand it is the bounded loop every Python engineer
already writes:

```python
from circuitflow import retry

draft = retry(write, critique, state, max_attempts=3)
# critique(result) -> {"passed": bool, "findings": str}
# on rejection the next lap's work carries work["feedback"] = findings
```

A factory's `loopbacks` run on this same contract inside a lane.

- Layout (`LAYOUT`) is the editor's concern. Positions live in a deletable
  block at the bottom of a managed file; a generated file re-derives them when
  it is opened.
