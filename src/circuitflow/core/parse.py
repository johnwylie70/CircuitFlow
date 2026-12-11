"""parse(source) -> Flow. Python file → graph model. Deterministic.

Tolerant by design: a file that fails to parse yields the last good Flow
plus diagnostics — a live editor must never punish incomplete code.
"""

import ast


def parse(source: str, filename: str = "<flow>") -> tuple["Flow | None", list[str]]:
    """Return (flow_or_None, diagnostics). See core/model.Flow."""
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return None, [f"{filename}: line {e.lineno}: {e.msg}"]
    diagnostics: list[str] = []
    flow = _extract(tree, diagnostics)          # implemented in build phase 1
    return flow, diagnostics


def _extract(tree: ast.AST, diagnostics: list[str]):
    """Walk decorators, flow bodies and statements. Build-phase 1."""
    raise NotImplementedError("build phase 1")
