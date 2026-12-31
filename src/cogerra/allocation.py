"""Pure deterministic allocation helpers — the manager's reusable floor.

These are the mechanics behind a factory's manager: dependency ordering,
feature grouping, worktree decisions and plan validation. They work on plain
ticket dicts and can be called from any custom pipeline or workflow without
declaring a factory.
"""

from __future__ import annotations

from typing import Any, Dict, FrozenSet, Iterable, List, Optional

#: The spec's LANDS-AS selector (user data on the spec card, like dependsOn):
#: "shared" builds in the main checkout and ships with the plant; "branch"
#: is a complete epic on its own feature branch/worktree that merges alone;
#: "experimental" is isolated like branch but never auto-merges — only the
#: user promoting the spec (to branch/shared) lets it land. The selector is
#: authoritative over manager/factory worktree policy; the manager may
#: suggest, never flip it.
LANDS_AS_VALUES = ("shared", "branch", "experimental")


def parent_of(ticket: Dict[str, Any]) -> Optional[str]:
    value = ticket.get("parent_id") or ticket.get("parentId") or ticket.get("parent")
    return str(value) if value else None


def dependencies(ticket: Dict[str, Any]) -> List[str]:
    """Ticket ids this ticket waits on (`depends_on` / `dependsOn`)."""
    return [str(d) for d in (ticket.get("depends_on") or ticket.get("dependsOn") or [])]


def lands_as_value(record: Dict[str, Any]) -> Optional[str]:
    value = record.get("lands_as") or record.get("landsAs")
    return str(value) if str(value) in LANDS_AS_VALUES else None


def lands_as_of(ticket: Dict[str, Any], board: Any = None) -> Optional[str]:
    """The selector for a ticket: its own, else its parent spec's."""
    own = lands_as_value(ticket)
    if own:
        return own
    parent = parent_of(ticket)
    if board is not None and parent:
        try:
            spec = board.get(parent)
        except Exception:
            spec = None
        if spec:
            return lands_as_value(spec)
    return None


def worktree_decision_for_lands(lands: str, feature_key: Any) -> Any:
    if lands == "shared":
        return False  # False = work in the main checkout (see ensure_worktree)
    return {"key": str(feature_key), "scope": "spec", "lands_as": lands}


def _worktree_decision(ticket: Dict[str, Any], feature_id: str, members: int,
                       worktree_scope: str, worktrees: bool) -> Any:
    if not worktrees:
        return False
    lands = lands_as_value(ticket)
    if lands:
        return worktree_decision_for_lands(lands, feature_id)
    if worktree_scope == "release":
        return {"scope": "release"}
    if worktree_scope == "spec" or members > 1 or parent_of(ticket):
        return {"key": feature_id, "scope": "spec"}
    return {"key": ticket["id"], "scope": "ticket"}


def eligible_tickets(ready: Iterable[Dict[str, Any]],
                     done_ids: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """Ready tickets whose `depends_on` rows are all in ``done_ids``."""
    done = set(str(x) for x in done_ids)
    return [t for t in ready if set(dependencies(t)).issubset(done)]


def feature_groups(ready: List[Dict[str, Any]],
                   done_ids: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """Deterministic feature grouping over the eligible ready tickets.

    A spec parent forms one feature; a dependency chain roots at its first
    member (or its parent spec); standalone tickets are their own feature.
    Returns ``[{"id", "reason", "members": [...]}]`` in claim order.
    """
    eligible = eligible_tickets(ready, done_ids)
    by_id = {t["id"]: t for t in ready}

    def feature_of(ticket: Dict[str, Any]) -> Any:
        parent = parent_of(ticket)
        if parent:
            return parent, "spec parent"
        seen = set()
        current = ticket
        while True:
            deps = [by_id[d] for d in dependencies(current)
                    if d in by_id and d not in seen]
            if not deps:
                break
            seen.add(current["id"])
            current = deps[0]
        root_parent = parent_of(current)
        if root_parent:
            return root_parent, "spec parent"
        return current["id"], ("dependsOn chain" if current["id"] != ticket["id"] else "standalone")

    groups: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for ticket in eligible:
        fid, reason = feature_of(ticket)
        if fid not in groups:
            groups[fid] = {"id": fid, "reason": reason, "members": []}
            order.append(fid)
        groups[fid]["members"].append(ticket["id"])
    return [groups[fid] for fid in order]


def allocation_plan(ready: List[Dict[str, Any]], free_lanes: int, *,
                    done_ids: Iterable[str] = (),
                    worktree_scope: str = "ticket",
                    worktrees: bool = False) -> List[Dict[str, Any]]:
    """Deterministic allocation plan: one feature per lane, dependencies first."""
    if free_lanes < 1:
        return []
    groups = feature_groups(ready, done_ids)
    if not groups:
        return []
    by_id = {t["id"]: t for t in ready}
    assignments: List[Dict[str, Any]] = []
    for lane, group in enumerate(groups[:free_lanes]):
        first_id = group["members"][0]
        first_ticket = by_id[first_id]
        assignments.append({
            "ticket_id": first_id,
            "lane": lane,
            "feature": {"id": group["id"], "members": list(group["members"]),
                        "order": lane, "reason": group["reason"]},
            "worktree": _worktree_decision(first_ticket, group["id"],
                                           len(group["members"]),
                                           worktree_scope, worktrees),
        })
    return assignments


def normalise_plan(raw: Any, ready: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """A manager's answer -> assignment dicts. Ids, tickets or dicts accepted."""
    if raw is None:
        return []
    assignments: List[Dict[str, Any]] = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            assignments.append({"ticket_id": item, "lane": index})
        elif isinstance(item, dict):
            ticket_id = item.get("ticket_id") or item.get("id")
            if ticket_id is None:
                raise ValueError("manager plan entry has no ticket id: %r" % (item,))
            assignments.append({
                "ticket_id": str(ticket_id),
                "lane": item.get("lane", index),
            })
        else:
            raise ValueError("manager plan entries must be ids or dicts, got %r" % (item,))
    return assignments


def validate_plan(assignments: List[Dict[str, Any]], ready: List[Dict[str, Any]],
                  free_lanes: int) -> List[Dict[str, Any]]:
    """Validate a plan: known ready tickets, no duplicates, within lane cap."""
    ready_ids = {t["id"] for t in ready}
    seen = set()
    for assignment in assignments:
        ticket_id = assignment["ticket_id"]
        if ticket_id in seen:
            raise ValueError("manager plan assigns ticket %r twice" % ticket_id)
        seen.add(ticket_id)
        if ticket_id not in ready_ids:
            raise ValueError("manager plan assigns unready ticket %r" % ticket_id)
    if len(assignments) > free_lanes:
        raise ValueError(
            "manager plan assigns %d tickets to %d free lane(s)"
            % (len(assignments), free_lanes)
        )
    return assignments


class DefaultManager:
    """Deterministic allocation with feature grouping.

    The spec is the feature: tickets sharing a parent form one feature, a
    `dependsOn` chain is one feature in order, independent tickets are their
    own. The lane pool serves one feature per lane; a batch takes each
    feature's first eligible ticket (dependencies done), lanes fill feature by
    feature, and a chain advances one link per claim. The grouping is stamped
    on each assignment as `feature`; the manager also chooses each
    assignment's `worktree` decision (key/scope, or False for the main
    checkout).
    """

    def __init__(self, worktree_scope: str = "ticket", worktrees: bool = False) -> None:
        self.worktree_scope = worktree_scope
        self.worktrees = worktrees

    def plan(self, ready: List[Dict[str, Any]], free_lanes: int,
             done_ids: FrozenSet[str] = frozenset()) -> List[Dict[str, Any]]:
        return allocation_plan(ready, free_lanes, done_ids=done_ids,
                               worktree_scope=self.worktree_scope,
                               worktrees=self.worktrees)


__all__ = ["DefaultManager", "LANDS_AS_VALUES", "parent_of", "dependencies",
           "lands_as_value", "lands_as_of", "worktree_decision_for_lands",
           "eligible_tickets", "feature_groups", "allocation_plan",
           "normalise_plan", "validate_plan"]

# Back-compat aliases for the factory's internal names.
_parent_of = parent_of
_deps_of = dependencies
_lands_as_value = lands_as_value
_lands_as_of = lands_as_of
_worktree_decision_for_lands = worktree_decision_for_lands
