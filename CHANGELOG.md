# Changelog

## 1.7.0 — Cogerra

- **Renamed from CircuitFlow to Cogerra** — `pip install cogerra`, import from
  `cogerra`, CLI command `cogerra`. The PyPI project is new; `circuitflow` stays
  available as a compatibility metapackage and import shim (with migration
  warning), and legacy `CIRCUITFLOW_*` environment variables and `.circuitflow`
  local state are picked up automatically.
- `cogerra-finetune` 0.2.0 carries the matching rename; `circuitflow-finetune`
  remains as a compatibility metapackage.

## 1.6.0 — the MLOps ledger: eval history, auto-baselines, model versions and pricing

- **Zero-setup MLOps ledger (`circuitflow.state`)** — a stdlib-only SQLite
  ledger at `.circuitflow/state.db` (`CIRCUITFLOW_STATE_DB` overrides;
  `CIRCUITFLOW_STATE=off` disables). It is an index over the portable bundle
  files, not the artifact store; write failures warn and never break a flow.
  Extensible with the `StateStore` protocol (`state.configure_state(store=...)`),
  `state.register_price_source(fn)` and `state.register_hook(event, fn)`.
- **Automatic eval tracking and baselines** — every `evaluate(...)`,
  `evaluate_async(...)` and `circuitflow eval` run records an `eval_id`,
  pass rate, usage, cost, model ref and duration. Rerunning the same suite
  name auto-compares with the previous run: CLI JSON gains
  `auto_baseline.id`, `.delta` and `.diff` (`fixed` / `regressed` / `added` /
  `removed`), the receipt shows the delta and fixed/regressed count, and
  `report.metadata` carries `baseline_id` / `baseline_delta` (plus
  `report.baseline_diff`). Explicit `--baseline` still works for pinned CI gates.
- **Pricing and automatic eval cost** — a bundled model-price seed is stored
  in the ledger and overridden by `CONFIG["pricing"]`, `circuitflow pricing
  set`, or a registered price source. Agent usage is metered and priced
  automatically during evals; missing prices stay unknown (`None`) with a
  one-time warning rather than silently counting as zero.
- **Model versions, promotion and rollback** — `job.package(...)` registers
  an immutable version (content hash, manifest, binding entry, scorecard,
  lineage); `job.promote("prod")` / `job.rollback("prod")` (and
  `circuitflow finetune promote|rollback`) manage aliases with audit history.
  Versioned bindings resolve as normal models: `@agent(model="name@prod")`
  or pinned `name@2`.
- **CLI** — new `circuitflow models list|show|promote|rollback|history`,
  `circuitflow pricing list|show|set` and `circuitflow state show|export`
  (human receipts by default, `--json` for automation); `circuitflow eval`
  prints its receipt to stderr while stdout stays machine JSON.
- **Fine-tuning package `circuitflow-finetune 0.1.1`** — packaging registers
  versions, `job.promote` / `job.rollback` methods and CLI commands,
  state-disabled fallback so portable bundles still work.
- **Docs and agent skills** — new MLOps coverage page and improvement-loop
  tutorial (intent/outcome, iterate → auto-compare → fine-tune → promote /
  rollback → coding-agent-driven), refreshed CLI/Models/Fine-tuning/Evals/
  Observability/Portable/Safety/Harness pages with Extend-and-integrate hooks,
  updated CircuitFlow authoring skill and Circuitry Studio's CircuitFlow skill.

## 1.5.0 — webhook seams, the production eval loop, cross-session memory and fine-tuning

- **Fine-tuning stack** — `circuitflow-finetune` (`pip install "circuitflow[finetune]"`): Hugging Face model download/search, typed training records and builders (evals, conversations, corpus, files), loss-masked chat-template rendering, local/SSH/GPU training, held-out scorecards with judges, measured GGUF/MLX quant variants, model packaging for transformers/vLLM/llama.cpp/Ollama/browser WASM, `deploy("huggingface")` / `deploy("local")`, and a reference browser chat. See the guide: https://www.circuitry.dev/circuitflow/hf-to-browser

- **`on_event=` on every serve dialect** — the request lifecycle as plain
  dicts: `{"kind": "request", "path": …}` on arrival, then one terminal
  `{"kind": "result", "path": …, "status": …}` or `{"kind": "error", …,
  "error": "Type: msg"}` for flow exceptions. Hook errors are logged and
  dropped — analytics never breaks the endpoint. Streaming routes emit
  their terminal event from the frame stream (the frames themselves go to
  the client, not the hook).
- **`rate_limit=` on every serve dialect** — requests per 60-second
  window, per route path, per process; over the cap is a 429 checked
  before the token gate, so the auth path is protected too. Non-positive
  or non-integer values fail at build time. Fixed window and per-process
  by design: per-client keys and fleet-wide caps belong to a gateway or
  to the async shape (`queue_route` + a queue `rate_limit` checked at
  claim time) — documented, not hidden.
- Covers `build_app`, `flask_app`, `lambda_handler`, `django_view` /
  `django_urls` (one shared limiter across the urlconf), `starlette_app`,
  `stdlib_handler` / `serve_stdlib`; `serve`, `webhook_app` and
  `serve_flask` pass the kwargs through. Multi-route handlers now bind
  their route path at build time (events and caps are per-route even
  with several routes mounted).
- `examples/webhook_endpoint.py` — the two-minute version: a flow served
  on a port with analytics and a cap, plus the async `queue_route`
  shape for long-running work.
- **Production eval loop** — `runstore.recent_runs(store, hours=, sample=,
  where=, entry=)` samples recent run records (events included);
  `evalkit.merge_cases(existing, new, dedupe_on="input")` merges case
  lists with first-occurrence-wins so re-grading a window never doubles
  the dataset. Together with `cases_from_events` they close the loop:
  production runs → cases → dataset → CI gate. `recipes/grade_production.py`
  is the whole thing, runnable on a timer via `@schedule`.
- **Service listeners** — verified `auth=` hook factories `slack_auth`,
  `github_auth`, `stripe_auth` (HMAC over the raw request body, replay
  windows, fail closed); the auth hook now receives `info["raw"]` (the
  body exactly as received) in every dialect. `slack_route(queue)` adds
  Slack's URL-verification challenge to `queue_route`. Recipes:
  `slack_listener.py`, `github_webhook.py` — message triage, intake +
  worker, no factory required.
- **Queue ops** — `stale_seconds` reclaims items held too long even while
  their lease renews (a hung worker cannot hold an item forever; all three
  backends); `auto_pause_after` pauses a queue after N consecutive
  failures (a success resets the streak, `resume()` reopens);
  `queue.metrics()` returns counts/in-flight/oldest-wait/fail-streak/
  paused/dead as plain data.
- **Schedule ops** — `@schedule(tz=...)` anchors cron/daily to a zone's
  wall clock (validated at decoration); `@schedule(alert=...)` hooks
  errors and late firings (>2× interval — the missed-run signal);
  `SqliteScheduleState.claim` and new `PostgresScheduleState` let several
  runners fire a schedule exactly once (claim-before-run in `run_due`).
- **Cross-session memory** — `memory(key, persist=...)` is a keyed notepad
  that outlives one agent call: `remember(text)` files a note, `recall(query)`
  returns the closest ones (keyword-scored, newest-first tie-break, the same
  honesty as the knowledge stores), and `.tool()` hands the model a `recall`
  tool for `@agent(tools=[...])`. Backends are a role — `remember`/`recall`:
  `SqliteMemory` (default, `.circuitflow/memory.db`), `InMemoryMemory`,
  `PostgresMemory` (shared across processes); a vector index or external
  memory service plugs in through `persist=`.

## 1.4.4 — quality checklists, review testing defaults and spec-split research

- **Quality checklists (`checklist(domain)` tool)** — every station session can
  pull concrete common-defect checks on demand for `web`, `mobile-app`, `app`,
  `game-2d`, `game-3d`, `3d`, `api`, `cli`, `media` and `docs`; ticket turns
  suggest the relevant domains automatically. The 3D-game list covers
  z-fighting/polygon flicker, culling/clipping, lighting/UVs, character
  proportions, rig/animation faults and "too simplistic" fidelity checks; docs
  covers drift/gap detection on public surfaces and a no-internals boundary.
- **Review/Visual QA testing** — review and visualqa presets gain `shell` so
  headless plants can launch the app and drive Chrome/Chromium via
  chrome-devtools, Playwright or Puppeteer. Briefs tell stations to test
  appropriately for the surface and follow the ticket's `test_strategy` or
  Context when it names a method. Capability probing now counts shell as a
  browser-capable grant; non-visual tickets and plans marked `skip-visual`
  complete immediately without a browser, checklist or re-running Validate.
- **Spec split** — the split harness can inspect the bound project codebase
  and web-search when a spec needs outside references; briefs make an educated
  guess at ticket count (one ticket only for truly simple tasks, usually several
  when asked to split), restore research-first prerequisite tickets and prompt
  downstream research jobs to search the web and record sources.

## 1.4.3 — documentation links under the standalone /circuitflow tree

- No library code changes. README documentation links now point at the
  standalone CircuitFlow docs at circuitry.dev/circuitflow (docs home
  /circuitflow/docs, topic pages /circuitflow/<topic>); the project
  Documentation URL points at /circuitflow/docs.

## 1.4.2 — metadata and documentation links

- No library code changes. README links now point at the hosted documentation
  at circuitry.dev (so they render on GitHub and PyPI), the README top links to
  the standalone CircuitFlow product page, and the project Homepage URL points
  at https://www.circuitry.dev/circuitflow.

## 1.3.0 — reusable factory mechanics: worktrees, gates, budgets

- **Worktrees** — new `circuitflow.worktrees` module + top-level `Worktree`:
  create/reuse linked git worktrees on their own branches, list worktrees,
  release clean trees safely (dirty trees preserved; onboarding-materialized
  entries count as baseline, so their symlinks do not pin a clean tree while
  tracked edits/new files still keep it), and onboard the main checkout's
  untracked/ignored state. Onboarding modes: `symlink` (default, shared
  `node_modules`/.env/caches with no reinstall per iteration), `cow`
  (copy-on-write clone / copy fallback), `copy`, `none`.
  `factory(worktrees=True)` now uses the same primitive and accepts
  `worktree_onboard=` to opt out of symlinks; the served board config panel
  exposes/saves the same setting and the Circuitry JS twin mirrors the
  strategies.
- **Gates** — new `circuitflow.gate` module + top-level `Gate`: a lightweight
  batch approval hold (`hold`, `approve`, `reject`, `decide`, `pending`,
  `drain`, `wait`) usable in any flow or custom pipeline; distinct from in-run
  `parks`. The factory's `gate="human"` hold uses it for its Review-lane batch
  and exposes `gate_state`, board-backed `pending_approvals()`, `approve()`
  and `reject()` for inspection/programmatic dispositions.
- **Budgets** — new `circuitflow.budget` module + top-level `Budget` /
  `BudgetExceeded`: token/spend caps with reported usage accounting, optional
  loader/saver persistence and `check()`. The factory's `budget_tokens=` tally
  and model-binding `BudgetModel` both use it.
- **Allocation helpers** — new `circuitflow.allocation` module with pure
  `feature_groups`, `allocation_plan`, `normalise_plan`, `validate_plan`,
  `eligible_tickets` and `DefaultManager`, extracted from `factory.py` so
  custom loops can reuse deterministic dependency ordering and worktree decisions.
- **Docs / tests** — new **Worktrees**, **Gates**, **Budgets** and **Building
  your own pipeline** pages; factory/terminology/README/API reference updated and
  mirrored; `tests/test_worktrees.py`, `test_gates.py`, `test_budget.py`,
  `test_allocation.py`; factory worktree onboarding tests cover symlink default
  and `cow` opt-out.

## 1.2.0 — named durable queues and workers

- **Queues** — new `circuitflow.queues` module + top-level `Queue` and `@worker`:
  named durable queues (memory / SQLite / Postgres backends) with atomic
  claims, lease + heartbeat + reaper recovery, retries/backoff, dead-letter
  (`on_fail` hook or message/database/http sink), priority, delayed delivery,
  idempotency-key dedupe, pause/resume, concurrency and rate limits.
- **Workers** — `@worker(queue=…, lanes=…)` over any `@flow`; `process_one`,
  `run_workers`, source adapters (`database` poll, `start` schedule) via
  `poll_sources`; CLI `circuitflow queue FILE [--once]`.
- **Docs / canvas** — new **Queues & workers** page (`docs/queues.md`, API
  reference regenerated); Circuitry canvas Queue / Send-to-queue nodes and
  reference-wired sources/worker/on_fail; two-way writer/reader codegen
  (`Queue(...)`, `@worker`, `queue.put`, labeled attachments); LangGraph/ADK/
  MAF/dialect writers absorb queue boundaries with a named warning.
- **Tests** — `tests/test_queues.py`; flow-pair `queue-boundary.test.ts`.

## 1.1.0 — eval tools, budget cap, recipes

- **Evals** — `cases_from_events` (recorded run events become cases —
  trace-to-case without re-running), `trajectory_report`/`trajectory_judge`
  (required steps in order, forbidden steps absent), `ensemble_judge`
  (majority/all/any votes with dissent-visible reasons), `elo_tournament`
  (round-robin arena over named runners, both orders combined).
- **Factory** — `budget_tokens=` spend cap: stop claiming at the cap; the
  served status reports cap, usage and the exceeded flag; the tally is
  persisted, so the cap survives restarts.
- **Docs** — Recipes page plus four runnable `recipes/` declarations
  (triage factory, QA lab, release train, spec split); judges page gains
  trajectory, trace-to-case, ensembles/tournaments and evaluator-card
  sections; factory budget section; API reference regenerated.

## 1.0.6 — eval concurrency

- **Evals** — `circuitflow eval --concurrency N` runs cases through
  `evaluate_async` instead of one at a time; the default is declared in
  `CONFIG["eval"]["concurrency"]`. `evaluate_async(..., concurrency=N)`
  remains the Python seam; input order is preserved.

## 1.0.5 — the ticket's journey

- **Docs** — new concept page **The ticket's journey**: tickets as
  people's artifacts (specs, bug reports, feature requests) arriving
  from the board, Jira, GitHub issues, the Fleet Manager's board or a
  QA/tester board; the trail as the record of every hop; peers,
  send-backs with comments and release-train sign-off; specs as an
  origin; and a closing section on teams beyond software development.
  Linked from the board, issues and runs pages.
- **Tests** — sandbox platform-guard tests raise on any host; the fleet
  SSE first-frame test survives baseline races.

## 1.0.4 — docs concept pages, navigation and CI

- **Docs** — new concept pages: **Judges** (the deterministic-to-LLM judge
  ladder, judge-model choice, calibration and flakiness) and **Guardrails**
  (guards at agent seams, built-in detectors and their limits, measuring
  guard behaviour). Each topic group now leads with its walkthrough; the
  lifecycle playbook moved to Getting started. HTML rebuilt.
- **CI** — GitHub Actions workflow running the suite on Python 3.11–3.13;
  the `test` extra carries the dependencies those tests import (Pillow,
  pyyaml, langgraph, numpy).
- **Packaging** — Development Status classifier aligned with the 1.0
  release; README links are absolute so they resolve on PyPI.
- **Tests** — cloud CLI expectations aligned with current deploy commands.

## 1.0.3 — evaluation, safety evaluation, observability and API reference

- **Evals (`circuitflow.evalkit`)** — JSON/JSONL/CSV datasets,
  `evaluate`/`evaluate_async`/`evaluate_repeated`, classification/per-tag
  metrics, latency/usage/cost hooks, LLM rubric and pairwise judges, reliability
  (`pass@k`, flakes), JSON/JSONL/CSV/Markdown/JUnit/HTML exports, baseline
  `ReportDiff`, `generate` → human review sheet → `load_review` golden-set
  workflow, and the `circuitflow eval` CLI with `--inputs` / `--review` /
  `--baseline` / CI gates.
- **Safety evaluation** — built-in `SAFETY_PROBES`/`safety_cases`, PII/secret/
  toxicity/refusal detectors, `safety_judge`, and `guardrail_eval` block/false
  positive/negative scoring alongside `circuitflow.guardrails`.
- **Observability (`circuitflow.telemetry`)** — OpenTelemetry tracing and
  metrics configuration (`configure_telemetry`, OTLP/HTTP and gRPC endpoints,
  `console=True` local span printing, sampling, resource attrs, content capture
  opt-in), runner root/node spans, `gen_ai.*` model spans, agent/harness/
  guardrail spans, eval metrics, trace-context propagation helpers, OTel log
  handler, `otel_sink`/`inject_events`, `--otel` / `CIRCUITFLOW_OTEL` env
  support; `[otel]` extra now includes the OTLP/HTTP exporter.
- **Docs** — tutorial-first guides with customer-question dataset and optional
  Circuitry Studio Step 0, dedicated `Evals` / `Safety Evals` / `Observability`
  / `Integrations` reference pages, a production lifecycle playbook, a
  runnable `examples/triage/` + CI workflow template, and generated API
  reference pages (`api.md`, `api-core.md`, `api-models.md`, `api-evals.md`,
  `api-runtime.md`) covering every public module, signature, parameter and
  docstring.
- **Packaging** — `__version__` aligned with the package version.

## 1.0.2 — project-supplied factory briefs and project context

- **Factory** — station briefs are read from the project even when a lane runs
  in a worktree, and project-supplied manager context is honoured when present.
- **Manager** — shipped manager prompt now includes the newer test guidance,
  chaining wording, report-log provenance, and grouping example.

## 1.0.1 — package description

- **Packaging** — align the PyPI project summary with the README.

## 1.0.0 — first release

The standalone library: flows, agents, harnesses and factories in plain
Python, standard-library core with lazy extras.

- **Workflows** — `@flow`, `@agent`, `@harness`, `@factory`/`@station`/
  `@manager`, `@proc`/`@tool`; trace runner with per-node events,
  stop/cancellation, recorded runs (`circuitflow run`/`runs`/`inspect`),
  parked human approvals with replay resume, `@schedule` runner,
  job queue + worker, `circuitflow bundle` deploy directories.
- **Models** — OpenAI-compatible, native Anthropic and Google wires,
  Ollama and local/LAN servers, CLI coding agents, fake provider for
  tests; `budget_tokens` caps and `fallback` bindings.
- **Node functions** — Tier-1 families (http, gather, wait, file(s),
  save, ui, vectorstore, mcp client *and* server, env, schedule) and
  Tier-2 modules (imgops, database, notify, vision OCR/background,
  tovec, pdf, report, stores, plugin integrations).
- **Knowledge** — memory/http stores plus Chroma, Qdrant and pgvector
  engines behind one `search()` protocol; custom engines via
  `register_engine`.
- **Serving** — FastAPI, Flask, Django, Starlette, Lambda and stdlib
  webhook dialects under one contract, `token=`/`auth=` gates, SSE
  streaming on HTTP dialects.
- **In production** — run records (memory/sqlite + `RunStore` protocol),
  pluggable logging handlers, OpenTelemetry span sink (`[otel]`),
  reliability kwargs (`retries`/`timeout`/`idempotency_key`),
  testing/eval kit (`provider: "fake"`, `evalkit.evaluate`),
  guardrail hooks, sandbox backends (local/docker/Seatbelt/bubblewrap/
  systemd/Windows Job/service), board logins with operator/viewer
  roles and OIDC bearer auth.
- **Framework dialects/bridges** — LangGraph, ADK, Microsoft Agent
  Framework, OpenAI Agents, BeeAI, CrewAI, LlamaIndex Workflows,
  Strands (each behind its extra; compat is per-release, see
  docs/api.md "Versioning and stability").
