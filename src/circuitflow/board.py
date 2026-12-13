"""The factory board: where tickets live, claim by claim.

A board is the plant's intake and memory. Tickets wait in a queue; the plant
claims them, works them in flight, parks them at the human gate (``review``),
and finishes them ``done`` or ``triage``. Stations append to a ticket's trail
as they work; the plant writes a report row per pass.

The library ships two boards: ``MemoryBoard`` (ephemeral; tests and custom
embeddings) and ``SqliteBoard`` (the local board — a file in the project, so a
parked pass survives a restart). Any object with this surface is a board — a
Jira/GitHub/custom adapter implements the same methods and the plant feeds
from it without knowing the difference. Tickets are plain dicts throughout:
``id``, ``title``, ``kind`` ("ticket"/"spec"), ``status``, ``labels``,
``depends_on``, ``state``, ``lane``, ``worktree``, ``trail``, ``order``
(the ticket's position within its lane — the served board stamps it on a
drag; unstamped tickets keep insertion order), plus whatever the source
system carries.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Protocol


STATES = ("queued", "in-flight", "review", "done", "triage")


def _is_ready(ticket: Dict[str, Any], queue: Optional[Dict[str, Any]]) -> bool:
    """Claimable: queued for the factory — not shelf stock (Specs/Backlog)."""
    if ticket.get("declined"):
        return False  # declined from the board menu: filed away, never claimed
    if ticket.get("state") != "queued" or ticket.get("kind") == "spec":
        return False
    if str(ticket.get("list") or "").lower() in ("backlog", "specs"):
        return False
    return _matches(ticket, queue)


def _matches(ticket: Dict[str, Any], queue: Optional[Dict[str, Any]]) -> bool:
    """Does this ticket match what "ready" means? (`status` + `label`.)"""
    if not queue:
        return True
    status = queue.get("status")
    if status is not None and ticket.get("status") != status:
        return False
    label = queue.get("label")
    if label is not None and label not in (ticket.get("labels") or []):
        return False
    return True


def _order_rank(ticket: Dict[str, Any]) -> float:
    """A ticket's lane position: its `order` stamp, else last (stable)."""
    order = ticket.get("order")
    if isinstance(order, bool) or not isinstance(order, (int, float)):
        return float("inf")
    return float(order)


def _normalise(ticket: Dict[str, Any]) -> Dict[str, Any]:
    ticket = dict(ticket)
    if not ticket.get("id"):
        raise ValueError("a board ticket needs an id: %r" % (ticket,))
    ticket["id"] = str(ticket["id"])
    ticket.setdefault("title", ticket["id"])
    ticket.setdefault("kind", "ticket")
    ticket.setdefault("labels", [])
    ticket.setdefault("depends_on", [])
    ticket.setdefault("state", "queued")
    ticket.setdefault("trail", [])
    return ticket


class Board(Protocol):
    """The surface a plant needs. Structural: implement it, feed the plant."""

    def add(self, ticket: Dict[str, Any]) -> Dict[str, Any]: ...

    def ready(self, queue: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]: ...

    def claim(self, ticket_id: str, lane: Any = None) -> Dict[str, Any]: ...

    def update(self, ticket_id: str, *, state: Optional[str] = None,
               trail: Optional[Dict[str, Any]] = None, **fields: Any) -> Dict[str, Any]: ...

    def get(self, ticket_id: str) -> Optional[Dict[str, Any]]: ...

    def delete(self, ticket_id: str) -> None: ...

    def list(self, state: Optional[str] = None) -> List[Dict[str, Any]]: ...

    def report(self, record: Dict[str, Any]) -> Dict[str, Any]: ...

    def reports(self) -> List[Dict[str, Any]]: ...


def check_board(board: Any) -> Any:
    """Fail early, by name, when a custom board misses part of the surface."""
    missing = [name for name in ("add", "ready", "claim", "update", "get", "list", "report", "reports")
               if not callable(getattr(board, name, None))]
    if missing:
        raise TypeError(
            "board %r is missing %s — a board implements add/ready/claim/update/get/list/report/reports"
            % (board, ", ".join(missing))
        )
    return board


class MemoryBoard:
    """An ephemeral, thread-safe board. Tests and embedded plants."""

    def __init__(self, tickets: Iterable[Dict[str, Any]] = ()) -> None:
        self._lock = threading.Lock()
        self._tickets: Dict[str, Dict[str, Any]] = {}
        self._reports: List[Dict[str, Any]] = []
        for ticket in tickets:
            self.add(ticket)

    def add(self, ticket: Dict[str, Any]) -> Dict[str, Any]:
        ticket = _normalise(ticket)
        with self._lock:
            self._tickets[ticket["id"]] = ticket
            return dict(ticket)

    def ready(self, queue: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        with self._lock:
            ready = [dict(t) for t in self._tickets.values() if _is_ready(t, queue)]
            ready.sort(key=_order_rank)  # the lane's dragged order is the claim order
            return ready

    def claim(self, ticket_id: str, lane: Any = None) -> Dict[str, Any]:
        return self.update(ticket_id, state="in-flight", lane=lane)

    def update(self, ticket_id: str, *, state: Optional[str] = None,
               trail: Optional[Dict[str, Any]] = None, **fields: Any) -> Dict[str, Any]:
        with self._lock:
            ticket = self._tickets.get(str(ticket_id))
            if ticket is None:
                raise KeyError("no such ticket on the board: %r" % (ticket_id,))
            ticket.update(fields)
            if state is not None:
                ticket["state"] = state
            if trail is not None:
                ticket.setdefault("trail", []).append(dict(trail))
            return dict(ticket)

    def get(self, ticket_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            ticket = self._tickets.get(str(ticket_id))
            return dict(ticket) if ticket else None

    def delete(self, ticket_id: str) -> None:
        with self._lock:
            self._tickets.pop(str(ticket_id), None)

    def list(self, state: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            tickets = [dict(t) for t in self._tickets.values()
                       if state is None or t["state"] == state]
            tickets.sort(key=_order_rank)  # stable: unstamped keep insertion order
            return tickets

    def report(self, record: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._reports.append(dict(record))
            return dict(record)

    def reports(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._reports)


class SqliteBoard:
    """The local board: tickets and reports in a sqlite file in the project.

    A parked gate pass is just tickets in ``review`` state in this file, so
    killing and restarting the plant resumes exactly where it stopped.
    """

    def __init__(self, path: Any, tickets: Iterable[Dict[str, Any]] = ()) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute("CREATE TABLE IF NOT EXISTS tickets (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        self._conn.execute("CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL)")
        self._conn.commit()
        for ticket in tickets:
            self.add(ticket)

    def _save(self, ticket: Dict[str, Any]) -> Dict[str, Any]:
        self._conn.execute(
            "INSERT OR REPLACE INTO tickets (id, data) VALUES (?, ?)",
            (ticket["id"], json.dumps(ticket)),
        )
        self._conn.commit()
        return dict(ticket)

    def _load(self, ticket_id: str) -> Optional[Dict[str, Any]]:
        row = self._conn.execute("SELECT data FROM tickets WHERE id = ?", (str(ticket_id),)).fetchone()
        return json.loads(row[0]) if row else None

    def add(self, ticket: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            return self._save(_normalise(ticket))

    def ready(self, queue: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        return [t for t in self.list() if _is_ready(t, queue)]

    def claim(self, ticket_id: str, lane: Any = None) -> Dict[str, Any]:
        return self.update(ticket_id, state="in-flight", lane=lane)

    def update(self, ticket_id: str, *, state: Optional[str] = None,
               trail: Optional[Dict[str, Any]] = None, **fields: Any) -> Dict[str, Any]:
        with self._lock:
            ticket = self._load(ticket_id)
            if ticket is None:
                raise KeyError("no such ticket on the board: %r" % (ticket_id,))
            ticket.update(fields)
            if state is not None:
                ticket["state"] = state
            if trail is not None:
                ticket.setdefault("trail", []).append(dict(trail))
            return self._save(ticket)

    def get(self, ticket_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._load(ticket_id)

    def delete(self, ticket_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM tickets WHERE id = ?", (str(ticket_id),))
            self._conn.commit()

    def list(self, state: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT data FROM tickets ORDER BY rowid").fetchall()
        tickets = [json.loads(row[0]) for row in rows]
        tickets = [t for t in tickets if state is None or t.get("state") == state]
        tickets.sort(key=_order_rank)  # stable over rowid: unstamped keep insertion order
        return tickets

    def report(self, record: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._conn.execute("INSERT INTO reports (data) VALUES (?)", (json.dumps(record),))
            self._conn.commit()
            return dict(record)

    def reports(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT data FROM reports ORDER BY id").fetchall()
        return [json.loads(row[0]) for row in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
