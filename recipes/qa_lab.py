"""QA-only plant: no build station.

Reviewers (or agent reviewers) claim work from the QA queue, walk the
validation and visual-QA protocols, and return verdicts — pass, or
send-back with findings riding the trail. The human gate approves the
batch; nothing in this plant writes feature code.
"""
from circuitflow import factory

qa_factory = factory(
    board="local",
    project="/path/to/your-project",
    queue={"status": "Ready for QA", "label": "qa-ready"},
    lanes=2,
    worktrees=True,
    pipeline=["validate", "visualqa"],
    loopbacks={"visualqa": "validate"},
    gate="human",
)

if __name__ == "__main__":
    qa_factory.serve()
