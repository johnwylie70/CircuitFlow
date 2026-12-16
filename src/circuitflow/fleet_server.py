"""The Fleet Manager server — one watched estate of factories.

`FleetManager` is the declaration (`from circuitflow import FleetManager`);
`FleetServer` is the served interface, in the same stdlib, single-process
spirit as the factory board. The console is a client-rendered shell
(`fleet_ui.py` + assets/fleet/app.js) over the JSON API: one snapshot
endpoint feeds every page (overview map, attention, the fleet board,
specs & backlog, releases, factories, messages, activity, keys), and the
machine API factories use (enroll, heartbeat, event ingest, pending
actions) sits beside it.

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
from . import fleet_ui
from .debuglog import get_logger
from .fleet import (DEFAULT_SCOPES, MANAGER_REF, PROTOCOL, FleetError, RemoteFactory,
                    key_digest, new_factory_key, normalise_peer, review_lane_name, slugify)

_log = get_logger("fleet")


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
                CREATE TABLE IF NOT EXISTS reviews (
                  review_id TEXT PRIMARY KEY, sender_ref TEXT, origin_ticket_id TEXT,
                  receiver_ref TEXT, lane TEXT, review_ticket_id TEXT, deploy TEXT,
                  status TEXT, created_at REAL, granted_at REAL, reason TEXT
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

    # -- reviews (cross-factory approval requests) --------------------------------
    def add_review(self, sender_ref: str, origin_ticket_id: str, receiver_ref: str,
                   lane: str, deploy: Optional[List[str]] = None,
                   review_ticket_id: str = "") -> Dict[str, Any]:
        rid = "RV-%s" % uuid.uuid4().hex[:8]
        self._exec(
            "INSERT INTO reviews(review_id,sender_ref,origin_ticket_id,receiver_ref,lane,"
            "review_ticket_id,deploy,status,created_at,granted_at,reason) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (rid, sender_ref, origin_ticket_id, receiver_ref, lane, review_ticket_id,
             json.dumps(deploy or []), "pending", time.time(), None, ""))
        return self.get_review(rid) or {"review_id": rid}

    def get_review(self, review_id: str) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM reviews WHERE review_id=?", (review_id,))
        if row:
            row["deploy"] = json.loads(row.get("deploy") or "[]")
        return row

    def list_reviews(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM reviews"
        args: tuple = ()
        if status:
            sql += " WHERE status=?"
            args = (status,)
        sql += " ORDER BY created_at DESC"
        rows = self._rows(sql, args)
        for r in rows:
            r["deploy"] = json.loads(r.get("deploy") or "[]")
        return rows

    def review_by_origin(self, sender_ref: str, origin_ticket_id: str) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM reviews WHERE sender_ref=? AND origin_ticket_id=?",
                        (sender_ref, origin_ticket_id))
        if row:
            row["deploy"] = json.loads(row.get("deploy") or "[]")
        return row

    def set_review_ticket(self, sender_ref: str, origin_ticket_id: str, ticket_id: str) -> None:
        self._exec("UPDATE reviews SET review_ticket_id=? WHERE sender_ref=? AND origin_ticket_id=?",
                   (ticket_id, sender_ref, origin_ticket_id))

    def set_review_status(self, review_id: str, status: str, reason: str = "") -> None:
        self._exec("UPDATE reviews SET status=?, granted_at=?, reason=? WHERE review_id=?",
                   (status, time.time() if status in ("granted", "rejected") else None,
                    reason, review_id))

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
                self._scan_reviews(ref, tickets)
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
            kind = str(event.get("kind") or "")
            if kind == "review.requested":
                self._route_review(factory_ref, event)
            elif kind == "ticket.done":
                self._maybe_grant_from_event(factory_ref, event)
            self._evaluate_flow(factory_ref, event)
        return fresh

    # -- reviews: route a request up, grant down -----------------------------------
    def _route_review(self, sender_ref: str, event: Dict[str, Any]) -> None:
        """A factory parked a ticket for external approval. Route the review
        to its peer: a connected factory receives it on its seeded review
        lane; an unrouted peer — or the Fleet Manager itself — lands on the
        manager's own board in a lane named for the sender."""
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        peer = normalise_peer(event.get("peer") or payload.get("peer"))
        origin = str(event.get("ticket_id") or payload.get("ticket_id") or "")
        if not peer or not origin:
            return
        lane = str(event.get("lane") or payload.get("lane") or "")
        sender = self.store.get_factory(sender_ref) or {}
        origin_ticket = None
        for t in ((sender.get("snapshot") or {}).get("tickets") or []):
            if str(t.get("id")) == origin:
                origin_ticket = t
                break
        title = str((origin_ticket or {}).get("title") or "") or ("Review: %s" % origin)
        notes = str((origin_ticket or {}).get("notes") or "")
        known = {f["factory_ref"] for f in self.store.list_factories()}
        if peer == MANAGER_REF or peer not in known:
            declared = ""
            for rel in ((sender.get("snapshot") or {}).get("info") or {}).get("relationships") or []:
                if (rel.get("kind") == "review"
                        and normalise_peer(rel.get("peer")) == MANAGER_REF and rel.get("lane")):
                    declared = str(rel["lane"])
                    break
            lane = lane or declared or "review:%s" % sender_ref.split(":")[-1]
            ticket = self.store.create_board_ticket(
                title, "ticket", lane,
                "Sent for review by %s (ticket %s)." % (sender_ref, origin),
                ["review"], fleet={"review": True,
                                   "origin": {"factory_ref": sender_ref, "ticket_id": origin}})
            self.store.add_review(sender_ref, origin, MANAGER_REF, lane, None,
                                  review_ticket_id=str(ticket["id"]))
            return
        receiver = self.store.get_factory(peer) or {}
        info = (receiver.get("snapshot") or {}).get("info") or {}
        lane = lane or review_lane_name(info, sender_ref)
        deploy = None
        for edge in (self.store.get_flow().get("edges") or []):
            if (str(edge.get("from") or "") in (sender_ref, sender_ref.split(":")[-1])
                    and str(edge.get("to") or "") in (peer, peer.split(":")[-1])
                    and edge.get("deploy")):
                deploy = edge["deploy"] if isinstance(edge["deploy"], list) else [edge["deploy"]]
                break
        self.store.add_review(sender_ref, origin, peer, lane, deploy)
        self.create_action(peer, "ticket.review", "", {
            "from_ref": sender_ref,
            "origin": {"factory_ref": sender_ref, "ticket_id": origin},
            "title": title, "notes": notes, "lane": lane,
            "deploy": deploy, "labels": ["review"],
        }, actor={"id": "fleet-manager", "via": "fleet-manager"})

    def _maybe_grant_from_event(self, receiver_ref: str, event: Dict[str, Any]) -> None:
        ticket_id = str(event.get("ticket_id") or "")
        if not ticket_id:
            return
        for review in self.store.list_reviews("pending"):
            if review.get("receiver_ref") == receiver_ref and str(review.get("review_ticket_id") or "") == ticket_id:
                self._grant_review(review, receiver_ref)

    def _grant_review(self, review: Dict[str, Any], approver: str) -> None:
        """The receiver granted: the sender's parked ticket becomes done with
        provenance, its release then-steps run (deploying where the designed
        flow sends it), and downstream edges keyed on the approval fire."""
        if str(review.get("status") or "") != "pending":
            return
        self.store.set_review_status(str(review["review_id"]), "granted")
        sender_ref, origin = str(review["sender_ref"]), str(review["origin_ticket_id"])
        self.create_action(sender_ref, "ticket.comment", origin,
                           {"text": "Approved by %s via Fleet Manager (review lane %s)."
                                    % (approver, review.get("lane") or "")},
                           actor={"id": "fleet-manager", "via": "fleet-manager"})
        self.create_action(sender_ref, "ticket.move", origin, {"to_state": "done", "to_list": ""},
                           actor={"id": approver, "via": "fleet-manager"})
        self.create_action(sender_ref, "release.trigger", origin,
                           {"ticket_id": origin, "deploy_targets": review.get("deploy") or []},
                           actor={"id": "fleet-manager", "via": "fleet-manager"})
        self._evaluate_flow(sender_ref, {"kind": "review.approved", "ticket_id": origin})

    def _scan_reviews(self, factory_ref: str, tickets: List[Dict[str, Any]]) -> None:
        """Mirror-side review tracking: record the receiver ticket id when the
        review action landed, and settle reviews whose ticket moved (done =
        granted elsewhere, triage = rejected)."""
        for t in tickets:
            prov = t.get("fleet") if isinstance(t.get("fleet"), dict) else {}
            origin = prov.get("origin") if isinstance(prov.get("origin"), dict) else {}
            if not prov.get("review") or not origin:
                continue
            review = self.store.review_by_origin(str(prov.get("from_ref") or ""),
                                                 str(origin.get("ticket_id") or ""))
            if review is None or review.get("receiver_ref") != factory_ref:
                continue
            if not review.get("review_ticket_id") and t.get("id"):
                self.store.set_review_ticket(str(review["sender_ref"]),
                                             str(review["origin_ticket_id"]), str(t["id"]))
                review = self.store.get_review(str(review["review_id"])) or review
            state = str(t.get("state") or "").lower()
            if state == "done":
                self._grant_review(review, factory_ref)
            elif state in ("triage",) and str(review.get("status") or "") == "pending":
                self.store.set_review_status(str(review["review_id"]), "rejected",
                                             "receiver moved the review ticket to %s" % state)
                self.create_action(str(review["sender_ref"]), "ticket.comment",
                                   str(review["origin_ticket_id"]),
                                   {"text": "Review rejected by %s (moved to %s)." % (factory_ref, state)},
                                   actor={"id": "fleet-manager", "via": "fleet-manager"})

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
                    "trail": [r for r in (event.get("trail") or []) if isinstance(r, dict)],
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
        if str(action.get("kind") or "") == "ticket.review" and ticket.get("id"):
            payload = action.get("payload") if isinstance(action.get("payload"), dict) else {}
            origin = payload.get("origin") if isinstance(payload.get("origin"), dict) else {}
            self.store.set_review_ticket(str(payload.get("from_ref") or ""),
                                         str(origin.get("ticket_id") or ""), str(ticket["id"]))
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

    def move_board_ticket(self, tid: str, to_list: str, to_state: str,
                          approver: str = "fleet-manager") -> Optional[Dict[str, Any]]:
        """Move a manager-board ticket; granting done on a review ticket is
        the manager's approval act — it releases the sender's parked ticket
        and the designed flow downstream."""
        ticket = self.store.move_board_ticket(tid, to_list, to_state)
        if ticket and str(to_state or to_list).lower() == "done":
            meta = ticket.get("fleet") if isinstance(ticket.get("fleet"), dict) else {}
            origin = meta.get("origin") if isinstance(meta.get("origin"), dict) else {}
            if meta.get("review") and origin:
                review = self.store.review_by_origin(str(origin.get("factory_ref") or ""),
                                                     str(origin.get("ticket_id") or ""))
                if review and review.get("receiver_ref") == MANAGER_REF:
                    self._grant_review(review, approver)
        return ticket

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
            "reviews": self.store.list_reviews(),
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
                    query = parse_qs(urlparse(self.path).query)
                    self._send(200, fleet_ui.login_html(next_url=(query.get("next") or [""])[0]))
                    return
                if path == "/assets/fleet/app.css":
                    self._send(200, fleet_ui.css(), "text/css; charset=utf-8")
                    return
                if path == "/assets/fleet/app.js":
                    self._send(200, fleet_ui.js(), "text/javascript; charset=utf-8")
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
                    def _summary(snap):
                        # Counts, not content: any change the console should
                        # notice moves one of these numbers.
                        return {
                            "attention": len(snap.get("attention") or []),
                            "factories": len(snap.get("factories") or []),
                            "events": len(snap.get("events") or []),
                            "board": len(snap.get("board") or []),
                            "backlog": len(snap.get("backlog") or []),
                            "messages": len(snap.get("messages") or []),
                            "epics": len(snap.get("epics") or []),
                            "actions": len(snap.get("actions") or []),
                            "pending_actions": sum(1 for a in snap.get("actions") or [] if a.get("status") == "pending"),
                        }
                    try:
                        last = json.dumps(_summary(manager.snapshot()), sort_keys=True)
                    except Exception:
                        last = None
                    try:
                        while not server._stop.is_set():
                            summary = _summary(manager.snapshot())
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
                # The console shell carries no fleet data — every route serves
                # the same document and the client renders from the snapshot
                # API, which enforces auth on its own. Unauthenticated visitors
                # get the shell; the first API call redirects them to /login.
                _console_routes = {"/", "/attention", "/board", "/specs", "/master",
                                   "/releases", "/factories", "/messages", "/activity", "/keys"}
                if path in _console_routes:
                    self._send(200, fleet_ui.shell_html(name=manager.name, version=_VERSION))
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
                        self._send(401, fleet_ui.login_html("Wrong password.",
                                                            next_url=str(body.get("next") or "")))
                        return
                    token = secrets.token_hex(16)
                    with server._lock:
                        server._sessions[token] = role
                    dest = str(body.get("next") or "")
                    if not (dest.startswith("/") and not dest.startswith("//")):
                        dest = "/"
                    self._send(302, "")
                    self.send_header("Location", dest)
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
                    elif path.startswith("/api/fleet/servers/") and path.endswith("/enable"):
                        ref = unquote_id(path[len("/api/fleet/servers/"):-len("/enable")])
                        server.store.set_factory_enabled(ref, True)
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
                        ticket = manager.move_board_ticket(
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
