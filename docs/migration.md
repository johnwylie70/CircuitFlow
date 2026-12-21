# Coming from LangGraph, CrewAI, and other frameworks

In CircuitFlow, the Python control flow *is* the graph: functions are nodes, calls are edges, `if` is a branch, `for` is a loop, and `return` ends execution.

**Other frameworks (builder-style):**

```python
@agent(model="fast")
def classify(ticket: dict) -> str:
    """Reply with urgent, normal, or spam."""

def route(state):
    label = classify(state)
    return "page" if label == "urgent" else "queue"
```

**CircuitFlow (plain Python):**

```python
@agent(model="fast")
def classify(ticket: dict) -> str:
    """Reply with urgent, normal, or spam."""

@flow
def triage(ticket: dict) -> dict:
    label = classify(ticket)
    if label == "urgent":
        return page_oncall(ticket)
    return queue(ticket)
```

---

## Concept map

| Framework concept | CircuitFlow equivalent |
|---|---|
| Node / task / step | A plain Python function, or `@agent` for a model call |
| Graph edges & conditional edges | Function calls, `if` / `else`, `for`, `return` |
| Shared `StateGraph` / `TypedDict` | Local variables and explicit dict/return values |
| Supervisor / router agent | An `@agent` returning a label, branched with `if` ([Agents](agents.md)) |
| Crew / role-playing agent | `@agent` with a docstring prompt ([Agents](agents.md)) |
| Tool definition | Plain function with docstring + type hints, or `Tool` / `@tool` ([Agents](agents.md#tools)) |
| Memory / sessions | Stateless per call; pass `history` list in, or use `@harness` compaction ([Harness](harness.md)) |
| Knowledge base / retriever | Named store via `knowledge=[...]` or `vectorstore.search(...)` ([Knowledge](knowledge.md)) |
| Human-in-the-loop interrupt | `ui.*` with `--park` and `circuitflow resume`, or `gate="human"` on a factory ([Durable runs](runs.md#human-approval-pauses)) |
| Checkpointer / thread store | Run records (`circuitflow runs` / `inspect`, `RunStore` protocol; resume replays from top) |
| Streaming tokens / events | `@agent(on_token=...)`, `on_event` / NDJSON CLI events, SSE serving |
| Retry / timeout policy | Per-call kwargs (`retries=`, `timeout=`) + `CONFIG` defaults ([In production](enterprise.md#reliability-kwargs)) |
| Cron / scheduled trigger | `@schedule(...)` + `circuitflow schedule` ([Schedules & jobs](scheduling.md#schedule-runner)) |
| Named queues / task queues / worker pools | Named `Queue` + `@worker` + `put`/sources/sinks, with leases, retries, priority, dedupe and dead-letter ([Queues & workers](queues.md)); plus the factory board (tickets) and simple `SqliteJobQueue` |
| Webhook endpoint | `circuitflow.serve` (FastAPI, Flask, Django, Starlette, Lambda, stdlib) with `token=` / `auth=` |
| Eval / test harness | `{"provider": "fake"}` + `circuitflow.evalkit.evaluate` ([In production](enterprise.md#testing-and-evaluating)) |
| Logging & tracing | Run records + [Logging](logging.md) handlers + optional OpenTelemetry sink |

---

## Migration notes by framework

- **LangGraph:** Your node functions stay functions; `add_edge` and conditional routers become ordinary Python order and `if` statements. If you want to keep an existing `StateGraph` inside a factory lane, see [Framework dialects](dialects.md#langgraph).
- **CrewAI / BeeAI:** Replace declarative crew/task lists with a `@flow` calling `@agent` functions in sequence. The sequence stays readable as plain Python.
- **LlamaIndex Workflows:** Event handlers become direct function calls and branches. Use the [LlamaIndex bridge](dialects.md#llamaindex-workflows) if you want to run an existing event-driven workflow inside a factory lane.
- **OpenAI Agents / ADK / Strands / MAF:** Agent objects map to `@agent` functions; handoffs are plain calls; guardrails and sessions plug in as decorators ([Agents](agents.md), [Safety](safety.md)).
- **Temporal / Prefect / Celery / Inngest:** Keep the engine when you need replay determinism, backfills, or a managed broker. Named queues (`Queue` + `@worker`, with leases, retries and dead-letter) are the in-library model for offloading work without a broker ([Queues & workers](queues.md)); the factory board covers ticket-shaped work and `SqliteJobQueue` covers simple flow-run dispatch. Keep the engine for replay determinism, backfills, or a managed broker.

---

## Intentional non-equivalents

- **Separate graph-definition files:** The Python file is the definition; Circuitry Studio projects diagrams directly from it so code and canvas never drift.
- **Required hosted persistence:** Run records live in local SQLite by default behind the `RunStore` protocol so you can plug in your own database.
- **Duplex realtime voice sockets:** Turn-based voice is built in ([Voice](voice.md)). For live barge-in over duplex WebSockets, wrap your provider's realtime API as a tool inside a flow.
- **A2A wire protocols:** Expose workflows to other agents as MCP servers (`mcp.serve_stdio`) or HTTP webhooks (`circuitflow.serve`).
- **Generative UI components:** UI presentation lives in Circuitry Studio and the served factory board; the library emits structured data and events.
