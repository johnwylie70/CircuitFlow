"""Cross-session memory: a keyed notepad that outlives one agent call.

One @agent call is one session; nothing carries over. Memory is the
smallest durable layer: a key (a customer, a device, a run) with notes
under it. `remember()` files a note; `recall()` brings back the closest
ones, keyword-scored like the knowledge stores — the same honesty: it
is a keyword match, not a semantic index.

The backend is a role: `remember(key, text, now)` and
`recall(key, query, top_k)`. SqliteMemory is the zero-dependency
default, InMemoryMemory the test one, PostgresMemory the shared one —
anything with those two methods plugs in through `persist=`, so an
external memory service joins as a few lines of adapter, never a
dependency of the core.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from .knowledge import Chunk


def _scored(rows: list, query: str, top_k: int) -> list:
    """Rows closest to the query first (keyword hits, then recency);
    no query means newest first."""
    terms = [word for word in re.findall(r"[a-z0-9]+", (query or "").lower())
             if len(word) > 2]
    if not terms:
        return sorted(rows, key=lambda row: -float(row["created_at"]))[:max(1, top_k)]
    scored = []
    for row in rows:
        text = row["text"].lower()
        hits = sum(text.count(term) for term in terms)
        if hits:
            scored.append((-float(hits), -float(row["created_at"]), row))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [row for _neg_hits, _neg_when, row in scored[:max(1, top_k)]]


def _chunks(rows: list) -> List[Chunk]:
    return [Chunk(text=row["text"], source=row["key"], score=0.0) for row in rows]


class InMemoryMemory:
    """Notes in a dict — the zero-setup backend for tests and short runs.
    Nothing survives the process."""

    def __init__(self) -> None:
        self._rows: Dict[str, List[Dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._next_id = 0

    def remember(self, key: str, text: str, now: float) -> Dict[str, Any]:
        with self._lock:
            self._next_id += 1
            row = {"key": key, "text": str(text), "id": self._next_id,
                   "created_at": float(now)}
            self._rows.setdefault(key, []).append(row)
            return dict(row)

    def recall(self, key: str, query: str = "", top_k: int = 5) -> List[Chunk]:
        with self._lock:
            rows = list(self._rows.get(key) or [])
        return _chunks(_scored(rows, query, top_k))


class SqliteMemory:
    """remember/recall in one sqlite file — the zero-dependency default
    that survives restarts (`.circuitflow/memory.db`, or CIRCUITFLOW_MEMORY_DB)."""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or os.environ.get("CIRCUITFLOW_MEMORY_DB") \
            or os.path.join(".circuitflow", "memory.db")
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS memory_items"
                " (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL,"
                " text TEXT NOT NULL, created_at REAL NOT NULL)")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS memory_items_key"
                " ON memory_items (key, created_at)")
            self._conn.commit()

    def remember(self, key: str, text: str, now: float) -> Dict[str, Any]:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO memory_items (key, text, created_at) VALUES (?, ?, ?)",
                (key, str(text), float(now)))
            self._conn.commit()
            return {"key": key, "text": str(text),
                    "id": cur.lastrowid, "created_at": float(now)}

    def recall(self, key: str, query: str = "", top_k: int = 5) -> List[Chunk]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT text, created_at FROM memory_items WHERE key = ?"
                " ORDER BY created_at DESC", (key,))
            rows = [{"key": key, "text": row[0], "created_at": row[1]}
                    for row in cur.fetchall()]
        return _chunks(_scored(rows, query, top_k))

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class PostgresMemory:
    """remember/recall in a shared Postgres table — several processes
    (intake + worker) over one memory. Same contract as SqliteMemory;
    needs `psycopg` (`[postgres]`), and `dsn=` falls back to
    CIRCUITFLOW_MEMORY_DSN, then DATABASE_URL."""

    def __init__(self, dsn: Optional[str] = None) -> None:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgresMemory needs psycopg — pip install psycopg[binary]") from exc
        url = (dsn or os.environ.get("CIRCUITFLOW_MEMORY_DSN")
               or os.environ.get("DATABASE_URL"))
        if not url:
            raise RuntimeError(
                "PostgresMemory needs a dsn= (or CIRCUITFLOW_MEMORY_DSN / DATABASE_URL)")
        self._conn = psycopg.connect(url)
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS memory_items"
                " (id BIGSERIAL PRIMARY KEY, key TEXT NOT NULL,"
                " text TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL)")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS memory_items_key"
                " ON memory_items (key, created_at DESC)")

    def remember(self, key: str, text: str, now: float) -> Dict[str, Any]:
        with self._lock, self._conn:
            row = self._conn.execute(
                "INSERT INTO memory_items (key, text, created_at)"
                " VALUES (%s, %s, %s) RETURNING id", (key, str(text), float(now))).fetchone()
            return {"key": key, "text": str(text), "id": row[0], "created_at": float(now)}

    def recall(self, key: str, query: str = "", top_k: int = 5) -> List[Chunk]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT text, created_at FROM memory_items WHERE key = %s"
                " ORDER BY created_at DESC", (key,))
            rows = [{"key": key, "text": row[0], "created_at": float(row[1])}
                    for row in cur.fetchall()]
        return _chunks(_scored(rows, query, top_k))

    def close(self) -> None:
        self._conn.close()


class Memory:
    """One key's notes: remember() files, recall() retrieves. Built by
    `memory(key, ...)`."""

    def __init__(self, key: str, backend: Any, top_k: int = 5) -> None:
        self.key = key
        self._backend = backend
        self.top_k = max(1, int(top_k))

    def remember(self, text: str) -> Dict[str, Any]:
        """File a note under this key. Returns the stored row."""
        text = str(text or "").strip()
        if not text:
            raise ValueError("memory.remember needs non-empty text")
        return self._backend.remember(self.key, text, time.time())

    def recall(self, query: str = "", *, top_k: Optional[int] = None) -> List[Chunk]:
        """The closest notes to `query` (newest first when query is empty)."""
        return self._backend.recall(self.key, query, top_k or self.top_k)

    def tool(self, name: str = "recall", description: Optional[str] = None):
        """The recall tool for `@agent(tools=[...])` — the model asks,
        the notes answer."""
        from .tools import Tool

        def recall(query: str, top_k: Optional[int] = None) -> str:
            """Recall the notes this memory holds about the query."""
            chunks = self.recall(query, top_k=top_k)
            if not chunks:
                return "no remembered notes"
            return "\n".join("- " + chunk.text for chunk in chunks)

        recall.__name__ = name
        recall.__doc__ = description or (
            "Recall %r's remembered notes for the query." % self.key)
        return Tool(
            fn=recall,
            name=name,
            description=recall.__doc__,
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "what to recall"},
                    "top_k": {"type": "integer",
                              "description": "how many notes (default %d)" % self.top_k},
                },
                "required": ["query"],
            },
        )


def memory(key: str, *, persist: Any = None, top_k: int = 5) -> Memory:
    """One key's cross-session memory.

    `persist=` is any object with `remember(key, text, now)` and
    `recall(key, query, top_k)` — SqliteMemory (the default, one sqlite
    file), InMemoryMemory, PostgresMemory, or your own backend.
    """
    if not key or not isinstance(key, str):
        raise ValueError("memory() needs a non-empty key")
    backend = persist if persist is not None else SqliteMemory()
    if not (hasattr(backend, "remember") and hasattr(backend, "recall")):
        raise ValueError(
            "memory persist needs remember(key, text, now) and recall(key, query, top_k)")
    return Memory(key, backend, top_k)


__all__ = ["memory", "Memory", "InMemoryMemory", "SqliteMemory", "PostgresMemory"]