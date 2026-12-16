"""Fleet protocol — many factories, one Fleet Manager.

The wire contract between a factory (a long-lived plant with a served
board) and the Fleet Manager that watches it:

- every factory *declares* a fleet identity (`factory(fleet={...})`) and
  serves `/api/fleet/info` (descriptor + lane counts), `/api/fleet/events`
  (the lifecycle log), `/api/fleet/tickets` (the machine read), and
  `/api/fleet/inbox` + `/api/fleet/actions` (how the Fleet Manager files
  tickets and acts on the board, using the factory's own issued key —
  one key per factory, presented in both directions);
- the Fleet Manager (`FleetManager`, served by `fleet_server.FleetServer`)
  issues those keys, polls factories, dedupes their events, evaluates the
  configured flow, and queues actions for factories that are offline
  (delivered when the factory next polls, which is how a factory behind
  NAT or on a laptop participates).

Payloads are plain dicts, stdlib only. A ticket filed from another
factory always lands in Backlog with provenance and an idempotency key
(`from_ref` + `external_id`); actions (`ticket.move` / `ticket.flag` /
`ticket.reorder` / `ticket.comment` / `ticket.create` / `message.post`)
are applied idempotently against the board by the owning plant.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

PROTOCOL = 1

EXECUTIONS = ("autonomous", "manned", "hybrid", "qa")
_EXECUTION_ALIASES = {"unmanned": "autonomous", "machine": "autonomous",
                      "human": "manned", "team": "manned", "test": "qa", "testing": "qa"}

#: What a factory does with work it sends to a peer. ``review`` parks the
#: sender's ticket until the receiver grants it done on their review lane;
#: the others file or announce. ``fleet:manager`` is the reserved peer ref
#: for the Fleet Manager itself (the enterprise approval gate).
RELATIONSHIP_KINDS = ("review", "handoff", "notify", "file")
MANAGER_REF = "fleet:manager"
_MANAGER_ALIASES = {"manager", "fleet", "fleet:manager", "head-office", "head office"}


def normalise_peer(peer: Any) -> str:
    """One peer reference: short ids gain the circuitflow namespace; the
    manager's aliases collapse to the reserved ``fleet:manager`` ref."""
    ref = str(peer if isinstance(peer, str) else
              (peer.get("ref") or peer.get("id") or peer.get("peer") or ""))
    low = ref.strip().lower()
    if low in _MANAGER_ALIASES:
        return MANAGER_REF
    if not ref:
        return ""
    return ref if ":" in ref else "circuitflow:%s" % ref


def normalise_relationships(entries: Any) -> List[Dict[str, Any]]:
    """Declared inter-factory relationships, the well-known shape every
    dialect emits: ``{peer, kind, on?, lane?, deploy?}``.

    - ``peer``   who receives (factory ref or ``fleet:manager``);
    - ``kind``   review | handoff | notify | file;
    - ``on``     the sender event that triggers it (review defaults to
      ``done`` — the pass parks until the receiver grants);
    - ``lane``   the receiver-side lane name the artifact lands in
      (review relationships seed a board lane with this name);
    - ``deploy`` deploy targets this relationship's releases travel to,
      overriding the sender factory's own ``deploy`` default.
    """
    out: List[Dict[str, Any]] = []
    for raw in (entries or []):
        if isinstance(raw, str):
            raw = {"peer": raw}
        if not isinstance(raw, dict):
            continue
        peer = normalise_peer(raw.get("peer") or raw.get("ref") or raw.get("id"))
        if not peer:
            continue
        kind = str(raw.get("kind") or "review").lower()
        if kind not in RELATIONSHIP_KINDS:
            kind = "review"
        rel: Dict[str, Any] = {"peer": peer, "kind": kind,
                               "on": str(raw.get("on") or ("done" if kind == "review" else ""))}
        if raw.get("lane"):
            rel["lane"] = str(raw["lane"])
        deploy = raw.get("deploy")
        if isinstance(deploy, str):
            deploy = [deploy]
        if isinstance(deploy, list) and deploy:
            rel["deploy"] = [str(d) for d in deploy if str(d).strip()]
        out.append(rel)
    return out


def review_lane_name(receiver: Optional[Dict[str, Any]], sender_ref: str) -> str:
    """The receiver-side lane a review from ``sender_ref`` lands in: the
    receiver's declared lane for that peer, else a named-by-sender lane."""
    for rel in (receiver or {}).get("relationships") or []:
        if rel.get("kind") == "review" and normalise_peer(rel.get("peer")) == normalise_peer(sender_ref):
            if rel.get("lane"):
                return str(rel["lane"])
    return "Review from %s" % str(sender_ref).split(":")[-1]


def resolve_deploy_targets(fleet_config: Optional[Dict[str, Any]],
                           ticket: Optional[Dict[str, Any]] = None) -> List[str]:
    """Where this factory's releases push: a per-ticket override carried on
    the filed ticket's fleet metadata (an edge-level ``deploy`` from the
    designed flow) wins over the factory's own ``deploy`` default."""
    prov = (ticket or {}).get("fleet") if isinstance((ticket or {}).get("fleet"), dict) else {}
    override = prov.get("deploy")
    if isinstance(override, str):
        override = [override]
    if isinstance(override, list) and override:
        return [str(d) for d in override if str(d).strip()]
    cfg = fleet_config or {}
    deploy = cfg.get("deploy")
    if isinstance(deploy, str):
        deploy = [deploy]
    return [str(d) for d in (deploy or []) if str(d).strip()]

#: Scopes a factory key is issued with by default. `ticket.queue` is
#: deliberately absent: moving work into Queued (which an autonomous
#: plant will claim) is opt-in per factory. `ticket.move` is present:
#: ordinary lane moves (Triage, Backlog, the gates, the grant's done)
#: are normal manager operations — only the Queued entry needs a grant.
DEFAULT_SCOPES = ("events:write", "tickets:read", "inbox:receive",
                  "ticket.comment", "ticket.flag", "ticket.reorder",
                  "ticket.move")
QUEUE_SCOPE = "ticket.queue"

ACTION_SCOPES = {
    "ticket.create": "inbox:receive",
    "ticket.review": "inbox:receive",
    "ticket.move": "ticket.move",
    "ticket.flag": "ticket.flag",
    "ticket.reorder": "ticket.reorder",
    "ticket.comment": "ticket.comment",
    "message.post": "ticket.comment",
    "ticket.update": "ticket.comment",
}


class FleetError(RuntimeError):
    """A fleet HTTP call failed; carries the status and body when known."""

    def __init__(self, message: str, *, status: Optional[int] = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


def slugify(value: Any) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return slug or "factory"


def normalise_fleet_config(config: Optional[Dict[str, Any]], default_name: str = "") -> Dict[str, Any]:
    """The declaration-side fleet identity. Code supplies the defaults;
    the board panel / Fleet Manager enrollment may override operational
    fields at runtime (see BoardServer's fleet connection)."""
    raw = dict(config or {})
    execution = str(raw.get("execution") or raw.get("mode") or "autonomous").lower()
    execution = _EXECUTION_ALIASES.get(execution, execution)
    if execution not in EXECUTIONS:
        execution = "autonomous"
    factory_id = str(raw.get("id") or raw.get("factory_id") or slugify(default_name) or "factory")
    return {
        "id": factory_id,
        "system": str(raw.get("system") or factory_id),
        "execution": execution,
        "tags": [str(t) for t in (raw.get("tags") or [])],
        "allow_fleet_queue": bool(raw.get("allow_fleet_queue", raw.get("allowFleetQueue", False))),
        "allow_local_backlog_edit": bool(raw.get("allow_local_backlog_edit",
                                                  raw.get("allowLocalBacklogEdit", True))),
        "owns_backlog": bool(raw.get("owns_backlog", raw.get("ownsBacklog", False))),
        "peers": [
            ({"id": str(p.get("id") or p.get("ref") or "").split(":")[-1],
              "ref": str(p.get("ref") or ("circuitflow:%s" % str(p.get("id") or "").split(":")[-1])),
              "url": str(p.get("url") or ""),
              "token_env": str(p.get("token_env") or p.get("tokenEnv") or "")}
             if isinstance(p, dict) else str(p))
            for p in (raw.get("peers") or [])
        ],
        "relationships": normalise_relationships(raw.get("relationships")),
        "deploy": [str(d) for d in
                   (([raw["deploy"]] if isinstance(raw.get("deploy"), str)
                     else (raw.get("deploy") or []))) if str(d).strip()],
    }


def factory_ref(config: Dict[str, Any]) -> str:
    return "circuitflow:%s" % config.get("id", "factory")


def key_digest(token: str) -> str:
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def new_factory_key(factory_id: str) -> str:
    return "ffk_%s_%s" % (slugify(factory_id), secrets.token_urlsafe(24))


def lane_counts(board: Any) -> Dict[str, Any]:
    tickets = board.list()
    by_state: Dict[str, int] = {}
    by_list: Dict[str, int] = {}
    for t in tickets:
        by_state[str(t.get("state") or "queued")] = by_state.get(str(t.get("state") or "queued"), 0) + 1
        lst = str(t.get("list") or t.get("state") or "queued")
        by_list[lst] = by_list.get(lst, 0) + 1
    return {"total": len(tickets), "by_state": by_state, "by_list": by_list}


def fleet_info(board: Any, config: Dict[str, Any], *, running: bool = False,
               paused: bool = False, url: Optional[str] = None,
               version: str = "") -> Dict[str, Any]:
    return {
        "protocol": PROTOCOL,
        "runtime": "circuitflow",
        "factory_ref": factory_ref(config),
        "id": config.get("id"),
        "name": config.get("system") or config.get("id"),
        "system": config.get("system"),
        "execution": config.get("execution", "autonomous"),
        "tags": list(config.get("tags") or []),
        "relationships": list(config.get("relationships") or []),
        "deploy": list(config.get("deploy") or []),
        "url": url,
        "running": bool(running),
        "paused": bool(paused),
        "version": version,
        "lane_counts": lane_counts(board),
        "capabilities": {
            "events": True, "inbox": True, "actions": True,
            "queue_from_fleet": bool(config.get("allow_fleet_queue")),
        },
    }


class FleetEventLog:
    """The factory-side lifecycle log the Fleet Manager polls."""

    def __init__(self, limit: int = 2000) -> None:
        self._lock = threading.Lock()
        self._events: List[Dict[str, Any]] = []
        self._seq = 0
        self._limit = limit

    def append(self, kind: str, ticket_id: Optional[str] = None, **payload: Any) -> Dict[str, Any]:
        with self._lock:
            self._seq += 1
            event = {
                "event_id": str(uuid.uuid4()),
                "seq": self._seq,
                "kind": str(kind),
                "ticket_id": ticket_id,
                "at": time.time(),
                **payload,
            }
            self._events.append(event)
            if len(self._events) > self._limit:
                self._events = self._events[-self._limit:]
            return dict(event)

    def since(self, seq: int = 0, limit: int = 500) -> Dict[str, Any]:
        with self._lock:
            events = [dict(e) for e in self._events if e["seq"] > seq]
            head = self._seq
        return {"events": events[:limit], "seq": head}

    @property
    def head(self) -> int:
        with self._lock:
            return self._seq


# -- inbox (another factory / the Fleet Manager files a ticket here) ---------

def _apply_review_request(board: Any, payload: Dict[str, Any],
                          actor: Dict[str, Any]) -> Dict[str, Any]:
    """Land a review request on the receiver's review lane. Idempotent on
    (from_ref, origin ticket): a replay returns the existing review ticket.
    Granting done on this ticket is how the receiver approves the sender's
    parked ticket (the Fleet Manager routes the grant back down)."""
    origin = payload.get("origin") if isinstance(payload.get("origin"), dict) else {}
    from_ref = str(payload.get("from_ref") or origin.get("factory_ref") or "")
    origin_id = str(origin.get("ticket_id") or payload.get("ticket_id") or "")
    title = str(payload.get("title") or "").strip()
    if not title:
        return {"status": "rejected", "reason": "ticket.review needs a title"}
    lane = str(payload.get("lane") or "").strip() or "Review"
    for existing in board.list():
        prov = existing.get("fleet") if isinstance(existing.get("fleet"), dict) else {}
        origin_meta = prov.get("origin") if isinstance(prov.get("origin"), dict) else {}
        if prov.get("from_ref") == from_ref and origin_meta.get("ticket_id") == origin_id:
            return {"status": "applied", "ticket": existing, "deduped": True}
    ticket: Dict[str, Any] = {
        "id": "T-%s" % uuid.uuid4().hex[:8],
        "title": title,
        "kind": "ticket",
        "list": lane,
        "state": "queued",
        "labels": [str(x) for x in (payload.get("labels") or [])],
        "fleet": {
            "from_ref": from_ref,
            "external_id": str(payload.get("external_id") or uuid.uuid4()),
            "origin": {"factory_ref": from_ref, "ticket_id": origin_id},
            "review": True,
            "actor": str(actor.get("id") or actor.get("ref") or "fleet-manager"),
            "received_at": time.time(),
        },
        "trail": [{"event": "fleet.review_request", "from": from_ref,
                   "origin_ticket": origin_id, "lane": lane, "at": time.time()}],
    }
    if payload.get("notes"):
        ticket["notes"] = str(payload["notes"])
    deploy = payload.get("deploy")
    if isinstance(deploy, str):
        deploy = [deploy]
    if isinstance(deploy, list) and deploy:
        ticket["fleet"]["deploy"] = [str(d) for d in deploy if str(d).strip()]
    return {"status": "applied", "ticket": board.add(ticket), "deduped": False}


def _normalise_dep(dep: Any) -> Any:
    if isinstance(dep, dict):
        return {"factory_ref": str(dep.get("factory_ref") or dep.get("factory") or ""),
                "ticket_id": str(dep.get("ticket_id") or dep.get("ticket") or "")}
    return str(dep)


def validate_inbox_message(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("inbox message must be a JSON object")
    ticket = raw.get("ticket")
    if not isinstance(ticket, dict):
        raise ValueError("inbox message needs a ticket object")
    title = str(ticket.get("title") or "").strip()
    if not title:
        raise ValueError("inbox ticket needs a title")
    kind = str(ticket.get("kind") or "ticket").lower()
    if kind not in ("ticket", "spec"):
        raise ValueError("inbox ticket kind must be ticket or spec")
    target = str(raw.get("target_list") or raw.get("targetList") or "Backlog")
    if target.lower() not in ("backlog",):
        raise ValueError("fleet filings always land in Backlog (got %r)" % target)
    frm = raw.get("from") if isinstance(raw.get("from"), dict) else {}
    from_ref = str(raw.get("from_ref") or frm.get("ref") or frm.get("factory_ref") or "fleet:unknown")
    external_id = str(raw.get("external_id") or raw.get("externalId") or raw.get("message_id") or "")
    if not external_id:
        external_id = str(uuid.uuid4())
    hops = int(raw.get("hops") or 0)
    if hops > 8:
        raise ValueError("fleet message hop limit exceeded (8)")
    return {
        "from_ref": from_ref,
        "external_id": external_id,
        "message_id": str(raw.get("message_id") or external_id),
        "kind": kind,
        "title": title,
        "notes": str(ticket.get("notes") or ""),
        "labels": [str(x) for x in (ticket.get("labels") or [])],
        "depends_on": [_normalise_dep(d) for d in (ticket.get("depends_on") or ticket.get("dependsOn") or [])],
        "hops": hops,
        # The sender's pass/hop-level tail (the contract's wire tail): journey
        # rows, not station-level rows. Seeded onto the filed ticket as arrived
        # rows; empty when the sender carried none.
        "trail": [r for r in (raw.get("trail") or []) if isinstance(r, dict)],
    }


def _find_filed(board: Any, from_ref: str, external_id: str) -> Optional[Dict[str, Any]]:
    for t in board.list():
        prov = t.get("fleet") if isinstance(t.get("fleet"), dict) else {}
        if prov.get("from_ref") == from_ref and prov.get("external_id") == external_id:
            return t
    return None


def file_remote_ticket(board: Any, raw: Any) -> Dict[str, Any]:
    """Apply an inbox message to a board. Idempotent on
    (`from_ref`, `external_id`): a replay returns the existing ticket with
    ``deduped: True`` instead of filing a twin."""
    msg = validate_inbox_message(raw)
    existing = _find_filed(board, msg["from_ref"], msg["external_id"])
    if existing is not None:
        return {"ticket": existing, "deduped": True}
    ticket: Dict[str, Any] = {
        "id": "T-%s" % uuid.uuid4().hex[:8],
        "title": msg["title"],
        "kind": msg["kind"],
        "list": "Backlog",
        "state": "queued",
        "labels": msg["labels"],
        "depends_on": msg["depends_on"],
        "fleet": {
            "from_ref": msg["from_ref"],
            "external_id": msg["external_id"],
            "message_id": msg["message_id"],
            "received_at": time.time(),
        },
        "trail": [{"event": "fleet.file", "from": msg["from_ref"],
                   "external_id": msg["external_id"], "at": time.time()}],
    }
    # The sender's tail seeds the ticket as ARRIVED rows — immutable, carrying
    # their origin factory (the audit contract: the journey record travels,
    # the station-level rows stay home behind the origin link).
    for row in msg.get("trail") or []:
        ticket["trail"].append({**row, "origin": msg["from_ref"]})
    if msg["notes"]:
        ticket["notes"] = msg["notes"]
    return {"ticket": board.add(ticket), "deduped": False}


# -- actions (the Fleet Manager acts on this board) ---------------------------

def _lane_tickets(board: Any, ticket: Dict[str, Any]) -> List[Dict[str, Any]]:
    lst = str(ticket.get("list") or "")
    state = str(ticket.get("state") or "")
    peers = [t for t in board.list() if str(t.get("list") or "") == lst] if lst else \
        [t for t in board.list() if str(t.get("state") or "") == state]
    def rank(t: Dict[str, Any]) -> float:
        order = t.get("order")
        return float(order) if isinstance(order, (int, float)) and not isinstance(order, bool) else float("inf")
    return sorted(peers, key=rank)


def _order_for(board: Any, ticket: Dict[str, Any], payload: Dict[str, Any]) -> float:
    peers = _lane_tickets(board, ticket)
    ids = [t["id"] for t in peers]
    def rank(t: Dict[str, Any]) -> float:
        order = t.get("order")
        return float(order) if isinstance(order, (int, float)) and not isinstance(order, bool) else float(len(ids) + 1)
    by_id = {t["id"]: rank(t) for t in peers}
    before_id = str(payload.get("before_id") or "")
    after_id = str(payload.get("after_id") or "")
    if before_id in by_id:
        idx = ids.index(before_id)
        prev = by_id[ids[idx - 1]] if idx > 0 else None
        return by_id[before_id] - 1.0 if prev is None else (prev + by_id[before_id]) / 2.0
    if after_id in by_id:
        idx = ids.index(after_id)
        nxt = by_id[ids[idx + 1]] if idx + 1 < len(ids) else None
        return by_id[after_id] + 1.0 if nxt is None else (by_id[after_id] + nxt) / 2.0
    if "order" in payload:
        return float(payload["order"])
    return float(len(peers) + 1)


def apply_fleet_action(board: Any, action: Dict[str, Any], *,
                       allow_queue: bool = False) -> Dict[str, Any]:
    """Apply one Fleet Manager action to a board. Returns
    ``{status: applied|rejected, reason?, ticket?}``; never raises for a
    refused gesture — the board's own rules decide."""
    kind = str(action.get("kind") or "")
    payload = action.get("payload") if isinstance(action.get("payload"), dict) else {}
    actor = action.get("actor") if isinstance(action.get("actor"), dict) else {}
    ticket_id = str(action.get("ticket_id") or payload.get("ticket_id") or "")
    trail = {"event": "fleet.action", "action": kind,
             "actor": str(actor.get("id") or actor.get("ref") or "fleet-manager"),
             "at": time.time()}
    try:
        if kind == "ticket.create":
            result = file_remote_ticket(board, payload or action)
            return {"status": "applied", "ticket": result["ticket"], "deduped": result["deduped"]}
        if kind == "ticket.review":
            return _apply_review_request(board, payload, actor)
        if kind == "message.post":
            if not ticket_id:
                return {"status": "rejected", "reason": "message.post needs a ticket_id"}
            ticket = board.get(ticket_id)
            if ticket is None:
                return {"status": "rejected", "reason": "ticket not found: %s" % ticket_id}
            text = str(payload.get("text") or "")
            return {"status": "applied",
                    "ticket": board.update(ticket_id, trail={**trail, "text": text})}
        ticket = board.get(ticket_id) if ticket_id else None
        if ticket is None:
            return {"status": "rejected", "reason": "ticket not found: %s" % ticket_id}
        if kind == "ticket.update":
            fields: Dict[str, Any] = {}
            for key in ("title", "notes"):
                if key in payload:
                    fields[key] = str(payload[key])
            if isinstance(payload.get("labels"), list):
                fields["labels"] = [str(x) for x in payload["labels"]]
            return {"status": "applied", "ticket": board.update(ticket_id, trail=trail, **fields)}
        if kind == "ticket.comment":
            return {"status": "applied",
                    "ticket": board.update(ticket_id, trail={**trail, "text": str(payload.get("text") or "")})}
        if kind == "ticket.flag":
            important = bool(payload.get("important", True))
            fields: Dict[str, Any] = {"important": important}
            if important and payload.get("pin_to_top", True):
                fields["order"] = _order_for(board, ticket, {"before_id": _lane_tickets(board, ticket)[0]["id"]
                                                             if _lane_tickets(board, ticket) else ""})
            return {"status": "applied", "ticket": board.update(ticket_id, trail=trail, **fields)}
        if kind == "ticket.reorder":
            effective = dict(payload)
            if effective.get("pin_to_top"):
                peers = _lane_tickets(board, ticket)
                effective["before_id"] = peers[0]["id"] if peers else ""
            return {"status": "applied",
                    "ticket": board.update(ticket_id, trail=trail, order=_order_for(board, ticket, effective))}
        if kind == "ticket.move":
            to_list = str(payload.get("to_list") or payload.get("list") or "")
            to_state = str(payload.get("to_state") or payload.get("state") or "")
            # The grant covers moves INTO the factory's execution queue. A
            # shelf destination (Backlog/Specs) that merely needs the neutral
            # "queued" state to clear a derived lane is not a queue move.
            dest_is_queued = (str(to_list).lower() == "queued"
                              or (str(to_state).lower() == "queued" and not to_list))
            if dest_is_queued:
                if not allow_queue:
                    return {"status": "rejected", "reason": "this factory does not accept Fleet-to-Queued moves"}
            fields: Dict[str, Any] = {}
            if to_list:
                fields["list"] = to_list
            if to_state:
                fields["state"] = to_state
            if payload.get("pin_to_top"):
                peers = _lane_tickets(board, ticket)
                fields["order"] = _order_for(board, ticket, {"before_id": peers[0]["id"] if peers else ""})
            if fields:
                moved = board.move(ticket_id, state=to_state or None, to_list=to_list or None,
                                   order=fields.get("order"))
                return {"status": "applied", "ticket": board.update(ticket_id, trail=trail)}
            return {"status": "applied", "ticket": board.update(ticket_id, trail=trail)}
        return {"status": "rejected", "reason": "unknown action kind: %s" % kind}
    except Exception as exc:  # a refused gesture changes nothing
        return {"status": "rejected", "reason": "%s: %s" % (type(exc).__name__, exc)}


# -- credential storage (factory side) -----------------------------------------

def credential_path(config_path: Optional[Any]) -> Optional[Path]:
    if not config_path:
        return None
    return Path(config_path).expanduser().parent / "fleet-credential.json"


def save_fleet_credential(config_path: Any, record: Dict[str, Any]) -> Optional[Path]:
    path = credential_path(config_path)
    if path is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    return path


def load_fleet_credential(config_path: Any) -> Dict[str, Any]:
    path = credential_path(config_path)
    env_token = os.environ.get("CIRCUITFLOW_FLEET_TOKEN")
    if path is not None and path.is_file():
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(record, dict) and record.get("token"):
                return record
        except (ValueError, OSError):
            pass
    return {"token": env_token} if env_token else {}


def clear_fleet_credential(config_path: Any) -> None:
    path = credential_path(config_path)
    if path is not None and path.is_file():
        try:
            path.unlink()
        except OSError:
            pass


# -- the client (a factory talking to a peer, or to the Fleet Manager) --------

class RemoteFactory:
    """One factory (or the Fleet Manager) over HTTP, keyed by its token."""

    def __init__(self, base_url: str, token: Optional[str] = None, *, timeout: float = 10.0):
        self.base_url = str(base_url).rstrip("/")
        self.token = token or os.environ.get("CIRCUITFLOW_FLEET_TOKEN")
        self.timeout = timeout

    def request(self, method: str, path: str, obj: Any = None) -> Any:
        data = None if obj is None else json.dumps(obj).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", "Bearer %s" % self.token)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 (operator-named URL)
                body = resp.read().decode("utf-8", "replace")
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(body)
            except ValueError:
                parsed = body
            raise FleetError("fleet %s %s -> %s" % (method, path, exc.code),
                             status=exc.code, body=parsed) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise FleetError("fleet %s %s unreachable: %s" % (method, path, exc)) from exc

    # factory surface
    def info(self) -> Dict[str, Any]:
        return self.request("GET", "/api/fleet/info")

    def events(self, since: int = 0) -> Dict[str, Any]:
        return self.request("GET", "/api/fleet/events?since=%d" % int(since))

    def tickets(self) -> List[Dict[str, Any]]:
        return self.request("GET", "/api/fleet/tickets").get("tickets") or []

    def ticket(self, ticket_id: str) -> Dict[str, Any]:
        return self.request("GET", "/api/fleet/tickets/%s" % ticket_id)

    def file_ticket(self, message: Dict[str, Any]) -> Dict[str, Any]:
        return self.request("POST", "/api/fleet/inbox", message)

    def action(self, action: Dict[str, Any]) -> Dict[str, Any]:
        return self.request("POST", "/api/fleet/actions", action)

    def wait_ticket(self, ticket_id: str, states: Iterable[str] = ("done",),
                    timeout: float = 60.0, interval: float = 1.0,
                    stop: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
        wanted = {str(s).lower() for s in states}
        deadline = time.time() + timeout
        last: Dict[str, Any] = {}
        while time.time() < deadline:
            if stop is not None and stop():
                break
            try:
                last = self.ticket(ticket_id)
            except FleetError:
                last = {}
            if str(last.get("state") or "").lower() in wanted:
                return last
            time.sleep(interval)
        return last

    # Fleet Manager surface
    def enroll(self, key: str, descriptor: Dict[str, Any]) -> Dict[str, Any]:
        return RemoteFactory(self.base_url, timeout=self.timeout).request(
            "POST", "/api/fleet/enroll", {"key": key, "descriptor": descriptor})

    def heartbeat(self) -> Dict[str, Any]:
        return self.request("POST", "/api/fleet/heartbeat", {})

    def pending_actions(self) -> List[Dict[str, Any]]:
        return self.request("GET", "/api/fleet/actions").get("actions") or []

    def ack_action(self, action_id: str, result: Dict[str, Any]) -> Dict[str, Any]:
        return self.request("POST", "/api/fleet/actions/%s/ack" % action_id, result)

    def report_events(self, events: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self.request("POST", "/api/fleet/events", {"events": events})


def notify_fleet_station(factory_ref: str, *, event: str = "release.pr_opened",
                         url_env: str = "CIRCUITFLOW_FLEET_URL",
                         token_env: str = "CIRCUITFLOW_FLEET_TOKEN") -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    """A deterministic post-gate station: report a release event to the
    Fleet Manager (the canvas's Notify Fleet node compiles to this).
    Best-effort by design — an unreachable Fleet Manager must never fail
    a release whose branch/PR already exists; the factory's own event
    log + reporter thread remain the durable path when connected."""
    def notify_fleet(work: Dict[str, Any]) -> Dict[str, Any]:
        url = os.environ.get(url_env, "")
        if not url:
            return {"exit": "complete", "summary": "fleet notify skipped (%s unset)" % url_env}
        work = work if isinstance(work, dict) else {}
        train = str(work.get("release_train") or work.get("releaseTrain") or "")
        artifacts = work.get("artifacts") if isinstance(work.get("artifacts"), dict) else {}
        try:
            RemoteFactory(url, os.environ.get(token_env) or None).report_events([{
                "event_id": str(uuid.uuid4()), "kind": event, "factory_ref": factory_ref,
                "release_train": train, "artifacts": artifacts,
                "ticket_id": work.get("id") or work.get("ticket_id"),
            }])
        except Exception as exc:
            return {"exit": "complete", "summary": "fleet notify deferred: %s" % exc}
        return {"exit": "complete", "summary": "fleet notified (%s)" % event}
    notify_fleet.__name__ = "notify_fleet"
    return notify_fleet


def send_for_review_station(peer: str = "", *, lane: str = "") -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    """A station whose completion parks the pass for external approval: the
    plant hears ``exit: "review"``, parks the ticket awaiting the peer's
    grant on its Review state, and reports ``review.requested`` up to the
    Fleet Manager (the canvas's Send for Review node compiles to this)."""
    def send_for_review(work: Dict[str, Any]) -> Dict[str, Any]:
        work = work if isinstance(work, dict) else {}
        review: Dict[str, Any] = {"peer": str(peer or "")}
        if lane:
            review["lane"] = str(lane)
        return {"exit": "review", "review": review,
                "summary": "sent for review to %s" % (peer or "peer")}
    send_for_review.__name__ = "send_for_review"
    return send_for_review


def wait_for_factory_station(peers: Optional[Dict[str, Dict[str, str]]] = None, *,
                             timeout: float = 3600.0, interval: float = 5.0) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    """A station that holds a pass until each cross-factory dependency —
    the work ticket's ``depends_on`` rows naming a peer factory — reads
    done on the peer's board. ``peers`` maps ``{factory_ref_or_id:
    {"url", "token_env"}}``; the canvas's Fleet peer nodes supply it.
    Unreachable peers wait (never crash a claim); a timeout sends the
    ticket back with a named roadblock rather than passing silently."""
    def wait_for_factory(work: Dict[str, Any]) -> Dict[str, Any]:
        work = work if isinstance(work, dict) else {}
        ticket = work.get("ticket") if isinstance(work.get("ticket"), dict) else {}
        deps = [d for d in (work.get("depends_on") or ticket.get("depends_on") or [])
                if isinstance(d, dict)]
        if not deps:
            return {"exit": "complete", "summary": "no cross-factory waits"}
        peer_map = peers or {}
        deadline = time.time() + timeout
        for dep in deps:
            ref = str(dep.get("factory_ref") or dep.get("factory") or "")
            tid = str(dep.get("ticket_id") or dep.get("ticket") or "")
            peer = peer_map.get(ref) or peer_map.get(ref.split(":")[-1]) or {}
            url = str(peer.get("url") or "")
            if not url or not tid:
                return {"exit": "send_back",
                        "summary": "wait for factory: peer %s is not declared" % (ref or "?")}
            token = os.environ.get(str(peer.get("token_env") or "")) or None
            remaining = deadline - time.time()
            if remaining <= 0:
                return {"exit": "send_back",
                        "summary": "wait for factory: %s %s timed out" % (ref, tid)}
            try:
                checked = RemoteFactory(url, token, timeout=10.0).wait_ticket(
                    tid, states=("done",), timeout=remaining, interval=interval)
            except Exception as exc:
                return {"exit": "send_back",
                        "summary": "wait for factory: %s unreachable (%s)" % (ref, exc)}
            if str(checked.get("state") or "").lower() != "done":
                return {"exit": "send_back",
                        "summary": "wait for factory: %s %s not done yet" % (ref, tid)}
        return {"exit": "complete", "summary": "cross-factory waits satisfied"}
    wait_for_factory.__name__ = "wait_for_factory"
    return wait_for_factory


def parse_registry_file(path: Any) -> List[Dict[str, Any]]:
    """fleet.json: a list of {url, token_env|token, name?} server entries."""
    data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    entries = data.get("servers") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise ValueError("fleet registry must be a list of servers (or {servers: [...]})")
    return [dict(e) for e in entries if isinstance(e, dict) and e.get("url")]
