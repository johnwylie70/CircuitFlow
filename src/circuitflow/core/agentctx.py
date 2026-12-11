"""Agent context magic, made explicit and kept automatic.

- knowledge=my_store / data=my_db on @agent  → ATTACHED: never a step; the
  runner queries each store with the agent input (empty query = the input's
  'question' field, topK default) and injects results before the model call.
  The prompt stays prompt-only; the user writes nothing extra.
- my_store(query) called in the flow body → a STEP: a retrieval node.
- prompt_ref="factory.triage.v3" → resolved by the host (Circuitry injects
  the CURRENT prompt); on export the host's prompt is SNAPSHOTTED into the
  project with a provenance header. Prompts are content, not the language.
"""


def attached_context(agent_config: dict, agent_input) -> str:
    """Context text injected before the model call. Build phase 4."""
    raise NotImplementedError("build phase 4")
