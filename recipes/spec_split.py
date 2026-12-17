"""Specs on the board, claimed in dependency order.

Write specs in the board's Specs lane; *Create backlog tickets* splits
each spec into ordered child tickets (`parent_id`, `depends_on`) with a
planning harness, and the plant claims the children in dependency order.
This declaration is the plant — the splitting lives on the board.
"""
from circuitflow import factory

spec_factory = factory(
    board="local",
    project="/path/to/your-project",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=2,
    worktrees=True,
    pipeline=["plan", "build", "validate"],
    loopbacks={"validate": "build"},
    gate="human",
    then=["integrate", "release-pr"],
)

if __name__ == "__main__":
    spec_factory.serve()
