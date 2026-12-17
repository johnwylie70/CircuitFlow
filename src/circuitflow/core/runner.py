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

from ..debuglog import get_logger
from ..parks import Parked, park_context

_log = get_logger("runner")

EVENT_STATUSES = ("running", "done", "error", "skipped")


class FlowCancelled(Exception):
    """Raised from the trace hook when stop() is requested."""


def run(flow_module: Any, entry: str, args: tuple = (), on_event: Optional[Callable[[dict], None]] = None,
        should_stop: Optional[Callable[[], bool]] = None, run_store: Any = None,
        run_id: Optional[str] = None, *, park_at_ui: bool = False,
        park_answers: Any = None) -> Any:
    """Run one @flow function with tracing; return its result.

    `on_event(event_dict)` receives one dict per node boundary:
    ``{"nodeId", "status", "output", "startedAt"}`` where output is the
    return value on done, ``"Type: message"`` on error, else None.
    `should_stop()` polled at line boundaries (only when given, so the
    common path pays no line-tracing cost) raises FlowCancelled.
    Exceptions from the flow propagate after their error event.

    `park_at_ui=True` makes `ui.*` calls park the run (raise `Parked`,
    record status ``parked`` with the question) instead of prompting or
    auto-deciding; `park_answers=[...]` replays answers in call order
    for a resumed run (see `circuitflow.parks`). Parking implies a
    replay context even when no store is attached.

    `run_store` (a `circuitflow.runstore.RunStore`) additionally records
    the run durably: pass its `start_run` id as `run_id`, or leave it
    None and one is opened here. Recording never changes the flow's
    behaviour — a store failure is logged and swallowed, not raised into
    user code (DESIGN §75: enterprise machinery lives behind the seam).
    """
    user_emit = on_event or (lambda event: None)
    active_run_id: Optional[str] = None
    if run_store is not None:
        active_run_id = run_id or run_store.start_run(entry, args)
        if run_id is not None and hasattr(run_store, "resume_run"):
            try:
                run_store.resume_run(active_run_id)
            except Exception as exc:
                _log.warning("run resume-mark failed for %s: %s", active_run_id, exc)

    def emit(event: dict) -> None:
        nonlocal active_run_id
        if active_run_id is not None:
            event["runId"] = active_run_id
        user_emit(event)
        try:
            from ..telemetry import observe_event

            observe_event(event)
        except Exception:
            pass
        if active_run_id is not None:
            try:
                run_store.record_event(active_run_id, event)
            except Exception as exc:  # recording must not break the flow
                _log.warning("run record failed for %s: %s", active_run_id, exc)
                active_run_id = None  # one failure turns recording off, quietly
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
                    ended = time.time()
                    start = started.pop(key, ended)
                    emit({"nodeId": name, "status": "done", "output": arg,
                          "startedAt": start, "endedAt": ended,
                          "durationMs": max(0.0, (ended - start) * 1000.0)})
            return tracer
        if event == "exception":
            if isinstance(arg[1], (FlowCancelled, Parked)):
                return tracer
            if depth.get(key, 0) == 1 and key not in errored:
                ended = time.time()
                start = started.pop(key, ended)
                emit({"nodeId": name, "status": "error",
                      "output": "%s: %s" % (type(arg[1]).__name__, arg[1]),
                      "startedAt": start, "endedAt": ended,
                      "durationMs": max(0.0, (ended - start) * 1000.0)})
                errored.add(key)
                frame.f_trace_lines = False
            return tracer
        return tracer

    def _finish(status: str, *, result: Any = None, error: Optional[str] = None) -> None:
        if active_run_id is not None:
            try:
                run_store.finish_run(active_run_id, status, result=result, error=error)
            except Exception as exc:  # same rule as emit: never break the flow
                _log.warning("run finish failed for %s: %s", active_run_id, exc)

    previous = sys.gettrace()
    sys.settrace(tracer)
    try:
        try:
            from ..telemetry import span as _telemetry_span

            root_cm = _telemetry_span(
                "circuitflow.run",
                {"circuitflow.entry": entry, "circuitflow.run_id": active_run_id or ""},
            )
            root_cm.__enter__()
        except Exception:
            root_cm = None
        try:
            if park_at_ui or park_answers is not None:
                with park_context(park_answers or ()):
                    result = entry_fn(*args)
            else:
                result = entry_fn(*args)
        except Exception:
            if root_cm is not None:
                try:
                    root_cm.__exit__(*sys.exc_info())
                except Exception:
                    pass
            raise
        else:
            if root_cm is not None:
                try:
                    root_cm.__exit__(None, None, None)
                except Exception:
                    pass
    except Parked as park:
        sys.settrace(previous)  # recording must not re-enter the tracer
        if active_run_id is not None and hasattr(run_store, "park_run"):
            try:
                run_store.park_run(active_run_id, park.question, park.answers)
            except Exception as exc:
                _log.warning("run park failed for %s: %s", active_run_id, exc)
                _finish("parked", error=repr(park.question))
        else:
            _finish("parked", error=repr(park.question))
        raise
    except FlowCancelled:
        _finish("cancelled", error="cancelled")
        raise
    except BaseException as exc:
        _finish("error", error="%s: %s" % (type(exc).__name__, exc))
        raise
    else:
        if park_answers is not None and active_run_id is not None and hasattr(run_store, "park_run"):
            try:
                run_store.park_run(active_run_id, {}, list(park_answers))
            except Exception as exc:
                _log.warning("run answers update failed for %s: %s", active_run_id, exc)
        _finish("done", result=result)
        return result
    finally:
        sys.settrace(previous)
