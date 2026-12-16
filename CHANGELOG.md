# Changelog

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
