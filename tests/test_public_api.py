"""The public surface, and the promise that the core imports nothing third-party."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import circuitflow
from circuitflow import agent, flow, harness, models, proc, tool

SOURCE = Path(circuitflow.__file__).parent


def test_the_public_names_exist():
    assert circuitflow.__all__ == [
        "flow", "agent", "harness", "factory", "station", "manager", "stations",
        "retry", "RetryExhausted", "tool", "proc",
        "create_ticket", "get_ticket", "list_tickets", "update_ticket",
        "delete_ticket", "move_ticket",
        "board", "knowledge", "models", "__version__",
    ]
    for name in circuitflow.__all__:
        assert hasattr(circuitflow, name)


def test_flow_is_an_inert_marker():
    @flow
    def triage(ticket: dict) -> dict:
        return ticket

    assert triage({"id": 1}) == {"id": 1}
    assert triage.__circuitflow_flow__ == {"name": "triage"}


def test_tool_marks_the_function():
    @tool
    def search(query: str) -> list:
        return []

    assert search("x") == []
    assert search.__circuitflow_tool__["name"] == "search"


def test_core_imports_only_the_standard_library():
    allowed = set(getattr(sys, "stdlib_module_names", set())) | {"circuitflow"}
    offenders = []
    for path in SOURCE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and (node.level or 0) == 0 and node.module:
                names = [node.module.split(".")[0]]
            else:
                continue
            for name in names:
                if name not in allowed and name != "__future__":
                    offenders.append("%s: %s" % (path.name, name))
    assert offenders == [], "third-party imports in the lib: %s" % offenders


def test_models_exposes_the_adapters():
    assert models.OpenAICompatModel is not None
    assert models.OllamaModel is not None
    assert models.CliModel is not None
    assert callable(models.make) and callable(models.get)
