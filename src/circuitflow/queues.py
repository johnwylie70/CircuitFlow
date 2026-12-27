"""Named durable queues — the boundary between runs.

A queue is where work waits between *runs*: producers put items in, a worker
flow claims one item at a time, and people can inspect, pause and retry the
queue. It is deliberately not a node inside a flow.

    from circuitflow import flow, worker, Queue

    inbox = Queue("invoices", backend="sqlite", retries=3, lease_seconds=300)

    @worker(queue="invoices", lanes=4)
    @flow
    def handle_invoice(item: dict) -> dict:
        ...

    inbox.put({"id": 7, "total": 42.0}, key="invoice:7")

What a queue gives you, stdlib-only by default:

- **Named queues** — many per program, each with its own policy and backend
  (memory / sqlite / postgres / any object with the same methods).
- **Leases + heartbeats + a reaper** — a worker claims an item for a lease;
  ``process_one`` heartbeats while the handler runs; expired leases return
  to the queue (or dead-letter after the retry budget). A crashed worker no
  longer strands an item in "running" forever.
- **Retries with exponential backoff** and a terminal **dead-letter** state;
  an ``on_fail`` hook (callable or a message/database descriptor) fires once
  when an item dies.
- **Priority, delayed delivery and idempotency keys** — higher priority is
  claimed first; ``delay=`` waits before the item is claimable; a ``key``
  dedupes repeated puts (returning the existing item's id).
- **Pause/resume, concurrency and rate limits** — checked at claim time.
- **Sources** — single-provider intake adapters (database poll, schedule
  tick) driven by ``poll_sources()``; multi-step intake belongs in a feeder
  flow that calls ``queue.put``.
- **Traceable runs** — ``process_one`` runs the handler through the trace
  runner when given a RunStore, so every item attempt lands in the same
  durable run records as any other flow.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("queues")

STATES = ("queued", "leased", "done", "failed", "dead")
_DEFAULT_DB = ".circuitflow/queues.db"
_ENV_TEMPLATE = re.compile(r"\{\{\s*env\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def _jsonable(value: Any) -> str:
    try:
        return json.dumps(value)
    except (TypeError, ValueError):
        return json.dumps(repr(value))


def _parsed(text: Any) -> Any:
    if text is None:
        return None
    if not isinstance(text, str):
        return text
    try:
        return json.loads(text)
    except ValueError:
        return text


def _resolve_env(value: Any) -> Any:
    """Resolve `{{env.NAME}}` references in adapter descriptors/configs."""
    if isinstance(value, str):
        return _ENV_TEMPLATE.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: _resolve_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_env(v) for v in value]
    return value


def _worker_id(prefix: str = "worker") -> str:
    return "%s-%d-%s" % (prefix, os.getpid(), uuid.uuid4().hex[:8])


def _backoff_delay(attempts: int, base: float, cap: float) -> float:
    if base <= 0:
        return 0.0
    return min(float(cap), float(base) * (2 ** max(0, attempts - 1)))


class MemoryQueueBackend:
    """In-process queue store — tests and embedding."""

    def __init__(self) -> None:
        self._rows: List[Dict[str, Any]] = []
        self._meta: Dict[Tuple[str, str], str] = {}
        self._lock = threading.RLock()

    def put(self, queue: str, row: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        with self._lock:
            key = row.get("key")
            if key is not None:
                for existing in self._rows:
                    if existing["queue"] == queue and existing.get("key") == key:
                        return dict(existing), False
            self._rows.append(dict(row))
            return dict(row), True

    def claim(self, queue: str, worker_id: str, lease_seconds: float, now: float,
              concurrency: Optional[int], rate_limit: Optional[int]) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._meta.get((queue, "paused")) == "1":
                return None
            qrows = [r for r in self._rows if r["queue"] == queue]
            if concurrency is not None:
                leased = sum(1 for r in qrows if r["state"] == "leased")
                if leased >= concurrency:
                    return None
            if rate_limit is not None:
                cutoff = now - 60.0
                recent = sum(1 for r in qrows if r.get("claimed_at") is not None
                             and r["claimed_at"] >= cutoff)
                if recent >= rate_limit:
                    return None
            due = [r for r in qrows
                   if r["state"] in ("queued", "failed") and r["available_at"] <= now]
            if not due:
                return None
            # higher priority first; then due order; then insertion order
            due.sort(key=lambda r: (-float(r.get("priority") or 0),
                                    float(r["available_at"]), float(r["created_at"]),
                                    r["_seq"]))
            target = due[0]
            target["state"] = "leased"
            target["attempts"] = int(target.get("attempts") or 0) + 1
            target["leased_by"] = worker_id
            target["lease_expires_at"] = now + float(lease_seconds)
            target["started_at"] = now
            target["claimed_at"] = now
            target["updated_at"] = now
            return dict(target)

    def get(self, queue: str, item_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for r in self._rows:
                if r["queue"] == queue and r["id"] == item_id:
                    return dict(r)
        return None

    def list(self, queue: str, state: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [dict(r) for r in self._rows
                    if r["queue"] == queue and (state is None or r["state"] == state)]
        rows.sort(key=lambda r: (-float(r.get("priority") or 0), float(r["created_at"]), r["id"]))
        return rows[:max(0, int(limit))]

    def counts(self, queue: str) -> Dict[str, int]:
        out = {s: 0 for s in STATES}
        with self._lock:
            for r in self._rows:
                if r["queue"] == queue:
                    out[r["state"]] = out.get(r["state"], 0) + 1
        return out

    def heartbeat(self, queue: str, item_id: str, worker_id: Optional[str],
                  lease_expires_at: float, now: float) -> Optional[Dict[str, Any]]:
        with self._lock:
            for r in self._rows:
                if (r["queue"] == queue and r["id"] == item_id and r["state"] == "leased"
                        and (worker_id is None or r.get("leased_by") == worker_id)):
                    r["lease_expires_at"] = lease_expires_at
                    r["updated_at"] = now
                    return dict(r)
        return None

    def complete(self, queue: str, item_id: str, worker_id: Optional[str],
                 result_json: Optional[str], now: float) -> Optional[Dict[str, Any]]:
        with self._lock:
            for r in self._rows:
                if (r["queue"] == queue and r["id"] == item_id and r["state"] == "leased"
                        and (worker_id is None or r.get("leased_by") == worker_id)):
                    r["state"] = "done"
                    r["result_json"] = result_json
                    r["result"] = _parsed(result_json)
                    r["error"] = None
                    r["ended_at"] = now
                    r["updated_at"] = now
                    return dict(r)
        return None

    def mark_failed(self, queue: str, item_id: str, worker_id: Optional[str],
                    state: str, available_at: float, error: str, now: float,
                    dead_at: Optional[float] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            for r in self._rows:
                if (r["queue"] == queue and r["id"] == item_id
                        and r["state"] in ("leased", "failed", "queued")
                        and (worker_id is None or r.get("leased_by") == worker_id)):
                    r["state"] = state
                    r["available_at"] = available_at
                    r["error"] = error
                    r["leased_by"] = None if state != "leased" else r.get("leased_by")
                    r["lease_expires_at"] = None
                    if state == "dead":
                        r["dead_at"] = dead_at if dead_at is not None else now
                    r["updated_at"] = now
                    return dict(r)
        return None

    def reap(self, queue: str, now: float,
             settle: Callable[[Dict[str, Any]], Dict[str, Any]], *,
             stale_before: Optional[float] = None) -> List[Dict[str, Any]]:
        changed: List[Dict[str, Any]] = []
        with self._lock:
            for r in self._rows:
                if r["queue"] != queue or r["state"] != "leased":
                    continue
                expires = r.get("lease_expires_at")
                lease_expired = expires is not None and expires <= now
                stale = (stale_before is not None
                         and r.get("started_at") is not None
                         and r["started_at"] <= stale_before)
                if not lease_expired and not stale:
                    continue
                updates = settle(dict(r))
                r.update(updates)
                r["leased_by"] = None
                r["lease_expires_at"] = None
                r["updated_at"] = now
                if r["state"] == "dead" and updates.get("dead_at") is None:
                    r["dead_at"] = now
                changed.append(dict(r))
        return changed

    def requeue(self, queue: str, item_id: str, now: float) -> Optional[Dict[str, Any]]:
        with self._lock:
            for r in self._rows:
                if r["queue"] == queue and r["id"] == item_id:
                    r["state"] = "queued"
                    r["attempts"] = 0
                    r["available_at"] = now
                    r["leased_by"] = None
                    r["lease_expires_at"] = None
                    r["error"] = None
                    r["result_json"] = None
                    r["result"] = None
                    r["dead_at"] = None
                    r["updated_at"] = now
                    return dict(r)
        return None

    def set_meta(self, queue: str, key: str, value: Optional[str]) -> None:
        with self._lock:
            if value is None:
                self._meta.pop((queue, key), None)
            else:
                self._meta[(queue, key)] = str(value)

    def get_meta(self, queue: str, key: str) -> Optional[str]:
        with self._lock:
            return self._meta.get((queue, key))

    def close(self) -> None:
        pass


def _sqlite_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = {k: row[k] for k in row.keys()}
    d["item"] = _parsed(d.get("data"))
    d["result"] = _parsed(d.get("result_json"))
    return d


class SqliteQueueBackend:
    """One sqlite file holding every named queue (`circuitflow/queues.db`).

    Safe across threads and processes: claims run inside a `BEGIN IMMEDIATE`
    transaction, so two workers (or two plants) cannot claim the same item.
    """

    def __init__(self, path: str = _DEFAULT_DB) -> None:
        if path != ":memory:":
            parent = os.path.dirname(os.path.abspath(path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.path = path
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=30,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock, self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS queue_items ("
                "queue TEXT NOT NULL, id TEXT NOT NULL, data TEXT, key TEXT,"
                "priority REAL NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'queued',"
                "attempts INTEGER NOT NULL DEFAULT 0, available_at REAL NOT NULL,"
                "leased_by TEXT, lease_expires_at REAL, claimed_at REAL,"
                "created_at REAL NOT NULL, started_at REAL, ended_at REAL,"
                "updated_at REAL NOT NULL, dead_at REAL, error TEXT, result_json TEXT,"
                "PRIMARY KEY (queue, id), UNIQUE (queue, key))")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS queue_items_claim"
                " ON queue_items (queue, state, available_at)")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS queue_meta ("
                "queue TEXT NOT NULL, key TEXT NOT NULL, value TEXT,"
                "PRIMARY KEY (queue, key))")

    def _tx(self):
        return _SqliteTx(self._conn, self._lock)

    def put(self, queue: str, row: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        with self._tx() as cur:
            if row.get("key") is not None:
                cur.execute("SELECT * FROM queue_items WHERE queue = ? AND key = ?",
                            (queue, row["key"]))
                existing = cur.fetchone()
                if existing is not None:
                    return _sqlite_row(existing), False
            cur.execute(
                "INSERT INTO queue_items (queue, id, data, key, priority, state, attempts,"
                " available_at, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (queue, row["id"], _jsonable(row.get("item")), row.get("key"),
                 float(row.get("priority") or 0), row["state"], int(row.get("attempts") or 0),
                 row["available_at"], row["created_at"], row["updated_at"]))
            cur.execute("SELECT * FROM queue_items WHERE queue = ? AND id = ?",
                        (queue, row["id"]))
            return _sqlite_row(cur.fetchone()), True

    def claim(self, queue: str, worker_id: str, lease_seconds: float, now: float,
              concurrency: Optional[int], rate_limit: Optional[int]) -> Optional[Dict[str, Any]]:
        with self._tx() as cur:
            cur.execute("SELECT value FROM queue_meta WHERE queue = ? AND key = 'paused'",
                        (queue,))
            row = cur.fetchone()
            if row is not None and row[0] == "1":
                return None
            if concurrency is not None:
                cur.execute("SELECT COUNT(*) FROM queue_items WHERE queue = ? AND state = 'leased'",
                            (queue,))
                if cur.fetchone()[0] >= concurrency:
                    return None
            if rate_limit is not None:
                cur.execute(
                    "SELECT COUNT(*) FROM queue_items WHERE queue = ? AND claimed_at IS NOT NULL"
                    " AND claimed_at >= ?", (queue, now - 60.0))
                if cur.fetchone()[0] >= rate_limit:
                    return None
            cur.execute(
                "SELECT id FROM queue_items WHERE queue = ?"
                " AND state IN ('queued', 'failed') AND available_at <= ?"
                " ORDER BY priority DESC, available_at ASC, created_at ASC, rowid ASC LIMIT 1",
                (queue, now))
            pick = cur.fetchone()
            if pick is None:
                return None
            item_id = pick[0]
            cur.execute(
                "UPDATE queue_items SET state = 'leased', attempts = attempts + 1,"
                " leased_by = ?, lease_expires_at = ?, started_at = ?, claimed_at = ?,"
                " updated_at = ? WHERE queue = ? AND id = ?"
                " AND state IN ('queued', 'failed') AND available_at <= ?",
                (worker_id, now + float(lease_seconds), now, now, now, queue, item_id, now))
            if cur.rowcount != 1:
                return None
            cur.execute("SELECT * FROM queue_items WHERE queue = ? AND id = ?",
                        (queue, item_id))
            return _sqlite_row(cur.fetchone())

    def get(self, queue: str, item_id: str) -> Optional[Dict[str, Any]]:
        with self._tx() as cur:
            cur.execute("SELECT * FROM queue_items WHERE queue = ? AND id = ?",
                        (queue, item_id))
            row = cur.fetchone()
            return _sqlite_row(row) if row is not None else None

    def list(self, queue: str, state: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._tx() as cur:
            if state is None:
                cur.execute(
                    "SELECT * FROM queue_items WHERE queue = ?"
                    " ORDER BY priority DESC, created_at ASC, rowid ASC LIMIT ?",
                    (queue, int(limit)))
            else:
                cur.execute(
                    "SELECT * FROM queue_items WHERE queue = ? AND state = ?"
                    " ORDER BY priority DESC, created_at ASC, rowid ASC LIMIT ?",
                    (queue, state, int(limit)))
            return [_sqlite_row(r) for r in cur.fetchall()]

    def counts(self, queue: str) -> Dict[str, int]:
        out = {s: 0 for s in STATES}
        with self._tx() as cur:
            cur.execute("SELECT state, COUNT(*) FROM queue_items WHERE queue = ? GROUP BY state",
                        (queue,))
            for state, count in cur.fetchall():
                out[state] = int(count)
        return out

    def heartbeat(self, queue: str, item_id: str, worker_id: Optional[str],
                  lease_expires_at: float, now: float) -> Optional[Dict[str, Any]]:
        with self._tx() as cur:
            cur.execute(
                "UPDATE queue_items SET lease_expires_at = ?, updated_at = ?"
                " WHERE queue = ? AND id = ? AND state = 'leased'"
                + (" AND leased_by = ?" if worker_id is not None else ""),
                ((lease_expires_at, now, queue, item_id, worker_id)
                 if worker_id is not None else (lease_expires_at, now, queue, item_id)))
            if cur.rowcount != 1:
                return None
            cur.execute("SELECT * FROM queue_items WHERE queue = ? AND id = ?",
                        (queue, item_id))
            return _sqlite_row(cur.fetchone())

    def complete(self, queue: str, item_id: str, worker_id: Optional[str],
                 result_json: Optional[str], now: float) -> Optional[Dict[str, Any]]:
        with self._tx() as cur:
            cur.execute(
                "UPDATE queue_items SET state = 'done', result_json = ?, error = NULL,"
                " ended_at = ?, updated_at = ?"
                " WHERE queue = ? AND id = ? AND state = 'leased'"
                + (" AND leased_by = ?" if worker_id is not None else ""),
                ((result_json, now, now, queue, item_id, worker_id)
                 if worker_id is not None else (result_json, now, now, queue, item_id)))
            if cur.rowcount != 1:
                return None
            cur.execute("SELECT * FROM queue_items WHERE queue = ? AND id = ?",
                        (queue, item_id))
            return _sqlite_row(cur.fetchone())

    def mark_failed(self, queue: str, item_id: str, worker_id: Optional[str],
                    state: str, available_at: float, error: str, now: float,
                    dead_at: Optional[float] = None) -> Optional[Dict[str, Any]]:
        with self._tx() as cur:
            cur.execute(
                "UPDATE queue_items SET state = ?, available_at = ?, error = ?,"
                " leased_by = NULL, lease_expires_at = NULL, updated_at = ?,"
                " dead_at = CASE WHEN ? = 'dead' THEN ? ELSE dead_at END"
                " WHERE queue = ? AND id = ? AND state IN ('leased', 'failed', 'queued')"
                + (" AND leased_by = ?" if worker_id is not None else ""),
                ((state, available_at, error, now, state,
                  dead_at if dead_at is not None else now, queue, item_id, worker_id)
                 if worker_id is not None else
                 (state, available_at, error, now, state,
                  dead_at if dead_at is not None else now, queue, item_id)))
            if cur.rowcount != 1:
                return None
            cur.execute("SELECT * FROM queue_items WHERE queue = ? AND id = ?",
                        (queue, item_id))
            return _sqlite_row(cur.fetchone())

    def reap(self, queue: str, now: float,
             settle: Callable[[Dict[str, Any]], Dict[str, Any]], *,
             stale_before: Optional[float] = None) -> List[Dict[str, Any]]:
        changed: List[Dict[str, Any]] = []
        with self._tx() as cur:
            if stale_before is None:
                cur.execute(
                    "SELECT * FROM queue_items WHERE queue = ? AND state = 'leased'"
                    " AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?",
                    (queue, now))
            else:
                cur.execute(
                    "SELECT * FROM queue_items WHERE queue = ? AND state = 'leased'"
                    " AND ((lease_expires_at IS NOT NULL AND lease_expires_at <= ?)"
                    " OR (started_at IS NOT NULL AND started_at <= ?))",
                    (queue, now, stale_before))
            expired = [_sqlite_row(r) for r in cur.fetchall()]
            for old in expired:
                updates = settle(dict(old))
                dead_at = updates.get("dead_at")
                if updates.get("state") == "dead" and dead_at is None:
                    dead_at = now
                cur.execute(
                    "UPDATE queue_items SET state = ?, available_at = ?, error = ?,"
                    " leased_by = NULL, lease_expires_at = NULL, updated_at = ?,"
                    " dead_at = COALESCE(?, dead_at)"
                    " WHERE queue = ? AND id = ? AND state = 'leased'",
                    (updates["state"], updates["available_at"], updates.get("error"),
                     now, dead_at, queue, old["id"]))
                updated = cur.rowcount == 1
                if not updated:
                    continue
                cur.execute("SELECT * FROM queue_items WHERE queue = ? AND id = ?",
                            (queue, old["id"]))
                row = cur.fetchone()
                if row is not None:
                    changed.append(_sqlite_row(row))
        return changed

    def requeue(self, queue: str, item_id: str, now: float) -> Optional[Dict[str, Any]]:
        with self._tx() as cur:
            cur.execute(
                "UPDATE queue_items SET state = 'queued', attempts = 0, available_at = ?,"
                " leased_by = NULL, lease_expires_at = NULL, error = NULL,"
                " result_json = NULL, dead_at = NULL, updated_at = ?"
                " WHERE queue = ? AND id = ?", (now, now, queue, item_id))
            if cur.rowcount != 1:
                return None
            cur.execute("SELECT * FROM queue_items WHERE queue = ? AND id = ?",
                        (queue, item_id))
            return _sqlite_row(cur.fetchone())

    def set_meta(self, queue: str, key: str, value: Optional[str]) -> None:
        with self._tx() as cur:
            if value is None:
                cur.execute("DELETE FROM queue_meta WHERE queue = ? AND key = ?", (queue, key))
            else:
                cur.execute(
                    "INSERT INTO queue_meta (queue, key, value) VALUES (?, ?, ?)"
                    " ON CONFLICT(queue, key) DO UPDATE SET value = excluded.value",
                    (queue, key, str(value)))

    def get_meta(self, queue: str, key: str) -> Optional[str]:
        with self._tx() as cur:
            cur.execute("SELECT value FROM queue_meta WHERE queue = ? AND key = ?", (queue, key))
            row = cur.fetchone()
            return row[0] if row is not None else None

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class _SqliteTx:
    """Context manager: one `BEGIN IMMEDIATE` write transaction per operation."""

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock) -> None:
        self.conn = conn
        self.lock = lock
        self.cur: Optional[sqlite3.Cursor] = None

    def __enter__(self) -> sqlite3.Cursor:
        self.lock.acquire()
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            self.cur = self.conn.cursor()
            return self.cur
        except Exception:
            self.lock.release()
            raise

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if self.cur is not None:
                self.cur.close()
            if exc_type is None:
                self.conn.execute("COMMIT")
            else:
                self.conn.execute("ROLLBACK")
        finally:
            self.lock.release()


def _pg_row(row: Dict[str, Any]) -> Dict[str, Any]:
    d = dict(row)
    d["item"] = _parsed(d.get("data"))
    d["result"] = _parsed(d.get("result_json"))
    return d


class PostgresQueueBackend:
    """Shared queues in Postgres (`pip install circuitflow[postgres]`)."""

    def __init__(self, dsn: str) -> None:
        try:
            import psycopg
        except ImportError as exc:  # pragma: no cover - optional extra
            raise CircuitFlowError(
                "Postgres queues need the postgres extra: pip install circuitflow[postgres]") from exc
        self._psycopg = psycopg
        self._conn = psycopg.connect(dsn, autocommit=False)
        self._lock = threading.RLock()
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS circuitflow_queue_items ("
                "queue TEXT NOT NULL, id TEXT NOT NULL, data TEXT, key TEXT,"
                " priority DOUBLE PRECISION NOT NULL DEFAULT 0,"
                " state TEXT NOT NULL DEFAULT 'queued',"
                " attempts INTEGER NOT NULL DEFAULT 0,"
                " available_at DOUBLE PRECISION NOT NULL,"
                " leased_by TEXT, lease_expires_at DOUBLE PRECISION,"
                " claimed_at DOUBLE PRECISION, created_at DOUBLE PRECISION NOT NULL,"
                " started_at DOUBLE PRECISION, ended_at DOUBLE PRECISION,"
                " updated_at DOUBLE PRECISION NOT NULL, dead_at DOUBLE PRECISION,"
                " error TEXT, result_json TEXT,"
                " PRIMARY KEY (queue, id), UNIQUE (queue, key))")
            cur.execute(
                "CREATE INDEX IF NOT EXISTS circuitflow_queue_claim"
                " ON circuitflow_queue_items (queue, state, available_at)")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS circuitflow_queue_meta ("
                "queue TEXT NOT NULL, key TEXT NOT NULL, value TEXT,"
                " PRIMARY KEY (queue, key))")
            self._conn.commit()

    def _cursor(self):
        return _PgTx(self._conn, self._lock, self._psycopg)

    def put(self, queue: str, row: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        with self._cursor() as cur:
            params = (queue, row["id"], _jsonable(row.get("item")), row.get("key"),
                      float(row.get("priority") or 0), row["state"], int(row.get("attempts") or 0),
                      row["available_at"], row["created_at"], row["updated_at"])
            if row.get("key") is None:
                cur.execute(
                    "INSERT INTO circuitflow_queue_items (queue, id, data, key, priority, state,"
                    " attempts, available_at, created_at, updated_at)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
                    params)
                return _pg_row(cur.fetchone()), True
            # Atomic dedupe: a concurrent put of the same key loses the unique
            # constraint and falls through to the winning row.
            cur.execute(
                "INSERT INTO circuitflow_queue_items (queue, id, data, key, priority, state,"
                " attempts, available_at, created_at, updated_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (queue, key) DO NOTHING RETURNING *",
                params)
            inserted = cur.fetchone()
            if inserted is not None:
                return _pg_row(inserted), True
            cur.execute("SELECT * FROM circuitflow_queue_items WHERE queue = %s AND key = %s",
                        (queue, row["key"]))
            return _pg_row(cur.fetchone()), False

    def claim(self, queue: str, worker_id: str, lease_seconds: float, now: float,
              concurrency: Optional[int], rate_limit: Optional[int]) -> Optional[Dict[str, Any]]:
        with self._cursor() as cur:
            cur.execute("SELECT value FROM circuitflow_queue_meta WHERE queue = %s AND key = 'paused'",
                        (queue,))
            row = cur.fetchone()
            if row is not None and row["value"] == "1":
                return None
            if concurrency is not None:
                cur.execute("SELECT COUNT(*) AS n FROM circuitflow_queue_items"
                            " WHERE queue = %s AND state = 'leased'", (queue,))
                if cur.fetchone()["n"] >= concurrency:
                    return None
            if rate_limit is not None:
                cur.execute("SELECT COUNT(*) AS n FROM circuitflow_queue_items"
                            " WHERE queue = %s AND claimed_at IS NOT NULL AND claimed_at >= %s",
                            (queue, now - 60.0))
                if cur.fetchone()["n"] >= rate_limit:
                    return None
            cur.execute(
                "SELECT id FROM circuitflow_queue_items WHERE queue = %s"
                " AND state IN ('queued', 'failed') AND available_at <= %s"
                " ORDER BY priority DESC, available_at ASC, created_at ASC LIMIT 1 FOR UPDATE SKIP LOCKED",
                (queue, now))
            pick = cur.fetchone()
            if pick is None:
                return None
            item_id = pick["id"]
            cur.execute(
                "UPDATE circuitflow_queue_items SET state = 'leased', attempts = attempts + 1,"
                " leased_by = %s, lease_expires_at = %s, started_at = %s, claimed_at = %s,"
                " updated_at = %s WHERE queue = %s AND id = %s RETURNING *",
                (worker_id, now + float(lease_seconds), now, now, now, queue, item_id))
            return _pg_row(cur.fetchone())

    def get(self, queue: str, item_id: str) -> Optional[Dict[str, Any]]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM circuitflow_queue_items WHERE queue = %s AND id = %s",
                        (queue, item_id))
            row = cur.fetchone()
            return _pg_row(row) if row is not None else None

    def list(self, queue: str, state: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._cursor() as cur:
            if state is None:
                cur.execute(
                    "SELECT * FROM circuitflow_queue_items WHERE queue = %s"
                    " ORDER BY priority DESC, created_at ASC LIMIT %s", (queue, int(limit)))
            else:
                cur.execute(
                    "SELECT * FROM circuitflow_queue_items WHERE queue = %s AND state = %s"
                    " ORDER BY priority DESC, created_at ASC LIMIT %s", (queue, state, int(limit)))
            return [_pg_row(r) for r in cur.fetchall()]

    def counts(self, queue: str) -> Dict[str, int]:
        out = {s: 0 for s in STATES}
        with self._cursor() as cur:
            cur.execute("SELECT state, COUNT(*) AS n FROM circuitflow_queue_items"
                        " WHERE queue = %s GROUP BY state", (queue,))
            for row in cur.fetchall():
                out[row["state"]] = int(row["n"])
        return out

    def heartbeat(self, queue: str, item_id: str, worker_id: Optional[str],
                  lease_expires_at: float, now: float) -> Optional[Dict[str, Any]]:
        sql = ("UPDATE circuitflow_queue_items SET lease_expires_at = %s, updated_at = %s"
               " WHERE queue = %s AND id = %s AND state = 'leased'")
        params: List[Any] = [lease_expires_at, now, queue, item_id]
        if worker_id is not None:
            sql += " AND leased_by = %s"
            params.append(worker_id)
        sql += " RETURNING *"
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return _pg_row(row) if row is not None else None

    def complete(self, queue: str, item_id: str, worker_id: Optional[str],
                 result_json: Optional[str], now: float) -> Optional[Dict[str, Any]]:
        sql = ("UPDATE circuitflow_queue_items SET state = 'done', result_json = %s,"
               " error = NULL, ended_at = %s, updated_at = %s"
               " WHERE queue = %s AND id = %s AND state = 'leased'")
        params: List[Any] = [result_json, now, now, queue, item_id]
        if worker_id is not None:
            sql += " AND leased_by = %s"
            params.append(worker_id)
        sql += " RETURNING *"
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return _pg_row(row) if row is not None else None

    def mark_failed(self, queue: str, item_id: str, worker_id: Optional[str],
                    state: str, available_at: float, error: str, now: float,
                    dead_at: Optional[float] = None) -> Optional[Dict[str, Any]]:
        sql = ("UPDATE circuitflow_queue_items SET state = %s, available_at = %s,"
               " error = %s, leased_by = NULL, lease_expires_at = NULL, updated_at = %s,"
               " dead_at = CASE WHEN %s = 'dead' THEN %s ELSE dead_at END"
               " WHERE queue = %s AND id = %s AND state IN ('leased', 'failed', 'queued')")
        params: List[Any] = [state, available_at, error, now, state,
                             dead_at if dead_at is not None else now, queue, item_id]
        if worker_id is not None:
            sql += " AND leased_by = %s"
            params.append(worker_id)
        sql += " RETURNING *"
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return _pg_row(row) if row is not None else None

    def reap(self, queue: str, now: float,
             settle: Callable[[Dict[str, Any]], Dict[str, Any]], *,
             stale_before: Optional[float] = None) -> List[Dict[str, Any]]:
        changed: List[Dict[str, Any]] = []
        with self._cursor() as cur:
            if stale_before is None:
                cur.execute(
                    "SELECT * FROM circuitflow_queue_items WHERE queue = %s AND state = 'leased'"
                    " AND lease_expires_at IS NOT NULL AND lease_expires_at <= %s"
                    " FOR UPDATE SKIP LOCKED", (queue, now))
            else:
                cur.execute(
                    "SELECT * FROM circuitflow_queue_items WHERE queue = %s AND state = 'leased'"
                    " AND ((lease_expires_at IS NOT NULL AND lease_expires_at <= %s)"
                    " OR (started_at IS NOT NULL AND started_at <= %s))"
                    " FOR UPDATE SKIP LOCKED", (queue, now, stale_before))
            expired = [_pg_row(r) for r in cur.fetchall()]
            for old in expired:
                updates = settle(dict(old))
                dead_at = updates.get("dead_at")
                if updates.get("state") == "dead" and dead_at is None:
                    dead_at = now
                cur.execute(
                    "UPDATE circuitflow_queue_items SET state = %s, available_at = %s,"
                    " error = %s, leased_by = NULL, lease_expires_at = NULL, updated_at = %s,"
                    " dead_at = COALESCE(%s, dead_at)"
                    " WHERE queue = %s AND id = %s AND state = 'leased' RETURNING *",
                    (updates["state"], updates["available_at"], updates.get("error"),
                     now, dead_at, queue, old["id"]))
                row = cur.fetchone()
                if row is not None:
                    changed.append(_pg_row(row))
        return changed

    def requeue(self, queue: str, item_id: str, now: float) -> Optional[Dict[str, Any]]:
        with self._cursor() as cur:
            cur.execute(
                "UPDATE circuitflow_queue_items SET state = 'queued', attempts = 0,"
                " available_at = %s, leased_by = NULL, lease_expires_at = NULL,"
                " error = NULL, result_json = NULL, dead_at = NULL, updated_at = %s"
                " WHERE queue = %s AND id = %s RETURNING *", (now, now, queue, item_id))
            row = cur.fetchone()
            return _pg_row(row) if row is not None else None

    def set_meta(self, queue: str, key: str, value: Optional[str]) -> None:
        with self._cursor() as cur:
            if value is None:
                cur.execute("DELETE FROM circuitflow_queue_meta WHERE queue = %s AND key = %s",
                            (queue, key))
            else:
                cur.execute(
                    "INSERT INTO circuitflow_queue_meta (queue, key, value) VALUES (%s, %s, %s)"
                    " ON CONFLICT(queue, key) DO UPDATE SET value = EXCLUDED.value",
                    (queue, key, str(value)))

    def get_meta(self, queue: str, key: str) -> Optional[str]:
        with self._cursor() as cur:
            cur.execute("SELECT value FROM circuitflow_queue_meta WHERE queue = %s AND key = %s",
                        (queue, key))
            row = cur.fetchone()
            return row["value"] if row is not None else None

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class _PgTx:
    def __init__(self, conn: Any, lock: threading.RLock, psycopg: Any) -> None:
        self.conn = conn
        self.lock = lock
        self.psycopg = psycopg
        self.cur = None

    def __enter__(self):
        self.lock.acquire()
        try:
            self.cur = self.conn.cursor(row_factory=self.psycopg.rows.dict_row)
            return self.cur
        except Exception:
            self.lock.release()
            raise

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if self.cur is not None:
                self.cur.close()
            if exc_type is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            self.lock.release()


def _envelope(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Backend row → the public item envelope (camelCase, job-queue style)."""
    if row is None:
        return None
    return {
        "id": row["id"],
        "queue": row["queue"],
        "item": row.get("item"),
        "key": row.get("key"),
        "priority": row.get("priority"),
        "state": row.get("state"),
        "attempts": row.get("attempts"),
        "availableAt": row.get("available_at"),
        "leasedBy": row.get("leased_by"),
        "leaseExpiresAt": row.get("lease_expires_at"),
        "createdAt": row.get("created_at"),
        "startedAt": row.get("started_at"),
        "endedAt": row.get("ended_at"),
        "updatedAt": row.get("updated_at"),
        "deadAt": row.get("dead_at"),
        "error": row.get("error"),
        "result": (row.get("result") if "result" in row
                   else _parsed(row.get("result_json"))),
    }


class Queue:
    """A named durable queue. See module docstring for the surface."""

    def __init__(self, name: str, *, backend: Any = None, path: Optional[str] = None,
                 dsn: Optional[str] = None, retries: int = 0,
                 lease_seconds: float = 300.0, backoff_seconds: float = 1.0,
                 max_backoff: float = 300.0, priority: float = 0,
                 concurrency: Optional[int] = None, rate_limit: Optional[int] = None,
                 stale_seconds: Optional[float] = None,
                 auto_pause_after: Optional[int] = None,
                 sources: Optional[Iterable[Any]] = None,
                 on_fail: Optional[Any] = None, db: Optional[str] = None) -> None:
        if not name or not isinstance(name, str):
            raise ValueError("Queue needs a non-empty name")
        self.name = name
        self.retries = max(0, int(retries))
        self.lease_seconds = float(lease_seconds)
        self.backoff_seconds = float(backoff_seconds)
        self.max_backoff = float(max_backoff)
        self.priority = float(priority)
        self.concurrency = None if concurrency is None else max(1, int(concurrency))
        self.rate_limit = None if rate_limit is None else max(0, int(rate_limit))
        # stale_seconds: a leased item held longer than this is reclaimed by
        # reap() even while its lease is being renewed — a hung worker that
        # keeps heartbeating must not hold an item forever.
        self.stale_seconds = None if stale_seconds is None else max(1.0, float(stale_seconds))
        # auto_pause_after: N consecutive failures pause the queue (claims
        # stop until resume()); a success resets the streak.
        self.auto_pause_after = (None if auto_pause_after is None
                                 else max(1, int(auto_pause_after)))
        self.sources = list(sources or [])
        self.on_fail = on_fail
        self._backend_spec = backend
        self._path = path or db
        self._dsn = dsn
        self._backend: Any = None
        self._lock = threading.Lock()
        self._source_memory: Dict[int, float] = {}

    # -- backend resolution -------------------------------------------------
    def _get_backend(self) -> Any:
        if self._backend is not None:
            return self._backend
        with self._lock:
            if self._backend is not None:
                return self._backend
            spec = self._backend_spec
            if spec is not None and not isinstance(spec, str):
                backend = spec
            else:
                kind = str(spec or os.environ.get("CIRCUITFLOW_QUEUE_BACKEND") or "sqlite").lower()
                if kind == "memory":
                    backend = MemoryQueueBackend()
                elif kind == "sqlite":
                    path = (self._path or os.environ.get("CIRCUITFLOW_QUEUE_DB")
                            or _DEFAULT_DB)
                    backend = SqliteQueueBackend(path)
                elif kind in ("postgres", "postgresql", "pg"):
                    url = (self._dsn or os.environ.get("CIRCUITFLOW_QUEUE_DSN")
                           or os.environ.get("DATABASE_URL"))
                    if not url:
                        raise CircuitFlowError(
                            "postgres queue %r needs a dsn= or CIRCUITFLOW_QUEUE_DSN / "
                            "DATABASE_URL" % self.name)
                    backend = PostgresQueueBackend(url)
                else:
                    raise ValueError(
                        "unknown queue backend %r (expected memory, sqlite, postgres, or a "
                        "backend object)" % (spec,))
            self._backend = backend
            return backend

    # -- producing ----------------------------------------------------------
    def put(self, item: Dict[str, Any], *, key: Optional[str] = None,
            priority: Optional[float] = None, delay: float = 0.0) -> str:
        """Enqueue `item`; returns the item id. A repeated `key` dedupes and
        returns the existing item's id without creating a new row."""
        if not isinstance(item, dict):
            raise TypeError("queue items are dicts — got %r" % (type(item).__name__,))
        if delay < 0:
            raise ValueError("delay must be >= 0 seconds")
        now = time.time()
        item_id = uuid.uuid4().hex
        row = {
            "id": item_id,
            "queue": self.name,
            "item": dict(item),
            "key": key,
            "priority": float(self.priority if priority is None else priority),
            "state": "queued",
            "attempts": 0,
            "available_at": now + float(delay or 0),
            "created_at": now,
            "updated_at": now,
            "claimed_at": None,
            "_seq": 0,
        }
        stored, _created = self._get_backend().put(self.name, row)
        return str(stored["id"])

    # -- consuming ----------------------------------------------------------
    def paused(self) -> bool:
        return self._get_backend().get_meta(self.name, "paused") == "1"

    def pause(self) -> None:
        self._get_backend().set_meta(self.name, "paused", "1")

    def resume(self) -> None:
        self._get_backend().set_meta(self.name, "paused", None)

    def claim(self, *, worker_id: Optional[str] = None,
              lease_seconds: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """Atomically lease the next due item and return its envelope, or None."""
        backend = self._get_backend()
        worker = worker_id or _worker_id()
        row = backend.claim(
            self.name, worker, self.lease_seconds if lease_seconds is None else float(lease_seconds),
            time.time(), self.concurrency, self.rate_limit)
        return _envelope(row)

    def heartbeat(self, item_id: str, *, worker_id: Optional[str] = None,
                  lease_seconds: Optional[float] = None) -> Optional[Dict[str, Any]]:
        now = time.time()
        lease = self.lease_seconds if lease_seconds is None else float(lease_seconds)
        row = self._get_backend().heartbeat(
            self.name, item_id, worker_id, now + lease, now)
        return _envelope(row)

    def complete(self, item_id: str, result: Any = None, *,
                 worker_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        backend = self._get_backend()
        row = backend.complete(
            self.name, item_id, worker_id,
            _jsonable(result) if result is not None else None, time.time())
        if row is not None:
            backend.set_meta(self.name, "fail_streak", "0")  # a success resets the streak
        return _envelope(row)

    def _settle_failed(self, row: Dict[str, Any], error: str,
                       now: float) -> Dict[str, Any]:
        attempts = int(row.get("attempts") or 0)
        if attempts <= self.retries:
            wait = _backoff_delay(attempts, self.backoff_seconds, self.max_backoff)
            return {"state": "failed", "available_at": now + wait, "error": error,
                    "dead_at": None}
        return {"state": "dead", "available_at": now, "error": error, "dead_at": now}

    def fail(self, item_id: str, error: str = "", *,
             worker_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Fail a leased item: retry with backoff, or dead-letter + on_fail."""
        backend = self._get_backend()
        existing = backend.get(self.name, item_id)
        if existing is None:
            return None
        now = time.time()
        decision = self._settle_failed(existing, str(error), now)
        row = backend.mark_failed(self.name, item_id, worker_id, decision["state"],
                                  decision["available_at"], decision["error"], now,
                                  dead_at=decision.get("dead_at"))
        env = _envelope(row)
        if env is not None and env["state"] == "dead":
            self._fire_on_fail(env)
        if (env is not None and env["state"] in ("failed", "dead")
                and self.auto_pause_after is not None):
            backend = self._get_backend()
            streak = int(backend.get_meta(self.name, "fail_streak") or 0) + 1
            backend.set_meta(self.name, "fail_streak", str(streak))
            if streak >= self.auto_pause_after and not self.paused():
                self.pause()
                _log.warning("queue %s auto-paused after %d consecutive failures "
                             "(resume() to continue)", self.name, streak)
        return env

    def reap(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Return expired (or stale) leases to the queue, or dead-letter them."""
        moment = time.time() if now is None else float(now)
        dead: List[Dict[str, Any]] = []
        changed: List[Dict[str, Any]] = []
        stale_before = (moment - self.stale_seconds
                        if self.stale_seconds is not None else None)

        def settle(row: Dict[str, Any]) -> Dict[str, Any]:
            return self._settle_failed(row, "lease expired", moment)

        rows = self._get_backend().reap(self.name, moment, settle,
                                        stale_before=stale_before)
        for row in rows:
            env = _envelope(row)
            changed.append(env)
            if env and env["state"] == "dead":
                dead.append(env)
        for env in dead:
            self._fire_on_fail(env)
        return changed

    # -- inspection / ops ---------------------------------------------------
    def get(self, item_id: str) -> Optional[Dict[str, Any]]:
        return _envelope(self._get_backend().get(self.name, item_id))

    def list(self, *, state: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        return [_envelope(r) for r in self._get_backend().list(self.name, state, limit)]

    def stats(self) -> Dict[str, int]:
        return self._get_backend().counts(self.name)

    def metrics(self, *, sample: int = 1000) -> Dict[str, Any]:
        """Ops snapshot: counts per state, in-flight, oldest-wait, fail streak,
        paused, dead. Plain data — export it wherever you export metrics."""
        backend = self._get_backend()
        counts = backend.counts(self.name)
        now = time.time()
        oldest: Optional[float] = None
        try:
            for r in backend.list(self.name, "queued", sample):
                created = r.get("created_at")
                if created is not None and (oldest is None or created < oldest):
                    oldest = float(created)
        except Exception:  # defensive: metrics never break the caller
            pass
        return {
            "queue": self.name,
            "counts": counts,
            "inflight": counts.get("leased", 0),
            "wait": round(now - oldest, 1) if oldest is not None else None,
            "fail_streak": int(backend.get_meta(self.name, "fail_streak") or 0),
            "paused": self.paused(),
            "dead": counts.get("dead", 0),
        }

    def retry(self, item_id: str) -> Optional[Dict[str, Any]]:
        """Requeue a dead/failed/done item with a fresh attempt budget."""
        return _envelope(self._get_backend().requeue(self.name, item_id, time.time()))

    def close(self) -> None:
        if self._backend is not None:
            self._backend.close()
            self._backend = None

    # -- hooks & sources ----------------------------------------------------
    def _fire_on_fail(self, envelope: Dict[str, Any]) -> None:
        hook = self.on_fail
        if hook is None:
            return
        try:
            if callable(hook):
                hook(envelope)
            elif isinstance(hook, dict):
                _run_sink(hook, envelope)
            else:
                _log.warning("queue %s on_fail is not callable or a descriptor: %r",
                             self.name, hook)
        except Exception as exc:
            # A failing hook must never lose the dead-letter state or crash
            # the worker; it is a notification seam.
            _log.warning("queue %s on_fail failed for %s: %s",
                         self.name, envelope.get("id"), exc)

    def poll_sources(self, *, now: Optional[float] = None,
                     force: bool = False) -> Dict[str, Any]:
        """Run the queue's source adapters once; returns {queued, sources}.

        Each source's cadence (`every` seconds) is tracked in queue meta so
        restarting the worker does not re-poll faster than declared. A
        descriptor without `every` polls on every call.
        """
        moment = time.time() if now is None else float(now)
        backend = self._get_backend()
        queued = 0
        ran = 0
        results: List[Dict[str, Any]] = []
        for index, source in enumerate(self.sources):
            if not isinstance(source, dict):
                if callable(source):
                    try:
                        source(self)
                    except Exception as exc:
                        results.append({"index": index, "error": str(exc)})
                    continue
                continue
            label = str(source.get("label") or source.get("kind") or index)
            marker = "source_polled_%d" % index
            last_text = backend.get_meta(self.name, marker)
            last = float(last_text) if last_text else None
            every = source.get("every")
            if not force and every is not None and last is not None:
                if moment < last + float(every):
                    continue
            try:
                items = _run_source(source, moment, last)
            except Exception as exc:
                _log.warning("queue %s source %r failed: %s", self.name, label, exc)
                results.append({"label": label, "error": str(exc)})
                continue
            backend.set_meta(self.name, marker, str(moment))
            ran += 1
            made = 0
            for item, key in items:
                self.put(item, key=key)
                made += 1
                queued += 1
            results.append({"label": label, "queued": made})
        return {"queued": queued, "sources": ran, "results": results}


# ── source adapters & sink adapters ────────────────────────────────────────

def _source_database(source: Dict[str, Any], moment: float) -> List[Tuple[Dict[str, Any], Optional[str]]]:
    from . import database
    cfg = _resolve_env(source)
    sql = cfg.get("sql") or cfg.get("query")
    if not sql:
        raise CircuitFlowError("database source needs a sql query")
    engine = cfg.get("engine") or cfg.get("backend") or "sqlite"
    if engine == "sqlite-wasm":
        engine = "sqlite"
    file = cfg.get("file") or cfg.get("sqliteFile")
    params = cfg.get("params") or ()
    rows = database.query(str(sql), params, engine=str(engine), file=file,
                          dsn=cfg.get("dsn") or cfg.get("connectionString"))
    key_template = cfg.get("key")
    out: List[Tuple[Dict[str, Any], Optional[str]]] = []
    for row in rows:
        key = None
        if isinstance(key_template, str) and key_template:
            try:
                key = key_template.format(**row)
            except Exception:
                key = None
        elif key_template is None and cfg.get("key_field"):
            value = row.get(str(cfg["key_field"]))
            key = str(value) if value is not None else None
        out.append((dict(row), key))
    return out


def _source_start(source: Dict[str, Any], moment: float,
                  last: Optional[float]) -> List[Tuple[Dict[str, Any], Optional[str]]]:
    from .nodefns import next_run
    node_type = str(source.get("nodeType") or source.get("node_type") or "manual").lower()
    payload = source.get("payload") if isinstance(source.get("payload"), dict) else {}
    if node_type == "schedule":
        if source.get("every") is not None:
            every = float(source["every"])
            if last is None or moment >= last + every:
                return [(dict(payload), None)]
            return []
        if source.get("cron") or source.get("daily"):
            spec: Dict[str, Any] = {"cron": source.get("cron")}
            if source.get("daily"):
                hour, _, minute = str(source["daily"]).partition(":")
                spec = {"cron": "%d %d * * *" % (int(minute or 0), int(hour or 0))}
            if last is None:
                return [(dict(payload), None)]
            import datetime as _dt
            after = _dt.datetime.fromtimestamp(last)
            now_dt = _dt.datetime.fromtimestamp(moment)
            if next_run(spec, after=after) <= now_dt:
                return [(dict(payload), None)]
            return []
        return [(dict(payload), None)] if last is None else []
    if node_type == "webhook":
        raise CircuitFlowError(
            "webhook sources are delivered by `circuitflow.serve` — call queue.put() "
            "from the route instead of polling")
    return []


def _run_source(source: Dict[str, Any], moment: float,
                last: Optional[float]) -> List[Tuple[Dict[str, Any], Optional[str]]]:
    kind = str(source.get("kind") or "").lower()
    if kind == "database":
        return _source_database(source, moment)
    if kind in ("start", "schedule", "webhook"):
        return _source_start(source, moment, last)
    if kind in ("callback", "callable") and callable(source.get("fn")):
        result = source["fn"](moment)
        if isinstance(result, list):
            return [(r, None) if isinstance(r, dict) else ({"value": r}, None)
                    for r in result]
        return []
    raise CircuitFlowError(
        "queue source kind %r has no ingest adapter in the library — use a feeder "
        "flow that calls queue.put()" % (kind,))


def _render_sink_text(template: Any, envelope: Dict[str, Any]) -> Any:
    """Replace `{{error}}` / `{{item}}` / `{{queue}}` / `{{id}}` / `{{attempts}}`
    placeholders in a sink descriptor string (or nested dict/list)."""
    if isinstance(template, dict):
        return {k: _render_sink_text(v, envelope) for k, v in template.items()}
    if isinstance(template, list):
        return [_render_sink_text(v, envelope) for v in template]
    if not isinstance(template, str):
        return template
    return (template
            .replace("{{error}}", str(envelope.get("error") or ""))
            .replace("{{item}}", json.dumps(envelope.get("item"), default=str))
            .replace("{{queue}}", str(envelope.get("queue") or ""))
            .replace("{{id}}", str(envelope.get("id") or ""))
            .replace("{{attempts}}", str(envelope.get("attempts") or "")))


def _run_sink(descriptor: Dict[str, Any], envelope: Dict[str, Any]) -> Any:
    cfg = _resolve_env(descriptor)
    kind = str(cfg.get("kind") or "").lower()
    text = cfg.get("text") or cfg.get("body")
    if not text:
        item_text = json.dumps(envelope.get("item"), default=str)
        text = ("Queue %s item %s failed after %s attempt(s): %s\n%s"
                % (envelope.get("queue"), envelope.get("id"), envelope.get("attempts"),
                   envelope.get("error") or "unknown error", item_text))
    else:
        text = _render_sink_text(text, envelope)
    if kind == "message":
        from . import notify
        channel = cfg.get("channel") or "slack"
        return notify.send(text, channel=channel,
                           webhook_url=cfg.get("webhookUrl") or cfg.get("webhook_url"),
                           chat_id=cfg.get("chatId") or cfg.get("chat_id"),
                           to=cfg.get("to"), subject=cfg.get("subject"))
    if kind == "database":
        from . import database
        sql = cfg.get("sql")
        if not sql:
            raise CircuitFlowError("database sink needs sql")
        engine = cfg.get("engine") or cfg.get("backend") or "sqlite"
        return database.execute(str(sql), cfg.get("params") or (),
                                engine=str(engine), file=cfg.get("file") or cfg.get("sqliteFile"),
                                dsn=cfg.get("dsn") or cfg.get("connectionString"))
    if kind in ("http", "plugin", "action"):
        from .nodefns import http
        url = cfg.get("url") or cfg.get("endpoint")
        if not url:
            raise CircuitFlowError("http sink needs url")
        body = cfg.get("body")
        return http.post(str(url), method=str(cfg.get("method") or "POST"),
                         body=_render_sink_text(body, envelope) if body is not None else {"text": text})
    if callable(cfg.get("fn")):
        return cfg["fn"](envelope)
    raise CircuitFlowError("queue sink kind %r is not supported" % (kind,))


# ── @worker decorator and worker runner ────────────────────────────────────

def worker(fn: Optional[Callable[..., Any]] = None, *, queue: str,
           lanes: int = 1, lease_seconds: Optional[float] = None) -> Any:
    """Mark a function as a queue worker; usable stacked over `@flow`:

        @worker(queue="invoices", lanes=4)
        @flow
        def handle_invoice(item: dict) -> dict:
            ...

    The decorator only attaches the binding (like `@schedule`); the body is
    the plain handler. `lanes` is the default worker count for the queue.
    """
    if not queue or not isinstance(queue, str):
        raise ValueError("worker() needs a non-empty queue= name")
    if int(lanes) < 1:
        raise ValueError("lanes must be at least 1")
    spec: Dict[str, Any] = {"queue": queue, "lanes": int(lanes)}
    if lease_seconds is not None:
        spec["lease_seconds"] = float(lease_seconds)

    def mark(function: Callable[..., Any]) -> Callable[..., Any]:
        setattr(function, "__circuitflow_worker__", dict(spec))
        return function

    return mark(fn) if fn is not None else mark


def _functions(target: Any) -> List[Tuple[str, Callable[..., Any]]]:
    if hasattr(target, "__dict__") and not callable(target) and not isinstance(target, type):
        items = [(name, getattr(target, name)) for name in vars(target)]
    elif isinstance(target, dict):
        items = list(target.items())
    elif callable(target):
        items = [(getattr(target, "__name__", "handler"), target)]
    else:
        items = [(getattr(fn, "__name__", str(i)), fn) for i, fn in enumerate(target)]
    return [(name, fn) for name, fn in items
            if not name.startswith("_") and callable(fn)]


def find_workers(target: Any) -> List[Dict[str, Any]]:
    """[{name, fn, spec}] for every @worker-marked function on a module/iterable."""
    found: List[Dict[str, Any]] = []
    for name, fn in _functions(target):
        spec = getattr(fn, "__circuitflow_worker__", None)
        if spec is not None:
            found.append({"name": name, "fn": fn, "spec": dict(spec)})
    return found


def _find_queue(target: Any, name: str) -> Queue:
    """Resolve a Queue instance in the module by name, or make a default one."""
    for _key, value in _functions(target):
        if isinstance(value, Queue) and value.name == name:
            return value
    if hasattr(target, "__dict__"):
        for name_, value in vars(target).items():
            if isinstance(value, Queue) and value.name == name:
                return value
    return Queue(name)


def _queue_bindings(target: Any) -> Dict[str, Queue]:
    out: Dict[str, Queue] = {}
    candidates: Iterable[Any]
    if hasattr(target, "__dict__"):
        candidates = [v for n, v in vars(target).items() if not n.startswith("_")]
    elif isinstance(target, dict):
        candidates = list(target.values())
    else:
        candidates = list(target) if isinstance(target, (list, tuple, set)) else [target]
    for value in candidates:
        if isinstance(value, Queue):
            out[value.name] = value
    return out


def _call_handler(handler: Callable[..., Any], payload: Any, module: Any = None,
                  entry_name: Optional[str] = None, run_store: Any = None,
                  on_event: Optional[Callable[[dict], None]] = None) -> Any:
    """Call the worker handler, through the trace runner when possible."""
    if module is not None and entry_name is not None and hasattr(module, entry_name):
        from .core.runner import run as traced_run
        return traced_run(module, entry_name, (payload,), on_event=on_event,
                          run_store=run_store)
    return handler(payload)


def process_one(queue: Queue, handler: Callable[..., Any], *,
                worker_id: Optional[str] = None, heartbeat: bool = True,
                module: Any = None, entry_name: Optional[str] = None,
                run_store: Any = None,
                on_event: Optional[Callable[[dict], None]] = None) -> Optional[Dict[str, Any]]:
    """Claim one item, run `handler(payload)`, and stamp done/failed.

    While the handler runs a daemon heartbeat renews the lease every third of
    its length, so long work is not mistaken for a dead worker. Returns the
    finished envelope (state done/failed/dead), or None when the queue has no
    claimable item. A handler exception is recorded on the item and the
    queue keeps going; KeyboardInterrupt fails the attempt and propagates.
    """
    backend = queue._get_backend()
    worker = worker_id or _worker_id()
    envelope = queue.claim(worker_id=worker)
    if envelope is None:
        _ = backend
        return None
    item_id = envelope["id"]
    stop = threading.Event()

    def beat() -> None:
        interval = max(0.05, queue.lease_seconds / 3.0)
        while not stop.wait(interval):
            try:
                queue.heartbeat(item_id, worker_id=worker)
            except Exception as exc:  # pragma: no cover - defensive
                _log.warning("queue %s heartbeat failed: %s", queue.name, exc)

    thread = None
    if heartbeat:
        thread = threading.Thread(target=beat, daemon=True,
                                  name="circuitflow-queue-heartbeat")
        thread.start()
    try:
        result = _call_handler(handler, envelope.get("item"), module=module,
                               entry_name=entry_name, run_store=run_store,
                               on_event=on_event)
    except KeyboardInterrupt:
        stop.set()
        if thread is not None:
            thread.join(timeout=1.0)
        queue.fail(item_id, "worker interrupted", worker_id=worker)
        raise
    except Exception as exc:
        stop.set()
        if thread is not None:
            thread.join(timeout=1.0)
        queue.fail(item_id, "%s: %s" % (type(exc).__name__, exc), worker_id=worker)
    else:
        stop.set()
        if thread is not None:
            thread.join(timeout=1.0)
        queue.complete(item_id, result, worker_id=worker)
    return queue.get(item_id)


def run_workers(target: Any, *, queues: Optional[Iterable[Queue]] = None,
                once: bool = False, interval: float = 1.0,
                stop_event: Optional[threading.Event] = None,
                run_store: Any = None,
                on_event: Optional[Callable[[dict], None]] = None,
                only: Optional[Iterable[str]] = None,
                lanes: Optional[int] = None) -> Dict[str, Any]:
    """Run every `@worker` function in `target` (a module or iterable).

    Each worker's `lanes` is its concurrency: in loop mode that many worker
    threads share the queue; `once=True` drains what is claimable now (and
    polls sources once) and returns a summary. A queue object in the module
    is reused; a worker naming a queue with no declaration gets a default
    Queue with the same name (env/CONFIG resolves its backend).

    `only=[...]` restricts the run to the named queues (CLI `--queue`);
    `lanes=N` overrides every worker's declared lane count (CLI `--lanes`).
    """
    workers = find_workers(target)
    if only:
        wanted = {str(name) for name in only}
        workers = [w for w in workers if w["spec"]["queue"] in wanted]
    if lanes is not None:
        override = int(lanes)
        if override < 1:
            raise ValueError("lanes must be at least 1")
        for spec in workers:
            spec["spec"]["lanes"] = override
    by_queue: Dict[str, Dict[str, Any]] = {}
    for spec in workers:
        qname = spec["spec"]["queue"]
        entry = by_queue.setdefault(qname, {"queue": None, "workers": [], "lanes": 0})
        entry["workers"].append(spec)
        entry["lanes"] += int(spec["spec"].get("lanes") or 1)
    declared = _queue_bindings(target)
    if queues is not None:
        for q in queues:
            declared[q.name] = q
    for qname, entry in by_queue.items():
        q = declared.get(qname) or _find_queue(target, qname)
        entry["queue"] = q
    summary = {"processed": 0, "done": 0, "failed": 0, "dead": 0, "queues": {}}
    module = target

    if once:
        for qname, entry in by_queue.items():
            q = entry["queue"]
            q.reap()
            polled = q.poll_sources()
            counts = {"done": 0, "failed": 0, "dead": 0, "sources": polled.get("queued", 0)}
            while True:
                progressed = False
                for spec in entry["workers"]:
                    done = process_one(q, spec["fn"], module=module,
                                       entry_name=spec["name"], run_store=run_store,
                                       on_event=on_event)
                    if done is None:
                        continue
                    progressed = True
                    summary["processed"] += 1
                    state = done.get("state") or "failed"
                    if state in counts:
                        counts[state] += 1
                    if state in summary:
                        summary[state] += 1
                if not progressed:
                    break
            summary["queues"][qname] = counts
        return summary

    stop = stop_event or threading.Event()
    threads: List[threading.Thread] = []

    def lane(entry: Dict[str, Any], worker_spec: Dict[str, Any], q: Queue, n: int) -> None:
        while not stop.is_set():
            try:
                q.reap()
                if n == 0:
                    q.poll_sources()
                done = process_one(q, worker_spec["fn"], module=module,
                                   entry_name=worker_spec["name"], run_store=run_store,
                                   on_event=on_event)
            except Exception as exc:  # pragma: no cover - defensive
                _log.warning("queue %s lane failed: %s", q.name, exc)
                stop.wait(max(0.05, float(interval)))
                continue
            if done is None:
                stop.wait(max(0.05, float(interval)))
    for qname, entry in by_queue.items():
        q = entry["queue"]
        for spec in entry["workers"]:
            for lane_no in range(int(spec["spec"].get("lanes") or 1)):
                t = threading.Thread(target=lane, args=(entry, spec, q, lane_no),
                                     daemon=True, name="circuitflow-worker-%s" % qname)
                threads.append(t)
                t.start()
    try:
        while any(t.is_alive() for t in threads) and not stop.is_set():
            stop.wait(0.1)
    except KeyboardInterrupt:
        stop.set()
    for t in threads:
        t.join(timeout=5.0)
    return summary


__all__ = [
    "Queue", "worker", "process_one", "run_workers", "find_workers",
    "MemoryQueueBackend", "SqliteQueueBackend", "PostgresQueueBackend",
    "STATES",
]
