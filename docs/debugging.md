# Debugging workflows and factories

> [Docs](README.md) · [Tutorial](tutorial.md) · [API](api.md) · [Models](models.md) · [Agents](agents.md) · [Harness](harness.md) · [Knowledge](knowledge.md) · [Procedures](procedures.md) · [Flows](flows.md) · [Factory](factory.md) · [Board](board.md) · [Issues](issues.md) · [Debugging](debugging.md)

A workflow or factory that misbehaves should be traceable end to end:
what ran, in what order, what it decided, and where it gave up.
Circuitry Studio and the CircuitFlow library split that job between
them.

## In Circuitry Studio

- **Run it on the canvas.** Workflows and factories run from the canvas
  the same way they run from Python — the canvas is the program.
- **Follow the Run Log.** Every node and station run lands in the Run
  Log with its name, type, start time, duration, outcome, depth, and
  skip/error reason — the track record of a run, readable after the fact.
- **Watch stations live.** The station monitor shows each running
  station's conversation as it happens.
- **Breakpoint-debug the Python.** The Studio code editor
  breakpoint-debugs Python: set breakpoints in the margin, pause a run,
  step through it, and inspect variables while the workflow is stopped.

## With the Python library alone

The library logs — opt-in, silent until you ask for it:

```python
from circuitflow import configure_logging

configure_logging("DEBUG")                          # stderr
configure_logging("DEBUG", filename="factory.log")  # a file
```

Or from the environment, picked up at import:
`CIRCUITFLOW_LOG=DEBUG CIRCUITFLOW_LOG_FILE=factory.log python my_factory.py`.

The log is the lib's run log in text form: sessions log their finish
(exit, steps, tokens), stations log start/exit per ticket, retry edges
log each verdict, and factories log claims, pass outcomes, gate parks,
spec splits, connection backoffs and board actions. It never logs
prompts, ticket notes or credentials. Full reference:
[Logging & debugging](api.md#logging--debugging-opt-in).

## On the served board

Failures surface where you are looking — split errors as a banner plus
the spec's trail, web-search provider trouble as a banner, connection
outages as the 🔌 card badge, and station failures in Triage with the
reason on the trail (see
[When things fail](board.md#when-things-fail-what-you-see-where)).

## The standalone runner

`circuitflow run` executes the file's real code under the trace runner
and streams one NDJSON event per node boundary as it happens; the run
is recorded by default, so after the fact you can replay exactly what
ran:

```bash
circuitflow run triage.py --input '{"ticket_id": 7}'   # live node events
circuitflow inspect <run-id>                           # the same events, kept
circuitflow runs                                       # every recorded run
```

In library code the same events arrive through `on_event=` on
`circuitflow.core.runner.run` (see [API](api.md#run-records--circuitflowrunstore)).
Visual testing and breakpoint debugging of Python flows and factories
live in Circuitry Studio, above; standalone, the live event stream,
run records, parked-question inspection and this logging are the
debugging story.
