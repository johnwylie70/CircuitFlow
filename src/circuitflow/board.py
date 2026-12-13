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
import os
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

    def move(self, ticket_id: str, *, state: Optional[str] = None,
             to_list: Optional[str] = None, order: Optional[float] = None) -> Dict[str, Any]: ...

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

    def move(self, ticket_id: str, *, state: Optional[str] = None,
             to_list: Optional[str] = None, order: Optional[float] = None) -> Dict[str, Any]:
        fields: Dict[str, Any] = {}
        if to_list is not None:
            fields["list"] = to_list
        if order is not None:
            fields["order"] = order
        return self.update(ticket_id, state=state,
                           trail={"event": "move", "to_state": state, "to_list": to_list}, **fields)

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
        self._conn.execute("PRAGMA journal_mode=WAL")  # readers don't block the single writer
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

    def move(self, ticket_id: str, *, state: Optional[str] = None,
             to_list: Optional[str] = None, order: Optional[float] = None) -> Dict[str, Any]:
        fields: Dict[str, Any] = {}
        if to_list is not None:
            fields["list"] = to_list
        if order is not None:
            fields["order"] = order
        return self.update(ticket_id, state=state,
                           trail={"event": "move", "to_state": state, "to_list": to_list}, **fields)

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


class PostgresBoard:
    """The shared board: tickets and reports in a Postgres database.

    For deployments where SQLite is the wrong shape — several plants or
    replicas reading the same queues, a VM group, a factory that must
    survive any one box. One implementation covers the whole Postgres
    family (RDS, Cloud SQL, Azure Database for PostgreSQL, Neon,
    Supabase's pooled/direct connection strings): it is all the same
    wire. The driver is the `postgres` extra (`pip install
    circuitflow[postgres]`, psycopg); the core library stays stdlib-only
    and imports it lazily. The connection string comes from `url=`, else
    `CIRCUITFLOW_BOARD_DATABASE_URL`, else the conventional
    `DATABASE_URL` — credentials live in the environment, never the file.

    Storage mirrors SqliteBoard (ticket JSON in one row per ticket, a
    `seq` for insertion order), with one upgrade: `claim` is a single
    conditional UPDATE, so two plants racing for the same ticket cannot
    both win it.
    """

    def __init__(self, url: Optional[str] = None, *,
                 tickets: Iterable[Dict[str, Any]] = ()) -> None:
        url = url or os.environ.get("CIRCUITFLOW_BOARD_DATABASE_URL") \
            or os.environ.get("DATABASE_URL")
        if not url:
            raise ValueError(
                "PostgresBoard needs a connection string: pass url= or set "
                "CIRCUITFLOW_BOARD_DATABASE_URL / DATABASE_URL in the environment")
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgresBoard needs the postgres extra: pip install circuitflow[postgres]"
            ) from exc
        self.url = url
        self._lock = threading.Lock()
        self._conn = psycopg.connect(url, autocommit=True)
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS circuitflow_tickets "
                "(id TEXT PRIMARY KEY, data TEXT NOT NULL, seq BIGSERIAL UNIQUE)")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS circuitflow_reports "
                "(id BIGSERIAL PRIMARY KEY, data TEXT NOT NULL)")
        for ticket in tickets:
            self.add(ticket)

    def _load(self, ticket_id: str) -> Optional[Dict[str, Any]]:
        with self._conn.cursor() as cur:
            cur.execute("SELECT data FROM circuitflow_tickets WHERE id = %s", (str(ticket_id),))
            row = cur.fetchone()
        return json.loads(row[0]) if row else None

    def _save(self, ticket: Dict[str, Any]) -> Dict[str, Any]:
        # Caller holds the lock (add/update do), like SqliteBoard._save.
        with self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO circuitflow_tickets (id, data) VALUES (%s, %s) "
                "ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data",
                (ticket["id"], json.dumps(ticket)))
        return dict(ticket)

    def add(self, ticket: Dict[str, Any]) -> Dict[str, Any]:
        normalised = _normalise(ticket)
        with self._lock:
            return self._save(normalised)

    def ready(self, queue: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        return [t for t in self.list() if _is_ready(t, queue)]

    def claim(self, ticket_id: str, lane: Any = None) -> Dict[str, Any]:
        # Atomic: one UPDATE guarded on the ticket still being queued, so
        # two plants cannot both claim it. A ticket already past queued
        # falls back to the plain update (the historical claim surface).
        claimed: Optional[Dict[str, Any]] = None
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "UPDATE circuitflow_tickets "
                "SET data = jsonb_set(jsonb_set(data::jsonb, '{state}', '\"in-flight\"'), "
                "'{lane}', %s::jsonb) "
                "WHERE id = %s AND data::jsonb->>'state' = 'queued' RETURNING data",
                (json.dumps(lane), str(ticket_id)))
            row = cur.fetchone()
            if row:
                claimed = json.loads(row[0])
        if claimed is not None:
            return claimed
        if self.get(ticket_id) is None:
            raise KeyError("no such ticket on the board: %r" % (ticket_id,))
        return self.update(ticket_id, state="in-flight", lane=lane)

    def update(self, ticket_id: str, *, state: Optional[str] = None,
               trail: Optional[Dict[str, Any]] = None, **fields: Any) -> Dict[str, Any]:
        with self._lock:
            ticket = self._load(str(ticket_id))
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
            return self._load(str(ticket_id))

    def delete(self, ticket_id: str) -> None:
        with self._lock, self._conn.cursor() as cur:
            cur.execute("DELETE FROM circuitflow_tickets WHERE id = %s", (str(ticket_id),))

    def move(self, ticket_id: str, *, state: Optional[str] = None,
             to_list: Optional[str] = None, order: Optional[float] = None) -> Dict[str, Any]:
        fields: Dict[str, Any] = {}
        if to_list is not None:
            fields["list"] = to_list
        if order is not None:
            fields["order"] = order
        return self.update(ticket_id, state=state,
                           trail={"event": "move", "to_state": state, "to_list": to_list}, **fields)

    def list(self, state: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute("SELECT data FROM circuitflow_tickets ORDER BY seq")
            tickets = [json.loads(row[0]) for row in cur.fetchall()]
        tickets = [t for t in tickets if state is None or t.get("state") == state]
        tickets.sort(key=_order_rank)  # stable over seq: unstamped keep insertion order
        return tickets

    def report(self, record: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute("INSERT INTO circuitflow_reports (data) VALUES (%s)", (json.dumps(record),))
        return dict(record)

    def reports(self) -> List[Dict[str, Any]]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute("SELECT data FROM circuitflow_reports ORDER BY id")
            return [json.loads(row[0]) for row in cur.fetchall()]

    def close(self) -> None:
        with self._lock:
            self._conn.close()


# ---------------------------------------------------------------------------
# The board CRUD + move API: plain functions over any board object.
#
# The same operations the served board's UI performs, callable from code
# (and from stations/agents) against whatever board the plant feeds from.
# They delegate to the board's own methods when it has them; `move_ticket`
# falls back to `update` for boards without a `move`.
# ---------------------------------------------------------------------------

def create_ticket(board: Any, ticket: Dict[str, Any]) -> Dict[str, Any]:
    """Create (add) a ticket on the board. Returns the stored ticket."""
    return board.add(dict(ticket))


def get_ticket(board: Any, ticket_id: str) -> Optional[Dict[str, Any]]:
    """Read one ticket by id, or None."""
    return board.get(str(ticket_id))


def list_tickets(board: Any, state: Optional[str] = None) -> List[Dict[str, Any]]:
    """List tickets (optionally one state), in the board's lane order."""
    return board.list(state)


def update_ticket(board: Any, ticket_id: str, **fields: Any) -> Dict[str, Any]:
    """Update fields on a ticket (`state=`, `list=`, `order=`, `trail=`...)."""
    return board.update(str(ticket_id), **fields)


def delete_ticket(board: Any, ticket_id: str) -> None:
    """Delete a ticket from the board. Boards without `delete` say so by name."""
    delete = getattr(board, "delete", None)
    if not callable(delete):
        raise ValueError("this board does not support delete: %r" % type(board).__name__)
    delete(str(ticket_id))


def move_ticket(board: Any, ticket_id: str, *, state: Optional[str] = None,
                to_list: Optional[str] = None, order: Optional[float] = None,
                before_id: Optional[str] = None) -> Dict[str, Any]:
    """Move a ticket to a state and/or list, optionally before another ticket.

    `before_id` inserts the ticket into that ticket's lane at that point:
    the lane (same state+list) is restamped with sequential `order`
    values, so the move is the order the factory claims from. With no
    `state`/`to_list`, the ticket adopts the target ticket's lane.
    """
    ticket = board.get(str(ticket_id))
    if ticket is None:
        raise KeyError("no such ticket: %r" % (ticket_id,))
    if before_id is not None and str(before_id) == str(ticket_id):
        return ticket

    def _move(**kwargs: Any) -> Dict[str, Any]:
        move = getattr(board, "move", None)
        if callable(move):
            return move(str(ticket_id), **kwargs)
        fields: Dict[str, Any] = {}
        if kwargs.get("to_list") is not None:
            fields["list"] = kwargs["to_list"]
        if kwargs.get("order") is not None:
            fields["order"] = kwargs["order"]
        return board.update(str(ticket_id), state=kwargs.get("state"),
                            trail={"event": "move", "to_state": kwargs.get("state"),
                                   "to_list": kwargs.get("to_list")}, **fields)

    if before_id is None:
        return _move(state=state, to_list=to_list, order=order)
    target = board.get(str(before_id))
    if target is None:
        raise KeyError("no such ticket: %r" % (before_id,))
    lane_state = state if state is not None else (
        target.get("state") if to_list is None else ticket.get("state"))
    lane_list = to_list if to_list is not None else (
        target.get("list") if state is None else ticket.get("list"))
    moved = _move(state=lane_state, to_list=lane_list, order=order)
    lane = [t for t in board.list()
            if t.get("state") == lane_state and (t.get("list") or None) == (lane_list or None)
            and not t.get("declined")]
    ids = [t["id"] for t in lane if t["id"] != str(ticket_id)]
    if str(before_id) in ids:
        ids.insert(ids.index(str(before_id)), str(ticket_id))
    else:
        ids.append(str(ticket_id))
    for index, tid in enumerate(ids):
        current = board.get(tid)
        if current is not None and current.get("order") != index:
            board.update(tid, order=index)
    return board.get(str(ticket_id)) or moved
