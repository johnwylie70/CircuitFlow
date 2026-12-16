# The board: how a ticket moves

> [Docs](README.md) · [Tutorial](tutorial.md) · [API](api.md) · [Models](models.md) · [Agents](agents.md) · [Harness](harness.md) · [Knowledge](knowledge.md) · [Procedures](procedures.md) · [Flows](flows.md) · [Factory](factory.md) · [Board](board.md) · [Issues](issues.md)

The board is where work is picked, watched and disposed of. The plant
claims only from **Queued**; everything else is the human's curation
surface and the trail of what happened. The same operations are plain
functions over any board object — the served board's UI and your code
drive one API (full table under [The board API](#the-board-api-crud-and-move)):

```python
from circuitflow import create_ticket, list_tickets, move_ticket
from circuitflow.board import SqliteBoard

board = SqliteBoard("factory.db")              # or MemoryBoard in tests
ticket = create_ticket(board, {"id": "WEB-9", "title": "Export CSV fix",
                               "status": "Ready for Factory"})
move_ticket(board, ticket["id"], to_list="Queued")   # the plant may claim it now
open_tickets = list_tickets(board)
```

## The lanes

- **Specs** — abstract briefs (goal, acceptance, no file paths). Right-click
  a spec card → **Create backlog tickets** runs the plant's model over it
  and files the split into Backlog as ordered jobs (see the card menu below).
- **Issues / Jira** — mirrors of your trackers when connected; drag an
  issue onto a lane to take it on (see [Issues](issues.md)).
- **Backlog** — the curation shelf. Work waits here until you pick it.
- **Triage** — the allocation desk: captures, adaptors, and everything
  the plant could not finish lands here with its reason attached.
- **Queued** — the feed. Dragging a card here is the act that says the
  factory may pick this up.
- **In Progress, Review, Approved** — derived lanes: where cards
  actually are in their walk (working / parked at the human gate /
  approved), whatever lane they were dragged from.
- **Shipped** — one card per push: what landed, as one record per batch.

Beyond the system lanes, **defined (custom) lanes** are added in the
board's own setup — the gear's **Lanes** section — and a plant's routing
uses them: a Route-to-lane station parks finished work in a named lane,
and a Listen trigger fires the plant when a ticket arrives in one. The
lanes the pipeline moves through are therefore set up on the board, not
buried in code.

## Displaying the board

The served board has two presentations, switched from the header
(**Board** / **List**, persisted in the project config): the kanban of
vertical lanes, and a file-tree **list** where each lane is a folder and
its tickets sit indented beneath it — same lanes, same order, same drag
paths, just stacked. Lanes collapse in both (a collapsed lane is a shelf
strip in Board mode, a bare folder header in List mode, and still a drop
target either way). Tapping a lane selects it (new tickets land there);
tapping the selected lane again toggles its expansion — the chevron
always toggles immediately.

Dragging works the same in both presentations. A mouse (or pen) drags a
card immediately; on a touch screen, **long-press a ticket to lift it**,
drag it over the destination lane (collapsed lanes included — the ticket
appends there), and release. Order inside a lane rearranges the same way
in list view. The header's theme button toggles light / dark (persisted;
in light theme the header bar stays dark when your OS is in dark mode).
Circuitry's own board follows the app theme instead.

## The fields that order the work

Three ticket fields carry the relationships; the manager reads them
deterministically first, and judges with AI where they're missing:

- **`depends_on`** — ticket ids that must be **done before this one is
  claimed**. The manager holds the ticket until its prerequisites land;
  the chain also fixes their run order inside a feature.
- **`parent_id`** — the spec this ticket was split from. Siblings form
  one feature: one lane at a time, in dependency order. (Whether that
  feature shares one worktree is the spec's `lands_as`, next.)
- **`lands_as`** — set on **specs**: how the feature lands. `"shared"`
  (the default) builds in the main checkout under Plan's file lease and
  ships with the plant; `"branch"` is a complete epic on its own
  `factory/<feature>` branch/worktree that merges alone when done;
  `"experimental"` is isolated like branch but never auto-merges until
  you promote it (the board's spec preview select, or
  `board.update(spec_id, lands_as="branch")`). Split children inherit
  it. It overrides the factory's `worktree_scope` for that spec, and
  the manager may suggest a change but never flips it silently.
- **`order`** — the ticket's position in its lane, stamped `0, 1, 2…` by
  dragging on the board and stored on the ticket. Queued claims follow
  it, so dragging to the top of Queued is "do this next". Unstamped
  tickets keep insertion order.

Missing links are the AI manager's job: a ticket with no parent and no
`depends_on` rows gets judged from its trail and the board (reading code
once for an unlinked question), and the conclusion is stamped back as
grouping + reason — advisory over the deterministic floor, never instead
of the user's own rows. See [Factory](factory.md#the-manager).

### Creating a spec, and the spec ledger

A spec is a board item with `kind: "spec"` in the Specs lane — abstract
(goal, scope, acceptance, what to split by; never file paths):

```python
board.add({
    "id": "SPEC-1", "title": "Dark mode toggle", "kind": "spec",
    "list": "Specs", "state": "queued", "lands_as": "shared",
    "notes": "Goal\n- a toggle that switches the app theme\n\nDone when\n- ...",
})
```

Small specs can be dragged to Backlog/Queued and run as one ticket;
big ones split via the board's **Create backlog tickets** action (the
plant's split harness) into ordered Backlog jobs. Every spec carries a
**ledger** (`ledger` field on the spec record): files stations touched
and roadblocks they hit, stamped by the plant at station exits. Later
tickets on the spec read it in their envelope (`spec_ledger`) instead of
rediscovering the project, and the manager reads the same footprints
when allocating.

## The card menu

Right-click a card (same menu as Circuitry's board):

- **Send to station** (Queued tickets) — the walk starts at that station;
  everything upstream is skipped.
- **✦ Create backlog tickets** (specs, marked AI) — the plant's model
  reads the spec and files coarse jobs into Backlog, each a child of the
  spec (`parent_id`) with explicit `depends_on` chains and `order`
  stamps. Repeating a split skips titles already filed from that spec.
- **Duplicate** — a copy in the same lane.
- **Decline** — off the board and never claimed; the ticket stays in the
  store with its reason.
- **Delete** — removed from the store.

## Selecting several tickets

⌘/Ctrl-click toggles a card in or out of the selection; Shift-click
ranges from the last clicked card within the lane. Dragging any selected
card carries the **whole selection** — dropped at the insertion line it
lands as a block, in the selection's order, in another lane or at a new
position in its own. The block's tickets take consecutive `order` stamps
at the drop point, so claims follow the dragged order.

## When things fail (what you see where)

Failures are never silent on the board:

| Failure | Where you see it |
|---|---|
| Spec split model error / no jobs | Red banner under the header naming the cause + a `spec-split-error` entry on the spec's trail |
| Web search provider refused / rate-limited / unreachable | Amber banner under the header (latest provider + reason + recent-failure count, last 10 minutes); the tool result to the model carries the same error |
| Connection/provider outage during a walk | 🔌 badge on the card while the connection cycle backs off (20s → 5min, main↔fallback alternating); the ticket is held, never filed |
| Station failure / loop-back exhaustion | Ticket files to **Triage** with the model's own reason; full story in the preview's Trace/Log tabs |
| Model quirk (empty/no-exit reply) | One retry on the fallback model, recorded on the trail; a second failure files to Triage |

For the timestamped, whole-process story, opt into the debug log —
`configure_logging("DEBUG", filename="…")` in code or
`CIRCUITFLOW_LOG=DEBUG` in the environment (see
[API at a glance](api.md#logging--debugging-opt-in)).

## The board API: CRUD and move

The same operations the served board's UI performs are plain functions
over any board object (`circuitflow.board`, re-exported at top level):

| Function | What it does |
|---|---|
| `create_ticket(board, {...})` | Add a ticket; returns the stored ticket |
| `get_ticket(board, id)` | Read one ticket, or `None` |
| `list_tickets(board, state=None)` | List tickets in lane order |
| `update_ticket(board, id, **fields)` | Set fields (`state=`, `list=`, `order=`, `trail=`, …) |
| `delete_ticket(board, id)` | Remove the ticket from the store |
| `move_ticket(board, id, state=None, to_list=None, order=None, before_id=None)` | Move a ticket between lanes/states |

```python
from circuitflow import create_ticket, move_ticket, board as board_api

ticket = create_ticket(my_board, {
    "id": "WEB-9", "title": "Export CSV includes hidden columns",
    "status": "Ready for Factory", "labels": ["factory-ready"],
})

# Lane moves are data, not gestures: state/list change, order stamps the
# position, and the trail records the move. `before_id` inserts into that
# ticket's lane at that point — the whole lane is restamped, so the order
# the factory claims from is the order you just set.
move_ticket(my_board, "WEB-9", state="queued", to_list="queued")
move_ticket(my_board, "WEB-9", before_id="WEB-3")   # top of WEB-3's lane, next claim
board_api.delete_ticket(my_board, "WEB-9")
```

A custom board implements the protocol surface — `add`, `ready`,
`claim`, `update`, `get`, `list`, `report`, `reports` are what the plant
requires; `delete` and `move` complete the parity (the helpers above
delegate to them when present, and `move_ticket` falls back to `update`
when a board has no `move`).

Sessions that reason over the board — the manager, every station, and
the spec splitter — investigate through one shared read-only tool set
(Circuitry's `factory.board` parity): `board_overview` (every lane with
counts and card summaries), `board_search` (by text or lane word), and
`board_fetch` (one ticket in full). None of them can move or file
through these tools; writing stays with the plant, the board actions,
and the split tool.

### Postgres board (shared deployments)

`SqliteBoard` is the right board for one plant on one machine. When
several plants or replicas must read the same queues — a VM group, a
rolling deploy, any topology where a local file would diverge — use
`PostgresBoard`: one implementation for the whole Postgres family (RDS,
Cloud SQL, Azure Database for PostgreSQL, Neon, Supabase's connection
strings), installed as an extra so the core stays stdlib-only:

```bash
pip install circuitflow[postgres]
```

```python
from circuitflow.board import PostgresBoard

board = PostgresBoard()              # CIRCUITFLOW_BOARD_DATABASE_URL or DATABASE_URL
plant = factory(board=board, ...)    # or factory(board="postgres", ...) — URL from the env
```

`claim` is a single conditional UPDATE there, so two plants racing for
one ticket cannot both win it. SQLite boards run in WAL mode for the
same single-machine reason (readers don't block the writer).

## One ticket end to end

1. **Queue.** You drag a Backlog (or Triage, or mirror) card to Queued.
   Dependencies gate the claim: a prerequisite that isn't done keeps the
   ticket waiting.
2. **Claim.** Intake claims claimable Queued stock, the manager
   allocates it to lanes, and the card moves to **In Progress**. In the
   Python library the claim matches your `queue` (status + label);
   dragging a card to Queued stamps that match, so promoted issues are
   claimable next poll.
3. **Pipeline.** Plan → Build → Validate → Review, each a harness
   session in the lane's worktree. A `send_back` loops back with the
   findings, bounded; over the bound — or on `give_up`/`error` — the
   ticket files to **Triage** with the model's own reason, and unrelated
   work keeps running.
4. **Gate.** A completed ticket parks in **Review**. That pass then
   holds until the Review lane is empty — but the plant is not braked:
   other passes keep claiming while tickets accumulate in Review.
5. **Your call.** Approve (button, or drag to **Approved**), reject to
   Triage with a comment, or drag back to **Queued** for another pass —
   a fresh envelope, the full report trail preserved for every station
   to read.
6. **After the gate.** The `then` steps run for the drained batch —
   Integrate merges the approved work, then whatever your factory
   defines (Deploy, Release PR) — and the plant files its report. In
   Circuitry a feature's tree merges only when its last member is Done;
   a member still walking holds that tree.

Approve at your cadence, drag at yours: the board is the projection of
every station op, so the card's trail is the whole story of the walk.
