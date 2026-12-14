"""A job queue — enqueue a flow run, let a worker process chew through it.

The deploy shape behind `circuitflow worker`: producers enqueue
``(file, entry, input)`` triples into one sqlite file; a worker process
claims jobs one at a time (claiming is atomic — many workers can share
the file), runs each through the trace runner (recorded like any other
run), and stamps the outcome. Stdlib only; sqlite is a perfectly good
queue at this scale, and a Postgres-backed queue implementing the same
methods plugs in the same way `RunStore` backends do.

    from circuitflow.jobs import SqliteJobQueue
    from circuitflow.__main__ import _load  # your loader; the CLI wires its own

    queue = SqliteJobQueue(".circuitflow/jobs.db")
    job_id = queue.enqueue("triage.py", "triage", {"ticket_id": 7})
    process_one(queue, loader)       # claims + runs + stamps one job

    # or shell out:
    circuitflow enqueue triage.py --input '{"ticket_id": 7}'
    circuitflow worker              # loops; --once for one job then exit
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from .debuglog import get_logger

_log = get_logger("jobs")


def _jsonable(value: Any) -> str:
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


_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    file TEXT NOT NULL,
    entry TEXT NOT NULL,
    input_json TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    result_json TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    started_at REAL,
    ended_at REAL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created_at);
"""


class SqliteJobQueue:
    """The default queue: one sqlite file (CLI: `.circuitflow/jobs.db`).
    Safe across threads and processes (claims use a single UPDATE … WHERE
    status='queued' guarded by the rowcount)."""

    def __init__(self, path: str = ":memory:") -> None:
        import os

        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.executescript(_SCHEMA)

    def enqueue(self, file: str, entry: str, input_value: Any = None) -> str:
        job_id = uuid.uuid4().hex
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO jobs (job_id, file, entry, input_json, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (job_id, file, entry, _jsonable(input_value), time.time()))
        return job_id

    def claim(self) -> Optional[Dict[str, Any]]:
        """Atomically take the oldest queued job, or None when empty."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT job_id FROM jobs WHERE status = 'queued'"
                " ORDER BY created_at, rowid LIMIT 1").fetchone()
            if row is None:
                return None
            job_id = row[0]
            cur = self._conn.execute(
                "UPDATE jobs SET status = 'running', started_at = ?"
                " WHERE job_id = ? AND status = 'queued'",
                (time.time(), job_id))
            if cur.rowcount != 1:
                return None  # another worker took it first
            row = self._conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._row(row) if row is not None else None

    def complete(self, job_id: str, result: Any = None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE jobs SET status = 'done', ended_at = ?, result_json = ?,"
                " error = NULL WHERE job_id = ?",
                (time.time(), _jsonable(result) if result is not None else None, job_id))

    def fail(self, job_id: str, error: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE jobs SET status = 'failed', ended_at = ?, error = ?"
                " WHERE job_id = ?",
                (time.time(), error, job_id))

    def _row(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "jobId": row["job_id"], "file": row["file"], "entry": row["entry"],
            "input": _parsed(row["input_json"]), "status": row["status"],
            "result": _parsed(row["result_json"]), "error": row["error"],
            "createdAt": row["created_at"], "startedAt": row["started_at"],
            "endedAt": row["ended_at"],
        }

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._row(row) if row is not None else None

    def list_jobs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (int(limit),)).fetchall()
        return [self._row(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def process_one(queue: SqliteJobQueue, loader: Callable[[str], Any], *,
                run_store: Any = None,
                on_event: Optional[Callable[[dict], None]] = None) -> Optional[Dict[str, Any]]:
    """Claim and run one job. Returns the finished job, or None when the
    queue is empty. Load errors and flow errors stamp the job `failed`
    (the queue keeps chewing); `KeyboardInterrupt` propagates."""
    job = queue.claim()
    if job is None:
        return None
    try:
        module = loader(job["file"])
        from .core.runner import run as traced_run

        result = traced_run(module, job["entry"], (job["input"],),
                            on_event=on_event, run_store=run_store)
    except KeyboardInterrupt:
        queue.fail(job["jobId"], "worker interrupted")
        raise
    except Exception as exc:
        queue.fail(job["jobId"], "%s: %s" % (type(exc).__name__, exc))
        _log.warning("job %s (%s:%s) failed: %s",
                     job["jobId"], job["file"], job["entry"], exc)
    else:
        queue.complete(job["jobId"], result)
    return queue.get(job["jobId"])


__all__ = ["SqliteJobQueue", "process_one"]
