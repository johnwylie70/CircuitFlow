# Tutorial: your first factory

> [Docs](README.md) · [Tutorial](tutorial.md) · [API](api.md) · [Models](models.md) · [Agents](agents.md) · [Harness](harness.md) · [Knowledge](knowledge.md) · [Procedures](procedures.md) · [Flows](flows.md) · [Factory](factory.md) · [Board](board.md) · [Issues](issues.md)


In principle the setup is all simple: one file, a board, a pipeline, a
gate, and `serve()`. This tutorial leads with that setup, shows the board
it produces as the result, and explains the pipeline as the node workflow
it is — then walks each piece in order.

![The served ticket board — the result of the setup: Specs, Backlog, Triage, Queued, In Progress, Review, Approved and Shipped lanes](assets/served-board.png)

That board is the whole setup's result. Its lanes are defined in its own
setup — the gear opens the config panel: project folder, models, **Lanes**
(where the defined, custom lanes are added), house rules and test
strategies — and every card carries its history on its trail.

The pipeline behind the board is a workflow of nodes: stations wired
between intake and a human gate.

![The release factory drawn on a canvas — stations wired in a loop between intake and a human gate](assets/release-factory.png)

Alternatively, you can design in Circuitry Studio and it will generate
the code: a factory doc in the editor holds the workflow as nodes, and
the generator writes exactly the file below — two-way, so editing in
the code editor moves the diagram and the other way round.

## 1. The whole setup in one look

```python
from circuitflow import factory

release_factory = factory(
    board="local", project="/path/to/your-project", model="claude-code",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=2, worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build", "review": "build"},
    gate="human",
    then=["integrate", "deploy", "release-pr"],
)

if __name__ == "__main__":
    release_factory.serve(port=8765)   # the board in your browser
```

Five moves: a board to read work from, a project and model to work in, a
pipeline of stations, a human gate before release, and `serve()` — which
puts the board above in your browser. The sections below add the pieces
one at a time to one file, `my_factory.py`.

## 2. Put work on the board

A factory reads tickets from a board. The local board is a sqlite file in
your project folder — no server to run, nothing to sign up for.

```python
from circuitflow.board import SqliteBoard

board = SqliteBoard(".circuitflow/board.sqlite3")
board.add({
    "id": "WEB-1", "title": "Export CSV includes hidden columns",
    "status": "Ready for Factory", "labels": ["factory-ready"],
})
```

Three fields do the ordering work from here on: `depends_on` lists ticket
ids that must be done before this one is claimed, `parent_id` links a
ticket to the spec it was split from, and `order` is its position in its
lane (dragging on the board stamps it; Queued claims follow it). The
manager reads all three deterministically — and where they're missing,
it judges with AI instead (see [Factory](factory.md#the-manager)).

Larger work starts as a **spec** — abstract, never naming files — with a
`lands_as` mode saying how it lands: `"shared"` (default; builds in your
checkout alongside other work), `"branch"` (its own branch/worktree,
merges alone when done — a complete epic), or `"experimental"` (an
isolated spike that never merges until you promote it):

```python
board.add({
    "id": "SPEC-1", "title": "Dark mode toggle", "kind": "spec",
    "list": "Specs", "state": "queued", "lands_as": "shared",
    "notes": "Goal\n- a theme toggle\n\nDone when\n- the toggle switches the theme",
})
```

A small spec can run as one ticket; a big one splits from the served
board's **Create backlog tickets** action into ordered Backlog jobs.
Drag tickets to **Queued** to let the plant pick them up. When a station
hits a roadblock, the work manager absorbs it first — only decisions
that need you reach Triage, with the manager's question attached.

## 3. Pick the model the stations will use

Ask each CLI what it accepts, then bind it. (The probe section in
[Models](models.md) has the ten-line program; `claude-opus-5-5` at
`high` effort is the configuration used here.)

```python
CONFIG = {
    "models": {
        "claude-code": {"provider": "cli", "cli": "claude-code",
                        "model": "claude-opus-5-5", "effort": "high"},
        "opencode": {"provider": "cli", "cli": "opencode",
                     "model": "opencode-go/kimi-k3.1-pro", "effort": "deep"},
    }
}
```

The factory then writes `model="claude-code"`: the CLI's name, bound
above to Opus 5.5 thinking at high effort. `fallback_model="opencode"`
names the second binding — OpenCode running its latest Kimi model — for
the connection cycle and the one quirk retry.

## 4. Tune one station, name the rest by role

A role name in the pipeline uses that role's default station. Write a
`@station` only where this project does something its own way — here,
review always renders in a headless browser:

```python
from circuitflow import station

# Extra instructions to the review station
@station(role="review")
def review(work: dict) -> dict:
    'Use headless Playwright for visual review.'
```

A station can also carry its own model — `@station(role="review", model="opencode")` —
and its model wins over the plant's for that station.

## 5. Declare the plant, in detail

```python
from circuitflow import factory

release_factory = factory(
    board=board, project="/path/to/your-project", model="claude-code",
    fallback_model="opencode",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=2, worktrees=True,
    pipeline=["plan", "build", "validate", review],
    loopbacks={"validate": "build", "review": "build"},
    gate="human",
    then=["integrate", "deploy", "release-pr"],
)
```

Finished tickets park at the human gate. Failed validation loops back to
Build with the findings (twice by default, then Triage). A batch parked
at the gate never stops the plant claiming new work.

## 6. Run it, watch it, approve it

```python
if __name__ == "__main__":
    release_factory.serve(port=8765)   # the board's port — yours to set
```

`serve()` prints nothing and runs until stopped. Open
**http://127.0.0.1:8765** in your browser — that is the board URL it
serves (loopback; port 8000 is the default when you pass no `port=`;
`host=` binds other interfaces, and a non-loopback bind requires
`password=`). This is the same board as in Circuitry, served by the
Python process:

Put a login on the board with `serve(password="…")` — or set
`CIRCUITFLOW_BOARD_PASSWORD` in the environment instead of writing it in
code. The login form asks for a username as well as the password: it
defaults to `operator`, or whatever you name with
`factory(board_username=…)`. Every `serve()` option is tabled in
[API at a glance](api.md#serving-the-plant).

![The served ticket board: Specs, Backlog, Triage, Queued, In Progress, Review, Approved and Shipped lanes](assets/served-board.png)

- **Stop** (header) stops claiming; **Run** resumes. The board stays up either way.
- Approve work in **Review** (button or drag to Approved); the held pass then runs its `then` steps.
- The **gear** opens the config panel — including **Lanes**, where the defined, custom lanes are added. Values saved there (`.circuitflow/config.json`) override the code defaults at runtime — loop-back bound, board name, lane names, house rules and test strategies.

For CI, `once()` runs one batch and returns its report instead of serving
forever.

## Where to go next

- [Factory](factory.md) — the longform, the manager, hooks, and the
  whole configuration in code.
- [Models](models.md) — bindings, probing CLIs, effort levels.
- [Harness](harness.md) — what a station session actually is.
- [API](api.md) — every public name, one line each.
