# Flows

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

## What is not built yet

- `circuitflow run` (tracing, breakpoints, the event stream) — the file runs as
  plain Python today.
- The retry edge as an explicit construct. A bounded retry is plain Python
  today:

```python
for attempt in range(3):
    draft = write(state)
    review = critique(draft)
    if review["passed"]:
        break
    state = {**state, "feedback": review["findings"]}
```

- Layout (`LAYOUT`) is the editor's concern. Positions live in a deletable
  block at the bottom of a managed file; a generated file re-derives them when
  it is opened.
