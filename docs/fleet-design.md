# Designing your SDLC with factories: the Fleet Manager design guide

*For engineering organisations adopting software factories.*

The big story is simple: **a company's software work is created as specs
and tickets, and moved** — across teams and factories — by people, by the
Fleet Manager, and by automation. Work enters boards from wherever the
organisation keeps it (drafted as a spec, filed by a person, mirrored in
from Jira or GitHub); it flows to the dev or the team manning a station
to action it, to testers with their own factory and devices, or to the
manager manning the fleet for review; and any flow between teams and
factories can be designed. What it is of value to an enterprise is the
management of three things: the **action** — work moving and being acted
on; the **product** — the specs, epics and slices each team ships; and
the **release** — how it all comes together as a version: gated, and
shipped on its release train. CircuitFlow is the tools and framework —
completely customisable Python, open and pip-installable, extended by
your team with its own stations and plants. Alternatively, you can
design in Circuitry Studio — the full IDE and workflow design editor —
and it will generate the code; the generated files are plain Python
your team owns and edits. This guide is the
design of that flow: how a board is set up,
how a factory or the fleet is wired to talk to itself and its peers, how
tickets move, and how the whole manages work flowing between teams. Read
this before the [Fleet Manager guide](fleet.md); the two documents
together are the complete design — this one explains the model and the
scenarios, that one is the operating manual.

## The model in one page

A **factory** is a plant and the board in front of it. The plant turns
tickets into reviewed, integrated work: Intake claims from Queued, the
stations walk each ticket, a human gate parks finished work, and
post-gate steps land it. The **board** is where the team adds and judges
work, and its lanes are defined in the board's own setup — the gear's
Lanes section: the system lanes plus any custom lanes the team creates
for its own planning. How a ticket moves through a factory is set out in
[How a ticket moves](#how-a-ticket-moves) below.

A **fleet** is every factory a company runs, and the **Fleet Manager** is
the desk above them: its own board for the programme's specs and
decisions, and the wiring that makes the factories talk to each other.
Factories connect as **peers** through declared relationships — review,
hand-off, notify, wait — so one team's done work travels onto another
team's board, and the Manager routes, files and releases instead of
factories wiring to each other directly. Epics, sprints and release
slices are the teams' own planning objects; the scenarios below use them
as working knowledge, and the Manager sees the whole programme from
above the boards.

What the design gives a company is work flowing between teams as
factories: each team keeps its own board, its own logins and its own
pace; the estate divides the programme across them; and tickets move
between teams along the declared relationships — not in lockstep, with
an audit trail on every ticket saying how it travelled.

## Factory types

| Type | Pipeline | Manned by | Its board is for |
|---|---|---|---|
| **Build factory** (autonomous) | Plan → Build → Validate → Review → Gate → Integrate/PR | Nobody day-to-day; machines claim Queued work | The plant's own queue, driven by events and the manager's routing |
| **Build factory** (manned) | Same stations, humans claim and work tickets | A dev team (e.g. iOS developers) | The team's working board; Triage is their assignment queue |
| **QA factory** | Intake → Validate (device test protocol) → Review gate. **No Build station** | Testers — internal, or an outsourced device lab | Test tickets, device/build evidence, QA reports |
| **Fleet Manager** (super-factory) | Intake (factory events) → match release → fan out → collect → manager gate | The team manager / architect | Epic specs, release coordination tickets, decisions |

A QA factory deserves emphasis, because companies often ask whether testing
is "a lane in the Fleet Manager" or "a station in each build factory." It is
neither: when testers are different people (or a different company) with
physical devices, they get their **own factory** — their own board, their
own logins, a pipeline that cannot build anything, only evaluate. Its
report is the verdict the release waits for.

## How a ticket moves

The core premise is simple: **specs and tickets are created, and moved.**
Work enters a board from wherever your organisation keeps it — drafted as
a spec by the team or the Fleet Manager, filed by a person, or mirrored
in from Jira or GitHub — and from there it moves to wherever the action
is: to a dev, or the team manning a station to action the ticket; to
testers with their own factory, devices and logins; or to the manager
manning the fleet for review. The Fleet Manager and the plant's
automation move tickets as part of the design — filing follow-ups on
peer boards, parking work for a peer's grant, releasing a train — and
people move them too: approving, triaging, dragging.

Inside a factory, the plant adds exactly three moves of its own; every
other move is yours:

- **Finished work parks in Review.** When a pass completes, the gate
  parks the ticket there for a person to approve.
- **Stuck work files to Triage.** A station that cannot finish — a
  roadblock, a finding it cannot judge, retries exhausted — lands the
  ticket in Triage with its reason on the card; so does the work manager
  when it judges a ticket needs a person's decision rather than more
  machine work. Triage is where automated work hands off to a human.
- **Approving runs the post-gate.** Marking reviewed work Done is a
  human move — and its arrival in Done is what runs the post-gate steps
  (integrate, deploy, release PR). Rejecting sends it back; both are
  designed into the board.

Those three are the plant's whole opinionated movement surface inside a
factory. Between factories and across the estate, movement is declared
and designed: peer relationships (review, hand-off, notify, wait), lane
triggers, route-to-lane parking — any flow between teams and factories
can be drawn, however your organisation divides the work.

The two human-facing lanes have distinct jobs, and keeping them apart is
what makes the board readable: **Review** is "approve this finished work"
(the gate's output); **Triage** is "decide what to do with this stuck work"
(the automation handing off to you).

## Designing a factory in Circuitry

A factory is plain Python, written like any library use: a `factory(…)`
declaration, a pipeline of role names, an `@station` where the project
does something its own way — the [tutorial](tutorial.md) builds one end
to end. Alternatively, you can design in Circuitry Studio and it will
generate the code: a factory canvas holds the plant as nodes — Intake,
stations, the human gate, post-gate steps — the new-factory sheet ships
the release, PR, migration, QA and wired fleet-estate templates as
rewritable starting points.

![A release factory designed on the Circuitry canvas: stations, gate, and post-gate steps](assets/release-factory.png)

The generated file is plain Python your team owns and edits:

```python
from circuitflow import factory, station

CONFIG = {
    "models": {
        "claude-code": {"provider": "cli", "cli": "claude-code",
                        "model": "claude-opus-5-5", "effort": "high"},
    }
}

def notify_fleet(work):
    """Notify Fleet node: report this release to the Fleet Manager."""
    import os
    import uuid as _uuid
    from circuitflow.fleet import RemoteFactory
    url = os.environ.get("CIRCUITFLOW_FLEET_URL", "")
    if not url:
        return {"exit": "complete", "summary": "fleet notify skipped (CIRCUITFLOW_FLEET_URL unset)"}
    try:
        RemoteFactory(url, os.environ.get("CIRCUITFLOW_FLEET_TOKEN") or None).report_events([{
            "event_id": str(_uuid.uuid4()), "kind": "release.pr_opened",
            "release_train": str(work.get("release_train") or ""),
            "artifacts": work.get("artifacts") or {},
            "ticket_id": work.get("id") or work.get("ticket_id"),
        }])
    except Exception as exc:  # the release exists; the fleet catches up
        return {"exit": "complete", "summary": "fleet notify deferred: %s" % exc}
    return {"exit": "complete", "summary": "fleet notified"}

release_factory = factory(
    board="local", project="/path/to/your-project", model="claude-code",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=3, worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build", "review": "build"},
    gate="human",
    then=["integrate", "deploy", "release-pr", notify_fleet],
    fleet={"id": "backend", "system": "backend"},
)
release_factory.serve()
```

Three things to notice:

- **Notify Fleet is a node, not a webhook you bolt on.** Drop it after the
  PR step; every release it makes reports itself to the Fleet Manager —
  branch, PR link, release train — with no model call involved.
- **`fleet={…}` is identity, not plumbing.** The factory declares who it
  is (`id`, `system`, execution mode, peers). Connection — Fleet Manager
  URL and the issued key — is entered once on the served board's config
  panel by an operator (see the Fleet Manager guide).
- **The file is the deployment.** Run it on a laptop, a VM under systemd,
  or in a container; each factory is one long-lived process with its own
  board port. The Fleet Manager guide's deployment section covers the
  enterprise topologies (AWS/Azure/VM/Kubernetes).

## Designing the fleet itself

Draw the fleet the same way: **Factory** nodes for each plant, a
**Fleet Manager** hub node, and typed edges between factories
(`depends_on` — wait for it; `hands_off_to` — when it releases, file the
follow-up there; `notifies` — keep it informed). The same Python button
generates the super-factory declaration:

```python
from circuitflow import FleetManager

fleet = FleetManager(
    name="Acme systems",
    servers=[
        {"id": "backend", "system": "backend",
         "url": "https://backend-factory.corp:8000", "token_env": "BACKEND_FLEET_TOKEN"},
        {"id": "ios", "system": "ios",
         "url": os.environ.get("IOS_FACTORY_URL", "")},
        {"id": "android", "system": "android",
         "url": "https://android-factory.corp:8000"},
    ],
    flow={"edges": [
        {"from": "backend", "to": "ios", "kind": "hands_off_to"},
        {"from": "backend", "to": "android", "kind": "hands_off_to"},
    ]},
)
fleet.serve_ui(port=8100)
```

At runtime the Fleet Manager renders those peer relationships live — factories
as nodes around the manager hub, events travelling up, pushes travelling
down, animated only while something is actually happening. The Overview
puts that map above **Needs attention**: everything parked in Triage,
waiting at Review, offline, or awaiting delivery, grouped and one click
from the ticket:

![The Fleet Manager Overview: the fleet map — factories around the manager hub — above the grouped Needs attention list](assets/fleet-overview.png)

## The boards you will live in

**A factory board** (each factory serves its own; Circuitry's editor board
is the same board):

![The served factory board: Specs, Issues, Jira, Backlog, Triage, Queued, In Progress, Review, Approved, Shipped](assets/served-board.png)

**The Fleet Manager Board** — the cross-factory working surface: every
factory's tickets in one lane view, colour-coded by factory, with the
route row above it and a detail drawer on click (edit, flag, move,
comment, route, trail):

![The Fleet Manager Board: every factory's tickets in one lane view, colour-coded by factory, route row above, filter and drawer controls](assets/fleet-board.png)

Two surfaces deserve naming, because they are easy to confuse:

- **Specs & backlog** is the Fleet Manager's *own* board: the manager's
  specs, release-coordination tickets, and decisions, plus the filing
  queue of items waiting to reach a factory. It works like any factory
  board (drag, edit, gate) because the manager is one.
- **Board** is where the estate is worked: drag a card between lanes to
  move it on its own factory, drop it on a factory in the route row to
  send it there — into a manned team's Triage, into an autonomous
  factory's Backlog, or as a handoff proposal onto another factory's
  ticket.

**The Design page** draws the architecture itself: the configured flow
and the declared review relationships, in the Circuitry node language,
with the grants still waiting on a receiver listed below the graph. It
pairs with the declaration that produces it — the Fleet canvas's
generated manager, edges carrying their trigger and deploy tags:

![The Fleet Manager Design page: the hub-and-spoke fleet graph with the peers' configured relationships — review lanes in amber — above the list of grants awaiting a receiver](assets/fleet-design.png)

```python
fleet = FleetManager(
    name="Acme systems",
    servers=[{"id": "backend", "url": os.environ.get("BACKEND_FACTORY_URL", "")},
             {"id": "ios", "url": os.environ.get("IOS_FACTORY_URL", "")}],
    flow={"edges": [
        {"from": "backend", "to": "ios", "kind": "hands_off_to",
         "on": "release.*", "deploy": ["staging"]},
    ]},
)
```

and, inside the sending factory's canvas, the **Send for review** node
compiles to a real station — the walk finishes, the ticket parks for the
peer's grant, and the grant releases the release then-steps:

```python
def send_for_review(work):
    from circuitflow.fleet import send_for_review_station
    return send_for_review_station("circuitflow:ios", lane="API review")(work)
```

The code is the contract both ways: the reader parses a generated
`FleetManager(…)` — or a factory's `fleet={peers, relationships, deploy}`
— back into the same canvas shapes, so peers, relationships and deploy
targets survive a canvas → code → canvas round trip, in every dialect.

## Scenarios: five ways companies actually run this

### 1. Solo developer, one factory, no Fleet Manager

One dev, one factory, one custom lane named after the release
(`board` → custom list `2.0`). They drag spec tickets into the lane,
queue them when ready, and work the gate. The Fleet Manager adds nothing
at this scale — which is fine; factories are valuable alone. Add the
Fleet Manager when a second team or a second platform appears.

### 2. CTO release planning (staggered epic)

Priya creates the epic under Releases — description, acceptance,
per-factory slices (`backend → API v3`, `ios → 2.0`, `android → 1.4
parity`). She defines a **lane shape** ("every factory grows a lane named
for its version") and pushes it; each factory board gains its lane under
its local name. iOS races ahead; Android joins the epic at *planning*
stage weeks later. Nothing is in lockstep except the edges that genuinely
order work (the API contract). Her C-level view is the epic: stage per
factory, blockers, decisions awaiting her gate.

### 3. Backend-first fan-out

Backend's factory pushes its branch and opens the PR; its Notify Fleet
node reports the release. The Fleet Manager's flow fans out: iOS and
Android each receive a filed ticket in their release lane — when *they*
are ready to pick it up, each on its own cadence. The epic's coordination
ticket (on her Specs & backlog board) tracks the train until every slice reports
done, then lands in Review for Priya's gate.

### 4. Manned-team coordination

The iOS factory is manned by developers, so its Triage lane is a human
assignment queue, not a failure lane. Priya drags an issue there from the
Board; it arrives as a ticket reporting her as the reporter,
awaiting acknowledgement. Unacknowledged assignments resurface in her
Attention queue. The factory's plant does not claim manned Triage work —
humans do, visibly.

### 5. Device QA gate (outsourced testing)

The QA factory is a separate deployment run by the test team: pipeline
`Intake → Validate → Gate`, brief = the device test protocol (devices,
OS versions, build under test, acceptance script). The flow routes each
release slice to it automatically (`ios 2.0 slice → qa`). Testers work
tickets on *their* board and exit with a QA report — verdict per
acceptance line, evidence attached. **Pass:** the epic slice advances
(tested → ready to commit). **Fail:** the finding is filed both back to
the origin factory's Triage (fix it) and onto the epic (stage reverts,
Priya sees it at her gate) — and the release does not commit until QA
passes. When Priya tests personally instead, the same pattern shrinks to
a QA lane on her own board; the standalone QA factory is for when
testers are other people.

## Sharing specs: who writes what, where

- **The manager/architect** owns epics (Releases) and cross-factory
  specs (Specs & backlog). These are the programme's source of truth.
- **A dev manning a station** can author a spec in their own factory to
  craft a feature; it starts local and is **shared up** to the epic when
  ready (provenance keeps the author/factory attached). Other factories
  see that it exists and what it decided.
- **Per-factory slices** are derived tickets: when a spec is assigned to a
  factory, it files into that factory's backlog/release lane with a link
  back to the epic — each team then splits and runs it their way.

The rule of thumb: **epics and specs flow down and across; tickets and
reports flow back up.** Lanes are local; epics are shared.

## Release lifecycle per slice

`planning → building → PR/gate → QA → integrated → done`

Each factory slice walks it at its own pace. The gates that matter
cross-factory are the peer relationships: a slice cannot start its client work
before the API slice's PR event; a release cannot commit before its QA
slice reports pass. Everything else is local autonomy.

## Security and topology (summary)

One key per factory, issued by the Fleet Manager, used in both directions
(reporting up, scoped actions down), revocable per factory; humans keep
their own board logins, and actions through the Fleet Manager carry the
human's identity onto the factory's trail. Factories that are offline
(laptop-hosted, behind NAT) participate by polling: events queue locally
and reconcile with deduplication on reconnect, so a factory going down
never loses work or blocks the fleet. Full detail in the
[Fleet Manager guide](fleet.md#security-model-in-one-paragraph) and
[Fleet deployment](enterprise.md).

## Where to go next

- Operating the Fleet Manager day to day (keys, permissions, board
  semantics): [Fleet Manager](fleet.md).
- Designing one factory: [Factory](factory.md) · [The board](board.md).
- Hosting in production (AWS/Azure/VM/Kubernetes, secrets, health):
  [In production](enterprise.md).
