"""One repo, ticket queue to reviewed PR.

Copy, point `project` at your repo, adjust the queue label, run.
The plant claims ready tickets, walks the pipeline in worktrees, loops
failed checks back with findings, and parks at the human gate before
the release steps.
"""
from circuitflow import factory

CONFIG = {
    "models": {
        "claude-code": {"provider": "cli", "cli": "claude-code",
                        "model": "claude-opus-5-5", "effort": "high"},
    }
}

release_factory = factory(
    board="local",
    project="/path/to/your-project",
    model="claude-code",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=3,
    worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build", "review": "build"},
    gate="human",
    then=["integrate", "deploy", "release-pr"],
)

if __name__ == "__main__":
    release_factory.serve()
