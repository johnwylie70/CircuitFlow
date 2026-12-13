"""Run the flow's REAL code; observe it. 'Python is the engine, the core is
the observer' — never a re-written copy of the user's logic.

- Import the module, call the @flow function in the sandbox.
- A trace hook (sys.monitoring on 3.12+, fallback sys.settrace) maps line
  spans → node ids and emits status events:
    {nodeId, status: running|done|error, output, startedAt}
- stop() raises FlowCancelled at the next line boundary; breakpoints and
  step-through ride the same hook.
- Attached stores/db (agent kwargs) inject context automatically (agentctx);
  prompt_ref= values are resolved by the HOST and snapshotted on export.
- The canvas's own executor stays untouched: it runs pure canvas workflows.
  This runner serves flows WITH a Python source.

Implemented with sys.settrace (the portable path, matching the editor
runner's fallback): sys.monitoring coexists with coverage tooling but is
3.12+ only, and the event contract is identical either way. Tracing is
current-thread only. Node identity is the function name for functions
defined in the flow module's own file — the editor maps those names to
canvas nodes by its '# node:' markers.
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Any, Callable, Optional

EVENT_STATUSES = ("running", "done", "error", "skipped")


class FlowCancelled(Exception):
    """Raised from the trace hook when stop() is requested."""


def run(flow_module: Any, entry: str, args: tuple = (), on_event: Optional[Callable[[dict], None]] = None,
        should_stop: Optional[Callable[[], bool]] = None) -> Any:
    """Run one @flow function with tracing; return its result.

    `on_event(event_dict)` receives one dict per node boundary:
    ``{"nodeId", "status", "output", "startedAt"}`` where output is the
    return value on done, ``"Type: message"`` on error, else None.
    `should_stop()` polled at line boundaries (only when given, so the
    common path pays no line-tracing cost) raises FlowCancelled.
    Exceptions from the flow propagate after their error event.
    """
    emit = on_event or (lambda event: None)
    target_file = getattr(flow_module, "__file__", None)
    entry_fn = getattr(flow_module, entry)
    depth: dict = {}
    started: dict = {}
    errored: set = set()

    def tracer(frame, event, arg):
        if target_file is not None and frame.f_code.co_filename != target_file:
            return None
        name = frame.f_code.co_name
        if name.startswith("<"):
            return None
        key = (threading.get_ident(), name)
        if event == "call":
            level = depth.get(key, 0) + 1
            depth[key] = level
            if level == 1:
                started[key] = time.time()
                emit({"nodeId": name, "status": "running", "output": None,
                      "startedAt": started[key]})
            if should_stop is not None:
                frame.f_trace_lines = True
            return tracer
        if event == "line":
            if should_stop is not None and should_stop():
                raise FlowCancelled("run stopped by request")
            return tracer
        if event == "return":
            level = depth.get(key, 1) - 1
            depth[key] = max(level, 0)
            if level <= 0:
                if key in errored:
                    # unwind after an error event: done would double-report
                    errored.discard(key)
                    started.pop(key, None)
                else:
                    emit({"nodeId": name, "status": "done", "output": arg,
                          "startedAt": started.pop(key, time.time())})
            return tracer
        if event == "exception":
            if isinstance(arg[1], FlowCancelled):
                return tracer
            if depth.get(key, 0) == 1 and key not in errored:
                emit({"nodeId": name, "status": "error",
                      "output": "%s: %s" % (type(arg[1]).__name__, arg[1]),
                      "startedAt": started.pop(key, time.time())})
                errored.add(key)
                frame.f_trace_lines = False
            return tracer
        return tracer

    previous = sys.gettrace()
    sys.settrace(tracer)
    try:
        return entry_fn(*args)
    finally:
        sys.settrace(previous)
