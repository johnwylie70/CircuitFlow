# API Reference

Complete reference for CircuitFlow's public Python API, generated from the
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

`import circuitflow` / `from circuitflow import ...` exposes the primary
decorators and runtime objects below. Each links to its defining module and
full signature in the detail pages.

| Name | Kind | Module |
|---|---|---|
| `flow` | function | [circuitflow.flow](api-core.md#circuitflowflow) |
| `agent` | function | [circuitflow.agent](api-core.md#circuitflowagent) |
| `harness` | function | [circuitflow.harness.api](api-core.md#circuitflowharnessapi) |
| `factory` | function | [circuitflow.factory](api-core.md#circuitflowfactory) |
| `station` | function | [circuitflow.stations](api-core.md#circuitflowstations) |
| `manager` | function | [circuitflow.factory](api-core.md#circuitflowfactory) |
| `stations` | StationsProxy | [circuitflow.factory](api-core.md#circuitflowfactory) |
| `merge_station_result` | function | [circuitflow.factory](api-core.md#circuitflowfactory) |
| `FleetManager` | class | [circuitflow.fleet_server](api-runtime.md#circuitflowfleet_server) |
| `RemoteFactory` | class | [circuitflow.fleet](api-runtime.md#circuitflowfleet) |
| `retry` | function | [circuitflow.flow](api-core.md#circuitflowflow) |
| `RetryExhausted` | class | [circuitflow.flow](api-core.md#circuitflowflow) |
| `tool` | function | [circuitflow.tools](api-core.md#circuitflowtools) |
| `proc` | function | [circuitflow.procs](api-core.md#circuitflowprocs) |
| `Queue` | class | [circuitflow.queues](api-runtime.md#circuitflowqueues) |
| `worker` | function | [circuitflow.queues](api-runtime.md#circuitflowqueues) |
| `Worktree` | class | [circuitflow.worktrees](api-runtime.md#circuitflowworktrees) |
| `Budget` | class | [circuitflow.budget](api-runtime.md#circuitflowbudget) |
| `BudgetExceeded` | class | [circuitflow.budget](api-runtime.md#circuitflowbudget) |
| `Gate` | class | [circuitflow.gate](api-runtime.md#circuitflowgate) |
| `feature_groups` | function | [circuitflow.allocation](api-runtime.md#circuitflowallocation) |
| `allocation_plan` | function | [circuitflow.allocation](api-runtime.md#circuitflowallocation) |
| `validate_plan` | function | [circuitflow.allocation](api-runtime.md#circuitflowallocation) |
| `create_ticket` | function | [circuitflow.board](api-runtime.md#circuitflowboard) |
| `get_ticket` | function | [circuitflow.board](api-runtime.md#circuitflowboard) |
| `list_tickets` | function | [circuitflow.board](api-runtime.md#circuitflowboard) |
| `update_ticket` | function | [circuitflow.board](api-runtime.md#circuitflowboard) |
| `delete_ticket` | function | [circuitflow.board](api-runtime.md#circuitflowboard) |
| `move_ticket` | function | [circuitflow.board](api-runtime.md#circuitflowboard) |
| `configure_logging` | function | [circuitflow.debuglog](api-runtime.md#circuitflowdebuglog) |
| `LaneState` | class | [circuitflow.langgraph](api-core.md#circuitflowlanggraph) |
| `build_lane_graph` | function | [circuitflow.langgraph](api-core.md#circuitflowlanggraph) |
| `route_loopback` | function | [circuitflow.langgraph](api-core.md#circuitflowlanggraph) |
| `run_lane_graph` | function | [circuitflow.langgraph](api-core.md#circuitflowlanggraph) |
| `station_node` | function | [circuitflow.langgraph](api-core.md#circuitflowlanggraph) |
| `stop_or_next` | function | [circuitflow.langgraph](api-core.md#circuitflowlanggraph) |
| `GraphRunner` | class | [circuitflow.graphrunner](api-core.md#circuitflowgraphrunner) |
| `run_graph` | function | [circuitflow.graphrunner](api-core.md#circuitflowgraphrunner) |
| `arun_graph` | function | [circuitflow.graphrunner](api-core.md#circuitflowgraphrunner) |
| `async_station_node` | function | [circuitflow.graphrunner](api-core.md#circuitflowgraphrunner) |
| `build_lane_workflow` | function | [circuitflow.adk](api-core.md#circuitflowadk) |
| `run_lane_workflow` | function | [circuitflow.adk](api-core.md#circuitflowadk) |
| `station_event` | function | [circuitflow.adk](api-core.md#circuitflowadk) |
| `build_lane_agents` | function | [circuitflow.openai_agents](api-core.md#circuitflowopenai_agents) |
| `run_lane_agents` | function | [circuitflow.openai_agents](api-core.md#circuitflowopenai_agents) |
| `set_default_model` | function | [circuitflow.openai_agents](api-core.md#circuitflowopenai_agents) |
| `stash_result` | function | [circuitflow.openai_agents](api-core.md#circuitflowopenai_agents) |
| `station_agent` | function | [circuitflow.openai_agents](api-core.md#circuitflowopenai_agents) |
| `station_tool` | function | [circuitflow.openai_agents](api-core.md#circuitflowopenai_agents) |
| `http` | _Http | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `gather` | function | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `wait` | _Wait | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `file` | _File | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `files` | _Files | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `save` | _Save | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `ui` | _Ui | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `vectorstore` | _Vectorstore | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `mcp` | _Mcp | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `env` | function | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `schedule` | function | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `next_run` | function | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `store` | function | [circuitflow.nodefns](api-core.md#circuitflownodefns) |
| `api` | function | [circuitflow.services](api-runtime.md#circuitflowservices) |
| `memory` | function | [circuitflow.memory](api-runtime.md#circuitflowmemory) |
| `allocation` | module | [circuitflow.allocation](api-runtime.md#circuitflowallocation) |
| `board` | module | [circuitflow.board](api-runtime.md#circuitflowboard) |
| `budget` | module | [circuitflow.budget](api-runtime.md#circuitflowbudget) |
| `knowledge` | module | [circuitflow.knowledge](api-models.md#circuitflowknowledge) |
| `models` | module | [circuitflow.models](api-models.md#circuitflowmodels) |
| `imgops` | module | [circuitflow.imgops](api-models.md#circuitflowimgops) |
| `database` | module | [circuitflow.database](api-models.md#circuitflowdatabase) |
| `notify` | module | [circuitflow.notify](api-models.md#circuitflownotify) |
| `vision` | module | [circuitflow.vision](api-models.md#circuitflowvision) |
| `tovec` | module | [circuitflow.tovec](api-models.md#circuitflowtovec) |
| `pdf` | module | [circuitflow.pdf](api-models.md#circuitflowpdf) |
| `serve` | module | [circuitflow.serve](api-runtime.md#circuitflowserve) |
| `report` | module | [circuitflow.report](api-models.md#circuitflowreport) |
| `stores` | module | [circuitflow.stores](api-models.md#circuitflowstores) |
| `plugin` | module | [circuitflow.plugin](api-models.md#circuitflowplugin) |
| `runstore` | module | [circuitflow.runstore](api-runtime.md#circuitflowrunstore) |
| `parks` | module | [circuitflow.parks](api-runtime.md#circuitflowparks) |
| `scheduler` | module | [circuitflow.scheduler](api-runtime.md#circuitflowscheduler) |
| `telemetry` | module | [circuitflow.telemetry](api-runtime.md#circuitflowtelemetry) |
| `evalkit` | module | [circuitflow.evalkit](api-evals.md#circuitflowevalkit) |
| `jobs` | module | [circuitflow.jobs](api-runtime.md#circuitflowjobs) |
| `queues` | module | [circuitflow.queues](api-runtime.md#circuitflowqueues) |
| `gate` | module | [circuitflow.gate](api-runtime.md#circuitflowgate) |
| `worktrees` | module | [circuitflow.worktrees](api-runtime.md#circuitflowworktrees) |
| `sandbox` | module | [circuitflow.sandbox](api-runtime.md#circuitflowsandbox) |
| `guardrails` | module | [circuitflow.guardrails](api-evals.md#circuitflowguardrails) |
| `voice` | module | [circuitflow.voice](api-models.md#circuitflowvoice) |
| `skills` | module | [circuitflow.skills](api-core.md#circuitflowskills) |
| `services` | module | [circuitflow.services](api-runtime.md#circuitflowservices) |
| `state` | module | [circuitflow.state](api-models.md#circuitflowstate) |
| `__version__` | str | [circuitflow](#top-level-package) |

## Configuration and environment

Runtime configuration is plain data (`CONFIG` in a module/CONFIG binding) and
environment variables (credentials are never stored in code). Key references:

- **Models and credentials:** [Models](models.md) — provider/model/effort/
  `base_url`/`key`/`timeout`/`window`/`budget_tokens`/`fallback` bindings and
  conventional environment variable names.
- **Knowledge stores:** [Knowledge](knowledge.md) — `CONFIG["stores"]` engines.
- **Web search:** [Models](models.md#web-search) — `CONFIG["search"]` and
  `CIRCUITFLOW_SEARCH_*` variables.
- **HTTP/retries:** [In production](enterprise.md#reliability-kwargs) — call-site
  `retries`/`timeout`/`idempotency_key` and `CONFIG["http"]`.
- **Runtime environment:** [In production](enterprise.md) and the per-page
  references (`CIRCUITFLOW_RUN_DB`, `CIRCUITFLOW_LOG`, `CIRCUITFLOW_OTEL`,
  `CIRCUITFLOW_BOARD_*`, `JIRA_*`, `GH_TOKEN`, ...).
- **Telemetry:** [Observability](observability.md) — `configure_telemetry` options
  and `CIRCUITFLOW_OTEL` / `OTEL_*` environment variables.

## Stability

After 1.0 growth is additive-only: new names, keyword-only parameters with
defaults, new `CONFIG` keys and protocol implementations; no breaking
signature changes outside a major version; deprecations warn one minor
release before removal; dialect bridges are compatibility-tested per release.
Per-release changes are listed in `CHANGELOG.md` at the repository root.

Generated by `scripts/build_api_reference.py`; re-run it when public
signatures or docstrings change.
