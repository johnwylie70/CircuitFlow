# CircuitFlow

[![MIT licence](https://img.shields.io/badge/licence-MIT-green)](LICENSE)

**CircuitFlow** is an agentic orchestration library: you write your automation as plain Python — the way you already do — and the graph lives in the code, where you can see it, run it and share it. Or you design the flow on a canvas and the code writes itself. **It is the same file, both views are always true.**

Built by the [Circuitry](https://www.circuitry.dev) team, with first-class support inside Circuitry Studio — and it stands on its own: run it anywhere Python runs, and use it alongside LangGraph, CrewAI and friends.

A flow is a Python file. Functions are nodes, calls are edges, an `if` is a branch, and the layout of the picture is kept in one block at the bottom that is safe to delete. Run it with nothing installed (the core is pure standard library), or send it to LangGraph when you want a graph engine's features.

```python
from circuitflow import flow, agent

@agent(model="gpt-4o-mini", knowledge=my_store)   # knowledge attaches here
def classify(ticket: dict) -> str:
    """Classify the ticket's severity. Past cases are provided."""

@flow(name="triage")
def triage(ticket: dict) -> dict:
    data    = fetch_ticket(ticket)      # code node: a plain function
    verdict = classify(data)            # agent node
    # @branches: urgent -> notify, else -> archive
    if verdict.startswith("urgent"):
        notify(data, verdict)
    else:
        archive(data)
    return {"escalated": verdict.startswith("urgent")}
```

Open that file in [Circuitry Studio](https://www.circuitry.dev) and the canvas appears, in the positions the author laid out. Edit the canvas, the code updates. Edit the code, the canvas follows. Nothing is generated behind your back and nothing is ever lost: the canvas *patches*, it never rewrites.

Already have LangGraph code? Open it and the graph displays, read-only or fully co-editable — your builder calls stay yours.

CircuitFlow is a sibling of [Pyctures](https://github.com/johnwylie70/pyctures) and [synths](https://github.com/johnwylie70/synths-py), designed for projects made in Circuitry Studio.

## Sharing a file with Prefect, LangChain or CrewAI?

Their decorators use the same friendly names (`@flow` is Prefect's, `@tool` is
LangChain's). circuitflow never confuses them — it reads which import each
decorator came from. In a file that uses both, import with a namespace or an
alias and everything coexists:

```python
import circuitflow as cf

@cf.flow
def triage(ticket: dict) -> dict: ...
```

It stands alone: standalone flow files keep the short form: `from circuitflow import flow, agent`.

## Outside Circuitry

CircuitFlow needs no editor. The decorators are real runtime objects: `@flow`
registers with the runner, `@agent` attaches its config, and

```
python triage_flow.py        # or: circuitflow run triage_flow.py
```

executes the flow — attached `knowledge=`/`data=` stores still inject their
context automatically, UI nodes fall back to terminal prompts, and `to_langgraph()`
compiles to a StateGraph if you want a graph engine's features. The LAYOUT
block is inert data without a canvas. The core is pure standard library, so the
file runs anywhere Python runs: servers, laptops, Pyodide, phones — with the
extras it actually uses, and nothing else.

## Status

Planning. The design lives in Circuitry's plan: grammar, no-loss round trip, execution, adapters, environments. This README and the docs grow with the code — they are written together, from one source, so they never drift.

## Licence

MIT.
