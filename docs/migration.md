# Coming from LangGraph, CrewAI, agents frameworks…

The short version: in CircuitFlow the graph *is* the Python. Nodes are
functions, edges are calls, branches are `if`, loops are `for`, and the
return value is the end. If your current code already looks like that,
you are most of the way home; the mapping below covers the concepts
that have different names or addresses here.

```python
# LangGraph-flavoured sketch          # the same flow, plain Python
@agent(model="fast")                  @agent(model="fast")
def classify(ticket: dict) -> str:    def classify(ticket: dict) -> str:
    'urgent, normal or spam?'             'urgent, normal or spam?'

def route(state):                     @flow
    label = classify(state)           def triage(ticket: dict) -> dict:
    return "page" if label == "urgent" else "queue"
                                      label = classify(ticket)
                                      if label == "urgent":
                                          return page_oncall(ticket)
                                      return queue(ticket)
```

## Concept map (all of them)

| Where you are | Here |
|---|---|
| Node / task / step function | a plain function, or `@agent` for a model step |
| Graph edges, conditional edges | calls, `if`/`return`, `for` |
| Shared state dict / `TypedDict` state | locals and return values; pass the dict explicitly |
| Supervisor / router agent | an `@agent` (or plain `if`) returning a label, then code branches — see [Agents](agents.md) |
| Crew / role-playing agent config | `@agent` + a docstring prompt; roles are functions, not objects |
| Tool definition | a function with a docstring (schema from the signature), or `Tool`/`@tool` — see [Agents](agents.md#tools) |
| Memory / sessions | one call = one session; hold history yourself or via `chat` — see [Agents](agents.md#sessions-and-memory); harness compaction in [Harness](harness.md) |
| Knowledge base / retriever | a named store attached with `knowledge=[...]`, or called as `vectorstore.search(...)` — see [Knowledge](knowledge.md) |
| Human-in-the-loop interrupt | `ui.*` in a parked run: `--park`, answer later with `resume` — see [In production](enterprise.md#human-approval-pauses); factory equivalent is `gate="human"` |
| Checkpointer / thread store | run records (`circuitflow runs/inspect`, `RunStore` protocol) — the record of what ran; resume replays instead of restoring a stack |
| Streaming tokens/events | runner `on_event` events (CLI NDJSON); spans via the telemetry sink |
| Retry/timeout policy | per-call kwargs (`retries=`, `timeout=`) + CONFIG defaults — see [In production](enterprise.md#reliability-kwargs) |
| Cron / trigger | `@schedule(...)` + `circuitflow schedule` — see [In production](enterprise.md#schedule-runner) |
| Webhook endpoint | `circuitflow.serve` dialects (FastAPI/Flask/Django/Starlette/Lambda/stdlib) with `token=`/`auth=` |
| Eval / test harness | `provider: "fake"` models + `circuitflow.evalkit.evaluate` — see [In production](enterprise.md#testing-and-evaluating) |
| Tracing | run records + `./logging.md` handlers + optional OpenTelemetry sink |

## Per-framework notes

**LangGraph** — your nodes become functions and your `add_edge` calls
become the order you write them in. State you passed around explicitly
stays explicit (it is just a dict parameter). Interrupts become parks.
For a factory lane that must *be* a LangGraph graph, the library
generates one (`build_lane_graph`) — you do not have to choose forever.

**CrewAI / BeeAI / agents-as-objects frameworks** — a "crew" is usually
one function that calls agent steps in sequence; a "role" is a prompt
docstring on an `@agent`. If you liked declarative task lists, note
they buy little over the sequence written out — and written out is
what reads best in a year.

**LlamaIndex Workflows / event-driven engines** — handlers become
ordinary branches; if the event fan-out is the point, bridges generate
the workflow for you, but the plain-Python shape is the default answer.

**OpenAI Agents / ADK / Strands / MAF** — agent objects map to `@agent`
functions; handoffs are calls; guardrails and sessions are the plugs
documented on [Safety](safety.md) and [Agents](agents.md). Where a
framework's runtime is genuinely stronger for a lane (durable
execution, a hosted control plane), the library bridges to it rather
than re-implementing it worse — see [Factory](factory.md) on dialect
lane bodies.

## What deliberately has no equivalent

- **A separate graph-definition file.** The code is the definition;
  anything else would drift from it.
- **Hosted run persistence you must rent.** Records are a sqlite file
  you own, behind a protocol your warehouse can implement.
- **Decoration for its own sake.** `@flow` is a marker, steps are
  functions — nothing to learn beyond Python.
- **Realtime (duplex websocket) voice agents.** Turn-based voice IS
  supported (`VoiceSession`: transcribe → step → synthesize — see
  [Voice](voice.md)). What has no equivalent is the low-latency
  duplex transport itself (barge-in, live interruption): wrap your
  provider's realtime API as a tool if a workflow needs it.
- **A2A / agent-to-agent wire protocols.** Other agents reach yours
  as MCP servers (`mcp.serve_stdio`) or webhook endpoints
  (`circuitflow.serve`); there is no A2A server surface.
- **Generative frontend UI.** Presentation is the editor's half
  (Studio, the served board); the lib emits data and events, never
  components.
