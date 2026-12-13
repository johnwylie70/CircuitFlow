"""Agent context magic, made explicit and kept automatic.

- knowledge=my_store / data=my_db on @agent  → ATTACHED: never a step; the
  runner queries each store with the agent input (empty query = the input's
  'question' field, topK default) and injects results before the model call.
  The prompt stays prompt-only; the user writes nothing extra.
- my_store(query) called in the flow body → a STEP: a retrieval node.
- prompt_ref="factory.triage.v3" → resolved by the host (Circuitry injects
  the CURRENT prompt); on export the host's prompt is SNAPSHOTTED into the
  project with a provenance header. Prompts are content, not the language.

Implementation delegates to `circuitflow.knowledge` — `prepare()` is the
one implementation shared by @agent and the harness session, so a station
and a step behave identically. This module is the core-tier address for
the pre-fetch side of the contract.
"""

from __future__ import annotations

from typing import Any, Dict

from ..knowledge import prepare, resolve


def attached_context(agent_config: Dict[str, Any], agent_input: Any) -> str:
    """Context text pre-fetched from the agent's attached stores.

    `agent_config` is the @agent keyword dict (``knowledge=`` / ``data=``
    items, store objects or names) optionally carrying the CONFIG it
    resolves names against (``stores=`` section). Returns the passages
    block to inject before the model call, or \"\" when nothing is attached.
    A store name that resolves nowhere fails by name (StoreNotFound) —
    silently injecting nothing would hide a wiring mistake.
    """
    spec = list(agent_config.get("knowledge") or []) + list(agent_config.get("data") or [])
    if not spec:
        return ""
    attachments = [resolve(item, agent_config) for item in spec]
    # supports_tools=False: this helper IS the pre-fetch path (models
    # without tool calling get the passages in their prompt).
    return prepare(attachments, agent_input, supports_tools=False).prefix
