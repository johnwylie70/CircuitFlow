# Flows

A flow is a plain Python function marked with `@flow`. Calls are steps, `if` is a branch, `for` is a loop, and `return` ends execution. Because `@flow` adds no runtime wrapper, `python triage.py` executes the exact code you wrote.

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

## Control is plain Python

- **Step:** a function or `@agent` call
- **Branch:** `if` / `elif` / `else`
- **Loop:** `for` over a collection
- **Fork / join:** `gather(...)` to collect parallel branch results
- **End:** `return`

There is no DSL to learn and no separate graph builder to keep in sync.

## Unmodeled steps

Statements that do not call a decorated function—such as plain helper calls or local assignments—remain visible in the file and appear as code blocks in Circuitry Studio. The Python file is always the source of truth; the diagram is a projection of it.

## Reusing flows

Because a flow is an ordinary function, one flow can call another directly:

```python
@flow
def nightly() -> None:
    for ticket in load_open_tickets():
        triage(ticket["id"])
```

If you want an **agent** to invoke a sub-flow as a tool, mark the function with `@proc` instead (see [Procedures](procedures.md)).

## Retries

Use `circuitflow.retry(step, judge, work)` for bounded critique-and-retry loops. On each pass, `judge` checks the result; if it rejects, its findings are passed into the next attempt (`work["feedback"] = findings`) up to `max_attempts` (default `3`). Exhaustion raises `RetryExhausted` carrying the last result.

```python
from circuitflow import retry

draft = retry(write, critique, state, max_attempts=3)
# critique(result) -> {"passed": bool, "findings": str}
```

Factory `loopbacks` run on this same contract inside a lane.

## Workflow dialects in Circuitry Studio

In Circuitry Studio, the code view includes a dialect picker supporting **CircuitFlow**, **LangGraph**, **Google ADK**, **Microsoft Agent Framework**, **OpenAI Agents SDK**, **IBM BeeAI**, **CrewAI**, **LlamaIndex**, and **Strands**.

Every dialect syncs two-way between the canvas and the file—selecting a node highlights its code, and editing conditions, prompts, or edges updates the canvas:

- **LangGraph:** `StateGraph` with node functions and conditional edges (`pip install circuitflow[langgraph]`).
- **Google ADK:** `@node` functions over `ctx.state` in a `Workflow` with explicit `Edge`s (`pip install circuitflow[adk]`).
- **Microsoft Agent Framework:** `Executor` steps transforming typed messages in a `WorkflowBuilder` (`pip install circuitflow[maf]`).
- **OpenAI Agents SDK:** One agent per step whose tool runs the step, sequenced in `run()` (`pip install circuitflow[openai]`).
- **IBM BeeAI:** Step functions over a Pydantic `State`, routing by returned step name (`pip install circuitflow[beeai]`; Python `>=3.11,<3.14`).
- **CrewAI:** Router methods on a `Flow[State]` subclass (`pip install circuitflow[crewai]`; Python `>=3.10,<3.14`).
- **LlamaIndex:** `@step` methods routing via event types (`pip install circuitflow[llama]`).
- **Strands:** Executor classes on a `GraphBuilder` with state-conditioned edges (`pip install circuitflow[strands]`).

Loops execute natively in each runtime, and agent steps wire directly to `CONFIG` model bindings.

## Debugging and editor layout

- **Breakpoints:** Step-through breakpoint debugging of Python flows is available in Circuitry Studio. When running standalone, `circuitflow run` streams per-node NDJSON events, records runs for `runs`/`inspect`, and supports pausing and resuming parked runs (see [In production](enterprise.md) and [CLI reference](cli.md)).
- **Canvas positions (`LAYOUT`):** Visual node coordinates live in an optional `LAYOUT` block at the bottom of Studio-managed files. You can safely delete it; Studio re-derives positions the next time the file is opened.
