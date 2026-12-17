# The ticket's journey

A factory is a build-and-review pipeline: plan, build, validate, review
behind a human gate, then release. The tickets it moves are written by
people — specs, bug reports, feature requests — and arrive from the
board, Jira, GitHub issues, the Fleet Manager's board or a QA/tester
board. This page follows one ticket from wherever it was born to
shipped, across factories and the Fleet Manager, and shows where each
hop is configured — in Python, or drawn in Circuitry Studio. Read
[The board](board.md) for how a ticket moves inside one factory; this is
the same story at fleet scale.

## The unit: a ticket and its trail

The ticket is the unit of work; the **trail** is its diary. Every hop
appends an entry — a lane move, a station verdict, a loop-back with
findings, a gate decision, a review request or grant, a hand-off
proposal, a release event — and the trail is stored with the ticket on
the board, survives restarts, and is readable on the card and in the
Fleet console. Two neighbours worth knowing:

- **Run records** ([Durable runs](runs.md)) narrate one *execution* —
  what the process did, node by node. The trail narrates the *ticket*.
- **Fleet events** are the manager's copy of cross-factory hops, queued
  and replayed when a factory reconnects.

Together they answer the only audit question that matters: *why is this
ticket here?*

## Act 1 — where it is born

Tickets arrive from the board and from everywhere work is tracked; the
factory only cares about the lane they land in:

- **Authored on the board** — specs, bug reports, feature requests,
  written by people. A spec in the **Specs** lane is split by *Create
  backlog tickets* into ordered child tickets (`parent_id`,
  `depends_on`) that the plant claims in dependency order.
- **Mirrored** from Jira or GitHub (`queue` status/label matching —
  [Issues](issues.md)); the mirror keeps IDs and syncs state back.
- **Routed in from another board** — the Fleet Manager's board or a
  QA/tester board sending work into this factory (Act 3).
- **Any tracker at all** through the board API (`create_ticket`) —
  scripts and UIs plug in at this seam; nothing is Jira-specific.

## Act 2 — inside the factory

A claimed ticket gets a lane and a git worktree, then walks
`plan → build → validate → review`. Failed checks **loop back** with
findings appended to the trail, so the next build iteration sees exactly
what the last one got wrong. The finished pass parks at the **human
gate**; approved work runs the post-gate steps (`integrate`, `deploy`,
`release-pr`). Every one of these hops is a trail entry — the build
iterations are visible on the card, not just in logs.

## Act 3 — across peers and the fleet

Factories declare **peers** toward siblings or the manager itself, and
the work crosses on typed edges:

- **Review** — *Send for review* parks the sender's ticket in **Review**
  and routes a review request onto a declared lane on the receiver's
  board (or the Fleet Manager's, for enterprise sign-off). Marking that
  review ticket **Done** returns an attributed grant and releases the
  sender's post-gate steps.
- **Hand off** — routed work becomes a linked ticket in the target's
  Backlog plus a trail entry on the source: a **proposal**, never a
  silent move. Anything already Queued or In Progress is never yanked.
- **Notify / file** — events to the manager, tickets filed into another
  plant's backlog.

A peer — a sibling factory, a **QA/tester board** walking its
validation protocol — can **reject or send back with a comment**: the
ticket returns to
the originating factory's trail with the findings attached, and the
build loop re-runs against them. The Fleet Manager sits above all of
this — cross-factory routing, peer reviews, release-train sign-off —
over outbound HTTPS only, so plants on laptops or behind NAT
participate without firewall rules; offline factories queue events and
replay them, deduplicated, on reconnect.

## Coding it, or drawing it

The same wiring exists as data and as canvas. In Python, a factory
declares its peers and a fleet declares its edges:

```python
release_factory = factory(
    board="local", project="/path/to/your-project",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    pipeline=["plan", "build", "validate", "review"],
    gate="human", then=["integrate", "deploy", "release-pr"],
    fleet={"peers": [
        {"ref": "circuitflow:qa", "kind": "review", "lane": "API review"},
        {"ref": "circuitflow:manager", "kind": "notify"},
    ]},
)

fleet = FleetManager(
    name="Platform Engineering",
    servers=[
        {"id": "api", "url": "https://api-factory.internal:8000"},
        {"id": "web", "url": "https://web-factory.internal:8000"},
    ],
    flow={"edges": [{"from": "api", "to": "web", "kind": "hands_off_to"}]},
)
```

In **Circuitry Studio** the Fleet palette is the same file: *Fleet peer*,
*Send for review*, *Wait for factory*, *Notify fleet* and *Hand off to
factory* compile to station functions over `circuitflow.fleet`; *Route to
lane* and *Listen* compile to lanes and `triggers=[...]`. Draw the edge,
get the Python; edit the Python, get the edge.

## One ticket, end to end

1. A Jira issue mirrors into **factory-api**'s Backlog; someone promotes
   it to Queued — trail: *mirrored, promoted*.
2. The plant claims it (lane + worktree), walks plan/build/validate;
   validate sends it back once with findings — trail: *claimed, plan
   done, build done, validate → build (findings), build done, validate
   done*.
3. It parks at the gate; an operator sends it for review to
   **factory-web** — trail: *gate, review requested*.
4. factory-web's reviewer marks the review ticket Done — the attributed
   grant releases factory-api's post-gate: integrate, deploy,
   release-pr — trail: *review granted, integrated, deployed, PR opened*.
5. The Fleet Manager signs the release train; the ticket ships — trail:
   *release approved, shipped*.

If step 4's reviewer had rejected it instead, the comment and findings
would ride the trail back into factory-api and step 2's loop would run
again — same ticket, same record, one more iteration.

## Beyond software development

The factory and the Fleet Manager are the software-development instance
of the machinery, not its limit. What CircuitFlow lets you design is the
harnesses (`@harness`, `@agent`), the teams (boards, lanes, peers,
gates) and the ticket flow between them — management, dev teams, test
teams. The ticket is those teams' communication protocol: request work,
report an issue, approve, send back with findings — between any two of
them, human or agent, with the trail as the record of every exchange.

Deep automation aims at a planned release: the plant runs its loop hard
when a release train is ready — gate, then the release steps — while
between releases work moves as tickets behind human gates. Point the
same primitives at other work — research, content, operations — and
teams of agents, and humans supervising agents, collaborate over the
same boards, trails and peer wiring.

## Where to go next

- [The board](board.md) — lanes, fields and the card menu inside one factory
- [Issues](issues.md) — mirroring Jira and GitHub, and plugging in any tracker
- [Fleet Manager](fleet.md) — operating the estate: console, roles, security
- [Fleet design & SDLC](fleet-design.md) — choosing factory types and edges
- [Durable runs](runs.md) — the execution-side record
