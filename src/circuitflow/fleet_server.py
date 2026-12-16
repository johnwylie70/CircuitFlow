"""The Fleet Manager server — one watched estate of factories.

`FleetManager` is the declaration (`from circuitflow import FleetManager`);
`FleetServer` is the served interface, in the same stdlib, single-process
spirit as the factory board: an Overview (flow + factory x lane heatmap),
an Attention list, aggregated board data, Servers & keys, the Fleet-owned
backlog, messages, and the machine API factories use (enroll, heartbeat,
event ingest, pending actions).

State is one sqlite file (registry, keys, deduped events, pending
actions, messages, central backlog). Run one replica until the store is
Postgres-backed; factories keep working locally whenever this server is
down and reconcile on reconnect.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import sqlite3
import threading
import time
import uuid
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from . import __version__ as _VERSION
from .debuglog import get_logger
from .fleet import (DEFAULT_SCOPES, PROTOCOL, FleetError, RemoteFactory,
                    key_digest, new_factory_key, slugify)

_log = get_logger("fleet")

_LANES = ("specs", "backlog", "triage", "queued", "in-flight", "review", "done", "shipped")


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _encryption_key() -> Optional[bytes]:
    raw = os.environ.get("CIRCUITFLOW_FLEET_ENCRYPTION_KEY")
    return hashlib.sha256(raw.encode("utf-8")).digest() if raw else None


def encrypt_factory_secret(token: str) -> str:
    """At-rest encryption for factory keys the Fleet Manager must present
    back to factories. With CIRCUITFLOW_FLEET_ENCRYPTION_KEY set the
    stored value is `enc:v1:<nonce>:<tag>:<ciphertext>` (HMAC-stream XOR,
    stdlib only); without it the value is stored as-is (loopback/local
    development only — docs call this out)."""
    if not token or str(token).startswith("enc:v1:"):
        return str(token or "")
    key = _encryption_key()
    if key is None:
        return str(token)
    nonce = secrets.token_bytes(16)
    plain = str(token).encode("utf-8")
    stream = b"".join(hmac.new(key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
                      for i in range((len(plain) + 31) // 32))
    cipher = bytes(a ^ b for a, b in zip(plain, stream))
    tag = hmac.new(key, b"tag" + nonce + cipher, hashlib.sha256).digest()
    enc = lambda b: base64.urlsafe_b64encode(b).decode("ascii")
    return "enc:v1:%s:%s:%s" % (enc(nonce), enc(tag), enc(cipher))


def decrypt_factory_secret(stored: Any) -> Optional[str]:
    if not stored:
        return None
    text = str(stored)
    if not text.startswith("enc:v1:"):
        return text
    key = _encryption_key()
    if key is None:
        raise FleetError("factory key is encrypted but CIRCUITFLOW_FLEET_ENCRYPTION_KEY is not set")
    try:
        _v, _kind, nonce_b64, tag_b64, cipher_b64 = text.split(":", 4)
        nonce = base64.urlsafe_b64decode(nonce_b64)
        tag = base64.urlsafe_b64decode(tag_b64)
        cipher = base64.urlsafe_b64decode(cipher_b64)
    except Exception as exc:
        raise FleetError("stored factory key is malformed") from exc
    expected = hmac.new(key, b"tag" + nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise FleetError("stored factory key failed its integrity check")
    stream = b"".join(hmac.new(key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
                      for i in range((len(cipher) + 31) // 32))
    return bytes(a ^ b for a, b in zip(cipher, stream)).decode("utf-8")


class FleetStore:
    """Sqlite by default; a `postgres://` DSN (path/env) selects the
    Postgres-backed store for multi-replica Fleet Managers
    (`pip install circuitflow[postgres]`). Same SQL surface both ways."""

    _SCHEMA = """
                CREATE TABLE IF NOT EXISTS factories (
                  factory_ref TEXT PRIMARY KEY, factory_id TEXT, name TEXT, system TEXT,
                  execution TEXT, base_url TEXT, key_id TEXT, token_env TEXT, token_secret TEXT,
                  scopes TEXT, enabled INTEGER DEFAULT 1, created_at REAL, last_seen_at REAL,
                  last_seq INTEGER DEFAULT 0, snapshot TEXT
                );
                CREATE TABLE IF NOT EXISTS keys (
                  key_id TEXT PRIMARY KEY, token_hash TEXT, token_secret TEXT, factory_id TEXT,
                  label TEXT, scopes TEXT, enabled INTEGER DEFAULT 1, bound_ref TEXT,
                  created_at REAL, last_used_at REAL
                );
                CREATE TABLE IF NOT EXISTS events (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, factory_ref TEXT, event_id TEXT,
                  seq INTEGER, kind TEXT, ticket_id TEXT, payload TEXT, at REAL,
                  UNIQUE(factory_ref, event_id)
                );
                CREATE TABLE IF NOT EXISTS actions (
                  action_id TEXT PRIMARY KEY, factory_ref TEXT, kind TEXT, ticket_id TEXT,
                  payload TEXT, actor TEXT, status TEXT, result TEXT, created_at REAL
                );
                CREATE TABLE IF NOT EXISTS messages (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, factory_ref TEXT, ticket_id TEXT,
                  author TEXT, text TEXT, at REAL
                );
                CREATE TABLE IF NOT EXISTS backlog (
                  id TEXT PRIMARY KEY, factory_ref TEXT, title TEXT, notes TEXT, kind TEXT,
                  labels TEXT, status TEXT, external_id TEXT, ticket_id TEXT,
                  created_by TEXT, created_at REAL, updated_at REAL
                );
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS board_tickets (
                  id TEXT PRIMARY KEY, title TEXT, kind TEXT, state TEXT, list TEXT,
                  labels TEXT, notes TEXT, depends_on TEXT, fleet TEXT, trail TEXT,
                  created_at REAL, updated_at REAL
                );
                CREATE TABLE IF NOT EXISTS epics (
                  id TEXT PRIMARY KEY, title TEXT, train TEXT, description TEXT,
                  acceptance TEXT, status TEXT, owner TEXT, created_by TEXT,
                  created_at REAL, updated_at REAL
                );
                CREATE TABLE IF NOT EXISTS epic_slices (
                  epic_id TEXT, factory_ref TEXT, version TEXT, lane TEXT, stage TEXT,
                  updated_at REAL, PRIMARY KEY(epic_id, factory_ref)
                );
                CREATE TABLE IF NOT EXISTS lane_shapes (
                  id TEXT PRIMARY KEY, name TEXT, lanes TEXT, created_at REAL
                );
                """

    def __init__(self, path: Any = ".circuitflow/fleet.db") -> None:
        raw = str(path)
        self._pg = raw.startswith(("postgres://", "postgresql://"))
        self._lock = threading.Lock()
        if self._pg:
            import psycopg
            from psycopg.rows import dict_row
            self._conn = psycopg.connect(raw, autocommit=True)
            self._conn.row_factory = dict_row
            schema = self._SCHEMA.replace("AUTOINCREMENT", "GENERATED BY DEFAULT AS IDENTITY")
            with self._lock:
                for stmt in schema.split(";\n"):
                    stmt = stmt.strip()
                    if stmt:
                        self._conn.execute(stmt)
            self.path = raw  # DSN, for display only
            return
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(self._SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self._pg else sql

    def _rows(self, sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(self._sql(sql), args).fetchall()]

    def _one(self, sql: str, args: tuple = ()) -> Optional[Dict[str, Any]]:
        rows = self._rows(sql, args)
        return rows[0] if rows else None

    def _exec(self, sql: str, args: tuple = ()) -> None:
        with self._lock:
            self._conn.execute(self._sql(sql), args)
            self._conn.commit()

    def get_meta(self, key: str) -> Optional[str]:
        row = self._one("SELECT value FROM meta WHERE key=?", (key,))
        return row["value"] if row else None

    # -- the Fleet Manager's own (master) board -------------------------------
    def create_board_ticket(self, title: str, kind: str = "ticket", lst: str = "backlog",
                            notes: str = "", labels=None, fleet=None) -> Dict[str, Any]:
        tid = "FM-%s" % uuid.uuid4().hex[:8]
        state = "queued" if lst in ("specs", "backlog", "queued") else lst
        self._exec(
            "INSERT INTO board_tickets(id,title,kind,state,list,labels,notes,depends_on,fleet,trail,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (tid, title, kind, state, lst, json.dumps(labels or []), notes, "[]",
             json.dumps(fleet or {}), json.dumps([{"event": "filed", "at": time.time()}]), time.time(), time.time()))
        return self.get_board_ticket(tid) or {"id": tid}

    def get_board_ticket(self, tid: str) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM board_tickets WHERE id=?", (tid,))
        if row:
            row["labels"] = json.loads(row.get("labels") or "[]")
            row["fleet"] = json.loads(row.get("fleet") or "{}")
            row["trail"] = json.loads(row.get("trail") or "[]")
            row["depends_on"] = json.loads(row.get("depends_on") or "[]")
        return row

    def list_board_tickets(self) -> List[Dict[str, Any]]:
        rows = self._rows("SELECT * FROM board_tickets ORDER BY created_at")
        for r in rows:
            r["labels"] = json.loads(r.get("labels") or "[]")
            r["fleet"] = json.loads(r.get("fleet") or "{}")
            r["trail"] = json.loads(r.get("trail") or "[]")
            r["depends_on"] = json.loads(r.get("depends_on") or "[]")
        return rows

    def move_board_ticket(self, tid: str, to_list: str, to_state: str, note: str = "") -> Optional[Dict[str, Any]]:
        row = self.get_board_ticket(tid)
        if row is None:
            return None
        trail = list(row.get("trail") or []) + [{"event": "move", "to_list": to_list, "to_state": to_state,
                                                 "text": note, "at": time.time()}]
        self._exec("UPDATE board_tickets SET list=?, state=?, trail=?, updated_at=? WHERE id=?",
                   (to_list, to_state, json.dumps(trail), time.time(), tid))
        return self.get_board_ticket(tid)

    def update_board_ticket(self, tid: str, title: Optional[str] = None,
                            notes: Optional[str] = None) -> Optional[Dict[str, Any]]:
        row = self.get_board_ticket(tid)
        if row is None:
            return None
        self._exec("UPDATE board_tickets SET title=?, notes=?, updated_at=? WHERE id=?",
                   (title if title is not None else row["title"],
                    notes if notes is not None else (row.get("notes") or ""), time.time(), tid))
        return self.get_board_ticket(tid)

    # -- epics / releases / lane shapes ------------------------------------------
    def create_epic(self, title: str, train: str = "", description: str = "",
                    acceptance: str = "", owner: str = "", created_by: str = "fleet-manager") -> Dict[str, Any]:
        eid = "EP-%s" % uuid.uuid4().hex[:8]
        self._exec("INSERT INTO epics(id,title,train,description,acceptance,status,owner,created_by,created_at,updated_at) "
                   "VALUES(?,?,?,?,?, 'open', ?,?,?,?)",
                   (eid, title, train, description, acceptance, owner, created_by, time.time(), time.time()))
        return self.get_epic(eid) or {"id": eid}

    def get_epic(self, eid: str) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM epics WHERE id=?", (eid,))
        if row:
            row["slices"] = self._rows("SELECT * FROM epic_slices WHERE epic_id=? ORDER BY factory_ref", (eid,))
        return row

    def list_epics(self) -> List[Dict[str, Any]]:
        rows = self._rows("SELECT * FROM epics ORDER BY created_at DESC")
        for r in rows:
            r["slices"] = self._rows("SELECT * FROM epic_slices WHERE epic_id=? ORDER BY factory_ref", (r["id"],))
        return rows

    def update_epic(self, eid: str, **fields: str) -> Optional[Dict[str, Any]]:
        row = self.get_epic(eid)
        if row is None:
            return None
        sets, args = [], []
        for key in ("title", "description", "acceptance", "status", "owner", "train"):
            if key in fields and fields[key] is not None:
                sets.append("%s=?" % key); args.append(fields[key])
        sets.append("updated_at=?"); args.append(time.time()); args.append(eid)
        self._exec("UPDATE epics SET %s WHERE id=?" % ", ".join(sets), tuple(args))
        return self.get_epic(eid)

    def upsert_slice(self, epic_id: str, factory_ref: str, version: str = "", lane: str = "",
                     stage: str = "planning") -> Dict[str, Any]:
        self._exec(
            "INSERT INTO epic_slices(epic_id,factory_ref,version,lane,stage,updated_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(epic_id,factory_ref) DO UPDATE SET version=excluded.version, lane=excluded.lane, "
            "stage=excluded.stage, updated_at=excluded.updated_at",
            (epic_id, factory_ref, version, lane, stage, time.time()))
        return self.get_epic(epic_id) or {}

    def set_slice_stage(self, epic_id: str, factory_ref: str, stage: str) -> None:
        self._exec("UPDATE epic_slices SET stage=?, updated_at=? WHERE epic_id=? AND factory_ref=?",
                   (stage, time.time(), epic_id, factory_ref))

    def create_lane_shape(self, name: str, lanes: List[str]) -> Dict[str, Any]:
        sid = "LS-%s" % uuid.uuid4().hex[:8]
        self._exec("INSERT INTO lane_shapes(id,name,lanes,created_at) VALUES(?,?,?,?)",
                   (sid, name, json.dumps([str(x) for x in lanes]), time.time()))
        return {"id": sid, "name": name, "lanes": [str(x) for x in lanes]}

    def list_lane_shapes(self) -> List[Dict[str, Any]]:
        rows = self._rows("SELECT * FROM lane_shapes ORDER BY created_at DESC")
        for r in rows:
            r["lanes"] = json.loads(r.get("lanes") or "[]")
        return rows

    def get_lane_shape(self, sid: str) -> Optional[Dict[str, Any]]:
        rows = [r for r in self.list_lane_shapes() if r["id"] == sid]
        return rows[0] if rows else None

    def set_meta(self, key: str, value: str) -> None:
        self._exec("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, value))

    # factories ---------------------------------------------------------------
    def list_factories(self) -> List[Dict[str, Any]]:
        rows = self._rows("SELECT * FROM factories ORDER BY factory_id")
        for r in rows:
            r["scopes"] = json.loads(r.get("scopes") or "[]")
            r["snapshot"] = json.loads(r.get("snapshot") or "{}")
            r.pop("token_secret", None)
        return rows

    def get_factory(self, ref_or_id: str) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM factories WHERE factory_ref=? OR factory_id=?",
                        (ref_or_id, ref_or_id))
        if row:
            row["scopes"] = json.loads(row.get("scopes") or "[]")
            row["snapshot"] = json.loads(row.get("snapshot") or "{}")
        return row

    def upsert_factory(self, record: Dict[str, Any]) -> Dict[str, Any]:
        ref = record["factory_ref"]
        existing = self.get_factory(ref)
        merged = {**(existing or {}), **record}
        if existing:
            self._exec(
                "UPDATE factories SET factory_id=?, name=?, system=?, execution=?, base_url=?, "
                "key_id=?, token_env=?, token_secret=?, scopes=?, enabled=?, last_seen_at=?, snapshot=? "
                "WHERE factory_ref=?",
                (merged.get("factory_id"), merged.get("name"), merged.get("system"),
                 merged.get("execution"), merged.get("base_url"), merged.get("key_id"),
                 merged.get("token_env"), encrypt_factory_secret(merged.get("token_secret") or (existing.get("token_secret") if existing else None) or ""),
                 json.dumps(merged.get("scopes") or []), 1 if merged.get("enabled", 1) else 0,
                 merged.get("last_seen_at") or time.time(),
                 json.dumps(merged.get("snapshot") or {}), ref))
        else:
            self._exec(
                "INSERT INTO factories(factory_ref,factory_id,name,system,execution,base_url,key_id,"
                "token_env,token_secret,scopes,enabled,created_at,last_seen_at,last_seq,snapshot) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ref, record.get("factory_id"), record.get("name"), record.get("system"),
                 record.get("execution"), record.get("base_url"), record.get("key_id"),
                 record.get("token_env"), encrypt_factory_secret(record.get("token_secret") or ""), json.dumps(record.get("scopes") or []),
                 1, time.time(), time.time(), 0, json.dumps(record.get("snapshot") or {})))
        out = self.get_factory(ref) or {}
        out.pop("token_secret", None)
        return out

    def touch_factory(self, ref: str, seq: Optional[int] = None, snapshot: Optional[Dict[str, Any]] = None) -> None:
        sets = ["last_seen_at=?"]
        args: List[Any] = [time.time()]
        if seq is not None:
            sets.append("last_seq=?")
            args.append(int(seq))
        if snapshot is not None:
            sets.append("snapshot=?")
            args.append(json.dumps(snapshot))
        args.append(ref)
        self._exec("UPDATE factories SET %s WHERE factory_ref=?" % ", ".join(sets), tuple(args))

    # keys ----------------------------------------------------------------------
    def issue_key(self, factory_id: str, label: str = "", scopes: Optional[List[str]] = None) -> Dict[str, Any]:
        token = new_factory_key(factory_id)
        key_id = "key_%s_%s" % (slugify(factory_id), uuid.uuid4().hex[:6])
        scopes = list(scopes or DEFAULT_SCOPES)
        self._exec("INSERT INTO keys(key_id,token_hash,token_secret,factory_id,label,scopes,enabled,created_at) "
                   "VALUES(?,?,?,?,?,?,1,?)",
                   (key_id, key_digest(token), encrypt_factory_secret(token), factory_id, label, json.dumps(scopes), time.time()))
        return {"key_id": key_id, "token": token, "factory_id": factory_id, "scopes": scopes}

    def list_keys(self) -> List[Dict[str, Any]]:
        rows = self._rows("SELECT key_id,factory_id,label,scopes,enabled,bound_ref,created_at,last_used_at "
                          "FROM keys ORDER BY created_at")
        for r in rows:
            r["scopes"] = json.loads(r.get("scopes") or "[]")
        return rows

    def key_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM keys WHERE token_hash=? AND enabled=1", (key_digest(token),))
        if row:
            row["scopes"] = json.loads(row.get("scopes") or "[]")
            self._exec("UPDATE keys SET last_used_at=? WHERE key_id=?", (time.time(), row["key_id"]))
        return row

    def bind_key(self, key_id: str, factory_ref: str) -> None:
        self._exec("UPDATE keys SET bound_ref=? WHERE key_id=?", (factory_ref, key_id))

    def revoke_key(self, key_id: str) -> bool:
        self._exec("UPDATE keys SET enabled=0 WHERE key_id=?", (key_id,))
        return True

    def register_key_token(self, factory_ref: str, token: str, scopes: List[str]) -> str:
        """A server added by URL+key: remember an issued credential bound to it."""
        existing = self._one("SELECT * FROM keys WHERE bound_ref=?", (factory_ref,))
        if existing:
            self._exec("UPDATE keys SET token_secret=?, token_hash=?, scopes=?, enabled=1 WHERE key_id=?",
                       (encrypt_factory_secret(token), key_digest(token), json.dumps(scopes), existing["key_id"]))
            return existing["key_id"]
        key_id = "key_%s" % uuid.uuid4().hex[:8]
        self._exec("INSERT INTO keys(key_id,token_hash,token_secret,factory_id,label,scopes,enabled,bound_ref,created_at) "
                   "VALUES(?,?,?,?,?, ?,1,?,?)",
                   (key_id, key_digest(token), encrypt_factory_secret(token), slugify(factory_ref), factory_ref,
                    json.dumps(scopes), factory_ref, time.time()))
        return key_id

    # events / actions / messages / backlog --------------------------------------
    def add_event(self, factory_ref: str, event: Dict[str, Any]) -> bool:
        try:
            with self._lock:
                self._conn.execute(
                    self._sql("INSERT INTO events(factory_ref,event_id,seq,kind,ticket_id,payload,at) VALUES(?,?,?,?,?,?,?)"),
                    (factory_ref, str(event.get("event_id") or uuid.uuid4()),
                     int(event.get("seq") or 0), str(event.get("kind") or ""),
                     event.get("ticket_id"), json.dumps(event), float(event.get("at") or time.time())))
                self._conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False
        except Exception as exc:
            if (getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)) == "23505" \
                    or type(exc).__name__ == "UniqueViolation":
                return False
            raise

    def list_events(self, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._rows("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            r["payload"] = json.loads(r.get("payload") or "{}")
        return rows

    def add_action(self, factory_ref: str, kind: str, ticket_id: str,
                   payload: Dict[str, Any], actor: Dict[str, Any]) -> Dict[str, Any]:
        action_id = "act_%s" % uuid.uuid4().hex[:12]
        self._exec("INSERT INTO actions(action_id,factory_ref,kind,ticket_id,payload,actor,status,created_at) "
                   "VALUES(?,?,?,?,?,?,?,?)",
                   (action_id, factory_ref, kind, ticket_id or "", json.dumps(payload),
                    json.dumps(actor), "pending", time.time()))
        return {"action_id": action_id, "factory_ref": factory_ref, "kind": kind,
                "ticket_id": ticket_id, "payload": payload, "actor": actor, "status": "pending"}

    def get_action(self, action_id: str) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM actions WHERE action_id=?", (action_id,))
        if row:
            row["payload"] = json.loads(row.get("payload") or "{}")
            row["actor"] = json.loads(row.get("actor") or "{}")
            row["result"] = json.loads(row.get("result") or "{}")
        return row

    def list_actions(self, factory_ref: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]:
        sql, args = "SELECT * FROM actions", []
        clauses = []
        if factory_ref:
            clauses.append("factory_ref=?"); args.append(factory_ref)
        if status:
            clauses.append("status=?"); args.append(status)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at"
        rows = self._rows(sql, tuple(args))
        for r in rows:
            r["payload"] = json.loads(r.get("payload") or "{}")
            r["actor"] = json.loads(r.get("actor") or "{}")
            r["result"] = json.loads(r.get("result") or "{}")
        return rows

    def set_action_status(self, action_id: str, status: str, result: Any = None) -> None:
        self._exec("UPDATE actions SET status=?, result=? WHERE action_id=?",
                   (status, json.dumps(result or {}), action_id))

    def add_message(self, factory_ref: str, ticket_id: str, author: str, text: str) -> Dict[str, Any]:
        with self._lock:
            if self._pg:
                cur = self._conn.execute(
                    "INSERT INTO messages(factory_ref,ticket_id,author,text,at) VALUES(%s,%s,%s,%s,%s) RETURNING id",
                    (factory_ref, ticket_id or "", author, text, time.time()))
                mid = cur.fetchone()["id"]
            else:
                cur = self._conn.execute("INSERT INTO messages(factory_ref,ticket_id,author,text,at) VALUES(?,?,?,?,?)",
                                         (factory_ref, ticket_id or "", author, text, time.time()))
                self._conn.commit()
                mid = cur.lastrowid
        return {"id": mid, "factory_ref": factory_ref, "ticket_id": ticket_id, "author": author, "text": text}

    def list_messages(self, limit: int = 100) -> List[Dict[str, Any]]:
        return self._rows("SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,))

    def get_flow(self) -> Dict[str, Any]:
        raw = self.get_meta("flow")
        return json.loads(raw) if raw else {"edges": []}

    def set_flow(self, flow: Dict[str, Any]) -> None:
        self.set_meta("flow", json.dumps(flow))

    def add_backlog(self, factory_ref: str, title: str, notes: str, kind: str,
                    labels: List[str], created_by: str) -> Dict[str, Any]:
        item_id = "BL-%s" % uuid.uuid4().hex[:8]
        self._exec("INSERT INTO backlog(id,factory_ref,title,notes,kind,labels,status,external_id,created_by,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,?, 'queued', ?, ?, ?, ?)",
                   (item_id, factory_ref, title, notes, kind or "ticket", json.dumps(labels or []),
                    item_id, created_by, time.time(), time.time()))
        return self.get_backlog(item_id) or {"id": item_id}

    def get_backlog(self, item_id: str) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM backlog WHERE id=?", (item_id,))
        if row:
            row["labels"] = json.loads(row.get("labels") or "[]")
        return row

    def list_backlog(self) -> List[Dict[str, Any]]:
        rows = self._rows("SELECT * FROM backlog ORDER BY created_at DESC")
        for r in rows:
            r["labels"] = json.loads(r.get("labels") or "[]")
        return rows

    def mirror_ticket(self, factory_ref: str, ticket: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Upsert the Fleet-owned mirror of one factory ticket (Specs /
        Backlog shelf stock and anything filed from the fleet). Local
        edits on the factory board land here on the next sync."""
        prov = ticket.get("fleet") if isinstance(ticket.get("fleet"), dict) else {}
        lst = str(ticket.get("list") or "").lower()
        if not prov and lst not in ("backlog", "specs"):
            return None
        external_id = str(prov.get("external_id") or ("local:%s" % ticket.get("id")))
        row = self._one("SELECT * FROM backlog WHERE factory_ref=? AND external_id=?",
                        (factory_ref, external_id))
        title = str(ticket.get("title") or ticket.get("id"))
        notes = str(ticket.get("notes") or "")
        if row:
            if str(row.get("created_by") or "") in ("fleet-manager", "fleet-flow"):
                # FM-owned fields win: a local title/notes edit on the
                # factory board does not overwrite the centre's words —
                # only lifecycle (status/ticket link) mirrors back. The
                # local wording is preserved as a sync-conflict ticket
                # on the master board (once per distinct local text) so
                # a human resolves it instead of losing it silently.
                if title != row.get("title") or notes != (row.get("notes") or ""):
                    digest = hashlib.sha256((title + "\n" + notes).encode("utf-8")).hexdigest()[:12]
                    meta_key = "conflict:%s:%s" % (row["id"], digest)
                    if not self.get_meta(meta_key):
                        self.set_meta(meta_key, "1")
                        self.create_board_ticket(
                            "Sync conflict: %s" % row.get("title"), "ticket", "triage",
                            notes=("Factory wording: %s\nFactory notes: %s\n"
                                   "Centre wording kept: %s" % (title, notes, row.get("title"))),
                            fleet={"conflict_backlog": row["id"], "factory_ticket": str(ticket.get("id"))})
                self._exec("UPDATE backlog SET ticket_id=?, status=?, updated_at=? WHERE id=?",
                           (str(ticket.get("id")), str(ticket.get("state") or "queued"),
                            time.time(), row["id"]))
            else:
                self._exec("UPDATE backlog SET title=?, notes=?, ticket_id=?, status=?, updated_at=? WHERE id=?",
                           (title, notes, str(ticket.get("id")), str(ticket.get("state") or "queued"),
                            time.time(), row["id"]))
            return self.get_backlog(row["id"])
        item_id = "BL-%s" % uuid.uuid4().hex[:8]
        self._exec("INSERT INTO backlog(id,factory_ref,title,notes,kind,labels,status,external_id,ticket_id,created_by,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   (item_id, factory_ref, title, notes, str(ticket.get("kind") or "ticket"),
                    json.dumps(ticket.get("labels") or []), str(ticket.get("state") or "queued"),
                    external_id, str(ticket.get("id")), "factory-sync", time.time(), time.time()))
        return self.get_backlog(item_id)

    def set_factory_enabled(self, factory_ref: str, enabled: bool) -> None:
        self._exec("UPDATE factories SET enabled=? WHERE factory_ref=?", (1 if enabled else 0, factory_ref))

    def delete_factory(self, factory_ref: str) -> None:
        self._exec("DELETE FROM factories WHERE factory_ref=?", (factory_ref,))

    def delete_backlog(self, item_id: str) -> None:
        self._exec("DELETE FROM backlog WHERE id=?", (item_id,))

    def update_backlog(self, item_id: str, title: Optional[str] = None, notes: Optional[str] = None,
                       factory_ref: Optional[str] = None) -> Optional[Dict[str, Any]]:
        row = self.get_backlog(item_id)
        if row is None:
            return None
        sets, args = [], []
        if title is not None:
            sets.append("title=?"); args.append(title)
        if notes is not None:
            sets.append("notes=?"); args.append(notes)
        if factory_ref is not None:
            sets.append("factory_ref=?"); args.append(factory_ref)
        sets.append("updated_at=?"); args.append(time.time())
        args.append(item_id)
        self._exec("UPDATE backlog SET %s WHERE id=?" % ", ".join(sets), tuple(args))
        return self.get_backlog(item_id)

    def set_backlog_ticket(self, item_id: str, ticket_id: str, status: str = "filed") -> None:
        self._exec("UPDATE backlog SET ticket_id=?, status=?, updated_at=? WHERE id=?",
                   (ticket_id, status, time.time(), item_id))


class FleetManager:
    """The declaration: name, initial servers, flow, store, human auth."""

    def __init__(self, *, name: str = "Fleet", store_path: Any = ".circuitflow/fleet.db",
                 servers: Optional[List[Dict[str, Any]]] = None,
                 flow: Optional[Dict[str, Any]] = None,
                 password: Optional[str] = None,
                 users: Optional[Dict[str, Any]] = None,
                 oidc: Optional[Dict[str, Any]] = None) -> None:
        self.name = name
        self.store = FleetStore(store_path)
        self.password = password or os.environ.get("CIRCUITFLOW_FLEET_PASSWORD")
        self.users = dict(users or {})
        self.oidc: Dict[str, Any] = dict(oidc or {})
        self._jwks_cache: Dict[str, Any] = {"kid": None, "doc": None}
        if flow:
            self.store.set_flow(flow)
        self._server: Optional["FleetServer"] = None
        for entry in (servers or []):
            url = str(entry.get("url") or "")
            if not url:
                continue
            token = entry.get("token") or (os.environ.get(str(entry.get("token_env"))) if entry.get("token_env") else None)
            try:
                self.register_server(url, token)
            except Exception as exc:
                _log.warning("fleet initial server %s unreachable: %s", url, exc)

    # -- keys --------------------------------------------------------------------
    def issue_key(self, factory_id: str, label: str = "", scopes: Optional[List[str]] = None) -> Dict[str, Any]:
        return self.store.issue_key(factory_id, label, scopes)

    def revoke_key(self, key_id: str) -> bool:
        return self.store.revoke_key(key_id)

    def _factory_token(self, factory: Dict[str, Any]) -> Optional[str]:
        if factory.get("token_env"):
            env = os.environ.get(str(factory["token_env"]))
            if env:
                return env
        if factory.get("key_id"):
            row = self.store._one("SELECT token_secret FROM keys WHERE key_id=?", (factory["key_id"],))
            if row and row.get("token_secret"):
                return decrypt_factory_secret(row["token_secret"])
        return decrypt_factory_secret(factory.get("token_secret"))

    def _remote(self, factory: Dict[str, Any]) -> RemoteFactory:
        return RemoteFactory(str(factory.get("base_url") or ""), self._factory_token(factory))

    # -- registry ------------------------------------------------------------------
    def register_server(self, url: str, token: Optional[str] = None,
                        token_env: Optional[str] = None,
                        board_url: Optional[str] = None) -> Dict[str, Any]:
        token = token or (os.environ.get(token_env) if token_env else None)
        remote = RemoteFactory(url, token)
        info = remote.info()
        ref = str(info.get("factory_ref") or ("circuitflow:%s" % slugify(info.get("id") or url)))
        key_id = None
        scopes = list(DEFAULT_SCOPES)
        if token:
            key_id = self.store.register_key_token(ref, token, scopes)
        auth_required = False
        try:
            import urllib.request as _urlreq
            with _urlreq.urlopen(str(url).rstrip("/") + "/", timeout=3) as resp:
                auth_required = "/login" in (resp.geturl() or "")
        except Exception:
            pass
        info = {**info, "auth_required": auth_required}
        if board_url:
            info["board_url"] = str(board_url).rstrip("/")
        record = self.store.upsert_factory({
            "factory_ref": ref, "factory_id": info.get("id"), "name": info.get("name"),
            "system": info.get("system"), "execution": info.get("execution"),
            "base_url": str(url).rstrip("/"), "key_id": key_id, "token_env": token_env,
            "token_secret": token, "scopes": scopes, "enabled": True,
            "last_seen_at": time.time(), "snapshot": {"info": info},
        })
        return record

    def enroll(self, key: str, descriptor: Dict[str, Any]) -> Dict[str, Any]:
        key_row = self.store.key_by_token(key)
        if key_row is None:
            raise FleetError("unknown or revoked factory key", status=401)
        ref = str(descriptor.get("factory_ref") or ("circuitflow:%s" % slugify(descriptor.get("id") or key_row["factory_id"])))
        if key_row.get("bound_ref") and key_row["bound_ref"] != ref:
            raise FleetError("key already bound to %s" % key_row["bound_ref"], status=409)
        self.store.bind_key(key_row["key_id"], ref)
        self.store.upsert_factory({
            "factory_ref": ref, "factory_id": descriptor.get("id") or key_row["factory_id"],
            "name": descriptor.get("name"), "system": descriptor.get("system"),
            "execution": descriptor.get("execution"), "base_url": descriptor.get("url"),
            "key_id": key_row["key_id"], "scopes": key_row["scopes"], "enabled": True,
            "last_seen_at": time.time(), "snapshot": {"info": descriptor},
        })
        return {"factory_ref": ref, "key_id": key_row["key_id"], "scopes": key_row["scopes"],
                "protocol": PROTOCOL, "execution": descriptor.get("execution"),
                "owns_backlog": True, "allow_local_backlog_edit": True}

    # -- sync ------------------------------------------------------------------------
    def sync_once(self) -> Dict[str, Any]:
        summary = {"factories": 0, "events": 0, "actions_applied": 0, "unreachable": []}
        for factory in self.store.list_factories():
            if not factory.get("enabled", 1) or not factory.get("base_url"):
                continue
            summary["factories"] += 1
            ref = factory["factory_ref"]
            remote = self._remote(factory)
            try:
                info = remote.info()
                events = remote.events(int(factory.get("last_seq") or 0)).get("events") or []
                tickets = remote.tickets()
                for t in tickets:
                    self.store.mirror_ticket(ref, t)
                snapshot = {"info": info, "tickets": tickets[:200], "at": time.time()}
                newest = 0
                for event in events:
                    if self.ingest_event(ref, event):
                        summary["events"] += 1
                    newest = max(newest, int(event.get("seq") or 0))
                self.store.touch_factory(ref, seq=newest or factory.get("last_seq") or 0, snapshot=snapshot)
            except Exception as exc:
                summary["unreachable"].append({"factory_ref": ref, "error": str(exc)})
                _log.warning("fleet sync %s failed: %s", ref, exc)
                continue
            # Deliver anything queued for this factory (direct attempt).
            for action in self.store.list_actions(ref, "pending"):
                if self._deliver(action, remote):
                    summary["actions_applied"] += 1
        self._advance_superfactory()
        self._advance_epics()
        return summary

    def _advance_superfactory(self) -> None:
        """The Fleet Manager's own factory loop over its master board:
        a release train with fan-out work gets one coordination ticket
        (In Progress while downstream factories walk); when every filed
        downstream ticket mirrors back done, it moves to Review — the
        manager gate. Pure bookkeeping over stored state: survives
        restarts and Fleet Manager downtime."""
        trains: Dict[str, List[str]] = {}
        for row in self.store.list_events(500):
            payload = row.get("payload") or {}
            if not str(row.get("kind") or payload.get("kind") or "").startswith("release."):
                continue
            train = str(payload.get("release_train") or "")
            if train:
                trains.setdefault(train, []).append(row.get("factory_ref"))
        for train in trains:
            meta_key = "superfactory:%s" % train
            tid = self.store.get_meta(meta_key)
            ticket = self.store.get_board_ticket(tid) if tid else None
            if ticket is None:
                ticket = self.store.create_board_ticket(
                    "Release %s — fan-out coordination" % train, "ticket", "in-flight",
                    notes="Super-factory coordination for release train %s." % train,
                    fleet={"train": train, "stage": "fan-out"})
                self.store.set_meta(meta_key, ticket["id"])
                ticket = self.store.get_board_ticket(ticket["id"]) or ticket
            filed = [b for b in self.store.list_backlog()
                     if self.store.get_meta("backlog_train:%s" % b["id"]) == train and b.get("ticket_id")]
            if filed and all(str(b.get("status") or "") == "done" for b in filed) \
                    and str(ticket.get("list") or "") != "review":
                self.store.move_board_ticket(
                    ticket["id"], "review", "review",
                    "all downstream factories reported done — manager gate")

    def ingest_event(self, factory_ref: str, event: Dict[str, Any]) -> bool:
        fresh = self.store.add_event(factory_ref, event)
        self.store.touch_factory(factory_ref, seq=int(event.get("seq") or 0) or None)
        if fresh:
            self._evaluate_flow(factory_ref, event)
        return fresh

    def _evaluate_flow(self, factory_ref: str, event: Dict[str, Any]) -> None:
        kind = str(event.get("kind") or "")
        flow = self.store.get_flow()
        source_id = factory_ref.split(":", 1)[-1]
        for edge in flow.get("edges") or []:
            if str(edge.get("from") or "") not in (source_id, factory_ref):
                continue
            wanted = str(edge.get("on") or "release.*")
            matched = kind == wanted or (wanted.endswith("*") and kind.startswith(wanted[:-1]))
            if not matched:
                continue
            target = self.store.get_factory(str(edge.get("to") or ""))
            if target is None:
                continue
            target_ref = target["factory_ref"]
            train = str(event.get("release_train") or (event.get("payload") or {}).get("release_train") or "")
            if edge.get("kind") == "hands_off_to":
                title = str(edge.get("title") or "%s release ready (%s)" % (source_id, train or kind))
                notes = json.dumps(event.get("artifacts") or event.get("payload") or {}, indent=2)
                item = self.create_backlog(target_ref, title, notes, "ticket", [],
                                           created_by="fleet-flow", deliver=False)
                self.store.set_meta("backlog_train:%s" % item["id"], train)
                if str(target.get("execution") or "") == "qa":
                    self.store.set_meta("qa_origin:%s" % item["id"], factory_ref)
                    for _epic in self.store.list_epics():
                        if str(_epic.get("train") or "") == train:
                            for _sl in _epic.get("slices") or []:
                                if _sl.get("factory_ref") == factory_ref:
                                    self.store.set_slice_stage(_epic["id"], factory_ref, "qa")
                self.create_action(target_ref, "ticket.create", "", {
                    "from_ref": factory_ref, "external_id": item["id"],
                    "ticket": {"title": title, "notes": notes, "kind": "ticket"},
                }, actor={"id": "fleet-flow", "via": "fleet-manager"}, backlog_id=item["id"])
            elif edge.get("kind") == "notifies":
                text = str(edge.get("text") or "%s: %s" % (source_id, kind))
                self.post_message(target_ref, str(edge.get("ticket_id") or event.get("ticket_id") or ""),
                                  "fleet-flow", text, deliver=False)

    # -- actions / backlog / messages --------------------------------------------------
    def create_action(self, factory_ref: str, kind: str, ticket_id: str,
                      payload: Dict[str, Any], actor: Optional[Dict[str, Any]] = None,
                      backlog_id: Optional[str] = None) -> Dict[str, Any]:
        action = self.store.add_action(factory_ref, kind, ticket_id, payload,
                                       actor or {"id": "fleet-manager", "via": "fleet-manager"})
        if backlog_id:
            self.store.set_meta("backlog_action:%s" % backlog_id, action["action_id"])
        factory = self.store.get_factory(factory_ref)
        if factory and factory.get("base_url"):
            self._deliver(action, self._remote(factory))
            action = self.store.get_action(action["action_id"]) or action
        return action

    def _deliver(self, action: Dict[str, Any], remote: RemoteFactory) -> bool:
        try:
            result = remote.action({
                "action_id": action["action_id"], "kind": action["kind"],
                "ticket_id": action.get("ticket_id"), "payload": action.get("payload") or {},
                "actor": action.get("actor") or {},
            })
        except Exception as exc:
            _log.debug("fleet action %s delivery deferred: %s", action["action_id"], exc)
            return False
        status = str(result.get("status") or "applied")
        self.store.set_action_status(action["action_id"], status, result)
        ticket = result.get("ticket") if isinstance(result.get("ticket"), dict) else {}
        # Link a filed backlog item to the ticket it became.
        for item in self.store.list_backlog():
            if self.store.get_meta("backlog_action:%s" % item["id"]) == action["action_id"] and ticket.get("id"):
                self.store.set_backlog_ticket(item["id"], str(ticket["id"]))
        return status == "applied"

    def create_backlog(self, factory_ref: str, title: str, notes: str = "", kind: str = "ticket",
                       labels: Optional[List[str]] = None, created_by: str = "fleet-manager",
                       deliver: bool = True) -> Dict[str, Any]:
        item = self.store.add_backlog(factory_ref, title, notes, kind, labels or [], created_by)
        if deliver:
            self.create_action(factory_ref, "ticket.create", "", {
                "from_ref": "fleet-manager", "external_id": item["id"],
                "ticket": {"title": title, "notes": notes, "kind": kind, "labels": labels or []},
            }, actor={"id": created_by, "via": "fleet-manager"}, backlog_id=item["id"])
        return item

    def post_message(self, factory_ref: str, ticket_id: str, author: str, text: str,
                     deliver: bool = True) -> Dict[str, Any]:
        msg = self.store.add_message(factory_ref, ticket_id, author, text)
        if deliver and ticket_id:
            self.create_action(factory_ref, "ticket.comment", ticket_id, {"text": text},
                               actor={"id": author, "via": "fleet-manager"})
        return msg

    def update_backlog(self, item_id: str, title: str, notes: str,
                       actor: str = "fleet-manager") -> Optional[Dict[str, Any]]:
        item = self.store.update_backlog(item_id, title=title, notes=notes)
        if item is not None and item.get("ticket_id"):
            self.create_action(item["factory_ref"], "ticket.update", item["ticket_id"],
                               {"title": title, "notes": notes},
                               actor={"id": actor, "via": "fleet-manager"})
        return item

    def assign_backlog(self, item_id: str, target_ref: str,
                       actor: str = "fleet-manager") -> Optional[Dict[str, Any]]:
        item = self.store.get_backlog(item_id)
        if item is None:
            return None
        source_ref = item["factory_ref"]
        if source_ref == target_ref:
            return item
        if item.get("ticket_id"):
            # Already filed: a handoff proposal, never a steal.
            self.create_action(target_ref, "ticket.create", "", {
                "from_ref": source_ref, "external_id": item["id"] + ":handoff:" + target_ref,
                "ticket": {"title": item["title"], "notes": item.get("notes") or "",
                           "kind": item.get("kind") or "ticket"},
            }, actor={"id": actor, "via": "fleet-manager"})
            self.create_action(source_ref, "ticket.comment", item["ticket_id"],
                               {"text": "Handoff proposed to %s by %s via Fleet Manager" % (target_ref, actor)},
                               actor={"id": actor, "via": "fleet-manager"})
            return item
        return self.store.update_backlog(item_id, factory_ref=target_ref)

    def apply_lane_shape(self, shape_id: str, factory_refs: List[str],
                         actor: str = "fleet-manager") -> Dict[str, Any]:
        shape = self.store.get_lane_shape(shape_id)
        if shape is None:
            raise FleetError("lane shape not found: %s" % shape_id, status=404)
        applied = []
        for ref in factory_refs:
            for lane in shape.get("lanes") or []:
                applied.append(self.create_action(ref, "lane.ensure", "", {"name": lane},
                                                  actor={"id": actor, "via": "fleet-manager"}))
        return {"shape": shape, "actions": applied}

    def _advance_epics(self) -> None:
        """QA routing over epic slices: a slice whose QA ticket mirrors
        back done advances to integrated; a QA triage mirrors back as a
        defect filed to the origin factory AND a note on the epic's
        coordination ticket, slice back to building."""
        for epic in self.store.list_epics():
            train = str(epic.get("train") or "")
            for sl in epic.get("slices") or []:
                if str(sl.get("stage") or "") != "qa":
                    continue
                origin_ref = sl["factory_ref"]
                for item in self.store.list_backlog():
                    if self.store.get_meta("backlog_train:%s" % item["id"]) != train:
                        continue
                    qa_factory = self.store.get_factory(item["factory_ref"]) or {}
                    if str(qa_factory.get("execution") or "") != "qa":
                        continue
                    if self.store.get_meta("qa_origin:%s" % item["id"]) != origin_ref:
                        continue
                    status = str(item.get("status") or "")
                    if status == "done":
                        self.store.set_slice_stage(epic["id"], origin_ref, "integrated")
                    elif status == "triage" and not self.store.get_meta("qa_defect:%s" % item["id"]):
                        self.store.set_meta("qa_defect:%s" % item["id"], "1")
                        self.store.set_slice_stage(epic["id"], origin_ref, "building")
                        self.create_backlog(
                            origin_ref,
                            "QA failed: %s" % item.get("title"),
                            "QA reported this slice not ready (ticket %s on %s). "
                            "See the QA report on the QA factory board."
                            % (item.get("ticket_id") or "?", item["factory_ref"]),
                            "ticket", ["qa-failed"], created_by="fleet-flow")
                        coord = self.store.get_meta("superfactory:%s" % train)
                        if coord:
                            self.store.move_board_ticket(
                                coord, str((self.store.get_board_ticket(coord) or {}).get("list") or "in-flight"),
                                str((self.store.get_board_ticket(coord) or {}).get("state") or "in-flight"),
                                "QA failed for %s — defect filed to origin factory" % origin_ref)

    def pending_actions(self, factory_ref: str) -> List[Dict[str, Any]]:
        return [a for a in self.store.list_actions(factory_ref, "pending")]

    def snapshot(self) -> Dict[str, Any]:
        factories = self.store.list_factories()
        for f in factories:
            snap = f.get("snapshot") or {}
            info = snap.get("info") or {}
            f["stale"] = bool(f.get("last_seen_at") and (time.time() - float(f["last_seen_at"]) > 120))
            f["lane_counts"] = (info.get("lane_counts") or {})
            f["tickets"] = snap.get("tickets") or []
            f["info"] = info
        attention = []
        for f in factories:
            for t in f.get("tickets") or []:
                if str(t.get("state") or "") in ("triage", "review"):
                    attention.append({"factory_ref": f["factory_ref"], "ticket": t})
        return {
            "name": self.name, "protocol": PROTOCOL, "version": _VERSION,
            "factories": factories, "keys": self.store.list_keys(),
            "events": self.store.list_events(50),
            "messages": self.store.list_messages(50),
            "backlog": self.store.list_backlog(),
            "actions": self.store.list_actions(),
            "attention": attention[:100],
            "flow": self.store.get_flow(),
            "board": self.store.list_board_tickets(),
            "epics": self.store.list_epics(),
            "lane_shapes": self.store.list_lane_shapes(),
        }

    def oidc_claims(self, token: str) -> Optional[Dict[str, Any]]:
        if not self.oidc or not token:
            return None
        from . import oidc as _oidc_mod
        issuer = self.oidc.get("issuer")
        jwks_url = self.oidc.get("jwks_url") or (
            str(issuer).rstrip("/") + "/.well-known/jwks.json" if issuer else None)
        doc = self._jwks_cache.get("doc")
        claims = _oidc_mod.verify_token(token, issuer=issuer, audience=self.oidc.get("audience"),
                                        jwks_url=jwks_url, jwks=doc)
        if claims is None and jwks_url:
            try:
                doc = self._jwks_cache["doc"] = _oidc_mod.fetch_jwks(jwks_url)
            except Exception:
                return None
            claims = _oidc_mod.verify_token(token, issuer=issuer, audience=self.oidc.get("audience"),
                                            jwks_url=jwks_url, jwks=doc)
        return claims

    def serve_ui(self, host: str = "127.0.0.1", port: int = 8100, *, block: bool = True,
                 poll_interval: float = 5.0) -> str:
        # The Fleet Manager issues keys: never expose it unauthenticated
        # beyond loopback (the board server's rule, applied here too).
        if host not in ("127.0.0.1", "localhost", "::1") and not self.password and not self.users and not self.oidc:
            raise FleetError(
                "serve_ui(host=%r) without a password would expose key issuance "
                "unauthenticated — pass FleetManager(password=…/users=…) or set "
                "CIRCUITFLOW_FLEET_PASSWORD" % host, status=400)
        server = FleetServer(self, host, port, poll_interval=poll_interval)
        self._server = server
        url = server.start()
        _log.info("Fleet Manager %r serving at %s", self.name, url)
        if block:
            stop = threading.Event()
            try:
                import signal
                signal.signal(signal.SIGTERM, lambda *_a: stop.set())
                signal.signal(signal.SIGINT, lambda *_a: stop.set())
            except (ValueError, OSError, RuntimeError):
                pass
            try:
                while not stop.is_set():
                    stop.wait(0.5)
            except KeyboardInterrupt:
                pass
            finally:
                server.stop()
        return url

    def stop(self) -> None:
        if self._server is not None:
            self._server.stop()
            self._server = None


class FleetServer:
    """HTTP serving for a FleetManager (see module docstring)."""

    def __init__(self, manager: FleetManager, host: str, port: int, *, poll_interval: float = 5.0) -> None:
        self.manager = manager
        self.store = manager.store
        self.host = host
        self.port = port
        self.poll_interval = poll_interval
        self._sessions: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._poll_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    @property
    def url(self) -> Optional[str]:
        if self._httpd is None:
            return None
        host, port = self._httpd.server_address[:2]
        display = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        return "http://%s:%d" % (display, port)

    def start(self) -> str:
        server = self
        manager = self.manager

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, status: int, body: Any, content_type: str = "text/html; charset=utf-8") -> None:
                data = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _json(self, status: int, obj: Any) -> None:
                self._send(status, json.dumps(obj), "application/json")

            def _body(self) -> Dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8", "replace") if length else ""
                ctype = self.headers.get("Content-Type") or ""
                if ctype.startswith("application/json"):
                    try:
                        parsed = json.loads(raw or "{}")
                        return parsed if isinstance(parsed, dict) else {}
                    except ValueError:
                        return {}
                return {k: v[0] for k, v in parse_qs(raw).items()}

            def _bearer(self) -> str:
                auth = self.headers.get("Authorization") or ""
                return auth[7:].strip() if auth.lower().startswith("bearer ") else ""

            def _factory_key(self) -> Optional[Dict[str, Any]]:
                token = self._bearer()
                return server.store.key_by_token(token) if token else None

            def _role(self) -> Optional[str]:
                if manager.oidc:
                    claims = manager.oidc_claims(self._bearer())
                    if claims is not None:
                        from circuitflow.oidc import role_from_claims
                        return role_from_claims(claims, str(manager.oidc.get("role_claim") or "role"))
                    return None
                if not manager.password and not manager.users:
                    return "operator"
                jar = cookies.SimpleCookie()
                try:
                    jar.load(self.headers.get("Cookie") or "")
                except cookies.CookieError:
                    return None
                token = jar["fleet_session"].value if "fleet_session" in jar else ""
                with server._lock:
                    return server._sessions.get(token)

            def _require_human(self, write: bool = False) -> Optional[str]:
                role = self._role()
                if role is None:
                    self._json(401, {"error": "log in to the Fleet Manager"})
                    return None
                if write and role == "viewer":
                    self._json(403, {"error": "viewer role is read-only"})
                    return None
                return role

            def do_GET(self) -> None:
                path = urlparse(self.path).path
                if path == "/logo.png":
                    from .board_server import _LOGO_PNG
                    if _LOGO_PNG is not None:
                        self._send(200, _LOGO_PNG, "image/png")
                    else:
                        self._send(404, "not found", "text/plain")
                    return
                if path == "/healthz":
                    self._json(200, {"ok": True})
                    return
                if path == "/login":
                    self._send(200, _page("Fleet Manager — log in", _login_page()))
                    return
                if path == "/api/fleet/stream":
                    # SSE push for browsers: the snapshot summary whenever
                    # it changes (factories poll actions on their own
                    # outbound channel; this is the console's live feed).
                    if self._require_human() is None:
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()
                    def _fingerprint():
                        snap0 = manager.snapshot()
                        return json.dumps({
                            "attention": len(snap0.get("attention") or []),
                            "factories": len(snap0.get("factories") or []),
                            "events": len(snap0.get("events") or []),
                            "board": len(snap0.get("board") or []),
                            "pending_actions": sum(1 for a in snap0.get("actions") or [] if a.get("status") == "pending"),
                        }, sort_keys=True)
                    try:
                        last = _fingerprint()
                    except Exception:
                        last = None
                    try:
                        while not server._stop.is_set():
                            snap = manager.snapshot()
                            summary = {
                                "attention": len(snap.get("attention") or []),
                                "factories": len(snap.get("factories") or []),
                                "events": len(snap.get("events") or []),
                                "board": len(snap.get("board") or []),
                                "pending_actions": sum(1 for a in snap.get("actions") or [] if a.get("status") == "pending"),
                            }
                            fingerprint = json.dumps(summary, sort_keys=True)
                            if fingerprint != last:
                                last = fingerprint
                                frame = ("data: %s\n\n" % json.dumps(summary)).encode("utf-8")
                                self.wfile.write(frame)
                                self.wfile.flush()
                            time.sleep(2)
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    return
                if path == "/api/fleet/snapshot":
                    if self._require_human() is None:
                        return
                    self._json(200, manager.snapshot())
                    return
                if path == "/api/fleet/actions":
                    key = self._factory_key()
                    if key is None or not key.get("bound_ref"):
                        self._json(401, {"error": "factory token required"})
                        return
                    self._json(200, {"actions": manager.pending_actions(key["bound_ref"])})
                    return
                _pages = {"/": "overview", "/master": "master", "/board": "board",
                          "/factories": "factories", "/releases": "releases",
                          "/messages": "messages", "/keys": "keys", "/activity": "activity",
                          "/attention": "attention"}
                if path in _pages:
                    if self._role() is None and (manager.password or manager.users or manager.oidc):
                        self._send(302, "")
                        self.send_header("Location", "/login")
                        self.end_headers()
                        return
                    self._send(200, _page("Fleet Manager", _overview(manager, _pages[path])))
                    return
                self._send(404, "not found", "text/plain")

            def do_POST(self) -> None:
                path = urlparse(self.path).path
                body = self._body()
                if path == "/login":
                    username = str(body.get("username") or "")
                    given = str(body.get("password") or "")
                    role = None
                    if manager.users:
                        entry = manager.users.get(username)
                        if entry and hmac.compare_digest(given, entry[0]):
                            role = entry[1]
                    elif manager.password and hmac.compare_digest(given, manager.password):
                        role = "operator"
                    if role is None:
                        self._send(401, _page("Fleet Manager — log in", _login_page("Wrong password.")))
                        return
                    token = secrets.token_hex(16)
                    with server._lock:
                        server._sessions[token] = role
                    self._send(302, "")
                    self.send_header("Location", "/")
                    self.send_header("Set-Cookie", "fleet_session=%s; HttpOnly; Path=/; SameSite=Lax" % token)
                    self.end_headers()
                    return
                # Factory machine surface (per-factory key).
                if path == "/api/fleet/enroll":
                    try:
                        result = manager.enroll(str(body.get("key") or ""),
                                                body.get("descriptor") if isinstance(body.get("descriptor"), dict) else {})
                        self._json(200, result)
                    except FleetError as exc:
                        self._json(exc.status or 400, {"error": str(exc)})
                    return
                if path in ("/api/fleet/heartbeat", "/api/fleet/events", "/api/fleet/actions"):
                    key = self._factory_key()
                    if key is None or not key.get("bound_ref"):
                        self._json(401, {"error": "factory token required"})
                        return
                    ref = key["bound_ref"]
                    server.store.touch_factory(ref)
                    if path == "/api/fleet/events":
                        fresh = 0
                        for event in body.get("events") or []:
                            if isinstance(event, dict) and manager.ingest_event(ref, event):
                                fresh += 1
                        self._json(200, {"ingested": fresh})
                        return
                    if path == "/api/fleet/actions":
                        self._json(200, {"actions": manager.pending_actions(ref)})
                        return
                    self._json(200, {"factory_ref": ref, "actions": manager.pending_actions(ref),
                                     "policy": {"owns_backlog": True, "allow_local_backlog_edit": True}})
                    return
                if path.startswith("/api/fleet/actions/") and path.endswith("/ack"):
                    key = self._factory_key()
                    if key is None:
                        self._json(401, {"error": "factory token required"})
                        return
                    action_id = unquote_id(path)
                    action = server.store.get_action(action_id)
                    if action is None:
                        self._json(404, {"error": "action not found"})
                        return
                    status = str(body.get("status") or "applied")
                    server.store.set_action_status(action_id, status, body)
                    ticket = body.get("ticket") if isinstance(body.get("ticket"), dict) else {}
                    if ticket.get("id"):
                        for item in server.store.list_backlog():
                            if server.store.get_meta("backlog_action:%s" % item["id"]) == action_id:
                                server.store.set_backlog_ticket(item["id"], str(ticket["id"]))
                    self._json(200, {"ok": True})
                    return
                # Human surface.
                if self._require_human(write=True) is None:
                    return
                try:
                    if path == "/api/fleet/servers":
                        record = manager.register_server(str(body.get("url") or ""),
                                                         body.get("token") or None,
                                                         body.get("token_env") or None,
                                                         body.get("board_url") or None)
                        record.pop("token_secret", None)
                        self._json(200, record)
                    elif path == "/api/fleet/keys":
                        result = manager.issue_key(str(body.get("factory_id") or "factory"),
                                                   str(body.get("label") or ""),
                                                   body.get("scopes") or None)
                        self._json(201, result)
                    elif path.startswith("/api/fleet/keys/") and path.endswith("/revoke"):
                        key_id = unquote_id(path[len("/api/fleet/keys/"):-len("/revoke")])
                        self._json(200, {"revoked": manager.revoke_key(key_id)})
                    elif path == "/api/fleet/backlog":
                        item = manager.create_backlog(str(body.get("factory_ref") or ""),
                                                      str(body.get("title") or ""),
                                                      str(body.get("notes") or ""),
                                                      str(body.get("kind") or "ticket"),
                                                      body.get("labels") or [],
                                                      created_by=str(body.get("created_by") or "fleet-manager"))
                        self._json(201, item)
                    elif path == "/api/fleet/messages":
                        msg = manager.post_message(str(body.get("factory_ref") or ""),
                                                   str(body.get("ticket_id") or ""),
                                                   str(body.get("author") or "fleet-manager"),
                                                   str(body.get("text") or ""))
                        self._json(201, msg)
                    elif path == "/api/fleet/actions":
                        action = manager.create_action(
                            str(body.get("factory_ref") or ""), str(body.get("kind") or ""),
                            str(body.get("ticket_id") or ""),
                            body.get("payload") if isinstance(body.get("payload"), dict) else {},
                            actor=body.get("actor") if isinstance(body.get("actor"), dict) else None)
                        self._json(201, action)
                    elif path == "/api/fleet/flow":
                        server.store.set_flow(body if isinstance(body, dict) else {"edges": []})
                        self._json(200, {"ok": True})
                    elif path.startswith("/api/fleet/servers/") and path.endswith("/disable"):
                        ref = unquote_id(path[len("/api/fleet/servers/"):-len("/disable")])
                        server.store.set_factory_enabled(ref, False)
                        self._json(200, {"ok": True})
                    elif path.startswith("/api/fleet/servers/") and path.endswith("/remove"):
                        ref = unquote_id(path[len("/api/fleet/servers/"):-len("/remove")])
                        server.store.delete_factory(ref)
                        self._json(200, {"ok": True})
                    elif path.startswith("/api/fleet/backlog/") and path.endswith("/delete"):
                        item_id = unquote_id(path[len("/api/fleet/backlog/"):-len("/delete")])
                        server.store.delete_backlog(item_id)
                        self._json(200, {"ok": True})
                    elif path.startswith("/api/fleet/backlog/") and path.endswith("/update"):
                        item_id = unquote_id(path[len("/api/fleet/backlog/"):-len("/update")])
                        item = manager.update_backlog(item_id, str(body.get("title") or ""),
                                                      str(body.get("notes") or ""))
                        self._json(200 if item else 404, item or {"error": "backlog item not found"})
                    elif path.startswith("/api/fleet/backlog/") and path.endswith("/assign"):
                        item_id = unquote_id(path[len("/api/fleet/backlog/"):-len("/assign")])
                        item = manager.assign_backlog(item_id, str(body.get("factory_ref") or ""))
                        self._json(200 if item else 404, item or {"error": "backlog item not found"})
                    elif path == "/api/fleet/board/tickets":
                        ticket = server.store.create_board_ticket(
                            str(body.get("title") or ""), str(body.get("kind") or "ticket"),
                            str(body.get("list") or "backlog"), str(body.get("notes") or ""),
                            body.get("labels") or [], fleet={"manager": True})
                        self._json(201, ticket)
                    elif path.startswith("/api/fleet/board/") and path.endswith("/move"):
                        tid = unquote_id(path[len("/api/fleet/board/"):-len("/move")])
                        ticket = server.store.move_board_ticket(
                            tid, str(body.get("to_list") or body.get("list") or ""),
                            str(body.get("to_state") or body.get("state") or ""))
                        self._json(200 if ticket else 404, ticket or {"error": "board ticket not found"})
                    elif path.startswith("/api/fleet/board/") and path.endswith("/update"):
                        tid = unquote_id(path[len("/api/fleet/board/"):-len("/update")])
                        ticket = server.store.update_board_ticket(
                            tid, str(body.get("title") or "") or None, str(body.get("notes") or ""))
                        self._json(200 if ticket else 404, ticket or {"error": "board ticket not found"})
                    elif path == "/api/fleet/epics":
                        epic = server.store.create_epic(
                            str(body.get("title") or ""), str(body.get("train") or ""),
                            str(body.get("description") or ""), str(body.get("acceptance") or ""),
                            str(body.get("owner") or ""), created_by="fleet-manager")
                        self._json(201, epic)
                    elif path.startswith("/api/fleet/epics/") and path.endswith("/slices"):
                        eid = unquote_id(path[len("/api/fleet/epics/"):-len("/slices")])
                        epic = server.store.upsert_slice(
                            eid, str(body.get("factory_ref") or ""), str(body.get("version") or ""),
                            str(body.get("lane") or ""), str(body.get("stage") or "planning"))
                        self._json(200 if epic else 404, epic or {"error": "epic not found"})
                    elif path.startswith("/api/fleet/epics/") and path.endswith("/update"):
                        eid = unquote_id(path[len("/api/fleet/epics/"):-len("/update")])
                        epic = server.store.update_epic(
                            eid, title=str(body.get("title") or "") or None,
                            description=str(body.get("description") or "") or None,
                            acceptance=str(body.get("acceptance") or "") or None,
                            status=str(body.get("status") or "") or None,
                            owner=str(body.get("owner") or "") or None,
                            train=str(body.get("train") or "") or None)
                        self._json(200 if epic else 404, epic or {"error": "epic not found"})
                    elif path == "/api/fleet/lane-shapes":
                        shape = server.store.create_lane_shape(
                            str(body.get("name") or "shape"), body.get("lanes") or [])
                        self._json(201, shape)
                    elif path.startswith("/api/fleet/lane-shapes/") and path.endswith("/apply"):
                        sid = unquote_id(path[len("/api/fleet/lane-shapes/"):-len("/apply")])
                        result = manager.apply_lane_shape(sid, body.get("factory_refs") or [])
                        self._json(200, result)
                    elif path == "/api/fleet/sync":
                        self._json(200, manager.sync_once())
                    else:
                        self._json(404, {"error": "not found"})
                except FleetError as exc:
                    self._json(exc.status or 400, {"error": str(exc), "body": exc.body})
                except Exception as exc:
                    self._json(400, {"error": "%s: %s" % (type(exc).__name__, exc)})

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True,
                                        name="circuitflow-fleet-manager")
        self._thread.start()
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True,
                                             name="circuitflow-fleet-poll")
        self._poll_thread.start()
        return self.url or ""

    def _poll_loop(self) -> None:
        while not self._stop.wait(self.poll_interval):
            try:
                self.manager.sync_once()
            except Exception as exc:  # polling never kills the server
                _log.debug("fleet poll failed: %s", exc)

    def stop(self) -> None:
        self._stop.set()
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        for thread in (self._poll_thread, self._thread):
            if thread is not None:
                thread.join(timeout=5)


def unquote_id(segment: str) -> str:
    from urllib.parse import unquote
    return unquote(str(segment).strip("/").split("/")[0])


def _page(title: str, body: str) -> str:
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>" + _esc(title) + "</title><style>"
            "body{font-family:system-ui,sans-serif;background:#0c0c0e;color:#d4d4d8;margin:0;line-height:1.5}"
            ".wrap{padding:0 2rem 2rem}"
            "header.topbar{position:sticky;top:0;z-index:10;display:flex;align-items:center;gap:1rem;padding:.55rem 1.2rem;background:#101013;border-bottom:1px solid #27272a}"
            "header.topbar .logo{height:34px}"
            ".wordmark{font-weight:700;font-size:1.25rem;background:linear-gradient(90deg,#06b6d4,#c084fc);-webkit-background-clip:text;background-clip:text;color:transparent}"
            "header.topbar nav a{color:#a1a1aa;text-decoration:none;font-size:13px;margin-right:.8rem}header.topbar nav a:hover{color:#f4f4f5}"
            ".topstats{margin-left:auto;color:#a1a1aa;font-size:13px}"
            ".lanes.hide-empty .lane-col.empty{display:none}"
            ".st-run{fill:#4ade80}.st-idle{fill:#fbbf24}.st-stale{fill:#f87171}"
            "h1,h2{color:#f4f4f5}table{border-collapse:collapse;margin:.5rem 0 1.5rem}"
            "th,td{border:1px solid #27272a;padding:.35rem .6rem;font-size:13px}"
            "input,select,textarea{background:#27272a;color:#f4f4f5;border:1px solid #3f3f46;padding:.4rem}"
            "button{background:#2563eb;color:#fff;border:0;padding:.45rem .8rem;border-radius:6px;cursor:pointer}"
            ".bad{color:#f87171}.ok{color:#4ade80}.muted{color:#a1a1aa}.card{border:1px solid #27272a;border-radius:8px;padding:1rem;margin:1rem 0}"
            "svg.graph{width:100%;height:auto;background:#0f0f12;border-radius:8px}"
            ".edge{fill:none;stroke-width:2;stroke-dasharray:6 5}"
            ".edge.hot{animation:dash .8s linear infinite}"
            ".edge.notify{stroke:#38bdf8}.edge.handoff{stroke:#c084fc}"
            "@keyframes dash{to{stroke-dashoffset:-26}}"
            ".node rect{fill:#18181b;stroke:#3f3f46;rx:10}.node text{fill:#e4e4e7;font-size:13px}"
            "@media (prefers-reduced-motion: reduce){.edge.hot{animation:none}}"
            "svg.graph{max-width:100%;margin:0 auto;display:block}"
            ".lanes{display:flex;gap:.4rem;overflow-x:auto}.lane-col{min-width:118px;flex:1;background:#121214;border:1px solid #27272a;border-radius:6px;padding:.4rem}"
            ".lane-col h4{margin:.15rem 0 .4rem;font-size:11px;text-transform:uppercase;color:#a1a1aa}"
            ".chip{display:block;background:#1f1f23;border:1px solid #2e2e35;border-radius:5px;padding:.3rem .45rem;margin:.25rem 0;font-size:12px;color:#e4e4e7;text-decoration:none}"
            ".chip.flag{border-color:#f59e0b;color:#fcd34d}.cnt{font-weight:700;color:#f4f4f5}"
            "iframe.board{width:100%;height:440px;border:1px solid #27272a;border-radius:8px;background:#0c0c0e}"
            ".summary{display:flex;gap:1.2rem;flex-wrap:wrap}.summary b{font-size:1.3rem;color:#f4f4f5}"
            ".openbtn{background:#27272a;color:#e4e4e7;text-decoration:none;padding:.35rem .6rem;border-radius:6px;font-size:12px}"
            ".editor{display:grid;gap:.5rem;max-width:820px}.editor label{display:grid;gap:.25rem;font-size:12px;color:#a1a1aa}.editor textarea,.editor input,.editor select{width:100%;box-sizing:border-box}"
            ".fbadge{color:#0c0c0e;font-weight:700;font-size:11px;border-radius:99px;padding:.1rem .45rem;vertical-align:middle}"
            ".stagepill{font-size:11px;font-weight:700;border-radius:99px;padding:.1rem .5rem;background:#27272a;color:#a1a1aa}.stage-qa{background:#3b2d5c;color:#c4b5fd}.stage-integrated,.stage-done{background:#14532d;color:#86efac}.stage-building{background:#3f3305;color:#fcd34d}"
            ".sfsteps{display:flex;gap:.4rem;flex-wrap:wrap;align-items:stretch}.sfstep{flex:1;min-width:118px;background:#121214;border:1px solid #27272a;border-radius:8px;padding:.55rem;text-align:center}.sfstep b{display:block;font-size:1.35rem;color:#f4f4f5}.sfstep span{font-size:11px;color:#a1a1aa;text-transform:uppercase}.sfarrow{align-self:center;color:#6366f1;font-size:1.1rem}"
            ".board-card{cursor:grab}.board-card:active{cursor:grabbing}.lane-col.dragover{outline:2px dashed #38bdf8;outline-offset:-4px}"
            ".route-target{display:inline-block;border:2px dashed;padding:.3rem .7rem;border-radius:99px;margin:.2rem;cursor:pointer;color:#e4e4e7}"
            ".route-target.dragover{background:#1e293b}.fm-card{cursor:grab}.fm-lane.dragover{outline:2px dashed #c084fc;outline-offset:-4px}.drawer{border:1px solid #38bdf8;border-radius:8px;padding:.8rem;margin-top:.8rem;background:#101418}"
            "</style></head><body>" + body + "</body></html>")


def _login_page(error: str = "") -> str:
    return ("<h1>Fleet Manager</h1>%s<form method='post' action='/login'>"
            "<p><label>Username <input name='username' required></label></p>"
            "<p><label>Password <input name='password' type='password' required></label></p>"
            "<button type='submit'>Log in</button></form>"
            % ("<p class='bad'>%s</p>" % _esc(error) if error else ""))


def _overview(manager: FleetManager, page: str = "overview") -> str:
    snap = manager.snapshot()
    factories = snap["factories"]
    flow = snap.get("flow") or {}
    edges = flow.get("edges") or []

    def short_id(ref: str) -> str:
        return str(ref).split(":")[-1]

    _FACTORY_COLORS = ("#38bdf8", "#c084fc", "#4ade80", "#fbbf24", "#fb7185",
                       "#22d3ee", "#f59e0b", "#a3e635", "#f472b6", "#818cf8")

    _color_index = {f["factory_ref"]: i for i, f in enumerate(factories)}

    def factory_color(f: Dict[str, Any]) -> str:
        idx = _color_index.get(str(f.get("factory_ref") or ""),
                               sum(str(f.get("factory_ref") or "").encode("utf-8")))
        return _FACTORY_COLORS[idx % len(_FACTORY_COLORS)]

    def board_base(f: Dict[str, Any]) -> str:
        info = f.get("info") or {}
        return str(info.get("board_url") or f.get("base_url") or "").rstrip("/")

    def lane_count(f: Dict[str, Any], lane: str) -> int:
        by_list = {}
        for k, v in ((f.get("lane_counts") or {}).get("by_list") or {}).items():
            by_list[str(k).lower()] = v
        return int(by_list.get(lane, 0))

    def status_of(f: Dict[str, Any]) -> tuple:
        if f.get("stale"):
            return "stale", "STALE"
        return ("run", "RUNNING") if (f.get("info") or {}).get("running") else ("idle", "IDLE")

    # --- flow graph layout: layered by dependency depth, sized to content ---
    by_short = {short_id(f["factory_ref"]): f for f in factories}
    by_short.update({f["factory_ref"]: f for f in factories})
    depth: Dict[str, int] = {f["factory_ref"]: 0 for f in factories}
    for _ in range(len(factories) + 1):
        changed = False
        for e in edges:
            src = by_short.get(str(e.get("from") or ""))
            dst = by_short.get(str(e.get("to") or ""))
            if src and dst and depth[dst["factory_ref"]] < depth[src["factory_ref"]] + 1:
                depth[dst["factory_ref"]] = depth[src["factory_ref"]] + 1
                changed = True
        if not changed:
            break
    rows_at: Dict[int, int] = {}
    pos: Dict[str, Any] = {}
    for f in factories:
        d = depth[f["factory_ref"]]
        row = rows_at.get(d, 0)
        rows_at[d] = row + 1
        pos[f["factory_ref"]] = (70 + d * 290, 40 + row * 130)
    max_x = max((x + 190 for x, _y in pos.values()), default=400) + 50
    max_y = max((y + 60 for _x, y in pos.values()), default=200) + 40
    released_from = set()
    for e in snap.get("events") or []:
        payload = e.get("payload") or {}
        if str(e.get("kind") or payload.get("kind") or "").startswith("release."):
            released_from.add(e.get("factory_ref") or payload.get("factory_ref"))

    # --- hub-and-spoke graph: factories push events up to the Fleet
    # Manager (its own super-factory pipeline); the manager pushes
    # control (hands-off filings, notifies, actions) back down. Edge
    # animation runs ONLY for ~2 minutes after real activity.
    _now = time.time()
    _hot_sources = set()
    for _e in snap.get("events") or []:
        _p = _e.get("payload") or {}
        if str(_e.get("kind") or _p.get("kind") or "").startswith("release.") \
                and _now - float(_e.get("at") or _p.get("at") or 0) < 120:
            _hot_sources.add(_e.get("factory_ref") or _p.get("factory_ref"))
    _hot_targets = {a.get("factory_ref") for a in snap.get("actions") or []
                    if str((a.get("actor") or {}).get("id") or "") == "fleet-flow"
                    and _now - float(a.get("created_at") or 0) < 120}
    _outgoing = {str(e.get("from") or "") for e in edges}
    _incoming = {str(e.get("to") or "") for e in edges}
    # Sources-only factories sit left; anything receiving a push sits
    # right (a factory that is both reports up from the right column).
    _right = [f for f in factories if short_id(f["factory_ref"]) in _incoming
              or f["factory_ref"] in _incoming]
    _left = [f for f in factories if f not in _right]
    pos: Dict[str, Any] = {}
    for i, f in enumerate(_left):
        pos[f["factory_ref"]] = (60, 50 + i * 110)
    for i, f in enumerate(_right):
        pos[f["factory_ref"]] = (880, 50 + i * 110)
    _hub_x, _hub_y = 470, 200
    vb_w, vb_h = 1150, max(420, max((y + 68 for _x, y in pos.values()), default=200) + 60)
    _gradients = "".join(
        '<linearGradient id="fg-%s" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="%s"/><stop offset="1" stop-color="#3f3f46"/></linearGradient>'
        % (_esc(short_id(f["factory_ref"])), factory_color(f)) for f in factories)
    graph_parts = [
        '<svg class="graph" id="flowGraph" style="width:%dpx" viewBox="0 0 %d %d" role="img" aria-label="Fleet flow graph">' % (vb_w, vb_w, vb_h),
        '<defs>'
        '<marker id="arr-green" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#4ade80"/></marker>'
        '<marker id="arr-purple" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#c084fc"/></marker>'
        '<marker id="arr-blue" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#38bdf8"/></marker>'
        '<marker id="arr-indigo" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#6366f1"/></marker>'
        '<linearGradient id="fg-hub" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#06b6d4"/><stop offset="1" stop-color="#c084fc"/></linearGradient>'
        '%s</defs>' % _gradients,
    ]

    _labels: List[str] = []

    def _cubic(x1: int, y1: int, x2: int, y2: int):
        mx = (x1 + x2) / 2
        return mx, 0.125 * y1 + 0.375 * y1 + 0.375 * y2 + 0.125 * y2, mx

    def _edge_path(x1: int, y1: int, x2: int, y2: int, stroke: str, marker: str, hot: bool, label: str, arc: int = 0):
        mx, _my0, _m = _cubic(x1, y1, x2, y2)
        mid_x = 0.125 * x1 + 0.375 * mx + 0.375 * mx + 0.125 * x2
        mid_y = 0.125 * y1 + 0.375 * (y1 + arc) + 0.375 * (y2 + arc) + 0.125 * y2
        label_w = len(label) * 7 + 16
        _labels.append(
            '<rect x="%.0f" y="%.0f" width="%d" height="18" rx="9" fill="#1f1f23" stroke="#3f3f46"/>'
            '<text x="%.0f" y="%.0f" style="fill:#e4e4e7" font-size="11" text-anchor="middle">%s</text>'
            % (mid_x - label_w / 2, mid_y - 26, label_w, mid_x, mid_y - 12, _esc(label)))
        return ('<path class="edge%s" stroke="%s" marker-end="url(#%s)" d="M %d %d C %d %d, %d %d, %d %d"/>'
                % (" hot" if hot else "", stroke, marker, x1, y1, mx, y1 + arc, mx, y2 + arc, x2, y2))

    # event-up edges: EVERY factory reports up to the manager, animated
    # only while its release activity is fresh (2 minutes)
    for f in factories:
        x, y = pos[f["factory_ref"]]
        hot = f["factory_ref"] in _hot_sources
        _from_right = f in _right
        graph_parts.append(_edge_path(x + 210 if not _from_right else x - 4, y + 34,
                                      _hub_x - 4 if not _from_right else _hub_x + 214, _hub_y + 34,
                                      "#4ade80" if hot else "#6366f1",
                                      "arr-green" if hot else "arr-indigo", hot, "events ↑",
                                      arc=-36 if _from_right else -16))
    # push-down edges: the configured flow, animated only while a push
    # to that target is fresh
    _KIND_COLORS = {"hands_off_to": ("#c084fc", "arr-purple"), "notifies": ("#38bdf8", "arr-blue")}
    _STATUS_FILL = {"run": "#4ade80", "idle": "#fbbf24", "stale": "#f87171"}
    for e in edges:
        dst = by_short.get(str(e.get("to") or ""))
        if not dst:
            continue
        x2, y2 = pos[dst["factory_ref"]]
        kind = str(e.get("kind") or "depends_on")
        color, marker = _KIND_COLORS.get(kind, ("#6366f1", "arr-indigo"))
        hot = dst["factory_ref"] in _hot_targets
        if hot:
            color, marker = "#4ade80", "arr-green"
        graph_parts.append(_edge_path(_hub_x + 210, _hub_y + 34, x2 - 4, y2 + 34,
                                      color, marker, hot, kind, arc=36))

    def _node(f: Dict[str, Any], x: int, y: int, hub: bool = False) -> str:
        st, st_word = status_of(f) if not hub else ("run", "SUPER-FACTORY")
        total = (f.get("lane_counts") or {}).get("total", 0) if not hub else len(factories)
        color = "#06b6d4" if hub else factory_color(f)
        grad = "fg-hub" if hub else "fg-%s" % _esc(short_id(f["factory_ref"]))
        name = "Fleet Manager" if hub else (f.get("name") or f.get("factory_id"))
        sub = ("%d factories" % total) if hub else ("%s · %s tickets" % (f.get("execution") or "", total))
        return (
            '<g class="node"><a href="#factory-%s">'
            '<rect x="%d" y="%d" width="210" height="68" rx="12" fill="#151517" stroke="%s" stroke-width="1.5"/>'
            '<rect x="%d" y="%d" width="40" height="40" rx="9" fill="url(#%s)"/>'
            '<g transform="translate(%d,%d) scale(1.25)" fill="none" stroke="#ffffff" stroke-width="2" stroke-linejoin="round"><path d="M2 20a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8l-7 5V8l-7 5V4a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z"/></g>'
            '<circle cx="%d" cy="%d" r="5" style="fill:%s"/>'
            '<text x="%d" y="%d" style="fill:#f4f4f5" font-size="15" font-weight="bold">%s</text>'
            '<text x="%d" y="%d" style="fill:%s" font-size="10" letter-spacing="1">%s</text>'
            '<text x="%d" y="%d" style="fill:#a1a1aa" font-size="11">%s</text></a></g>'
            % (_esc(short_id(f["factory_ref"])) if not hub else "flow", x, y, color,
               x + 10, y + 12, grad, x + 16, y + 16,
               x + 186, y + 18, _STATUS_FILL[st],
               x + 60, y + 28, _esc(name),
               x + 60, y + 46, _STATUS_FILL[st], _esc(st_word),
               x + 60, y + 62, _esc(sub)))

    for f in factories:
        x, y = pos[f["factory_ref"]]
        graph_parts.append(_node(f, x, y))
    graph_parts.append(_node(factories[0] if factories else {"factory_ref": "hub", "factory_id": "hub"},
                             _hub_x, _hub_y, hub=True))
    graph_parts.extend(_labels)
    graph_parts.append("</svg>")
    graph = "".join(graph_parts) if factories else "<p class='muted'>No factories yet — add one below.</p>"
    legend = ("<p class='muted'><span style='color:#4ade80'>●</span> running &nbsp; "
              "<span style='color:#fbbf24'>●</span> idle &nbsp; <span style='color:#f87171'>●</span> stale/offline &nbsp; "
              "— animated edge = activity in the last 2 minutes (events up to the manager, pushes back down)</p>")

    # --- attention incl. stale factories + pending actions --------------------
    attention_rows = []
    for a in snap.get("attention") or []:
        t = a.get("ticket") or {}
        attention_rows.append("<div>%s — %s <span class='muted'>%s</span></div>"
                              % (_esc(a["factory_ref"]), _esc(t.get("title")), _esc(t.get("state"))))
    for f in factories:
        if f.get("stale"):
            attention_rows.append("<div class='bad'>%s — factory stale (no contact recently)</div>"
                                  % _esc(f["factory_ref"]))
    pending = [a for a in snap.get("actions") or [] if a.get("status") == "pending"]
    for a in pending:
        attention_rows.append("<div>%s — awaiting delivery: %s <span class='muted'>%s</span></div>"
                              % (_esc(a.get("factory_ref")), _esc(a.get("kind")), _esc(a.get("ticket_id") or "")))
    _FM_LANES = (("specs", "Specs"), ("backlog", "Backlog"), ("triage", "Triage"),
                 ("queued", "Queued"), ("in-flight", "In Progress"), ("review", "Review"), ("done", "Done"))
    _fm_tickets = snap.get("board") or []
    _fm_cols = []
    _lane_names = [l for l, _ in _FM_LANES]
    for _lane, _label in _FM_LANES:
        _cards = []
        for _t in _fm_tickets:
            if str(_t.get("list") or "").lower() == _lane:
                _idx = _lane_names.index(_lane)
                _next = _FM_LANES[_idx + 1] if _idx + 1 < len(_FM_LANES) else None
                _cards.append(
                    "<div class='chip fm-card' draggable='true' data-fm='%s' data-lane='%s'>"
                    "<b>%s</b> <span class='muted'>%s</span>"
                    "<div><button type='button' data-fmedit='%s'>Edit</button>%s</div></div>"
                    % (_esc(_t.get("id")), _esc(_lane), _esc(_t.get("title")),
                       _esc((_t.get("fleet") or {}).get("train") or _t.get("kind") or ""),
                       _esc(_t.get("id")),
                       ("<button type='button' data-fmadvance='%s' data-next='%s'>→ %s</button>"
                        % (_esc(_t.get("id")), _esc(_next[0]), _esc(_next[1]))) if _next else ""))
        _fm_cols.append("<div class='lane-col fm-lane%s' data-fmlane='%s'><h4>%s <span class='cnt'>%d</span></h4>%s</div>"
                        % (" empty" if not _cards else "", _esc(_lane), _esc(_label), len(_cards), "".join(_cards)))
    master_board = (
        "<div class='card' id='masterboard'><h2>Fleet Manager board</h2>"
        "<p class='muted'>The manager's own master board — the super-factory's tickets: "
        "release coordination, fan-out follow-ups, and anything the manager tracks across "
        "factories. Drag cards between lanes; Review is the manager gate.</p>"
        "<div class='lanes hide-empty'>%s</div>"
        "<form id='fmNewForm' class='editor'><label>Title<input name='title' placeholder='Spec or ticket title' required></label>"
        "<label>Kind<select name='kind'><option value='ticket'>Ticket</option><option value='spec'>Spec</option></select></label>"
        "<label>Lane<select name='list'><option value='specs'>Specs</option><option value='backlog'>Backlog</option>"
        "<option value='triage'>Triage</option><option value='queued'>Queued</option></select></label>"
        "<label>Labels (comma-separated)<input name='labels' placeholder='e.g. release, checkout'></label>"
        "<label>Notes / Done when… (acceptance criteria)<textarea name='notes' rows='6' placeholder='Write the spec out here: goal, scope, acceptance…'></textarea></label>"
        "<button>Add to master board</button></form>"
        "<script>window.FM_BOARD=%s;</script></div>"
        % ("".join(_fm_cols), _esc(json.dumps(_fm_tickets))))
    attention = "".join(attention_rows) or "<p class='muted'>Nothing needs attention.</p>"

    # --- per-factory lane strips + embedded boards --------------------------
    def ticket_chip(f: Dict[str, Any], t: Dict[str, Any]) -> str:
        base = board_base(f)
        href = "%s/?selected=%s" % (_esc(base), _esc(t.get("id"))) if base else "#"
        cls = "chip flag" if t.get("important") else "chip"
        star = " ★" if t.get("important") else ""
        return '<a class="%s" style="border-left:4px solid %s" href="%s" target="_blank" rel="noopener">%s%s</a>' % (cls, factory_color(f), href, _esc(t.get("title") or t.get("id")), star)

    factory_cards = []
    for f in factories:
        tickets = f.get("tickets") or []
        cols = []
        for lane in _LANES:
            in_lane = [t for t in tickets if str(t.get("list") or t.get("state") or "").lower() == lane]
            shown = "".join(ticket_chip(f, t) for t in in_lane[:3])
            more = ("<span class='muted'>+%d more</span>" % (len(in_lane) - 3)) if len(in_lane) > 3 else ""
            cols.append("<div class='lane-col%s'><h4>%s <span class='cnt'>%d</span></h4>%s%s</div>"
                        % (" empty" if not in_lane else "", _esc(lane), lane_count(f, lane), shown, more))
        info = f.get("info") or {}
        base = board_base(f)
        board_frame = ""
        preview_note = ""
        if base:
            if info.get("auth_required"):
                preview_note = "<span class='muted'>Opens the board login — the preview can't sign in for you.</span>"
            board_frame = ("<details><summary>Factory board preview</summary>%s"
                           "<iframe class='board' src='%s' title='%s board'></iframe></details>"
                           % (preview_note, _esc(base), _esc(f.get("factory_ref"))))
        factory_cards.append(
            "<div class='card factory-card' id='factory-%s' style='border-left:5px solid %s'><h3>"
            "<span style='color:%s'>●</span> %s <span class='muted'>%s · %s</span> "
            "<a class='openbtn' href='%s' target='_blank' rel='noopener'>Open board ↗</a></h3>"
            "<div class='lanes hide-empty'>%s</div>%s</div>"
            % (_esc(short_id(f["factory_ref"])), factory_color(f), factory_color(f),
               _esc(f.get("name") or f.get("factory_id")),
               _esc(f.get("factory_ref")), _esc(f.get("execution") or ""),
               _esc(base or "#"), "".join(cols), board_frame))

    # --- manager board: draggable cards across lanes + factory routing ----
    backlog_by_ticket = {str(b.get("ticket_id")): b.get("id") for b in snap.get("backlog") or [] if b.get("ticket_id")}
    board_tickets_js = []
    for f in factories:
        for t in f.get("tickets") or []:
            board_tickets_js.append({
                "factory_ref": f["factory_ref"], "ticket_id": t.get("id"),
                "title": t.get("title"), "notes": t.get("notes") or "",
                "labels": t.get("labels") or [], "state": t.get("state"),
                "list": t.get("list"), "important": bool(t.get("important")),
                "trail": t.get("trail") or [],
                "backlog_id": backlog_by_ticket.get(str(t.get("id"))) or "",
                "board_url": board_base(f),
            })
    board_cols = []
    for lane in _LANES:
        cards = []
        for f in factories:
            for t in f.get("tickets") or []:
                if str(t.get("list") or t.get("state") or "").lower() == lane:
                    backlog_id = backlog_by_ticket.get(str(t.get("id"))) or ""
                    cards.append(
                        '<div class="chip board-card%s" draggable="true" data-factory="%s" '
                        'data-ticket="%s" data-lane="%s" data-backlog="%s" style="border-left:4px solid %s">%s '
                        '<span class="fbadge" style="background:%s">%s</span></div>'
                        % (" flag" if t.get("important") else "", _esc(f["factory_ref"]),
                           _esc(t.get("id")), _esc(lane), _esc(backlog_id), factory_color(f),
                           _esc(t.get("title") or t.get("id")), factory_color(f),
                           _esc(short_id(f["factory_ref"]))))
        board_cols.append("<div class='lane-col drop-lane%s' data-lane='%s'><h4>%s <span class='cnt'>%d</span></h4>%s</div>"
                          % (" empty" if not cards else "", _esc(lane), _esc(lane), len(cards), "".join(cards[:24])))
    route_targets = "".join(
        "<span class='route-target' data-target='%s' style='border-color:%s'>⇢ %s</span> "
        % (_esc(f["factory_ref"]), factory_color(f), _esc(short_id(f["factory_ref"])))
        for f in factories)

    servers = "".join(
        "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>"
        "<button type='button' data-disable='%s'>Disable</button> "
        "<button type='button' data-remove='%s'>Remove</button></td></tr>"
        % (_esc(f.get("factory_ref")), _esc(f.get("base_url")), _esc(f.get("execution")),
           _esc(f.get("key_id") or ""), _esc(f.get("factory_ref")), _esc(f.get("factory_ref")))
        for f in factories) or "<tr><td colspan='5' class='muted'>No factories yet — add one below.</td></tr>"
    keys = "".join(
        "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
        % (_esc(k.get("key_id")), _esc(k.get("factory_id")), _esc(k.get("bound_ref") or "—"),
           _esc("enabled" if k.get("enabled") else "revoked"),
           ("<button type='button' data-revoke='%s'>Revoke</button>" % _esc(k.get("key_id")))
           if k.get("enabled") else "")
        for k in snap.get("keys") or [])
    backlog_rows = "".join(
        "<div>%s — %s <span class='muted'>%s %s</span> "
        "<button type='button' data-delbacklog='%s'>Delete</button></div>"
        % (_esc(b.get("factory_ref")), _esc(b.get("title")), _esc(b.get("status")),
           _esc(b.get("ticket_id") or ""), _esc(b.get("id")))
        for b in snap.get("backlog") or []) or "<p class='muted'>Backlog is empty.</p>"
    messages = "".join(
        "<div><b>%s</b> <span class='muted'>%s %s</span> — %s</div>"
        % (_esc(m.get("author")), _esc(m.get("factory_ref")), _esc(m.get("ticket_id") or ""), _esc(m.get("text")))
        for m in reversed(snap.get("messages") or [])) or "<p class='muted'>No messages yet.</p>"
    activity = "".join(
        "<div><span class='muted'>%s</span> %s %s</div>"
        % (_esc(e.get("kind") or (e.get("payload") or {}).get("kind")),
           _esc(e.get("factory_ref") or (e.get("payload") or {}).get("factory_ref") or "?"),
           _esc(e.get("ticket_id") or (e.get("payload") or {}).get("ticket_id") or ""))
        for e in snap.get("events") or []) or "<p class='muted'>No events yet.</p>"
    online = sum(1 for f in factories if not f.get("stale"))

    # --- the Fleet Manager as its own factory: intake -> fan-out -> gate ---
    _sf_events = snap.get("events") or []
    _sf_trains = {str((e.get("payload") or {}).get("release_train") or "")
                  for e in _sf_events if str(e.get("kind") or (e.get("payload") or {}).get("kind") or "").startswith("release.")}
    _sf_trains.discard("")
    _sf_actions = [a for a in snap.get("actions") or []
                   if str((a.get("actor") or {}).get("id") or "") == "fleet-flow"]
    _sf_targets = {a.get("factory_ref") for a in _sf_actions}
    _sf_filed = [b for b in snap.get("backlog") or []
                 if b.get("created_by") == "fleet-flow" and b.get("ticket_id")]
    # logo embedded so the header wordmark renders even from a snapshot/file view
    try:
        from .board_server import _LOGO_PNG as _logo_png
    except Exception:
        _logo_png = None
    logo_src = ("data:image/png;base64," + base64.b64encode(_logo_png).decode("ascii")) if _logo_png else "/logo.png"
    _sf_stages = [
        ("Intake", len(_sf_events)),
        ("Release trains", len(_sf_trains)),
        ("Fan-out actions", len(_sf_actions)),
        ("Factories reached", len(_sf_targets)),
        ("Filed downstream", len(_sf_filed)),
        ("Manager gate", len(attention_rows)),
    ]
    stepper = "<div class='sfsteps'>" + "<div class='sfarrow'>→</div>".join(
        "<div class='sfstep'><b>%d</b><span>%s</span></div>" % (count, _esc(label))
        for label, count in _sf_stages) + "</div>"

    _epic_rows = ""
    for _ep in snap.get("epics") or []:
        _slice_rows = "".join(
            "<div style='margin:.3rem 0'><span class='fbadge' style='background:%s'>%s</span> "
            "<span class='muted'>%s · lane %s</span> <span class='stagepill stage-%s'>%s</span></div>"
            % (factory_color({"factory_ref": _sl.get("factory_ref")}), _esc(_sl.get("factory_ref")),
               _esc(_sl.get("version") or "unversioned"), _esc(_sl.get("lane") or "—"),
               _esc(_sl.get("stage")), _esc(_sl.get("stage"))) for _sl in _ep.get("slices") or [])
        _gate = "ready to commit" if _ep.get("slices") and all(str(_s.get("stage")) in ("integrated", "done") for _s in _ep.get("slices")) else "blocked (slices not integrated)"
        _epic_rows += ("<div class='card'><b>%s</b> <span class='muted'>train %s · %s</span>"
                       "<p>%s</p><p class='muted'>Done when: %s</p>%s"
                       "<p class='muted'>Gate: %s</p></div>"
                       % (_esc(_ep.get("title")), _esc(_ep.get("train") or "—"), _esc(_ep.get("status")),
                          _esc(_ep.get("description") or ""), _esc(_ep.get("acceptance") or "—"),
                          _slice_rows, _esc(_gate)))
    releases_html = (
        "<div class='card' id='releases'><h2>Releases & epics</h2>"
        "<p class='muted'>Epics are the shared bodies of work; each factory slice walks its "
        "own stages (planning → building → qa → integrated). A slice reaches the gate only "
        "when its QA ticket passes.</p>%s"
        "<form id='epicForm' class='editor'><label>Epic title<input name='title' placeholder='e.g. Checkout payments overhaul' required></label>"
        "<label>Release train<input name='train' placeholder='e.g. 2026.12'></label>"
        "<label>Description<textarea name='description' rows='4' placeholder='What this epic is, for whom, and why now…'></textarea></label>"
        "<label>Done when… (acceptance)<textarea name='acceptance' rows='3' placeholder='Acceptance criteria for the epic as a whole'></textarea></label>"
        "<button>Create epic</button></form>"
        "<form id='sliceForm' class='editor'><label>Epic<select name='epic_id' required>%s</select></label>"
        "<label>Factory<select name='factory_ref' required>%s</select></label>"
        "<label>Version<input name='version' placeholder='e.g. 2.0'></label>"
        "<label>Lane (optional)<input name='lane' placeholder='e.g. 2026.12'></label>"
        "<button>Add slice</button></form>"
        "<h3>Lane shapes</h3>"
        "<form id='shapeForm' class='editor'><label>Shape name<input name='name' required></label>"
        "<label>Lanes (comma-separated)<input name='lanes' placeholder='e.g. 2026.12, QA' required></label>"
        "<button>Save lane shape</button></form>"
        "<div id='shapeApply'></div></div>"
        % ((_epic_rows or "<p class='muted'>No epics yet.</p>"),
           "".join("<option value='%s'>%s</option>" % (_esc(_ep.get("id")), _esc(_ep.get("title"))) for _ep in snap.get("epics") or []),
           "".join("<option value='%s'>%s</option>" % (_esc(_f.get("factory_ref")), _esc(_f.get("factory_ref"))) for _f in factories)))

    header = (
        "<header class='topbar'><img class='logo' src='%s' alt='Circuitry'>"
        "<span class='wordmark'>Fleet Manager</span>"
        "<nav><a href='/'>Flow</a><a href='/attention'>Attention</a>"
        "<a href='/master'>Master board</a><a href='/releases'>Releases</a><a href='/factories'>Factories</a><a href='/board'>Board</a>"
        "<a href='/master#backlog'>Backlog</a><a href='/board#act'>Act</a><a href='/keys'>Keys</a>"
        "<a href='/factories#servers'>Servers</a><a href='/messages'>Messages</a><a href='/activity'>Activity</a></nav>"
        "<span class='topstats'>%d online · %d stale · %d attention · %d backlog</span>"
        "<button type='button' id='syncBtn'>Sync now</button></header>"
        % (logo_src, online, len(factories) - online, len(attention_rows), len(snap.get("backlog") or [])))

    _sections = {
        "flow": "<div class='card' id='flow'><h2>Flow "
                "<button type='button' id='zoomOut'>−</button> <button type='button' id='zoomIn'>+</button></h2>" + graph + legend + "</div>",
        "stepper": "<div class='card'><h2>Super-factory pipeline</h2>"
                   "<p class='muted'>The Fleet Manager is its own factory: factory events in at Intake, "
                   "the configured flow fans releases out to the factories that depend on them, "
                   "and requests that need a human surface in Attention.</p>" + stepper + "</div>",
        "releases": releases_html,
        "attention": "<div class='card' id='attention'><h2>Attention</h2>" + attention + "</div>",
        "master": master_board,
        "act": ("<div class='card' id='act'><h2>Act on a ticket</h2>"
                "<form id='actionForm'><input name='factory_ref' placeholder='factory ref' required> "
                "<input name='ticket_id' placeholder='ticket id' required> "
                "<select name='kind'><option value='ticket.flag'>Flag important</option>"
                "<option value='ticket.reorder'>Move to top</option><option value='ticket.move'>Move to Queued</option>"
                "<option value='ticket.comment'>Comment</option></select> "
                "<input name='text' placeholder='comment / reason'> <button>Send action</button></form></div>"),
        "board": ("<div class='card' id='board'><h2>Manager board</h2>"
                  "<p class='muted'>Drag a card to another lane to move it on its own factory "
                  "(moving into Queued needs that factory's grant). Drop a card on a factory "
                  "below to route it there: unfiled backlog reassigns; filed work becomes a "
                  "handoff proposal, never a silent steal. Click a card for detail.</p>"
                  "<div>Route to: " + route_targets + "</div>"
                  "<div class='lanes hide-empty'>" + "".join(board_cols) + "</div>"
                  "<div id='ticketDrawer' class='drawer' hidden></div>"
                  "<script>window.FLEET_TICKETS=" + _esc(json.dumps(board_tickets_js)) + ";</script></div>"),
        "factories": ("<div class='card' id='factories'><h2>All factories "
                      "<input id='ticketSearch' placeholder='Filter tickets…' size='18'> "
                      "<label class='muted'><input type='checkbox' id='showEmpty'> show empty lanes</label></h2>"
                      + "".join(factory_cards) + "</div>"),
        "backlog": ("<div class='card' id='backlog'><h2>Fleet-owned backlog</h2>" + backlog_rows +
                    "<form id='backlogForm'><input name='factory_ref' placeholder='factory ref' required> "
                    "<input name='title' placeholder='Ticket title' required> <button>Add to backlog</button></form></div>"),
        "messages": ("<div class='card'><h2>Messages</h2>" + messages +
                     "<form id='messageForm'><input name='factory_ref' placeholder='factory ref' required> "
                     "<input name='ticket_id' placeholder='ticket id (optional)'> "
                     "<input name='text' placeholder='Message' required size='40'> <button>Post message</button></form></div>"),
        "keys": ("<div class='card' id='keys'><h2>Keys</h2><table><tr><th>Key</th><th>Factory</th><th>Bound to</th><th>State</th><th></th></tr>"
                 + keys + "</table>"
                 "<form id='keyForm'><input name='factory_id' placeholder='factory id (e.g. backend)' required> "
                 "<label class='muted'><input type='checkbox' name='scope' value='events:write' checked> events:write</label> "
                 "<label class='muted'><input type='checkbox' name='scope' value='tickets:read' checked> tickets:read</label> "
                 "<label class='muted'><input type='checkbox' name='scope' value='inbox:receive' checked> inbox:receive</label> "
                 "<label class='muted'><input type='checkbox' name='scope' value='ticket.flag'> ticket.flag</label> "
                 "<label class='muted'><input type='checkbox' name='scope' value='ticket.reorder'> ticket.reorder</label> "
                 "<label class='muted'><input type='checkbox' name='scope' value='ticket.comment'> ticket.comment</label> "
                 "<label class='muted'><input type='checkbox' name='scope' value='ticket.queue'> ticket.queue (move into Queued)</label> "
                 "<button>Issue key</button></form><pre id='issuedKey'></pre></div>"),
        "servers": ("<div class='card' id='servers'><h2>Add a factory server</h2>"
                    "<form id='serverForm'><input name='url' placeholder='https://factory.example:8000' required size='44'> "
                    "<input name='token' type='password' placeholder='factory key'> "
                    "<input name='board_url' placeholder='board URL (optional, EServer editor)'> "
                    "<button>Add &amp; probe</button></form>"
                    "<table><tr><th>Ref</th><th>URL</th><th>Mode</th><th>Key</th><th></th></tr>" + servers + "</table></div>"),
        "activity": "<div class='card' id='activity'><h2>Activity</h2>" + activity + "</div>",
    }
    _PAGES = {
        "overview": ["flow", "stepper", "attention"],
        "master": ["master", "backlog"],
        "board": ["board", "act"],
        "factories": ["factories", "servers"],
        "releases": ["releases"],
        "messages": ["messages"],
        "keys": ["keys"],
        "activity": ["activity"],
        "attention": ["attention"],
    }
    _want = _PAGES.get(page, _PAGES["overview"])
    return (header + "<div class='wrap'>"
            + "".join(_sections[k] for k in _want)
            + "</div>"
        "<script>"
        "async function postJSON(url,obj){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(obj||{})});if(!r.ok)throw new Error(await r.text());return r.json();}"
        "document.getElementById('syncBtn')?.addEventListener('click',async e=>{e.target.disabled=true;await postJSON('/api/fleet/sync',{});location.reload();});"
        "document.getElementById('serverForm')?.addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);await postJSON('/api/fleet/servers',{url:f.get('url'),token:f.get('token')||undefined,board_url:f.get('board_url')||undefined});location.reload();});"
        "document.getElementById('keyForm')?.addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);const r=await postJSON('/api/fleet/keys',{factory_id:f.get('factory_id'),scopes:f.getAll('scope')});document.getElementById('issuedKey').textContent='Key (shown once): '+r.token+'\\nGive this to the factory operator for its config panel.';});"
        "document.getElementById('backlogForm')?.addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);await postJSON('/api/fleet/backlog',{factory_ref:f.get('factory_ref'),title:f.get('title')});location.reload();});"
        "document.getElementById('messageForm')?.addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);await postJSON('/api/fleet/messages',{factory_ref:f.get('factory_ref'),ticket_id:f.get('ticket_id'),text:f.get('text')});location.reload();});"
        "document.getElementById('actionForm')?.addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);const kind=f.get('kind');const payload=kind==='ticket.flag'?{important:true,pin_to_top:true}:kind==='ticket.reorder'?{pin_to_top:true}:kind==='ticket.move'?{to_list:'Queued',state:'queued'}:{text:f.get('text')};await postJSON('/api/fleet/actions',{factory_ref:f.get('factory_ref'),ticket_id:f.get('ticket_id'),kind,payload});location.reload();});"
        "document.querySelectorAll('[data-revoke]').forEach(b=>b.addEventListener('click',async()=>{if(confirm('Revoke this key? The factory will disconnect.')){await postJSON('/api/fleet/keys/'+encodeURIComponent(b.dataset.revoke)+'/revoke',{});location.reload();}}));"
        "document.querySelectorAll('[data-disable]').forEach(b=>b.addEventListener('click',async()=>{await postJSON('/api/fleet/servers/'+encodeURIComponent(b.dataset.disable)+'/disable',{});location.reload();}));"
        "document.querySelectorAll('[data-remove]').forEach(b=>b.addEventListener('click',async()=>{if(confirm('Remove this factory from the watchlist?')){await postJSON('/api/fleet/servers/'+encodeURIComponent(b.dataset.remove)+'/remove',{});location.reload();}}));"
        "document.querySelectorAll('[data-delbacklog]').forEach(b=>b.addEventListener('click',async()=>{if(confirm('Delete this backlog item?')){await postJSON('/api/fleet/backlog/'+encodeURIComponent(b.dataset.delbacklog)+'/delete',{});location.reload();}}));"
        "document.getElementById('showEmpty')?.addEventListener('change',e=>{document.querySelectorAll('.lanes').forEach(el=>el.classList.toggle('hide-empty',!e.target.checked));});"
        "document.getElementById('ticketSearch')?.addEventListener('input',e=>{const q=e.target.value.toLowerCase();document.querySelectorAll('.factory-card').forEach(card=>{let any=false;card.querySelectorAll('.chip').forEach(ch=>{const hit=!q||ch.textContent.toLowerCase().includes(q);ch.style.display=hit?'':'none';if(hit)any=true;});card.style.display=(!q||any)?'':'none';});});"
        "(function(){const svg=document.getElementById('flowGraph');if(!svg)return;const base=svg.viewBox.baseVal;const bx=base.x,by=base.y,bw=base.width,bh=base.height;let steps=0;const apply=()=>{const scale=Math.pow(1.25,steps);const w=bw/scale,h=bh/scale;svg.setAttribute('viewBox',`${bx+(bw-w)/2} ${by+(bh-h)/2} ${w} ${h}`);};document.getElementById('zoomIn')?.addEventListener('click',()=>{steps=Math.min(8,steps+1);apply();});document.getElementById('zoomOut')?.addEventListener('click',()=>{steps=Math.max(-3,steps-1);apply();});svg.addEventListener('dblclick',()=>{steps=0;apply();});})();document.getElementById('epicForm')?.addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);await postJSON('/api/fleet/epics',{title:f.get('title'),train:f.get('train'),description:f.get('description'),acceptance:f.get('acceptance')});location.reload();});document.getElementById('sliceForm')?.addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);await postJSON('/api/fleet/epics/'+encodeURIComponent(f.get('epic_id'))+'/slices',{factory_ref:f.get('factory_ref'),version:f.get('version'),lane:f.get('lane')});location.reload();});document.getElementById('shapeForm')?.addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);await postJSON('/api/fleet/lane-shapes',{name:f.get('name'),lanes:String(f.get('lanes')).split(',').map(x=>x.trim()).filter(Boolean)});location.reload();});fetch('/api/fleet/snapshot').then(r=>r.json()).then(d=>{document.querySelectorAll('select[name=factory_ref]').forEach(sel=>{(d.factories||[]).forEach(f=>{const o=document.createElement('option');o.value=f.factory_ref;o.textContent=f.factory_ref;sel.appendChild(o);});});}).catch(()=>{});fetch('/api/fleet/snapshot').then(r=>r.json()).then(d=>{const host=document.getElementById('shapeApply');if(!host)return;(d.lane_shapes||[]).forEach(sh=>{const b=document.createElement('button');b.type='button';b.textContent='Apply shape: '+sh.name+' → factories…';b.onclick=async()=>{const refs=prompt('Factory refs (comma-separated, e.g. circuitflow:ios, circuitflow:android)');if(!refs)return;await postJSON('/api/fleet/lane-shapes/'+encodeURIComponent(sh.id)+'/apply',{factory_refs:refs.split(',').map(x=>x.trim()).filter(Boolean)});location.reload();};host.appendChild(b);host.appendChild(document.createTextNode(' '));});}).catch(()=>{});if(window.EventSource){let reloadTimer=null;const es=new EventSource('/api/fleet/stream');let firstFrame=true;es.onmessage=()=>{if(firstFrame){firstFrame=false;return;}if(reloadTimer)return;reloadTimer=setTimeout(()=>location.reload(),800);};}"
        "(function(){const LANE={specs:[\"Specs\",\"queued\"],backlog:[\"Backlog\",\"queued\"],triage:[\"Triage\",\"triage\"],queued:[\"Queued\",\"queued\"],\"in-flight\":[\"in-flight\",\"in-flight\"],review:[\"Review\",\"review\"],done:[\"Approved\",\"done\"],shipped:[\"Shipped\",\"done\"]};"
        "const byId={};(window.FLEET_TICKETS||[]).forEach(t=>byId[t.factory_ref+\"|\"+t.ticket_id]=t);"
        "let drag=null;"
        "const esc=s=>(\"\"+(s==null?\"\":s)).replace(/</g,\"&lt;\");"
        "document.querySelectorAll(\".board-card\").forEach(c=>{"
        "c.addEventListener(\"dragstart\",e=>{drag={factory:c.dataset.factory,ticket:c.dataset.ticket,lane:c.dataset.lane,backlog:c.dataset.backlog};e.dataTransfer.effectAllowed=\"move\";try{e.dataTransfer.setData(\"text/plain\",c.dataset.ticket);}catch(_){}});"
        "c.addEventListener(\"dragend\",()=>{drag=null;document.querySelectorAll(\".dragover\").forEach(x=>x.classList.remove(\"dragover\"));});"
        "c.addEventListener(\"click\",()=>{const t=byId[c.dataset.factory+\"|\"+c.dataset.ticket];if(!t)return;const d=document.getElementById(\"ticketDrawer\");"
        "const trail=(t.trail||[]).map(r=>\"<div class='muted'>\"+esc(r.station||r.event||\"\")+\" \u2014 \"+esc(r.text||r.summary||r.reason||\"\")+\"</div>\").join(\"\");"
        "d.hidden=false;"
        "d.innerHTML=\"<b>\"+esc(t.title)+\"</b> <span class='muted'>\"+esc(t.factory_ref)+\" \u00b7 \"+esc(t.ticket_id)+\" \u00b7 \"+esc(t.state)+\"</span><p>\"+esc(t.notes)+\"</p><div>\"+trail+\"</div>\""
        "+\"<button type='button' id='drawerFlag'>Flag important</button> <button type='button' id='drawerQueue'>Move to Queued</button> \""
        "+\"<button type='button' id='drawerEdit'>Edit title/notes</button> <a class='openbtn' target='_blank' href='\"+esc(t.board_url||\"#\")+\"/?selected=\"+encodeURIComponent(t.ticket_id)+\"'>Open on factory board \u2197</a>\";"
        "document.getElementById(\"drawerFlag\").onclick=async()=>{await postJSON(\"/api/fleet/actions\",{factory_ref:t.factory_ref,ticket_id:t.ticket_id,kind:\"ticket.flag\",payload:{important:true,pin_to_top:true}});location.reload();};"
        "document.getElementById(\"drawerQueue\").onclick=async()=>{await postJSON(\"/api/fleet/actions\",{factory_ref:t.factory_ref,ticket_id:t.ticket_id,kind:\"ticket.move\",payload:{to_list:\"Queued\",state:\"queued\"}});location.reload();};"
        "document.getElementById(\"drawerEdit\").onclick=async()=>{const title=prompt(\"Title\",t.title);if(title==null)return;const notes=prompt(\"Notes\",t.notes||\"\");if(notes==null)return;await postJSON(\"/api/fleet/actions\",{factory_ref:t.factory_ref,ticket_id:t.ticket_id,kind:\"ticket.update\",payload:{title:title,notes:notes}});location.reload();};"
        "d.scrollIntoView({behavior:\"smooth\",block:\"nearest\"});});});"
        "document.querySelectorAll(\".drop-lane\").forEach(col=>{"
        "col.addEventListener(\"dragover\",e=>{if(!drag)return;e.preventDefault();col.classList.add(\"dragover\");});"
        "col.addEventListener(\"dragleave\",()=>col.classList.remove(\"dragover\"));"
        "col.addEventListener(\"drop\",async e=>{e.preventDefault();col.classList.remove(\"dragover\");if(!drag)return;const lane=col.dataset.lane;"
        "if(lane===drag.lane||lane===\"shipped\"){drag=null;return;}"
        "const m=LANE[lane]||[lane,lane];"
        "await postJSON(\"/api/fleet/actions\",{factory_ref:drag.factory,ticket_id:drag.ticket,kind:\"ticket.move\",payload:{to_list:m[0],state:m[1]}});"
        "drag=null;location.reload();});});"
        "document.querySelectorAll(\".route-target\").forEach(rt=>{"
        "rt.addEventListener(\"dragover\",e=>{if(!drag)return;e.preventDefault();rt.classList.add(\"dragover\");});"
        "rt.addEventListener(\"dragleave\",()=>rt.classList.remove(\"dragover\"));"
        "rt.addEventListener(\"drop\",async e=>{e.preventDefault();rt.classList.remove(\"dragover\");if(!drag)return;const target=rt.dataset.target;const t=byId[drag.factory+\"|\"+drag.ticket];"
        "if(drag.backlog){await postJSON(\"/api/fleet/backlog/\"+encodeURIComponent(drag.backlog)+\"/assign\",{factory_ref:target});}"
        "else{await postJSON(\"/api/fleet/backlog\",{factory_ref:target,title:(t?t.title:\"ticket\")+\" (from \"+drag.factory+\")\",notes:\"Handoff proposed from \"+drag.factory+\" ticket \"+drag.ticket});"
        "await postJSON(\"/api/fleet/actions\",{factory_ref:drag.factory,ticket_id:drag.ticket,kind:\"ticket.comment\",payload:{text:\"Handoff proposed to \"+target+\" via Fleet Manager board\"}});}"
        "drag=null;location.reload();});});})();"
        "(function(){const post=async(u,o)=>{const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(o||{})});if(!r.ok)throw new Error(await r.text());return r.json();};"
        "const laneState=l=>(l==='backlog'||l==='specs'||l==='queued')?'queued':l;"
        "let dragId=null;"
        "document.querySelectorAll('.fm-card').forEach(c=>{"
        "c.addEventListener('dragstart',e=>{dragId=c.dataset.fm;try{e.dataTransfer.setData('text/plain',dragId);}catch(_){}});"
        "c.addEventListener('click',e=>{if(e.target.tagName==='BUTTON')return;const t=(window.FM_BOARD||[]).find(x=>x.id===c.dataset.fm);if(!t)return;const title=prompt('Title',t.title);if(title==null)return;const notes=prompt('Notes',t.notes||'');if(notes==null)return;post('/api/fleet/board/'+encodeURIComponent(t.id)+'/update',{title:title,notes:notes}).then(()=>location.reload());});});"
        "document.querySelectorAll('.fm-lane').forEach(col=>{"
        "col.addEventListener('dragover',e=>{if(dragId){e.preventDefault();col.classList.add('dragover');}});"
        "col.addEventListener('dragleave',()=>col.classList.remove('dragover'));"
        "col.addEventListener('drop',async e=>{e.preventDefault();col.classList.remove('dragover');if(!dragId)return;const lane=col.dataset.fmlane;await post('/api/fleet/board/'+encodeURIComponent(dragId)+'/move',{to_list:lane,to_state:laneState(lane)});dragId=null;location.reload();});});"
        "document.querySelectorAll('[data-fmadvance]').forEach(b=>b.addEventListener('click',async()=>{const lane=b.dataset.next;await post('/api/fleet/board/'+encodeURIComponent(b.dataset.fmadvance)+'/move',{to_list:lane,to_state:laneState(lane)});location.reload();}));"
        "document.querySelectorAll('[data-fmedit]').forEach(b=>b.addEventListener('click',async()=>{const t=(window.FM_BOARD||[]).find(x=>x.id===b.dataset.fmedit);const title=prompt('Title',t?t.title:'');if(title==null)return;const notes=prompt('Notes',t?t.notes||'':'');if(notes==null)return;await post('/api/fleet/board/'+encodeURIComponent(b.dataset.fmedit)+'/update',{title:title,notes:notes});location.reload();}));"
        "document.getElementById('fmNewForm')?.addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);await post('/api/fleet/board/tickets',{title:f.get('title'),kind:f.get('kind'),list:f.get('list'),notes:f.get('notes'),labels:String(f.get('labels')||'').split(',').map(x=>x.trim()).filter(Boolean)});location.reload();});})();"
        "</script>")
