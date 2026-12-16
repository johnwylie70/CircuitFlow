# Designing your SDLC with factories

*An architecture and workflow guide for engineering teams adopting software factories.*

**CircuitFlow** helps organizations turn specs and tickets into reviewed, shipped software across multiple teams and repositories. Each team runs its own **factory**; the **Fleet Manager** coordinates work, handoffs, and releases across all of them.

Teams adopt it for control over three things:

- **Action** — how tickets move between developers, stations, QA teams, and automated agents.
- **Product** — how specs, epics, and per-platform slices are organized and tracked.
- **Release** — how changes from separate teams are gated, verified, and shipped together on a release train.

Everything is **plain, customizable Python** (`pip install circuitflow`) that your team owns and extends. If you prefer visual design, **Circuitry Studio** generates the exact same Python files from a canvas—and parses your edits back two-way.

> **Reading order:** Start here for the concepts, team topologies, and scenarios. Then read the [Fleet Manager guide](fleet.md) to configure keys, permissions, and infrastructure.

---

## Core concepts

A fleet has three building blocks:

```text
Fleet Manager          ← Central oversight: epics, cross-team routing, release gates
└─ Factories           ← Independent team or service plants (e.g., API, client, QA)
   └─ Peers            ← Declared sideways links: reviews, handoffs, notifications
```

- **Factory:** One team's plant and ticket board. It pulls ready tickets from **Queued**, runs them through stations (or assigns them to people), parks finished work at a human gate, and runs post-gate steps (merge, deploy, open PR).
- **Peers:** Declared relationships between factories (`review`, `handoff`, `notify`, `wait`). Peers let an upstream release trigger downstream work or pause for QA approval without teams coordinating in chat.
- **Fleet Manager:** The coordination layer above the boards. It tracks epics and cross-factory specs, surfaces blockers, routes work between factories, and holds release gates—while each team keeps its own board, logins, and cadence.

---

## Factory types

Different teams run different pipelines. Every factory declares its own execution posture:

| Type | Pipeline | Operated by | Primary purpose |
|---|---|---|---|
| **Build (autonomous)** | Plan → Build → Validate → Review → Gate → Integrate | Automated agents claiming from Queued | Shipping code changes continuously behind a human gate |
| **Build (manned)** | Same stations, claimed and worked by people | A product engineering team | Team execution board; **Triage** acts as their inbox |
| **QA factory** | Intake → Validate (test protocol) → Review gate | Testers or an external device lab | Verifying builds with device evidence and pass/fail verdicts |
| **Fleet Manager** | Intake (factory events) → Fan-out → Collect → Gate | Engineering manager / architect | Coordinating epics, release trains, and cross-team approvals |

**Why QA gets its own factory:** When testers are a separate team or device lab, QA should not be a lane inside a build factory or inside the Fleet Manager. Giving QA its own factory gives testers their own board, logins, and a pipeline that can only evaluate and report verdicts—never modify application code.

---

## How work moves inside a factory

Tickets enter a board from specs, manual entry, or synced trackers ([Jira and GitHub](issues.md)). Custom lanes are configured in the board's **Lanes** settings, and teams move cards freely during planning.

Once a ticket is queued, the plant only makes **three automated moves**:

1. **Finished work → Review:** When a ticket finishes the pipeline, the gate parks it in **Review** for human approval.
2. **Stuck work → Triage:** If a station hits a blocker, exhausts retries, or needs a human decision, the ticket moves to **Triage** with the reason attached.
3. **Approved work → Post-gate:** Moving a card out of Review to **Approved / Done** triggers post-gate steps (`integrate`, `deploy`, `release-pr`). Rejecting sends it back.

> **Keep these two lanes separate:** **Review** means *"approve finished work."* **Triage** means *"unblock stuck work or assign a decision."*

---

## Wiring a factory into a fleet

You define a factory in Python with `factory(...)`—or draw the nodes in Circuitry Studio and export the file:

![A release factory on the Circuitry Studio canvas: intake, stations, human gate, and post-gate steps](assets/release-factory.png)

```python
import os
import uuid
from circuitflow import factory
from circuitflow.fleet import RemoteFactory

CONFIG = {
    "models": {
        "claude-code": {
            "provider": "cli",
            "cli": "claude-code",
            "model": "claude-opus-5-5",
            "effort": "high",
        },
    }
}


def notify_fleet(work: dict) -> dict:
    """Post-gate step: report a release PR to the Fleet Manager."""
    url = os.environ.get("CIRCUITFLOW_FLEET_URL", "")
    if not url:
        return {"exit": "complete", "summary": "fleet notify skipped (CIRCUITFLOW_FLEET_URL unset)"}
    try:
        client = RemoteFactory(url, os.environ.get("CIRCUITFLOW_FLEET_TOKEN") or None)
        client.report_events([{
            "event_id": str(uuid.uuid4()),
            "kind": "release.pr_opened",
            "release_train": str(work.get("release_train") or ""),
            "artifacts": work.get("artifacts") or {},
            "ticket_id": work.get("id") or work.get("ticket_id"),
        }])
    except Exception as exc:
        # Local release succeeded; the Fleet Manager catches up on reconnect.
        return {"exit": "complete", "summary": f"fleet notify deferred: {exc}"}
    return {"exit": "complete", "summary": "fleet notified"}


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
    then=["integrate", "deploy", "release-pr", notify_fleet],
    fleet={"id": "api", "system": "api"},
)

if __name__ == "__main__":
    release_factory.serve()
```

Three design details to note:

- **`notify_fleet` is just a post-gate step:** No model call is needed. Whenever a release PR opens, it reports the branch, PR link, and release train upstream.
- **`fleet={...}` is identity, not credentials:** The code declares *who* the factory is (`id`, `system`, posture, peers). The Fleet Manager URL and issued key are entered once on the board's config panel or via environment variables.
- **One file, any host:** Run `serve()` on a laptop, a VM under `systemd`, or in Kubernetes. Each factory is an independent Python process with its own board port (see [In production](enterprise.md)).

---

## Defining the Fleet Manager

The Fleet Manager declares the factories in your estate and the typed edges connecting them:

- `depends_on` — downstream work waits until the upstream factory finishes.
- `hands_off_to` — an upstream release files a follow-up ticket on the target factory's board.
- `notifies` — posts release notes or alerts to another factory's trail.

```python
import os
from circuitflow import FleetManager

fleet = FleetManager(
    name="Platform Engineering",
    servers=[
        {
            "id": "api",
            "system": "api",
            "url": "https://api-factory.internal:8000",
            "token_env": "API_FLEET_TOKEN",
        },
        {
            "id": "web",
            "system": "web",
            "url": os.environ.get("WEB_FACTORY_URL", ""),
        },
        {
            "id": "qa",
            "system": "qa",
            "url": "https://qa-factory.internal:8000",
        },
    ],
    flow={
        "edges": [
            {"from": "api", "to": "web", "kind": "hands_off_to"},
            {"from": "web", "to": "qa", "kind": "hands_off_to"},
        ]
    },
)

if __name__ == "__main__":
    fleet.serve_ui(port=8100)
```

At runtime, the **Overview** page turns this declaration into a live topology map above **Needs attention**—a single inbox of every ticket parked in Review or Triage, offline factories, and pending deliveries across your estate:

![Fleet Manager Overview showing factories around the manager hub and the Needs attention queue](assets/fleet-overview.png)

---

## The views you work in

### 1. Factory board (single team)

Each factory serves its own ticket board (matching Circuitry Studio's board). Teams curate **Specs** and **Backlog**, drag cards into **Queued**, and approve work in **Review**:

![Served factory board showing Specs, Issues, Jira, Backlog, Triage, Queued, In Progress, Review, Approved, and Shipped lanes](assets/served-board.png)

### 2. Fleet Manager Board (cross-team)

The Fleet Manager provides two distinct board views:

- **Board:** Shows tickets from *every* factory in one color-coded lane view. Drag a card across lanes to update its factory, or drop it onto a factory in the route row above to hand it off.
- **Specs & backlog:** The Fleet Manager's *own* board for programme-level specs, release-coordination tickets, and items queued for filing into downstream factories.

![Fleet Manager Board showing color-coded tickets across factories and the routing bar](assets/fleet-board.png)

### 3. Fleet Design (relationships and review gates)

The **Design** page visualizes your configured fleet flow, active peer **review** relationships (highlighted in amber), and pending review grants:

![Fleet Manager Design page showing hub-and-spoke relationships and pending review grants](assets/fleet-design.png)

You can attach trigger and deploy metadata to fleet edges, and use `send_for_review_station` inside a sending factory to pause release steps until a peer grants approval:

```python
import os
from circuitflow import FleetManager
from circuitflow.fleet import send_for_review_station

fleet = FleetManager(
    name="Platform Engineering",
    servers=[
        {"id": "api", "url": os.environ.get("API_FACTORY_URL", "")},
        {"id": "web", "url": os.environ.get("WEB_FACTORY_URL", "")},
    ],
    flow={
        "edges": [
            {
                "from": "api",
                "to": "web",
                "kind": "hands_off_to",
                "on": "release.*",
                "deploy": ["staging"],
            },
        ]
    },
)


def send_for_review(work: dict) -> dict:
    return send_for_review_station("circuitflow:web", lane="API review")(work)
```

Whether you edit this Python by hand or draw it in Circuitry Studio, the file is the single source of truth—peers, relationships, and deploy targets round-trip cleanly between code and canvas.

---

## Five common SDLC patterns

### 1. Solo developer, single factory
- **Setup:** One local factory, no Fleet Manager, and a custom release lane (e.g., `2.0`).
- **How it works:** Drag specs into the lane, move ready cards to Queued, and approve finished builds at the gate. Add the Fleet Manager only when a second team or platform enters the picture.

### 2. Staggered cross-service epic
- **Setup:** An engineering lead defines one epic under **Releases** with per-factory slices (for example, `api → v3`, `web → 2.0`, `docs → 2.0`) and pushes a shared lane shape to every board.
- **How it works:** Teams move at their own pace—one service can start weeks before another—while `depends_on` edges enforce real prerequisites like API contracts. Leadership tracks slice progress and blockers from one epic view.

### 3. Upstream-first release fan-out
- **Setup:** A `hands_off_to` edge from an upstream factory (e.g., `api`) to downstream consumer factories (e.g., `web` and `cli`).
- **How it works:** When the upstream factory opens its release PR, `notify_fleet` triggers the Fleet Manager to file follow-up tickets into each downstream factory's release lane. Once every slice reports done, the coordination ticket lands in **Review** for final sign-off.

### 4. Manned-team task routing
- **Setup:** A team-operated factory configured as **manned**, where **Triage** is the team's human assignment inbox.
- **How it works:** A lead routes an issue from the Fleet Board into that factory. It arrives in the team's Triage lane attributed to the sender and stays highlighted in **Needs attention** until someone acknowledges and claims it.

### 5. Dedicated QA / device-lab gate
- **Setup:** A standalone **QA factory** (`Intake → Validate → Review gate`) operated by internal testers or an outsourced device lab, using a device test protocol as its brief.
- **How it works:** Release slices route to QA automatically. Testers run checks on real devices and submit a verdict with evidence:
  - **Pass:** The epic slice advances to *ready to commit*.
  - **Fail:** Findings file back to the origin factory's **Triage** and block the release until re-tested.

*(If you test everything yourself, skip the standalone QA factory and add a QA lane to your own board instead.)*

---

## Ownership and release lifecycle

Follow one rule of thumb for specs and tickets across a fleet:

> **Epics and cross-team specs flow down and across; tickets and status reports flow back up.**

- **Programme specs & epics** live in the Fleet Manager (`Releases` and `Specs & backlog`).
- **Local specs** authored inside a team factory can be shared up to an epic with full author provenance.
- **Per-factory slices** are derived tickets linked back to the parent epic; each team splits and executes them locally.

Every slice moves independently through the same lifecycle:

```text
planning → building → PR / gate → QA → integrated → done
```

Only declared peer gates (such as waiting for an upstream API PR or a QA pass) synchronize teams; everything else stays autonomous.

---

## Security & resilience at a glance

- **Scoped machine keys:** The Fleet Manager issues one TLS-authenticated, revocable key per factory. Disconnected factories keep running locally and never expose their internal config or human UI through the fleet key.
- **Attributed human actions:** Every action taken through the Fleet Manager carries the human operator's identity onto the destination ticket's trail.
- **Offline-tolerant sync:** Factories poll outbound over HTTPS, so laptops and NATed runners work seamlessly. Events queue locally when either side is offline and deduplicate on reconnect.

For full security and deployment details, see the [Fleet Manager guide](fleet.md#security-model-in-one-paragraph) and [In production](enterprise.md).

---

## Where to go next

- **Operate the Fleet Manager:** Keys, permissions, console pages, and infra topologies → [Fleet Manager](fleet.md)
- **Build a single factory:** Plant setup, stations, and board lifecycle → [Factory](factory.md) · [The board](board.md) · [Examples](examples.md)
- **Run in production:** Auth, run records, schedules, and cloud deployment → [In production](enterprise.md)
