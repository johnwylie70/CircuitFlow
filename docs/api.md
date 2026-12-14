# API at a glance

> [Docs](README.md) · [Tutorial](tutorial.md) · [API](api.md) · [Models](models.md) · [Agents](agents.md) · [Harness](harness.md) · [Knowledge](knowledge.md) · [Procedures](procedures.md) · [Flows](flows.md) · [Node functions](nodes.md) · [Factory](factory.md) · [Board](board.md) · [Issues](issues.md)


Every public name in `circuitflow`, one line each. The linked page for
each group has the long form with examples. `from circuitflow import ...`
covers the top block; the rest live under their modules.

## Build steps

| Name | What it is | Page |
|---|---|---|
| `agent` | One model step: docstring prompt, tools, structured result | [Agents](agents.md) |
| `harness` | A coding step: brief, project folder, tool grants, exit ops | [Harness](harness.md) |
| `station` | A harness with a role (exits/tools/brief preset); docstring = extra instructions | [Factory](factory.md) |
| `manager` | Declare a custom lane allocator (validated plan) | [Factory](factory.md) |
| `factory` | The plant: shortform declaration or `@factory` longform lane | [Factory](factory.md) / [Tutorial](tutorial.md) |
| `flow` | Marker: this function is a workflow (body is the structure) | [Flows](flows.md) |
| `retry` / `RetryExhausted` | Bounded back-edge: verdict first, findings ride forward | [Flows](flows.md) |
| `tool` / `Tool` / `define_tool` | A Python function as a model-callable tool | [Agents](agents.md) |
| `proc` | Mark a function for automatic exposure as a tool | [Procedures](procedures.md) |
| `stations` | Proxy usable inside a longform lane: `stations.build(work)` | [Factory](factory.md) |

## Models — `circuitflow.models`

| Name | What it is |
|---|---|
| `make(name, CONFIG)` / `get(name)` / `configure(CONFIG)` | Resolve a binding to a model object |
| `probe(cli)` | Ask a CLI agent its exact model ids and effort levels |
| `CliModel` | A CLI coding agent as a model (`model_id=`, `effort=`) |
| `OpenAICompatModel` / `OllamaModel` | Hosted/LAN and native-Ollama wires |
| `find_executable` / `user_bin_dirs` / `clear_cache` | Where CLIs live, per platform |
| `web_search` / `web_read` | Web lookup tools (harness `web` grant); providers via CONFIG `search` / env, Circuitry's keyless chain by default |
| `Reply`, `ToolCall`, `Usage` | The reply shape every provider returns |
| `CircuitFlowError` + `AuthError`, `RateLimit`, `ModelNotFound`, `ProviderDown`, `UnsupportedProvider`, `ModelReplyError`, `ContextOverflow` | Typed failures the loop acts on |

See [Models](models.md).

## Node functions — the canvas node's Python surface

What canvas nodes compile to, and the library calls underneath them.
`from circuitflow import ...` covers the first block; the rest live
under their modules and import lazily (nothing pulls a backend until
its function is called). See [Node functions](nodes.md) for the full
canvas-node → Python table and the per-runtime matrix.

| Name | What it is |
|---|---|
| `http`, `gather`, `wait`, `file`, `files`, `save`, `ui`, `vectorstore`, `mcp` | Tier-1 families (stdlib): HTTP/Action, Fork/Join, Wait, File, Files, Save, Confirmation/Choice/Form/Message/Upload, Vector Store as a step, MCP tools |
| `env`, `schedule` / `next_run`, `store` | `{{env.X}}` as a call; `@schedule(cron=…)` on the flow; `@store` marking a retrieval helper |
| `imgops` | Image Ops: Pillow ops + OpenCV/numpy detect ops (`[images]`) |
| `database` | Non-sqlite Database node via SQLAlchemy (`[db]`); sqlite stays inline stdlib |
| `notify` | Send Message: Slack/Discord/Teams/Telegram/email (stdlib) |
| `vision` | OCR + remove-background: RapidOCR + snipbg (`[vision]`) |
| `tovec` | To Vector: raster → SVG via vtracer (`[tovec]`) |
| `pdf` | `pdf.render(html)` → PDF bytes via weasyprint (`[docs]`) |
| `serve` | Webhook flows as an API, one contract per dialect: FastAPI `build_app` (`[serve]`), Flask `flask_app` (`[flask]`), Django `django_view`/`django_urls` (`[django]`), Starlette `starlette_app` (`[starlette]`), Lambda `lambda_handler` and stdlib `serve_stdlib` (no extra) |
| `report` | Report node: one model call → document + `outputExt`/mime hints |
| `stores` | Chroma engine behind the knowledge Store protocol (`[stores]`) |
| `chat` / `ChatSession` | Chat node: one call, or a held conversation (`response`/`fullHistory` modes) |
| `plugin` | Integration node: connect an API endpoint by its OpenAPI description — operations as callables and agent Tools (stdlib) |

## Run records — `circuitflow.runstore`

| Name | What it is |
|---|---|
| `RunStore` | Protocol: `start_run` / `record_event` / `finish_run` / `get_run` / `list_runs` — the run record behind `circuitflow run` |
| `MemoryRunStore` | In-process store (tests, embedding) |
| `SqliteRunStore` | The default store (`.circuitflow/runs.db`); custom backends implement the protocol |

See [In production](enterprise.md).

## Knowledge — `circuitflow.knowledge`

| Name | What it is |
|---|---|
| `Knowledge` | A named store resolved from CONFIG; queryable with `search()` |
| `MemoryStore` / `HttpStore` | In-process and HTTP store engines |
| `register_engine(name, factory)` | Add a store engine (chroma/qdrant/…) as an extra |

See [Knowledge](knowledge.md).

## Board — `circuitflow.board`

| Name | What it is |
|---|---|
| `Board` | The protocol: `add/ready/claim/update/get/delete/move/list/report/reports` |
| `MemoryBoard` | Ephemeral board (tests, embedding) |
| `SqliteBoard` | The local board: tickets + reports in the project's sqlite file (WAL) |
| `PostgresBoard` | The shared board: Postgres via the `postgres` extra, URL from `DATABASE_URL`; `factory(board="postgres")` shorthand |
| `create_ticket` / `get_ticket` / `list_tickets` / `update_ticket` / `delete_ticket` / `move_ticket` | CRUD + lane moves over any board (`move_ticket(..., before_id=…)` stamps the lane order the factory claims from) |

A custom board (Jira/GitHub adapter, your own system) implements the
same surface and feeds the plant unchanged. See [Factory](factory.md).

## Serving the plant — `factory(...).serve()`

`serve()` runs the plant until stopped (`once()` takes one CI batch
instead). With a lib-owned board it also serves the ticket board in the
browser; `board_ui` overrides that default.

| Option | Default | What it does |
|---|---|---|
| `host=` | `127.0.0.1` | Bind address (loopback). A non-loopback bind **requires** `password=` |
| `port=` | `8000` | Board port (`port=0` picks a free one; read `plant.board_url`) |
| `password=` | env `CIRCUITFLOW_BOARD_PASSWORD`, else none | Board login. No password = open on loopback only |
| `board_ui=` | follows board ownership | Force the served board on (`True`) or run headless (`False`) |
| `poll_interval=` | `0.5` | Seconds between claim polls |
| `start_paused=` | `False` | Come up paused — the header's **▶ Run** starts claiming |
| `stop_event=` | — | A `threading.Event` the caller sets to stop `serve()` |

The login form's username defaults to `operator`; set it once with
`factory(board_username=…)` (or in the board's config panel). Options
beyond serving — pipeline, lanes, gate, models, worktree scope — are
declaration arguments on `factory(...)` itself; see [Factory](factory.md).

## Logging & debugging (opt-in)

The library logs through stdlib `logging` under the `circuitflow`
namespace and is **silent by default** (a NullHandler; nothing prints or
writes). Turn it on in code — or plug in your own handlers (JSON stdout,
a database, an event API, your cloud's handler) via `handlers=`; see
[Logging](logging.md) for examples-first variants:

```python
from circuitflow import configure_logging

configure_logging("DEBUG")                          # stderr
configure_logging("DEBUG", filename="factory.log")  # a file
```

…or purely from the environment, picked up at import:

```bash
CIRCUITFLOW_LOG=DEBUG CIRCUITFLOW_LOG_FILE=factory.log python my_factory.py
```

What it covers: plant lifecycle (claims, pass outcomes, gate holds),
connection-cycle backoff, spec splits (filed counts and failures), board
actions, CLI model launch failures, and web-search provider refusals —
ticket ids, counts, provider names and truncated error text. Prompts,
ticket notes and credentials are never logged. Re-calling
`configure_logging` replaces the previous handler.

This is the lib's run log, mirroring Circuitry's Run Log entries in log
form: every harness session logs its finish (exit, steps, tokens), every
station logs start/finish (name, role, ticket, exit), retry edges log
each attempt's verdict and exhaustion, and factories log claims, pass
outcomes, gate parks and splits as they happen — tail the file (or
stderr) to follow a run live. See
[When things fail](board.md#when-things-fail-what-you-see-where) for what
the board itself shows you without any logging at all.

The same workflows and factories can also be tested and debugged
visually in Circuitry Studio: run them on the canvas, follow the Run Log
and the station monitor, and set breakpoints in the Python editor — the
Studio IDE breakpoint-debugs Python (pause, step, inspect variables)
while the workflow runs. Standalone, the lib's part of that story is
this logging plus the board's trails and banners, and the trace runner:
`circuitflow run <file>` executes the real code emitting per-node
events and records the run (`circuitflow runs` / `inspect` read it
back — see [In production](enterprise.md)); breakpoints and
step-through remain Studio-side (see [Flows](flows.md) and
[Debugging](debugging.md)).

## Versioning and stability

1.0.0 is the first PyPI release. After 1.0 the shape does not jump:

- **Additive-only growth** — new names, keyword-only parameters with
  defaults, new `CONFIG` keys, new protocol implementations (a new
  `RunStore` backend never touches existing code).
- **No breaking signature changes** outside a major version;
  deprecations warn for one minor release before removal, major
  changes ship with migration notes.
- **Run-record schema** versions internally; old `.circuitflow/runs.db`
  files keep opening (columns are added, never renamed away).
- **Dialect bridges** (LangGraph, ADK, CrewAI, …) are the fragile
  surface — upstream frameworks churn underneath them. They are
  compat-tested per release; an upstream rename is absorbed by the
  bridge so user files do not change.
- Doc-page examples double as contract tests: an example that stops
  running is a stability regression caught in CI, not by a user.
