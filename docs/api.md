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
| `skills` / `load_skills` | SKILL.md packages appended to agent prompts / harness briefs | [Agents](agents.md#skills) |

## Models — `circuitflow.models`

| Name | What it is |
|---|---|
| `make(name, CONFIG)` / `get(name)` / `configure(CONFIG)` | Resolve a binding to a model object |
| `probe(cli)` | Ask a CLI agent its exact model ids and effort levels |
| `CliModel` | A CLI coding agent as a model (`model_id=`, `effort=`) |
| `OpenAICompatModel` / `OllamaModel` | Hosted/LAN and native-Ollama wires |
| `AnthropicModel` / `GoogleModel` | Native Anthropic Messages and Google Gemini wires |
| `voice` module | `VoiceSession` (turn/stream/feed with utterance endpointing + pause nudges); `voice_agent(model, brief=/context=/abilities=/tools=)` (`VoiceAgent`); `make_intent_step(model)`; `OpenAICompat`/`Deepgram`/`ElevenLabs`/`LocalWhisper` transcribers+synthesizers; `listen_local(session)` (`[voice-local]`); `voice_route`/`voice_event_route`/`voice_websocket` serve adapters; `voice_from_config(CONFIG, step)` |
| `find_executable` / `user_bin_dirs` / `clear_cache` | Where CLIs live, per platform |
| `web_search` / `web_read` | Web lookup tools (harness `web` grant); providers via CONFIG `search` / env, Circuitry's keyless chain by default |
| `Reply`, `ToolCall`, `Usage` | The reply shape every provider returns |
| `CircuitFlowError` + `AuthError`, `RateLimit`, `ModelNotFound`, `ProviderDown`, `UnsupportedProvider`, `ModelReplyError`, `ContextOverflow` | Typed failures the loop acts on |

See [Models](models.md).

## Node functions — every processing function, one line each

What a workflow node compiles to, and the library call underneath it.
`from circuitflow import ...` covers the first group; the rest live
in their modules and import lazily (nothing pulls a backend until its
function is called). Call examples for all of these are on
[Node functions](nodes.md) and [In production](enterprise.md).

| Family | Functions |
|---|---|
| `http` | `post(url, method="POST", body=…, retries=/timeout=/idempotency_key=)` · `get/put/patch/delete(url, …)` · `request(method, url, …)` · `configure(CONFIG)` — JSON in/out; HTTP errors return `{error, status, data}` |
| `gather` | `gather(*branch_results)` → list, in branch order |
| `wait` | `seconds(n[, value])` · `until(iso[, value])` |
| `file` | `read(path)` · `write(path, data)` (passes data through) |
| `files` | `iterate(dir)` → descriptors · `collect(dir, items)` |
| `save` | `files(dest, items)` — tabular rows save as one CSV |
| `ui` | `confirm(prompt)` · `choice(options, prompt)` · `form(fields, prompt)` · `message(text)` · `file(prompt)` — prompts in a terminal, auto-decide headless, park under `--park` |
| `vectorstore` | `search(store, query=, top_k=)` · `register(name, store)` · `configure(CONFIG)` · `get(name)` |
| `mcp` | Consume: `tools(server_id, filter=)` → Tools · `register_server(id, command=)` or `register_server(id, url=, token_env=)` · `configure(CONFIG)` · `close_all()` · Create: `serve_stdio(tools)` — your functions as an MCP server over stdio |
| `env` | `env(name, default=None)` |
| `schedule` | `@schedule(cron=…)` / `@schedule(every=seconds)` / `@schedule(daily="HH:MM")` · `next_run(spec_or_fn)` |
| `store` | `@store` — marks a retrieval helper (editor signal, inert at runtime) |
| `imgops` `[images]` | `resize` · `rotate` · `flip` · `crop` · `convert` · `strip_metadata` · `watermark` · `layers` · `favicon_set` · `app_icon_set` · `canny` · `edge_detect` · `threshold` · `find_contours` · `detect_shapes` (returns `{type, imageData/outputExt/…}` shapes) |
| `database` `[db]` | `query(sql, params, *, engine, file, dsn, retries=, retry_backoff=)` → rows · `execute(…)` → `{rowcount}` (sqlite works stdlib-only) |
| `notify` | `send(text, channel="slack", *, webhook_url=, …)` — slack/discord/teams/telegram/email, credentials from env |
| `vision` `[vision]` | `ocr(image)` → `{text, lines}` · `remove_background(image)` → PNG result |
| `tovec` `[tovec]` | `to_svg(image)` → SVG result |
| `pdf` `[docs]` | `render(html, base_url=)` → PDF bytes |
| `serve` | `build_app`/`webhook_app`/`serve` (`[serve]`) · `flask_app`/`serve_flask` (`[flask]`) · `django_view`/`django_urls` (`[django]`) · `starlette_app` (`[starlette]`) · `lambda_handler` · `stdlib_handler`/`serve_stdlib` (no extra) — all: `token=`/`auth=` gate, POST JSON in, flow result out |
| `report` | `report(data, *, model=, template=, format=, config=)` → document + `outputExt`/mime hints |
| `stores` | `chroma_store(name, documents=, path=, description=)` (`[stores]`) · `qdrant_store(name, documents=, *, url=/path=, embed=, dim=)` (`[qdrant]`) · `pgvector_store(name, documents=, *, dsn, embed=, dim=)` (`[pgvector]`) · `register_engines()` (knowledge `engine="chroma"\|"qdrant"\|"pgvector"`) |
| `plugin` | `load_plugin(manifest, *, base_url=, token_env=)` → operations as callables (`api.get_issue(…)`) and `.tools`; `Plugin` class; manifest as dict/JSON/path/URL |

## Run records — `circuitflow.runstore`

| Name | What it is |
|---|---|
| `RunStore` | Protocol: `start_run` / `record_event` / `finish_run` / `get_run` / `list_runs`, plus `park_run` / `resume_run` for human approval pauses |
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
- Per-release changes are listed in `CHANGELOG.md` at the repository
  root.
