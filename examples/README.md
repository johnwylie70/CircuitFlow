# Examples

Runnable scripts and deployment templates for CircuitFlow. For copy-pasteable starter programs, see [Examples](../docs/examples.md) and the [Tutorial](../docs/tutorial.md).

## Contents

- [`voice_demo.py`](voice_demo.py) — Live voice agent demo (greeting, microphone or `--file` input, tool calls including a `@flow` used as a tool, and spoken replies). See [Voice](../docs/voice.md). Run `python examples/voice_demo.py --help` for flags (`--debug` for endpointing diagnostics, `--no-play` to silence audio playback).
- [`triage-langgraph.py`](triage-langgraph.py) — Standard LangGraph `StateGraph` ticket-triage module (`TicketState`, RAG lookup, classification, and conditional routing) that runs unmodified and opens directly in Circuitry. See [Dialects](../docs/dialects.md) and [Migration](../docs/migration.md).
- [`deploy/`](deploy/) — Ready-to-use deployment templates (`Dockerfile.factory`, `docker-compose.yml`, `factory.service`, `fleet.service`, and `kubernetes.yaml`). See [Deploying](../docs/deploy.md) and [Enterprise](../docs/enterprise.md).
