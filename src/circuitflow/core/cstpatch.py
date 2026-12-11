"""Canvas/agent edits → targeted file patches. The no-loss guarantee.

Rules (plan §3):
- The canvas never regenerates the file; each edit is ONE targeted change:
  drag → LAYOUT block; config → that decorator/docstring; rename → function
  name + call sites; add/delete → one statement/function; rewire → the
  @branches marker or statement order.
- Comments, formatting and code the parser doesn't own are never touched.
- Dialect writers (circuitflow DSL, langgraph builder) implement the same op
  surface; a dialect may be view-only (write=None).
"""

OPS = ("set_config", "rename", "add_node", "delete_node", "rewire",
       "set_layout", "convert")


def apply_op(source: str, op: str, **kwargs) -> str:
    """One semantic edit → the patched file text. Build phase 2."""
    raise NotImplementedError("build phase 2")
