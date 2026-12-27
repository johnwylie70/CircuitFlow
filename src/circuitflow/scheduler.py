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

    def claim(self, name: str, moment: _dt.datetime,
              boundary: Optional[float] = None) -> bool:
        """Atomically claim this firing: True only for the one runner that
        stamps it. `boundary` is the occurrence's own fire time (epoch); a
        stamp at or beyond it means the occurrence is already taken. Safe
        across processes on the same file (BEGIN IMMEDIATE)."""
        epoch = moment.timestamp()
        threshold = -1.0 if boundary is None else float(boundary)
        with self._lock:
            with self._conn:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "INSERT INTO schedule_state (name, last_run) VALUES (?, ?)"
                    " ON CONFLICT(name) DO UPDATE SET last_run = excluded.last_run"
                    " WHERE schedule_state.last_run IS NULL"
                    " OR schedule_state.last_run < ?", (name, epoch, threshold))
                return row.rowcount == 1

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class PostgresScheduleState:
    """Last-firing stamps in Postgres — the shared state that lets several
    runners fire a schedule exactly once. Same contract as
    SqliteScheduleState (get/mark/claim); `dsn` falls back to
    CIRCUITFLOW_SCHEDULE_DSN, then DATABASE_URL."""

    def __init__(self, dsn: Optional[str] = None) -> None:
        import os
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgresScheduleState needs psycopg — pip install psycopg[binary]") from exc
        url = dsn or os.environ.get("CIRCUITFLOW_SCHEDULE_DSN") or os.environ.get("DATABASE_URL")
        if not url:
            raise RuntimeError("PostgresScheduleState needs a dsn= (or CIRCUITFLOW_SCHEDULE_DSN / DATABASE_URL)")
        self._conn = psycopg.connect(url)
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schedule_state"
                " (name TEXT PRIMARY KEY, last_run DOUBLE PRECISION NOT NULL)")

    def get(self, name: str) -> Optional[_dt.datetime]:
        with self._lock:
            row = self._conn.execute(
                "SELECT last_run FROM schedule_state WHERE name = %s", (name,)).fetchone()
        return _dt.datetime.fromtimestamp(row[0]) if row else None

    def mark(self, name: str, when: _dt.datetime) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO schedule_state (name, last_run) VALUES (%s, %s)"
                " ON CONFLICT (name) DO UPDATE SET last_run = EXCLUDED.last_run",
                (name, when.timestamp()))

    def claim(self, name: str, moment: _dt.datetime,
              boundary: Optional[float] = None) -> bool:
        epoch = moment.timestamp()
        threshold = -1.0 if boundary is None else float(boundary)
        with self._lock, self._conn:
            row = self._conn.execute(
                "INSERT INTO schedule_state (name, last_run) VALUES (%s, %s)"
                " ON CONFLICT (name) DO UPDATE SET last_run = EXCLUDED.last_run"
                " WHERE schedule_state.last_run IS NULL"
                " OR schedule_state.last_run < %s", (name, epoch, threshold))
            return row.rowcount == 1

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


def _job_moment(spec: Dict[str, Any], fallback: _dt.datetime) -> _dt.datetime:
    """The firing clock for one job: wall-clock in the job's `tz` when it
    declares one (cron/daily anchor there), else the runner's `now`."""
    tz_name = spec.get("tz")
    if not tz_name:
        return fallback
    import zoneinfo
    return _dt.datetime.now(zoneinfo.ZoneInfo(tz_name))


def _occurrence(spec: Dict[str, Any], last: Optional[_dt.datetime]
                ) -> Optional[_dt.datetime]:
    """The fire time of the occurrence `last` precedes — the claim boundary.
    None when there is no prior stamp (first firing)."""
    if last is None:
        return None
    if "every" in spec:
        return last + _dt.timedelta(seconds=float(spec["every"]))
    try:
        return next_run(spec, after=last)
    except Exception:
        return None


def run_due(target: Any, *, now: Optional[_dt.datetime] = None, state: Any = None,
            catch_up: bool = False, run_store: Any = None,
            on_event: Optional[Callable[[dict], None]] = None) -> List[Dict[str, Any]]:
    """Fire what is due now. Returns one entry per firing:
    ``{"name", "result"}`` or ``{"name", "error"}`` — a failing job never
    stops the others. `state` defaults to a fresh MemoryScheduleState
    (everything with no history that is due, fires).

    Jobs with `tz` fire on that zone's wall clock. When `state` supports
    `claim` (Sqlite/Postgres), the firing is claimed before running —
    several runners fire a schedule exactly once. A job's `alert` hook is
    called with ``{"name", "error"}`` on failure or
    ``{"name", "late_seconds"}`` when it fires more than twice its own
    interval late; a raising alert is logged, never breaks the loop."""
    moment = now or _dt.datetime.now()
    stamps = state if state is not None else MemoryScheduleState()
    claimable = hasattr(stamps, "claim")
    module = target if (hasattr(target, "__dict__") and not callable(target)) else None
    fired: List[Dict[str, Any]] = []
    for job in find_scheduled(target):
        spec = job["spec"]
        job_now = _job_moment(spec, moment)
        last = stamps.get(job["name"])
        if last is not None and last.tzinfo is None and job_now.tzinfo is not None:
            last = last.astimezone()          # naive machine-local -> aware
        if job_now.tzinfo is not None and last is not None and last.tzinfo is not None:
            import zoneinfo
            last = last.astimezone(job_now.tzinfo)
        if not is_due(spec, now=job_now, last=last, catch_up=catch_up):
            continue
        if claimable:
            boundary = _occurrence(spec, last)
            if not stamps.claim(job["name"], job_now,
                                None if boundary is None else boundary.timestamp()):
                continue                       # another runner took this occurrence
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
        if not claimable:
            stamps.mark(job["name"], job_now)
        alert = spec.get("alert")
        if alert is not None:
            try:
                if "error" in entry:
                    alert({"name": job["name"], "error": entry["error"]})
                elif last is not None:
                    interval = (_occurrence(spec, last) - last).total_seconds()
                    late = (job_now - last).total_seconds()
                    if interval > 0 and late > 2 * interval:
                        alert({"name": job["name"], "late_seconds": round(late, 1)})
            except Exception as exc:
                _log.warning("scheduled %s alert hook raised: %s", job["name"], exc)
        fired.append(entry)
    return fired


__all__ = ["find_scheduled", "run_due", "is_due",
           "MemoryScheduleState", "SqliteScheduleState", "PostgresScheduleState"]
