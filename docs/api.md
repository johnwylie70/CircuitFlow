# API Reference

Complete reference for Cogerra's public Python API, generated from the
package source and docstrings by `scripts/build_api_reference.py`.
Start with the task-oriented guides for explanations and runnable examples;
use these pages for exact names, signatures, parameters, return annotations
and docstrings.

The reference is split by area:

| Area | What it covers |
|---|---|
| [API Reference — Core](api-core.md) | Agents, harnesses, flows, factories, tools, procedures, dialects |
| [API Reference — Models](api-models.md) | Model bindings/clients, state ledger/pricing, knowledge stores, node functions, media and output helpers |
| [API Reference — Evals](api-evals.md) | Evaluation kit, judges, reports, safety helpers and guardrails |
| [API Reference — Runtime](api-runtime.md) | Telemetry, run records, boards, serving, scheduling, jobs, sandboxing, cloud/fleet and utilities |

## Top-level package

`import cogerra` / `from cogerra import ...` exposes the primary
decorators and runtime objects below. Each links to its defining module and
full signature in the detail pages.

| Name | Kind | Module |
|---|---|---|
| `flow` | function | [cogerra.flow](api-core.md#cogerraflow) |
| `agent` | function | [cogerra.agent](api-core.md#cogerraagent) |
| `harness` | function | [cogerra.harness.api](api-core.md#cogerraharnessapi) |
| `factory` | function | [cogerra.factory](api-core.md#cogerrafactory) |
| `station` | function | [cogerra.stations](api-core.md#cogerrastations) |
| `manager` | function | [cogerra.factory](api-core.md#cogerrafactory) |
| `stations` | StationsProxy | [cogerra.factory](api-core.md#cogerrafactory) |
| `merge_station_result` | function | [cogerra.factory](api-core.md#cogerrafactory) |
| `FleetManager` | class | [cogerra.fleet_server](api-runtime.md#cogerrafleet_server) |
| `RemoteFactory` | class | [cogerra.fleet](api-runtime.md#cogerrafleet) |
| `retry` | function | [cogerra.flow](api-core.md#cogerraflow) |
| `RetryExhausted` | class | [cogerra.flow](api-core.md#cogerraflow) |
| `tool` | function | [cogerra.tools](api-core.md#cogerratools) |
| `proc` | function | [cogerra.procs](api-core.md#cogerraprocs) |
| `Queue` | class | [cogerra.queues](api-runtime.md#cogerraqueues) |
| `worker` | function | [cogerra.queues](api-runtime.md#cogerraqueues) |
| `Worktree` | class | [cogerra.worktrees](api-runtime.md#cogerraworktrees) |
| `Budget` | class | [cogerra.budget](api-runtime.md#cogerrabudget) |
| `BudgetExceeded` | class | [cogerra.budget](api-runtime.md#cogerrabudget) |
| `Gate` | class | [cogerra.gate](api-runtime.md#cogerragate) |
| `feature_groups` | function | [cogerra.allocation](api-runtime.md#cogerraallocation) |
| `allocation_plan` | function | [cogerra.allocation](api-runtime.md#cogerraallocation) |
| `validate_plan` | function | [cogerra.allocation](api-runtime.md#cogerraallocation) |
| `create_ticket` | function | [cogerra.board](api-runtime.md#cogerraboard) |
| `get_ticket` | function | [cogerra.board](api-runtime.md#cogerraboard) |
| `list_tickets` | function | [cogerra.board](api-runtime.md#cogerraboard) |
| `update_ticket` | function | [cogerra.board](api-runtime.md#cogerraboard) |
| `delete_ticket` | function | [cogerra.board](api-runtime.md#cogerraboard) |
| `move_ticket` | function | [cogerra.board](api-runtime.md#cogerraboard) |
| `configure_logging` | function | [cogerra.debuglog](api-runtime.md#cogerradebuglog) |
| `LaneState` | class | [cogerra.langgraph](api-core.md#cogerralanggraph) |
| `build_lane_graph` | function | [cogerra.langgraph](api-core.md#cogerralanggraph) |
| `route_loopback` | function | [cogerra.langgraph](api-core.md#cogerralanggraph) |
| `run_lane_graph` | function | [cogerra.langgraph](api-core.md#cogerralanggraph) |
| `station_node` | function | [cogerra.langgraph](api-core.md#cogerralanggraph) |
| `stop_or_next` | function | [cogerra.langgraph](api-core.md#cogerralanggraph) |
| `GraphRunner` | class | [cogerra.graphrunner](api-core.md#cogerragraphrunner) |
| `run_graph` | function | [cogerra.graphrunner](api-core.md#cogerragraphrunner) |
| `arun_graph` | function | [cogerra.graphrunner](api-core.md#cogerragraphrunner) |
| `async_station_node` | function | [cogerra.graphrunner](api-core.md#cogerragraphrunner) |
| `build_lane_workflow` | function | [cogerra.adk](api-core.md#cogerraadk) |
| `run_lane_workflow` | function | [cogerra.adk](api-core.md#cogerraadk) |
| `station_event` | function | [cogerra.adk](api-core.md#cogerraadk) |
| `build_lane_agents` | function | [cogerra.openai_agents](api-core.md#cogerraopenai_agents) |
| `run_lane_agents` | function | [cogerra.openai_agents](api-core.md#cogerraopenai_agents) |
| `set_default_model` | function | [cogerra.openai_agents](api-core.md#cogerraopenai_agents) |
| `stash_result` | function | [cogerra.openai_agents](api-core.md#cogerraopenai_agents) |
| `station_agent` | function | [cogerra.openai_agents](api-core.md#cogerraopenai_agents) |
| `station_tool` | function | [cogerra.openai_agents](api-core.md#cogerraopenai_agents) |
| `http` | _Http | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `gather` | function | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `wait` | _Wait | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `file` | _File | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `files` | _Files | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `save` | _Save | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `ui` | _Ui | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `vectorstore` | _Vectorstore | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `mcp` | _Mcp | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `env` | function | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `schedule` | function | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `next_run` | function | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `store` | function | [cogerra.nodefns](api-core.md#cogerranodefns) |
| `api` | function | [cogerra.services](api-runtime.md#cogerraservices) |
| `memory` | function | [cogerra.memory](api-runtime.md#cogerramemory) |
| `allocation` | module | [cogerra.allocation](api-runtime.md#cogerraallocation) |
| `board` | module | [cogerra.board](api-runtime.md#cogerraboard) |
| `budget` | module | [cogerra.budget](api-runtime.md#cogerrabudget) |
| `knowledge` | module | [cogerra.knowledge](api-models.md#cogerraknowledge) |
| `models` | module | [cogerra.models](api-models.md#cogerramodels) |
| `imgops` | module | [cogerra.imgops](api-models.md#cogerraimgops) |
| `database` | module | [cogerra.database](api-models.md#cogerradatabase) |
| `notify` | module | [cogerra.notify](api-models.md#cogerranotify) |
| `vision` | module | [cogerra.vision](api-models.md#cogerravision) |
| `tovec` | module | [cogerra.tovec](api-models.md#cogerratovec) |
| `pdf` | module | [cogerra.pdf](api-models.md#cogerrapdf) |
| `serve` | module | [cogerra.serve](api-runtime.md#cogerraserve) |
| `report` | module | [cogerra.report](api-models.md#cogerrareport) |
| `stores` | module | [cogerra.stores](api-models.md#cogerrastores) |
| `plugin` | module | [cogerra.plugin](api-models.md#cogerraplugin) |
| `runstore` | module | [cogerra.runstore](api-runtime.md#cogerrarunstore) |
| `parks` | module | [cogerra.parks](api-runtime.md#cogerraparks) |
| `scheduler` | module | [cogerra.scheduler](api-runtime.md#cogerrascheduler) |
| `telemetry` | module | [cogerra.telemetry](api-runtime.md#cogerratelemetry) |
| `evalkit` | module | [cogerra.evalkit](api-evals.md#cogerraevalkit) |
| `jobs` | module | [cogerra.jobs](api-runtime.md#cogerrajobs) |
| `queues` | module | [cogerra.queues](api-runtime.md#cogerraqueues) |
| `gate` | module | [cogerra.gate](api-runtime.md#cogerragate) |
| `worktrees` | module | [cogerra.worktrees](api-runtime.md#cogerraworktrees) |
| `sandbox` | module | [cogerra.sandbox](api-runtime.md#cogerrasandbox) |
| `guardrails` | module | [cogerra.guardrails](api-evals.md#cogerraguardrails) |
| `voice` | module | [cogerra.voice](api-models.md#cogerravoice) |
| `skills` | module | [cogerra.skills](api-core.md#cogerraskills) |
| `services` | module | [cogerra.services](api-runtime.md#cogerraservices) |
| `state` | module | [cogerra.state](api-models.md#cogerrastate) |
| `__version__` | str | [cogerra](#top-level-package) |

## Configuration and environment

Runtime configuration is plain data (`CONFIG` in a module/CONFIG binding) and
environment variables (credentials are never stored in code). Key references:

- **Models and credentials:** [Models](models.md) — provider/model/effort/
  `base_url`/`key`/`timeout`/`window`/`budget_tokens`/`fallback` bindings and
  conventional environment variable names.
- **Knowledge stores:** [Knowledge](knowledge.md) — `CONFIG["stores"]` engines.
- **Web search:** [Models](models.md#web-search) — `CONFIG["search"]` and
  `COGERRA_SEARCH_*` variables.
- **HTTP/retries:** [In production](enterprise.md#reliability-kwargs) — call-site
  `retries`/`timeout`/`idempotency_key` and `CONFIG["http"]`.
- **Runtime environment:** [In production](enterprise.md) and the per-page
  references (`COGERRA_RUN_DB`, `COGERRA_LOG`, `COGERRA_OTEL`,
  `COGERRA_BOARD_*`, `JIRA_*`, `GH_TOKEN`, ...).
- **Telemetry:** [Observability](observability.md) — `configure_telemetry` options
  and `COGERRA_OTEL` / `OTEL_*` environment variables.

## Stability

After 1.0 growth is additive-only: new names, keyword-only parameters with
defaults, new `CONFIG` keys and protocol implementations; no breaking
signature changes outside a major version; deprecations warn one minor
release before removal; dialect bridges are compatibility-tested per release.
Per-release changes are listed in `CHANGELOG.md` at the repository root.

Generated by `scripts/build_api_reference.py`; re-run it when public
signatures or docstrings change.
