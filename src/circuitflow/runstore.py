"""Run records — what a flow run did, kept (DESIGN §75 P0).

A `RunStore` is the seam between the trace runner and persistence: the
runner already emits one event per node boundary, and a store keeps them
(run header + ordered events + final status) so a run can be inspected,
audited and — later — resumed after a human-approval pause. Stdlib only:
sqlite is the default backend (the CLI's `.circuitflow/runs.db`), memory
is for tests, custom backends (postgres, a warehouse) implement the same
protocol from outside the package.

Zero syntax tax (the beauty moat): the flow file never mentions stores.
Recording is a property of how the run is *launched* — `circuitflow run`
records by default, the library runner records only when handed a store:

    from circuitflow.core.runner import run
    from circuitflow.runstore import SqliteRunStore

    store = SqliteRunStore("runs.db")
    run_id = store.start_run("triage", ({"ticket": 7},))
    result = run(module, "triage", ({"ticket": 7},),
                 run_store=store, run_id=run_id)
    store.get_run(run_id)["events"]          # [{nodeId, status, ...}, ...]

Outputs are stored as JSON text (non-JSON values fall back to repr), so
the record is portable data, not pickled objects. This is stdlib logging's
cousin, not its replacement: logs narrate, run records answer "what did
that run do, step by step" after the process is gone.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence


def _jsonable(value: Any) -> str:
    """JSON text for a value: itself when serialisable, repr() otherwise."""
    try:
        return json.dumps(value)
    except (TypeError, ValueError):
        return json.dumps(repr(value))


def _parsed(text: Optional[str]) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


class RunStore(Protocol):
    """The run-record seam. Implementations: MemoryRunStore, SqliteRunStore."""

    def start_run(self, entry: str, args: tuple = ()) -> str:
        """Open a record for one run; returns its run id."""
        ...

    def record_event(self, run_id: str, event: Dict[str, Any]) -> None:
        """Append one runner event ({nodeId, status, output, startedAt})."""
        ...

    def finish_run(self, run_id: str, status: str, *, result: Any = None,
                   error: Optional[str] = None) -> None:
        """Close the record: done | error | cancelled."""
        ...

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        """One run with its events, newest-record shape; None when unknown."""
        ...

    def list_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Run summaries, newest first (no events)."""
        ...

    def park_run(self, run_id: str, question: Dict[str, Any],
                 answers: Sequence[Any] = ()) -> None:
        """Mark the run parked at a `ui.*` question (human approval pause)."""
        ...

    def resume_run(self, run_id: str) -> None:
        """Mark a parked run running again (replay in progress)."""
        ...


class MemoryRunStore:
    """In-process store for tests and embedding. Loses everything on exit."""

    def __init__(self) -> None:
        self._runs: Dict[str, Dict[str, Any]] = {}
        self._order: List[str] = []
        self._lock = threading.Lock()

    def start_run(self, entry: str, args: tuple = ()) -> str:
        run_id = uuid.uuid4().hex
        record: Dict[str, Any] = {
            "runId": run_id, "entry": entry, "status": "running",
            "startedAt": time.time(), "endedAt": None,
            "args": _parsed(_jsonable(list(args))), "result": None,
            "error": None, "events": [], "park": {"pending": None, "answers": []},
        }
        with self._lock:
            self._runs[run_id] = record
            self._order.append(run_id)
        return run_id

    def record_event(self, run_id: str, event: Dict[str, Any]) -> None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is not None:
                run["events"].append(dict(event))

    def finish_run(self, run_id: str, status: str, *, result: Any = None,
                   error: Optional[str] = None) -> None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is not None:
                run["status"] = status
                run["endedAt"] = time.time()
                run["result"] = _parsed(_jsonable(result)) if result is not None else None
                run["error"] = error
                if status != "parked" and run.get("park"):
                    run["park"]["pending"] = None

    def park_run(self, run_id: str, question: Dict[str, Any],
                 answers: Sequence[Any] = ()) -> None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is not None:
                run["status"] = "parked"
                run["park"] = {"pending": dict(question),
                               "answers": _parsed(_jsonable(list(answers)))}

    def resume_run(self, run_id: str) -> None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is not None:
                run["status"] = "running"
                run["endedAt"] = None

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            run = self._runs.get(run_id)
            return dict(run) if run is not None else None

    def list_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            out = []
            for run_id in reversed(self._order[-limit:]):
                summary = {k: v for k, v in self._runs[run_id].items() if k != "events"}
                out.append(summary)
            return out


_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    entry TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at REAL NOT NULL,
    ended_at REAL,
    args_json TEXT,
    result_json TEXT,
    error TEXT,
    park_json TEXT
);
CREATE TABLE IF NOT EXISTS run_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    seq INTEGER NOT NULL,
    node_id TEXT,
    status TEXT,
    output_json TEXT,
    started_at REAL,
    event_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS run_events_run ON run_events(run_id, seq);
"""


class SqliteRunStore:
    """The default store: one sqlite file, stdlib only.

    `path=":memory:"` works for tests; the CLI uses `.circuitflow/runs.db`.
    Safe to share across threads (one lock, one connection).
    """

    def __init__(self, path: str = ":memory:") -> None:
        import os

        parent = os.path.dirname(os.path.abspath(path))
        if path != ":memory:":
            os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.executescript(_SCHEMA)
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(runs)")}
            if "park_json" not in cols:  # pre-park databases
                self._conn.execute("ALTER TABLE runs ADD COLUMN park_json TEXT")

    def start_run(self, entry: str, args: tuple = ()) -> str:
        run_id = uuid.uuid4().hex
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO runs (run_id, entry, status, started_at, args_json)"
                " VALUES (?, ?, 'running', ?, ?)",
                (run_id, entry, time.time(), _jsonable(list(args))))
        return run_id

    def record_event(self, run_id: str, event: Dict[str, Any]) -> None:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(seq), -1) + 1 FROM run_events WHERE run_id = ?",
                (run_id,)).fetchone()
            seq = int(row[0])
            with self._conn:
                self._conn.execute(
                    "INSERT INTO run_events (run_id, seq, node_id, status,"
                    " output_json, started_at, event_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (run_id, seq, event.get("nodeId"), event.get("status"),
                     _jsonable(event.get("output")), event.get("startedAt"),
                     _jsonable(dict(event))))

    def finish_run(self, run_id: str, status: str, *, result: Any = None,
                   error: Optional[str] = None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE runs SET status = ?, ended_at = ?, result_json = ?,"
                " error = ? WHERE run_id = ?",
                (status, time.time(),
                 _jsonable(result) if result is not None else None, error, run_id))
            if status != "parked":
                row = self._conn.execute(
                    "SELECT park_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                park = _parsed(row[0]) if row else None
                if isinstance(park, dict) and park.get("pending") is not None:
                    park["pending"] = None
                    self._conn.execute("UPDATE runs SET park_json = ? WHERE run_id = ?",
                                       (_jsonable(park), run_id))

    def park_run(self, run_id: str, question: Dict[str, Any],
                 answers: Sequence[Any] = ()) -> None:
        park = {"pending": dict(question), "answers": _parsed(_jsonable(list(answers)))}
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE runs SET status = 'parked', ended_at = ?, park_json = ?"
                " WHERE run_id = ?",
                (time.time(), _jsonable(park), run_id))

    def resume_run(self, run_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE runs SET status = 'running', ended_at = NULL WHERE run_id = ?",
                (run_id,))

    def _row(self, row: sqlite3.Row, *, with_events: bool) -> Dict[str, Any]:
        record: Dict[str, Any] = {
            "runId": row["run_id"], "entry": row["entry"], "status": row["status"],
            "startedAt": row["started_at"], "endedAt": row["ended_at"],
            "args": _parsed(row["args_json"]), "result": _parsed(row["result_json"]),
            "error": row["error"],
            "park": (_parsed(row["park_json"]) if "park_json" in row.keys() and row["park_json"]
                     else {"pending": None, "answers": []}),
        }
        if with_events:
            events = self._conn.execute(
                "SELECT event_json FROM run_events WHERE run_id = ? ORDER BY seq",
                (row["run_id"],)).fetchall()
            record["events"] = [_parsed(r["event_json"]) for r in events]
        return record

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return self._row(row, with_events=True) if row is not None else None

    def list_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM runs ORDER BY started_at DESC, rowid DESC LIMIT ?",
                (int(limit),)).fetchall()
            return [self._row(r, with_events=False) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def recent_runs(store: RunStore, *, hours: float = 24.0, sample: float = 1.0,
                where: Optional[Callable[[Dict[str, Any]], bool]] = None,
                entry: Optional[str] = None,
                limit: int = 1000) -> List[Dict[str, Any]]:
    """Run records (with events) from the recent window — the production end
    of the eval loop.

    Walks the store newest-first inside the window, keeps runs matching
    `entry` and `where(run_summary)`, samples each kept run with
    probability `sample`, and returns full records (events included),
    newest first. Feed them to
    `evalkit.cases_from_events(run["events"], args=run["args"])` to turn
    what production did into eval cases — see
    `recipes/grade_production.py` for the whole loop.
    """
    import random

    cutoff = time.time() - float(hours) * 3600.0
    summaries = store.list_runs(limit=int(limit))
    kept = [s for s in summaries
            if float(s.get("startedAt") or 0) >= cutoff
            and (entry is None or s.get("entry") == entry)
            and (where is None or bool(where(s)))]
    if sample < 1.0:
        kept = [s for s in kept if random.random() < sample]
    records: List[Dict[str, Any]] = []
    for summary in kept:
        record = store.get_run(summary["runId"])
        if record is not None:
            records.append(record)
    return records


__all__ = ["RunStore", "MemoryRunStore", "SqliteRunStore", "recent_runs"]
