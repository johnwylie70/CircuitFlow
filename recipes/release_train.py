"""Release train: several repos, one Fleet Manager sign-off.

Each repo gets its own factory plant; the Fleet Manager holds the train —
cross-factory routing, peer reviews, and the release approval at the end.
The same edges can be drawn in Circuitry Studio's fleet canvas and
exported as this file.
"""
import os

from circuitflow import FleetManager, factory

api_factory = factory(
    board="local",
    project="/repos/api",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=2, worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build"},
    gate="human",
    then=["integrate", "release-pr"],
)

web_factory = factory(
    board="local",
    project="/repos/web",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=2, worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build"},
    gate="human",
    then=["integrate", "release-pr"],
)

fleet = FleetManager(
    name="Release train",
    servers=[
        {"id": "api", "url": os.environ.get("API_FACTORY_URL", "http://localhost:8000")},
        {"id": "web", "url": os.environ.get("WEB_FACTORY_URL", "http://localhost:8001")},
    ],
    flow={"edges": [
        {"from": "api", "to": "web", "kind": "hands_off_to"},
    ]},
)

if __name__ == "__main__":
    fleet.serve_ui()
