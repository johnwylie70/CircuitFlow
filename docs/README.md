# circuitflow docs

The library's documentation lives here, in the library's repo. Circuitry's
user help carries the same pages at
<https://www.circuitry.dev/docs/circuitflow> — these files are the source,
so the two never describe different software. The docstrings in
`src/circuitflow/` are the API source of truth; these pages explain the
same thing at the level of a task, with working examples.

## Getting started

- [Tutorial](tutorial.md) — your first factory, step by step

## Steps

- [Agents](agents.md) — `@agent`, prompts, tools, knowledge, procedures
- [Harness](harness.md) — `@harness`, briefs, project tools, exit operations,
  sessions and compaction
- [Flows](flows.md) — `@flow`, control, branches, loops and the retry edge
- [Procedures](procedures.md) — `@proc`, schemas, when an agent should call one

## Models and knowledge

- [Models](models.md) — bindings, providers, credentials, CLI agents,
  probing exact model/effort names, windows
- [Knowledge](knowledge.md) — stores, engines, RAG gateways, wiring rules

## Factories

- [Factory](factory.md) — the plant: boards, stations, lanes, gate, the
  served board, and the code↔panel configuration

## Reference

- [API](api.md) — every public name, one line each
