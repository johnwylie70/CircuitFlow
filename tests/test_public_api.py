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
        "flow", "agent", "harness", "factory", "station", "manager", "stations", "merge_station_result",
        "FleetManager", "RemoteFactory",
        "retry", "RetryExhausted", "tool", "proc", "Queue", "worker",
        "Worktree", "Budget", "BudgetExceeded", "Gate",
        "feature_groups", "allocation_plan", "validate_plan",
        "create_ticket", "get_ticket", "list_tickets", "update_ticket",
        "delete_ticket", "move_ticket", "configure_logging",
        "LaneState", "build_lane_graph", "route_loopback", "run_lane_graph", "station_node", "stop_or_next",
        "GraphRunner", "run_graph", "arun_graph", "async_station_node",
        "build_lane_workflow", "run_lane_workflow", "station_event",
        "build_lane_agents", "run_lane_agents", "set_default_model", "stash_result", "station_agent", "station_tool",
        "http", "gather", "wait", "file", "files", "save", "ui", "vectorstore", "mcp",
        "env", "schedule", "next_run", "store", "api", "memory",
        "allocation", "board", "budget", "knowledge", "models", "imgops", "database", "notify", "vision", "tovec", "pdf", "serve", "report", "stores", "plugin", "runstore", "parks", "scheduler", "telemetry", "evalkit", "jobs", "queues", "gate", "worktrees", "sandbox", "guardrails", "voice", "skills", "services", "state", "__version__",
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
    # What executes at import time must be stdlib-only. Function-local
    # imports are the optional-extras pattern (e.g. psycopg inside
    # PostgresBoard.__init__, behind the `postgres` extra): importing
    # circuitflow never reaches them, so they are not core imports.
    allowed = set(getattr(sys, "stdlib_module_names", set())) | {"circuitflow"}
    offenders = []

    def visit(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue  # lazy: runs only when called, i.e. an extra
            if isinstance(child, ast.Import):
                names = [alias.name.split(".")[0] for alias in child.names]
            elif isinstance(child, ast.ImportFrom) and (child.level or 0) == 0 and child.module:
                names = [child.module.split(".")[0]]
            else:
                names = []
            for name in names:
                if name not in allowed and name != "__future__":
                    offenders.append("%s: %s" % (path.name, name))
            visit(child)

    for path in SOURCE.rglob("*.py"):
        visit(ast.parse(path.read_text(encoding="utf-8")))
    assert offenders == [], "third-party imports in the lib: %s" % offenders


def test_importing_circuitflow_pulls_no_third_party():
    # The promise in behaviour, not just AST: importing the package (and
    # its Tier-2 submodules) loads no backend. Backends arrive only when
    # their node family is used — then either the extra is installed or
    # the call fails naming `pip install circuitflow[<extra>]`.
    import os
    import subprocess

    code = (
        "import sys, circuitflow\n"
        "missing = [n for n in circuitflow.__all__ if not hasattr(circuitflow, n)]\n"
        "assert not missing, missing\n"
        "from circuitflow import imgops, vision, database, pdf, tovec, notify\n"
        "bad = [m for m in ('PIL', 'cv2', 'numpy', 'onnxruntime', 'sqlalchemy',"
        " 'weasyprint', 'vtracer', 'snipbg', 'rapidocr', 'pytesseract', 'rembg')"
        " if m in sys.modules]\n"
        "print(','.join(bad))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(SOURCE.parent)}
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True,
        timeout=60, env=env, cwd=str(SOURCE.parent.parent))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "", proc.stdout


def test_version_matches_pyproject():
    # __version__ and the distribution version are one fact in two
    # places; this test is the reminder to bump both together.
    import tomllib
    from pathlib import Path as _P

    pyproject = tomllib.loads((_P(__file__).parent.parent / "pyproject.toml").read_text())
    assert circuitflow.__version__ == pyproject["project"]["version"]


def test_models_exposes_the_adapters():
    assert models.OpenAICompatModel is not None
    assert models.OllamaModel is not None
    assert models.CliModel is not None
    assert callable(models.make) and callable(models.get)
