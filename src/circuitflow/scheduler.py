"""The schedule runner — firing `@schedule` functions when due (§75 slice 3).

`@schedule` marks a function timer-triggered; this module is the timer.
`run_due` is one poll: find the scheduled functions, fire the ones due,
record each firing through the trace runner when handed a run store,
and stamp the state so the next poll knows what already ran. The CLI
loop (`circuitflow schedule FILE`) is just `run_due` on a timer with
state persisted in `.circuitflow/schedule.db`.

    @schedule(every=300)
    def poll_inbox():
        ...

    @schedule(cron="0 9 * * *")
    def morning_digest():
        ...

    from circuitflow.scheduler import run_due
    fired = run_due(module, state=SqliteScheduleState("schedule.db"))

Due semantics, stated plainly:

- `every=N`: due when never fired, else when `now >= last + N`.
- cron: due when the next fire time after the last firing is <= now.
  With no firing recorded, `catch_up=False` fires only if a fire time
  fell in the last minute (you started the runner just in time);
  `catch_up=True` looks back 8 days, so a daily/weekly job missed while
  the runner was down fires once on startup — once, not once per miss.
- A firing is stamped attempted whether it raised or not (the error is
  in the returned entry and the run record); a broken job must not spin
  the poll loop.

Scheduled functions are called with no arguments, or one `{}` input if
they declare a required parameter — the webhook shape, minus the webhook.
"""

from __future__ import annotations

import datetime as _dt
import inspect
import sqlite3
import threading
from typing import Any, Callable, Dict, List, Optional

from .debuglog import get_logger
from .nodefns import next_run

_log = get_logger("scheduler")


def _required_params(fn: Callable[..., Any]) -> int:
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return 0
    count = 0
    for param in signature.parameters.values():
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        if param.default is param.empty:
            count += 1
    return count


def find_scheduled(target: Any) -> List[Dict[str, Any]]:
    """[{name, fn, spec}] for every @schedule function on a module/iterable."""
    found: List[Dict[str, Any]] = []
    if hasattr(target, "__dict__") and not callable(target):
        items = [(name, getattr(target, name)) for name in vars(target)]
    elif callable(target):
        items = [(getattr(target, "__name__", "scheduled"), target)]
    else:
        items = [(getattr(fn, "__name__", str(i)), fn) for i, fn in enumerate(target)]
    for name, fn in items:
        if name.startswith("_"):
            continue
        spec = getattr(fn, "__circuitflow_schedule__", None)
        if spec is not None and callable(fn):
            found.append({"name": name, "fn": fn, "spec": dict(spec)})
    return found


class MemoryScheduleState:
    """In-process last-firing stamps, for tests and embedding."""

    def __init__(self, initial: Optional[Dict[str, _dt.datetime]] = None) -> None:
        self._stamps: Dict[str, _dt.datetime] = dict(initial or {})
        self._lock = threading.Lock()

    def get(self, name: str) -> Optional[_dt.datetime]:
        with self._lock:
            return self._stamps.get(name)

    def mark(self, name: str, when: _dt.datetime) -> None:
        with self._lock:
            self._stamps[name] = when

    def close(self) -> None:
        pass


class SqliteScheduleState:
    """Last-firing stamps in one sqlite file (the CLI's `.circuitflow/schedule.db`)."""

    def __init__(self, path: str = ":memory:") -> None:
        import os

        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schedule_state"
                " (name TEXT PRIMARY KEY, last_run REAL NOT NULL)")

    def get(self, name: str) -> Optional[_dt.datetime]:
        with self._lock:
            row = self._conn.execute(
                "SELECT last_run FROM schedule_state WHERE name = ?", (name,)).fetchone()
        return _dt.datetime.fromtimestamp(row[0]) if row else None

    def mark(self, name: str, when: _dt.datetime) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO schedule_state VALUES (?, ?)",
                (name, when.timestamp()))

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def is_due(spec: Dict[str, Any], *, now: _dt.datetime,
           last: Optional[_dt.datetime], catch_up: bool = False) -> bool:
    if "every" in spec:
        if last is None:
            return True
        return now >= last + _dt.timedelta(seconds=float(spec["every"]))
    if last is not None:
        return next_run(spec, after=last) <= now
    if catch_up:
        return next_run(spec, after=now - _dt.timedelta(days=8)) <= now
    return next_run(spec, after=now - _dt.timedelta(minutes=1)) <= now


def run_due(target: Any, *, now: Optional[_dt.datetime] = None, state: Any = None,
            catch_up: bool = False, run_store: Any = None,
            on_event: Optional[Callable[[dict], None]] = None) -> List[Dict[str, Any]]:
    """Fire what is due now. Returns one entry per firing:
    ``{"name", "result"}`` or ``{"name", "error"}`` — a failing job never
    stops the others. `state` defaults to a fresh MemoryScheduleState
    (everything with no history that is due, fires)."""
    moment = now or _dt.datetime.now()
    stamps = state if state is not None else MemoryScheduleState()
    module = target if (hasattr(target, "__dict__") and not callable(target)) else None
    fired: List[Dict[str, Any]] = []
    for job in find_scheduled(target):
        if not is_due(job["spec"], now=moment, last=stamps.get(job["name"]),
                      catch_up=catch_up):
            continue
        fn = job["fn"]
        args: tuple = ({},) if _required_params(fn) else ()
        entry: Dict[str, Any] = {"name": job["name"]}
        try:
            if module is not None and run_store is not None:
                from .core.runner import run as traced_run

                result = traced_run(module, job["name"], args, on_event=on_event,
                                    run_store=run_store)
            else:
                result = fn(*args)
            entry["result"] = result
        except Exception as exc:
            entry["error"] = "%s: %s" % (type(exc).__name__, exc)
            _log.warning("scheduled %s raised: %s", job["name"], exc)
        stamps.mark(job["name"], moment)
        fired.append(entry)
    return fired


__all__ = ["find_scheduled", "run_due", "is_due",
           "MemoryScheduleState", "SqliteScheduleState"]
