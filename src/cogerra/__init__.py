"""cogerra — agentic orchestration in plain Python.

The runtime only: decorators, model clients, the agent loop, the harness, the
factory and their roles. Reading and writing the diagram is the editor's job —
nothing here parses Python, patches source or knows a canvas exists.

Two rules this package is built to keep:
- the standard library is enough to run a flow (models use urllib, the CLI
  adapter uses subprocess, the rest is stdlib);
- the file names the model and the environment supplies the credential, so
  the same file runs in the editor, on a laptop and on a server.
"""

from __future__ import annotations

import os as _os
from pathlib import Path as _Path

# Legacy CircuitFlow environment variables keep working for one deprecation
# window: CIRCUITFLOW_* mirrors to COGERRA_* (the new name wins if both set).
for _k, _v in list(_os.environ.items()):
    if _k.startswith("CIRCUITFLOW_"):
        _os.environ.setdefault("COGERRA_" + _k[len("CIRCUITFLOW_"):], _v)

# Existing local state (.circuitflow/ boards, run and eval state, finetune
# bundles, ~/.circuitflow credentials/services) is migrated in place on first
# import. Failure to migrate is non-fatal; the new defaults still apply.
for _base in (_Path.cwd(), _Path.home()):
    _old, _new = _base / ".circuitflow", _base / ".cogerra"
    if _old.is_dir() and not _new.exists():
        try:
            _old.rename(_new)
        except OSError:
            pass

__version__ = "1.7.0"

from .flow import flow, retry, RetryExhausted
from .agent import agent
from .factory import factory, manager, merge_station_result, stations
from .fleet import RemoteFactory
from .fleet_server import FleetManager
from .harness.api import harness
from .knowledge import Knowledge, MemoryStore, HttpStore, register_engine
from .memory import Memory, InMemoryMemory, PostgresMemory, SqliteMemory, memory
from .procs import proc
from .queues import Queue, worker
from .worktrees import Worktree
from .budget import Budget, BudgetExceeded
from .gate import Gate
from .allocation import feature_groups, allocation_plan, validate_plan
from .stations import station
from .tools import Tool, define_tool, tool
from .board import (create_ticket, delete_ticket, get_ticket, list_tickets,
                    move_ticket, update_ticket)
from .debuglog import configure_logging
from .langgraph import LaneState, build_lane_graph, route_loopback, run_lane_graph, station_node, stop_or_next
from .graphrunner import GraphRunner, arun_graph, async_station_node, run_graph
from .adk import build_lane_workflow, run_lane_workflow, station_event
from .openai_agents import build_lane_agents, run_lane_agents, set_default_model, stash_result, station_agent, station_tool
from .nodefns import (env, file, files, gather, http, mcp, next_run, save,
                      schedule, store, ui, vectorstore, wait)
from .services import api
from . import allocation, board, budget, database, evalkit, gate, guardrails, imgops, jobs, knowledge, models, notify, parks, pdf, plugin, queues, report, runstore, sandbox, scheduler, services, serve, skills, state, telemetry, stores, tovec, vision, voice, worktrees

from .models.base import CogerraError

# Legacy name kept as an alias during the CircuitFlow → Cogerra transition.
CircuitFlowError = CogerraError

__all__ = [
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
