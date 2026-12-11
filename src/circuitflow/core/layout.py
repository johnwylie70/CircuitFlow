"""The LAYOUT block — positions only, machine-managed.

One dict at the bottom of the file:
    LAYOUT = { "classify": {"pos": [410, 340], "w": 260}, ... }
Deleting it costs nothing (positions are cosmetic). Foreign files (LangGraph)
get session-only positions until the user chooses Convert.
"""

MARK = "# --- circuitflow layout (managed — safe to delete) ---"


def read(source: str) -> dict:
    """The LAYOUT dict from a file's source, or {} if absent."""
    return {}


def write(source: str, positions: dict) -> str:
    """Rewrite ONLY the managed block. Build phase 2."""
    raise NotImplementedError("build phase 2")
