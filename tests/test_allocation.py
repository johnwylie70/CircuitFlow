"""Pure allocation helpers: dependencies, feature grouping, plan validation."""

from __future__ import annotations

import pytest

from circuitflow import allocation_plan, feature_groups, validate_plan
from circuitflow.allocation import eligible_tickets, normalise_plan


def ticket(tid, **kw):
    return {"id": tid, **kw}


def test_dependencies_and_eligibility():
    ready = [ticket("A"), ticket("B", depends_on=["A"]), ticket("C", depends_on=["B"])]
    assert [t["id"] for t in eligible_tickets(ready)] == ["A"]
    assert [t["id"] for t in eligible_tickets(ready, {"A"})] == ["A", "B"]
    assert [t["id"] for t in eligible_tickets(ready, {"A", "B"})] == ["A", "B", "C"]


def test_feature_groups_by_parent_and_dependency_chain():
    ready = [
        ticket("T1", parent_id="S1"),
        ticket("T2", parent_id="S1", depends_on=["T1"]),
        ticket("T3"),
        ticket("T4", depends_on=["T3"]),
    ]
    pending = feature_groups(ready)
    assert [g["id"] for g in pending] == ["S1", "T3"]
    assert [g["members"] for g in pending] == [["T1"], ["T3"]]
    # Once prerequisites are done, the dependent tickets join the same features.
    groups = feature_groups(ready, {"T1", "T3"})
    assert [g["id"] for g in groups] == ["S1", "T3"]
    assert groups[0]["members"] == ["T1", "T2"]
    assert groups[1]["members"] == ["T3", "T4"]


def test_allocation_plan_respects_lanes_and_worktree_policy():
    ready = [ticket("T1"), ticket("T2")]
    assert allocation_plan(ready, 0) == []
    one = allocation_plan(ready, 1, worktrees=True, worktree_scope="ticket")
    assert len(one) == 1 and one[0]["ticket_id"] == "T1"
    assert one[0]["worktree"] == {"key": "T1", "scope": "ticket"}
    assert allocation_plan(ready, 2, worktrees=True, worktree_scope="release")[0]["worktree"] == {"scope": "release"}
    spec = [ticket("A", parent_id="S1"), ticket("B", parent_id="S1")]
    plan = allocation_plan(spec, 2, worktrees=True, worktree_scope="spec")
    assert plan[0]["feature"]["members"] == ["A", "B"]
    assert plan[0]["worktree"] == {"key": "S1", "scope": "spec"}
    shared = [ticket("A", parent_id="S", lands_as="shared")]
    assert allocation_plan(shared, 1, worktrees=True)[0]["worktree"] is False


def test_normalise_and_validate_plans():
    ready = [ticket("T1"), ticket("T2")]
    assert normalise_plan(["T1", {"id": "T2", "lane": 1}], ready) == [
        {"ticket_id": "T1", "lane": 0}, {"ticket_id": "T2", "lane": 1}]
    assert normalise_plan(None, ready) == []
    assert validate_plan([{"ticket_id": "T1", "lane": 0}], ready, 1)
    with pytest.raises(ValueError, match="twice"):
        validate_plan([{"ticket_id": "T1"}, {"ticket_id": "T1"}], ready, 2)
    with pytest.raises(ValueError, match="unready"):
        validate_plan([{"ticket_id": "ZZ"}], ready, 2)
    with pytest.raises(ValueError, match="free lane"):
        validate_plan([{"ticket_id": "T1"}, {"ticket_id": "T2"}], ready, 1)
