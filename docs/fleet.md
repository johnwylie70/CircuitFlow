# Fleet Manager: operating many factories

The **Fleet Manager** is the central control plane for running multiple factories across machines, teams, and clouds. Each factory continues to run its own plant and board; the Fleet Manager watches health, routes cross-team work, and coordinates releases without doing station work itself.

> **New to fleets?** Read [Fleet design & SDLC](fleet-design.md) first for the architecture, peer model, and team scenarios. This page is the operator's manual.

---

## Roles and default policy

| Role | Who | Permissions |
|---|---|---|
| **Fleet Manager admin** | Owner of the Fleet Manager server | Issue and revoke factory keys, edit the fleet flow, edit any spec or backlog, act on any factory |
| **System lead** | Lead for a service or team | Edit their system's specs and backlog, route work, flag and reorder their factory's lanes |
| **Contributor** | Developer on a team | Edit their own factory's backlog (on by default), comment, file tickets |
| **Viewer / auditor** | Stakeholders needing visibility | Read everything within scope; make no changes |
| **Factory key** | Machine credential for one factory | Report events up and receive scoped actions down (one key per factory) |

The Fleet Manager stores **no human logins** for connected factories. It uses each factory's service key to read board state and post actions—never to impersonate a user. When a person acts through the Fleet Manager, their identity rides with the action onto the ticket trail.

**Default per-factory policy** (configured by an admin; displayed read-only on each factory's config panel):

- Local backlog edits by the factory's own team: **on**
- Fleet Manager filing tickets into a factory's **Backlog**: **on**
- Fleet Manager moving tickets straight into **Queued**: **off** until explicitly granted
- Machine credential scopes: events, read, comment/flag/reorder—never keys, config, or sibling factories

---

## Connecting a factory

1. In the Fleet Manager console, open **Keys → Issue key**, select the factory (e.g., `api-release`), and choose its scopes. Copy the key—it is displayed once.
2. Open that factory's board, click the **gear icon** (config panel) → **Fleet Manager**.
3. Enter the Fleet Manager URL (e.g., `https://fleet.corp.example:8100`) and the issued key, then click **Connect**.

Once connected, the panel displays the factory's fleet identity, key ID, active scopes, and a **Disconnect** button. Revoking a key in the Fleet Manager disconnects both sides immediately.

Keys are transmitted over TLS, stored server-side on the factory (never exposed in browser-visible board config), and masked in the Fleet Manager's secret store. A key issued for one factory cannot be used by any other.

---

## Console pages

The Fleet Manager web UI provides live health chips (*online*, *stale*, *needing attention*) alongside nine views:

- **Overview** — Live hub-and-spoke map of factories and animated typed edges (`depends_on`, `hands_off_to`, `notifies`), above **Needs attention** (all tickets in Triage or Review, offline factories, and undelivered actions).
- **Board** — Every factory's tickets in one color-coded lane view. Drag cards between lanes, drop cards onto a factory in the route row to hand them off, or open a card drawer to edit, flag important, comment, and inspect trails.
- **Design** — Visualizes the configured fleet flow, peer review relationships (in amber), and pending review grants.
- **Specs & backlog** — The Fleet Manager's own board (`Specs · Backlog · Triage · Queued · In Progress · Review · Done`) for release-coordination tickets and the filing queue of items not yet sent to a factory.
- **Releases** — Epics, lane shapes, and per-factory slices moving independently through `planning → building → QA → integrated` toward a commit gate.
- **Factories** — Per-factory lane strips with embedded board previews, plus **Connections** to register, disable, or remove factory servers.
- **Messages** — Message threads attached to a factory, edge, or ticket; mirrored onto the target factory's ticket trail on next sync.
- **Activity** — Chronological, filterable event feed (`claimed`, `parked`, `done`, `triaged`, `released`) across all factories.
- **Keys** — Issue and revoke per-factory machine keys.

The same live estate data is available as JSON at `/api/fleet/snapshot`.

---

## Specs and backlog sync

While connected, the Fleet Manager is the system of record for **Specs** and **Backlog**; once a ticket enters **Queued**, the factory owns execution and the Fleet Manager keeps a read-only mirror plus its event trail.

This split keeps planning resilient: leads can organize next sprint's backlog while a factory server is restarting or offline, and the factory pulls updates on reconnect. Local team backlog edits sync back to the Fleet Manager automatically.

If the Fleet Manager becomes unreachable, factories behave according to `fleetBacklogMode` in board config:

- **`cached` (default):** Local backlog and spec work continues normally and reconciles on reconnect.
- **`strict`:** Fleet-filed Backlog and Spec items reject local moves if disconnected past the threshold.

---

## Peer relationships, reviews, and deploy targets

Factories declare peer relationships (`review`, `handoff`, `notify`, `file`) toward sibling factories or the Fleet Manager itself (`fleet:manager`):

- **Peer reviews:** A *Send for review* step parks the sender's ticket in **Review** and routes a review request onto a declared review lane on the receiver's board (or on the Fleet Manager's own board for enterprise sign-off). Marking that review ticket **Done** returns an attributed grant and releases the sender's post-gate steps.
- **Deploy targets:** Each factory defines its default release target (`staging`, `main`, CI), which designed fleet edges can override per release fan-out.

---

## Execution modes and cross-factory routing

Each factory declares its posture, and the Fleet Manager routes work accordingly:

- **Manned** (e.g., a human-operated product team): Humans work the tickets; **Triage** serves as their assignment inbox. Unacknowledged assignments resurface in **Needs attention**.
- **Autonomous**: Agents claim **Queued** work continuously. Routed tickets land in **Backlog** unless the factory grants direct-to-Queued permission.
- **Hybrid**: Agents claim **Queued** work; humans manage **Triage** and the gate.

**Routing rule:** Unclaimed, Fleet-owned backlog items can be reassigned directly. Any ticket already in **Queued** or **In Progress** becomes a **handoff proposal**—creating a linked ticket in the target's Backlog and a trail entry on the source—never a silent move.

When multiple plants share a single [Postgres board](board.md#postgres-board-shared-deployments), claims are atomic and competitive, and the Fleet Manager reports aggregate capacity and utilization.

---

## Communication and offline resilience

All communication runs over outbound HTTPS from each factory to the Fleet Manager, so factories on laptops or behind NAT participate without inbound firewall rules:

- **Factory offline:** The Fleet Manager marks the factory *stale* and queues pending actions until it reconnects.
- **Fleet Manager offline:** Factories continue releasing locally and queue events; replays are deduplicated on reconnect.

To operate a connected factory remotely, open its board link from the Fleet Manager (or act via the Fleet Board): you can pin a Triage ticket **Important**, reorder the queue, add trail notes, and—if permitted—promote it to **Queued** with full user attribution.

---

## Defining fleets in Python (or Circuitry Studio)

Declare a `FleetManager` in plain Python—or draw factories and typed edges (`depends_on`, `hands_off_to`, `notifies`) in Circuitry Studio to generate the same file:

```python
from circuitflow import FleetManager

fleet = FleetManager(
    name="Platform Engineering",
    servers=[
        {"id": "api", "url": "https://api-factory.internal:8000"},
        {"id": "web", "url": "https://web-factory.internal:8000"},
    ],
    flow={
        "edges": [
            {"from": "api", "to": "web", "kind": "hands_off_to"},
        ]
    },
)

if __name__ == "__main__":
    fleet.serve_ui(port=8100)
```

Inside individual factory pipelines, Studio's Fleet palette also maps directly to Python helpers:

- **Cross-factory nodes:** *Fleet peer*, *Send for review*, *Wait for factory*, *Notify fleet*, and *Hand off to factory* compile to station functions over `circuitflow.fleet` alongside the factory's `fleet={...}` config.
- **Lane routing nodes:** *Route to lane* parks finished tickets in a custom lane; *Listen* compiles to `triggers=[...]` to launch runs when tickets arrive in a named lane.

Generated files round-trip cleanly between code and canvas across dialects.

---

## Running in production infrastructure

Both factories and the Fleet Manager are long-lived Python services (not serverless functions):

- **VMs (EC2, Azure VMs, on-prem):** Run each factory and the Fleet Manager under `systemd`.
- **Single-host containers:** Use Docker Compose with `restart: unless-stopped` and persistent volumes for `.circuitflow/` state.
- **Kubernetes (EKS, AKS, GKE):** Run one deployment per factory (with a persistent volume) plus the Fleet Manager deployment, probing `/healthz`.
- **Managed containers (ECS/Fargate, Azure Container Apps):** Keep at least one warm replica with persistent storage or an external database.

**State storage:** Use local SQLite for single-instance setups. Switch to Postgres (`pip install circuitflow[postgres]`, `--db` / `store_path` with a `postgres://` DSN for the Fleet Manager) before running multi-replica or rolling deployments so ticket claims remain atomic.

**Deploy templates:** Ready-to-edit starting points live in [`examples/deploy/`](../examples/deploy) (`Dockerfile.factory`, `docker-compose.yml`, `factory.service`, `fleet.service`, `kubernetes.yaml`). Inject keys, board passwords, and model API keys via your platform's secret store, terminate TLS at your ingress, and restrict fleet ports with security groups.

Upgrades are rolling restarts: tickets, gate holds, messages, and queued actions persist durably and replay without duplicates.

---

## Security model in one paragraph

One key per factory, issued by a Fleet Manager admin, presented over TLS in both directions, scoped per factory, revocable and rotatable from the Fleet Manager (and severable from the factory's own panel). The key opens the fleet API only—reads, events, and the specific actions its scopes name—and never the board's human UI or configuration. Human actions performed through the Fleet Manager carry the human's identity end-to-end and are audited on both sides. A factory that is disconnected (or whose key is revoked) keeps working locally; it simply stops reporting and stops accepting Fleet Manager actions until reconnected.
