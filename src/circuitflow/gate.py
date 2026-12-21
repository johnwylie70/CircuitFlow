"""Approval gates: a small batch hold that any workflow can use.

A **Gate** records items held for a decision and resolves them with
``approve`` / ``reject`` / ``decide``. It is deliberately storage-agnostic:
the factory keeps the visible ticket state on its **Board**'s Review lane and
uses a Gate to track the pass's holds; a custom pipeline can hold anything
(dicts, ids, records) and poll or wait for a decision.

    gate = Gate()
    gate.hold("deploy-7", item={"commit": "abc"}, reason="awaiting sign-off")
    gate.approve("deploy-7", note="ship it")
    gate.decision("deploy-7")["state"]   # "approved"

This is distinct from :mod:`circuitflow.parks`: a Park pauses one running flow
until its answer arrives; a Gate holds a batch and lets the caller continue
claiming/working elsewhere.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional


class Gate:
    """A lightweight in-memory batch approval hold."""

    def __init__(self, *, poll_interval: float = 0.05) -> None:
        self.poll_interval = max(0.0, float(poll_interval))
        self._lock = threading.RLock()
        self._order: List[str] = []
        self._holds: Dict[str, Dict[str, Any]] = {}
        self._decisions: Dict[str, Dict[str, Any]] = {}

    def hold(self, item_id: Any, *, item: Any = None, reason: str = "",
             **meta: Any) -> Dict[str, Any]:
        """Register an item as awaiting a decision; re-holding resets it."""
        key = str(item_id)
        record = {
            "id": key,
            "item": item if item is not None else key,
            "reason": str(reason or ""),
            "meta": dict(meta),
            "held_at": time.time(),
        }
        with self._lock:
            if key not in self._holds:
                self._order.append(key)
            self._holds[key] = record
            self._decisions.pop(key, None)
            return dict(record)

    def decide(self, item_id: Any, state: str, *, note: str = "",
               by: Optional[str] = None) -> Dict[str, Any]:
        """Record a decision (``approved`` / ``rejected`` / ``done`` / ...)."""
        key = str(item_id)
        decision = {
            "id": key,
            "state": str(state),
            "note": str(note or ""),
            "by": str(by) if by is not None else None,
            "decided_at": time.time(),
        }
        with self._lock:
            if key not in self._holds:
                raise KeyError("gate has no held item %r" % (key,))
            self._decisions[key] = decision
            return dict(decision)

    def approve(self, item_id: Any, *, note: str = "",
                by: Optional[str] = None) -> Dict[str, Any]:
        return self.decide(item_id, "approved", note=note, by=by)

    def reject(self, item_id: Any, *, reason: str = "",
               note: str = "", by: Optional[str] = None) -> Dict[str, Any]:
        return self.decide(item_id, "rejected", note=note or reason, by=by)

    def pending(self) -> List[Dict[str, Any]]:
        """Held items without a decision, in hold order."""
        with self._lock:
            return [dict(self._holds[key]) for key in self._order
                    if key in self._holds and key not in self._decisions]

    def pending_ids(self) -> List[str]:
        return [record["id"] for record in self.pending()]

    def resolved(self) -> List[Dict[str, Any]]:
        """All hold records that have a decision."""
        with self._lock:
            out: List[Dict[str, Any]] = []
            for key in self._order:
                if key in self._holds and key in self._decisions:
                    out.append({**dict(self._holds[key]),
                                "decision": dict(self._decisions[key])})
            return out

    def decision(self, item_id: Any) -> Optional[Dict[str, Any]]:
        with self._lock:
            decision = self._decisions.get(str(item_id))
            return dict(decision) if decision is not None else None

    def decisions(self) -> Dict[str, str]:
        """Map item id -> decision state for every resolved hold."""
        with self._lock:
            return {key: str(self._decisions[key]["state"])
                    for key in self._order if key in self._holds and key in self._decisions}

    def clear(self) -> None:
        with self._lock:
            self._order.clear()
            self._holds.clear()
            self._decisions.clear()

    def drain(self, handler: Callable[[List[Any]], Dict[str, str]]) -> Dict[str, str]:
        """Ask ``handler(items)`` for decisions and apply them by id.

        The handler receives the pending items (the original ``item`` if given,
        else the hold id) and returns ``{item_id: state}``."""
        pending = self.pending()
        if pending and handler is not None:
            items = [record["item"] for record in pending]
            dispositions = handler(items) or {}
            for record in pending:
                state = dispositions.get(record["id"])
                if state is None:
                    try:
                        state = dispositions.get(record["item"])
                    except TypeError:
                        state = None
                if state is not None:
                    self.decide(record["id"], str(state), by="handler")
        return self.decisions()

    def wait(self, *, stop_event: Optional[threading.Event] = None,
             poll_interval: Optional[float] = None,
             on_tick: Optional[Callable[["Gate"], Any]] = None) -> bool:
        """Block until no holds are pending (True) or ``stop_event`` is set (False).

        ``on_tick(gate)`` runs before each pending check, so a caller can sync
        decisions from its own board/store. ``poll_interval=None`` uses the
        gate's interval."""
        interval = self.poll_interval if poll_interval is None else max(0.0, float(poll_interval))
        while True:
            if on_tick is not None:
                on_tick(self)
            if not self.pending():
                return True
            if stop_event is not None and stop_event.is_set():
                return False
            time.sleep(interval)


__all__ = ["Gate"]
