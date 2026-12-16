# Factory

> [Docs](README.md) · [Tutorial](tutorial.md) · [API](api.md) · [Models](models.md) · [Agents](agents.md) · [Harness](harness.md) · [Knowledge](knowledge.md) · [Procedures](procedures.md) · [Flows](flows.md) · [Factory](factory.md) · [Board](board.md) · [Issues](issues.md)

On this page: [The shape](#the-shape) · [The manager](#the-manager) ·
[A worked example](#a-worked-example-jira--release-target-output) ·
[What the runtime does](#what-the-runtime-does-with-it) · [The board](#the-board) ·
[What it compiles to](#what-it-compiles-to) · [Fleet Manager](fleet.md)

The whole shape in one declaration — the shortform; the longform and
every knob are below under [The shape](#the-shape):

```python
release_factory = factory(
    board="local", queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=3, worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build", "review": "build"},
    gate="human", then=["integrate", "deploy", "release-pr"],
)
release_factory.serve()      # or .once() for one batch (CI)
```


A factory is a flow with a contract: tickets in from a board, stations that do
the work, a human gate, and an integrate step that lands what passed. It is a
library construct so a factory drawn on a canvas produces a factory that runs
the same as Python.

![The release factory designed in Circuitry Studio](assets/release-factory.png)

The runner core — the shortform declaration and the
longform lane body, board claim/allocate/walk, loop-backs with bounds, the
per-pass gate hold, `then` steps, worktree lanes, `once()` and `serve()`, over
the local (sqlite), memory, or a custom board. Standalone, `serve()` also
serves the board itself in the browser as a direct port of Circuitry's
board: the same columns in the same order (Specs, Issues, Jira, custom
lists incl. Backlog, Triage, Queued, In Progress, Review, Approved,
Shipped), the same dark styling and tints, the New-ticket composer, a
gear icon sliding the factory config panel in from the right (models,
limits, loop-back bound, house rules and test strategies, worktree
policy, connection settings — persisted to the project's
`.circuitflow/config.json` and read by the plant), cards you drag between
lanes, lanes you collapse to shelf strips, drag to rearrange, resize,
and double-click to rename, and a preview pane with details/report/
trace — behind a login when `serve(password=…)` is set. GitHub/Jira
lanes appear when those integrations are connected in config. The
AI-backed manager session is implemented (utility-model overlay over
the deterministic floor, bench-graded — see [The manager](#the-manager)).
In Circuitry those lanes mirror live provider issues (see
[Issues](issues.md)); standalone, the same lanes carry the mirror
entries filed on the board, and dragging one onto a lane promotes it
like any other card. Nothing here needs a real task to use its
mechanics — stations are harness sessions, testable with a scripted
model.

## The shape

```python
release_factory = factory(
    board="local", queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=3, worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build", "review": "build"},
    gate="human", then=["integrate", "deploy", "release-pr"],
)

release_factory.serve()
```

Model this in Circuitry Studio and it writes the Python for you; the file is
the same plant either way. This declaration is the **shortform** (fixed
pipeline); the **longform** is the `@factory` decorator with a custom lane
body, below under "Naming and the service loop".

- **Intake** — `queue` names what "ready" means on the board. `serve()` is the
  plant's loop: it watches the queue, claims while lanes are free, and keeps
  claiming while a batch waits at the gate. `once()` takes one batch (CI).
  The entry is `serve()`, not `run()`, because a plant never runs to
  completion — it serves, indefinitely, until stopped. And when the factory
  runs on its own, outside Circuitry — which it must — `serve()` serves the
  board itself in the browser: a direct port of the Circuitry factory board,
  with the same features — board lanes and ticket/spec cards, the gate
  queue with its dispositions, report trails in the preview pane, and the
  full config panel (models, retry bound, worktree policy,
  house rules, test strategies, integrations) writing the project's config
  files — served by the Python process (stdlib HTTP, localhost by default)
  over the same board data. When the board already has a UI — inside
  Circuitry, or a
  Jira/GitHub feed — the plant serves none and simply feeds from it. The
  served board can sit behind a login set in code —
  `release_factory.serve(password="…")` (or the
  `CIRCUITFLOW_BOARD_PASSWORD` environment variable); with no password it
  serves openly on loopback only, and refuses a non-loopback bind. For a
  team, per-user logins with roles instead:
  `serve(users={"alice": ("…", "operator"), "bob": ("…", "viewer")})` —
  viewers read the board, operators change it. Or your identity
  provider's tokens directly: `serve(oidc={"issuer": "https://…",
  "audience": "circuitflow-board"})` (see [Safety](safety.md)).
- **Pipeline** — the station roles in order. Each role has a default title, a
  default brief at `briefs/<role>.md` (editable), default exit operations and a
  default tool surface. Naming the role is enough.
- **Loop-backs** — the drawn ↻ edges. `loopbacks={validate: build}` says a
  `send_back` from Validate re-runs Build with the findings; the attempts
  counter lives on the envelope and is bounded; over the bound the ticket goes
  to triage.
- **Manager** — allocates the ready tickets to lanes; the library validates the
  plan and creates the worktrees.
- **Gate** — a blocking wait *per pass*: a walk parks its tickets (persisted,
  so the factory survives a restart) and that pass does not proceed to `then`
  until a person drains it. The plant is not braked — the watcher keeps
  claiming and walking new tickets to the gate while one pass waits there,
  so even with nothing running, new arrivals are processed as they land.
- **Then** — the batch steps after the gate, in order.
- **Report out** — the factory reports the run to the board itself.
- **Configuration** — a factory works on a project folder (the same binding a
  harness has). Config is supplied two ways into that one home: in the
  program (the declaration above, the module `CONFIG`), or edited on the
  board's config surface, which writes the same values into the project —
  house rules, test strategy, and the station briefs all live as files in
  the project folder. Every panel field has a code equivalent on the
  `factory(...)` call — `project` (the folder), `model`, `utility_model`,
  `fallback_model`, `max_steps`, `max_duration`, `loopback_retries`,
  `maximize_throughput`, `house_rules`, `local_test_strategy`,
  `cloud_test_strategy`, `environment`, `worktree_scope`, `max_worktrees`,
  `max_threads`, `station_trace`, `show_token_usage` (the board footer's
  opt-in tokens-in/out reading, e.g. `0.05m/1.25m` at the bottom-right),
  `lane_names`, `board_name`, and
  `board_project` (the external board's project key, e.g. Jira's `OPS` —
  distinct from `project`, the folder) — so the
  declaration in code is the whole default configuration. Per-picker model
  options ride the same record as `modelOptions` (`main`/`utility`/
  `fallback`, each `{cli, model, effort}`): the CLI sub-model and effort
  the config panels' gear expanders pick from the CLI's own probed list
  (unset = the CLI's last-used model). The plant resolves them into the
  same bindings a CONFIG entry would build, and the Circuitry writer
  emits them as CONFIG bindings in the generated file. The plant reads
  only the project folder and the code;
  it never looks a value up in a host at run time. Precedence: the code
  declaration is the default; board-edited values override it at run time
  for operational settings (board name, lane names/order, loop-back bound,
  house rules/test strategy — re-read per claim, no restart). Structural
  declaration (pipeline, queue, gate, board, lanes) is code-only.

### The stations

The roles match Circuitry's station palette. Each has a default title, a
default brief at `briefs/<role>.md` (edit it without touching the code), default
exit operations and the right tools.

| Role | What it is for | Notable powers |
|---|---|---|
| `plan` | research, write the plan and the "for check" | reads the project's guide files |
| `build` | make the change | guides; owns the lane's worktree branch |
| `validate` | correctness: conformance and evidence | `send_back` to the station that can fix it |
| `review` | fitness: render or drive the surface | browser tools; `attach` puts captures on the card |
| `security` | compliance audit of what the change touches | `send_back`; only where a ticket needs it |
| `visualqa` | look at the rendered change | browser; screenshots |
| `integrate` | merge the approved lanes' worktrees | batch; `send_back` for conflicts it cannot resolve |
| `retro` | summarise the batch | `file_ticket`, `notify` |
| `deploy` | deploy the batch | git; no loop-back |
| `release-pr` | open the release PR | git; no loop-back |

### Overriding a station

Writing a `@station` is only needed when the role's defaults are not enough:

```python
# Extra instructions to the review station.
@station(role="review")
def review(work: dict) -> dict:
    'Use headless Playwright for visual review.'
```

The **docstring is the station's extra instructions** — the per-node context,
the same way an `@agent` docstring is its prompt. The role still supplies the
exit operations, the tools and the injected orientation; a brief or docstring
cannot remove those. The function name becomes the station's name; `name=`
renames it on the board ("Deploy to staging"). A station with nothing extra
needs no function at all — put the role name in the pipeline.

A station can also be configured with its own model, whichever way it is
declared — `@station(role="review", model="opencode")` on a tuned station,
or `make_station("review", model="opencode")` in the pipeline. `model=`
takes what the factory's `model=` takes: a CONFIG binding name, a bare
CLI name (`"claude-code"` runs Claude Code configured as Opus 5.5 at
high effort unless bound otherwise), or a model object. The station's
own model wins over the plant's for that station.

### Naming and the service loop

The plant is named for the plant, not its output: `release_factory`, not
`release`. You start it (`serve()`), you do not call it — the loop, the claim,
the lane allocation and the gate are the plant's, and it runs until stopped.
`serve()` stops on Ctrl-C or a stop event; it returns a summary with the
pass reports and the served board's URL. Its serving options are
`host`/`port` (loopback, 8000 by default), `password` (board login, or
`CIRCUITFLOW_BOARD_PASSWORD`), `board_ui` (force the served board on/off —
by default it follows board ownership), `poll_interval`, and
`start_paused=True` to come up paused. The board header's Stop button
stops claiming only — running walks finish to the gate — and Run resumes;
the board itself stays up either way.

No board is required: `serve(board_ui=False)` (and `once()`) runs the
plant headless, feeding purely from the board object it was handed — a
Jira/GitHub adapter or any custom board. Nothing is served, no port is
opened; configuration still comes from code and the project config file,
and gate dispositions arrive through the board or a `gate_handler`.

`@factory` remains for the other case: a factory whose per-ticket path is
custom code.

```python
@factory(board="local", queue={...}, gate="human", name="release")
def release_lane(ticket: dict, stations) -> dict:
    plan = stations.plan(ticket)
    built = stations.build(plan)
    verdict = stations.validate(built)
    if not verdict["passed"]:        # your own loop-back logic
        built = stations.build(verdict)
    stations.review(built)
    return built

release = release_lane  # the plant (the decorator rebound the name); release.serve()
```

The plant-level settings stay declarative in both forms — including
`then=[...]`, because then-steps are *batch* steps after the gate, and a
per-ticket lane body cannot express them; custom then-logic lives in
tuned `@station` functions named in the list. What the longform
customises is only the lane interior, as a function.

The `stations` parameter is the lane's station proxy (a one-argument body
may instead import it: `from circuitflow import stations`).

The declaration form is for the template (the pipeline is fixed); the decorator
form is for a path that needs its own logic. In the decorator form the body is
the *lane subflow* — the station loop the manager's streams run, one
invocation per ticket — customised however the path needs. The runtime still
owns intake, the manager, the lanes, the worktrees, the gate and the report
around it; only the lane interior is yours.

### Hooks (optional)

A station can wrap its session with deterministic code on either side. It is
not part of the simple demo; it is here for when a station genuinely needs
code.

```python
@station(
    role="review",
    before=attach_renders,     # (envelope) -> envelope, before the session
    after=verify_captures,     # (result) -> result, after it
)
def review(work: dict) -> dict:
    'Use headless Playwright for visual review.'
```

- **`before(envelope)`** — prepare or check the input, attach artifacts, fail
  fast. Raising stops the station before the model is called.
- **`after(result)`** — check or shape the result before the envelope moves on.
  Raising is a station error, routed like any other.
- Both are plain functions: testable without a model, and visible to the writer
  and reader by name.
- The body is the docstring (the station's extra instructions). Hooks are the
  code path around the session; nothing hides in an empty function.

## The manager

A factory's scheduler is its own role: what work is ready, how many lanes, what
goes on each, what waits, and where a worktree is created.

**It runs as a deterministic floor with an AI overlay**, because a board
is not guaranteed to be clean. Well-formed tickets — parent, acceptance,
dependencies — are scheduled by the floor from rows and spec parenting,
no model involved; the utility-model session (when a model is bound)
judges only what the floor left ungrouped, and a missing or failed
session never stalls the plant. Measured on the manager bench
(Strata qwen4-35b, 2026-12-15): small/medium boards grade at 100%
recall / 0% false links; at 24-ticket scale the session's effort varies
run to run, which is why the floor is law and the overlay may only
group tickets the floor left alone. A default manager runs when a
factory declares none; declare one when the policy needs to say
something specific. The manager is also the stations' **line manager**:
a station give-up is classified by it first (allocation error →
re-allocated internally, transient infra → retried from a fresh pass,
ticket defect/external → Triage *with the manager's question*) — the
user only sees roadblocks that need a customer decision.

```python
@manager(model="fast", brief_file="manager/policy.md")
def schedule(work: dict) -> dict:
    ...
```

- **The manager decides, the library executes.** The manager reads the board
  and the spec tree and returns a plan: lanes, assignments, deferrals (with
  reasons), release order. The library validates that plan — every ticket
  exists, no lane is doubled, caps respected — then creates the worktrees and
  starts the sessions. A malformed plan is rejected by name, not half-run.
- **Read-only tools.** The manager gets board and spec reads. It never creates a
  worktree and never starts a session itself.
- **The plan is data.** It is stored with the run, so "why was this deferred?"
  is answerable, and a test can replay it.
- **The spec split has its own brief file.** "Create backlog tickets" runs
  a harness session over a spec (board reads plus a `split` tool that
  files the jobs, like Circuitry's split harness; CLI models that cannot
  call our tools use the one-shot JSON path instead), with a planning
  brief like a station's:
  put your text in `<project>/briefs/spec-split.md`, or name a file with
  `factory(spec_split_brief_file=...)`; with neither, the built-in brief
  (research-first prerequisites, artefact deliverables, sizing by
  capability) applies. The plan/build/validate/review/visualqa/security
  station presets also carry the `web` tool grant (search providers are
  configurable — see [Models](models.md#web-search)).
- **The fields it reads.** `depends_on` (ticket ids that must be done first —
  the claim waits on them, and they fix the order), `parent_id` (the spec a
  ticket was split from — siblings are one feature), `lands_as` (the spec's
  selector: `"shared"` builds in the main checkout under Plan's file lease,
  `"branch"` on its own feature worktree, `"experimental"` isolated and
  never auto-merged until promoted — see [Board](board.md#the-fields-that-order-the-work)),
  and `order` (the ticket's position in its lane, stamped by board drags;
  Queued claims follow it). Where they're missing, judgement is the AI
  manager's: trails, board state, one read-only code look for an unlinked
  question, then a grouping stamped with its reason — advisory over the
  deterministic floor, so a missing plan never stalls a clean board.
  Each spec also carries a **ledger** (files touched, roadblocks hit,
  executor-stamped at station exits) that later tickets and the manager
  read instead of rediscovering the project.
- **The policy lives in a file** — priorities, release rules, lane limits,
  house constraints — so the factory file stays short.

### Deterministic scheduling

For a clean board, or CI where judgement is unwanted, a deterministic manager
schedules by explicit rule:

```python
@manager(deterministic="fifo")      # or "spec-parenting"
def schedule(work: dict) -> dict: ...
```

It is chosen explicitly, never silently used as a fallback — a factory that
needs judgement should not get FIFO without saying so.

On the canvas the manager's settings live on Intake (threads, worktrees, policy
file, model). The writer emits `@manager` above the factory; the reader maps it
back onto Intake. No new node to learn.

## A worked example: Jira → release (target output)

The shape the writer should emit for the release factory template, configured
to claim Jira issues by status and label. The constructs exist; this example
is **not runnable until the Jira board adapter ships** (use `board="local"`
or a custom board today).

```python
"""Release factory: Jira → plan/build/validate/review → human gate → release."""

from circuitflow import factory, manager

# Credentials come from the environment (JIRA_EMAIL / JIRA_TOKEN, the model
# provider's own variable). Models and bindings live in CONFIG.

CONFIG = {
    "models": {
        "claude-code": {"provider": "cli", "cli": "claude-code",
                        "model": "claude-opus-5-5", "effort": "high"},
        "opencode": {"provider": "cli", "cli": "opencode",
                     "model": "opencode-go/kimi-k3.1-pro", "effort": "deep"},
    }
}

release_factory = factory(
    board="local", board_project="OPS", project="/path/to/your-project", model="claude-code",
    fallback_model="opencode",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=3, worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build", "review": "build"},
    gate="human", then=["integrate", "deploy", "release-pr"],
)

if __name__ == "__main__":
    release_factory.serve()
```

## What the runtime does with it

The declaration says what the plant does; the runtime supplies the rest:

- **claims** up to `lanes` issues from the queue (status + label) and keeps
  claiming into free lanes while a batch waits at the gate;
- hands them to the **manager**, which returns the lane plan; the library
  validates the plan and creates a worktree per lane;
- runs each lane through the **pipeline**;
- when a station exits `send_back`, re-runs the station named by the
  **`loopbacks`** entry with the findings carried forward, up to the bound —
  the drawn ↻ edge;
- **holds** the batch at `gate="human"` until a person approves or declines;
- runs `then=[...]` on the approved batch — the canvas's Then rejoin — and
  reports the outcome to the board.

Every one of those is a declaration in one place, which is why the file stays
a page.

The canvas maps onto it node for node: Intake → `board.claim`, the Loop →
lanes, Plan/Build/Validate/Review → the station calls, Then → `then=`, Human
review → the gate, Integrate → the `then` station, Report out → `board.report`.

## The board

The board is a role with a small protocol — `claim`, `list`, `update`,
`report`, `comment`. The default is sqlite on the local machine; GitHub Issues
and Jira are adapters; the editor's board is one more client of the same
protocol, never a dependency of the library.

A factory works with no board at all: the ticket rides the envelope, which is
what CI and tests want.

## What it compiles to

Two axes, four shapes, all idiomatic — the same canvas, expanded. The
factory's Python button picks by base form (`codeStyle`: compact or
longform) × dialect checkbox (`langGraph`):

- **Compact** — the declaration above: `pipeline` roles, `loopbacks`
  on the `retry()` contract (bounded, findings ride forward), the gate as
  a persisted park on the board, `serve()` as the plant loop.
- **Longform** — the `@factory` decorator over a lane body written out:
  `stations.build(...)`, `stations.validate(...)`, and each drawn
  loop-back as a bounded `for` the reader can follow step by step.
- **LangGraph (short)** — compact + the checkbox: the lane as a graph
  built with the `circuitflow.langgraph` bridge
  (`build_lane_graph`/`run_lane_graph`: station nodes, conditional-edge
  loop-backs, attempts in state), invoked per ticket inside the longform
  body — the smallest LangGraph form.
- **LangGraph (long)** — longform + the checkbox: the lane as a
  `StateGraph` written out (your state class, one editable node
  *function* per station, explicit edges) — the shape a LangGraph user
  writes by hand, with the bridge pieces carrying merge/attempts
  semantics. The next section documents this form in full. The
  board/intake/manager/worktree
  machinery has no LangGraph equivalent — it is host code around the
  graph in every dialect; here `serve()` is that host loop, packaged.
  (Two dialects exist today — CircuitFlow and LangGraph; each is an
  emitter pair over the same canvas spec, so further framework dialects
  slot in without touching the canvas or the plant.)

The lib runs all four because they are one plant at two levels of
expansion: compact is a declaration the longform runtime expands, and
the other three shapes *are* longform bodies. They also interoperate by
hand: `circuitflow.langgraph` adapts any station — a role preset, a tuned
`@station`, an `@agent`/`@harness` callable, or your own function — into
a LangGraph node (`station_node`, `route_loopback`), builds a lane graph
from steps (`build_lane_graph`), and runs one inside a lane
(`run_lane_graph`). A CLI coding harness (Claude Code, OpenCode, Codex…)
behind a station is therefore a LangGraph node like any other: LangGraph
supplies the graph runtime, CircuitFlow supplies what the node does.
(`pip install circuitflow[langgraph]`; the bridge imports lazily.)

### Writing the LangGraph lane by hand

The generated LangGraph form is the smallest one that works, because the
canvas is one shape. LangGraph users write their own graphs — state
schema first, their node functions, edges, compile — and the point of
the bridge is compatibility in both directions: our stations drop into
*your* graph as nodes, and your graph drops into a factory lane as the
body. Hand-written, the same lane reads like the LangGraph code it is:

```python
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from circuitflow import factory, merge_station_result, stations
from circuitflow.langgraph import route_loopback, station_node


class ReleaseState(TypedDict, total=False):
    work: dict        # the ticket envelope, threaded station to station
    exit: str         # the last station's exit op
    findings: str
    attempts: dict    # loop-back counters, keyed "validate->build"


def score_risk(state):  # your own node, mixed in freely
    return {"work": {**state["work"], "risk": "high"}}


def step_build(state):  # a station as a node function — yours to customize
    result = stations.build(state["work"])
    return {"work": merge_station_result(state["work"], result, "build"),
            "exit": result.get("exit", "complete"),
            "findings": result.get("findings", "")}


def step_validate(state):
    result = stations.validate(state["work"])
    attempts = dict(state["attempts"])
    if result.get("exit") == "send_back":
        attempts["validate->build"] = attempts.get("validate->build", 0) + 1
    return {"work": merge_station_result(state["work"], result, "validate"),
            "exit": result.get("exit", "complete"),
            "findings": result.get("findings", ""), "attempts": attempts}


builder = StateGraph(ReleaseState)
builder.add_node("plan", station_node("plan"))
builder.add_node("risk", score_risk)
builder.add_node("build", step_build)
builder.add_node("validate", step_validate)
builder.add_edge(START, "plan")
builder.add_edge("plan", "risk")
builder.add_edge("risk", "build")
builder.add_conditional_edges(
    "validate",
    route_loopback("validate", "build", retries=3, next_node=END),
    ["build", END])
lane_graph = builder.compile()


@factory(board="local", gate="human", name="release")
def release_lane(ticket, stations):
    final = lane_graph.invoke(
        {"work": ticket, "exit": "", "findings": "", "attempts": {}})
    return {**final["work"], "exit": final["exit"] or "complete"}


release = release_lane  # the plant; release.serve()
```

`station_node` runs the station with the factory merge semantics
(envelope threaded, artifacts keyed, trail appended) and counts
loop-back attempts when `loopback=` is given; `route_loopback` is the
conditional router (target within bound, END on exhaustion or
`give_up`/`error` — the plant triages). Own nodes return plain state
updates like any LangGraph node. Because the graph is yours, everything
LangGraph-native works around it: `builder.compile(checkpointer=…)`
with a `thread_id` config for interrupts/resume, `graph.stream(...)` for
token streaming, `Send` fan-out, your own middleware. Inside a lane the
station nodes call through the plant's station proxy (worktrees,
connection cycle, board tools included); outside a lane, pass
`project=`/`model=` to `station_node` and the station runs directly —
which is also how a CLI coding harness becomes a node in a graph that
owes the factory nothing.

## Other frameworks' graphs as lane bodies

Any graph-shaped object can be a lane body through the generic runner —
sync or async-first, invoked or streamed. The runner finds the entry
point (`ainvoke`, `invoke`, `run_async`, `run`, a stream), crosses the
sync-lane/async-graph boundary per invocation, maps the envelope to the
framework's state and back (custom `to_state=`/`from_state=`/`invoke=`
when a framework's signature differs), and forwards streaming chunks as
events — to your `on_event=` callback and, inside a lane, onto the board
ticket's trail:

```python
from circuitflow import factory, run_graph


@factory(board="local", gate="human", name="release")
def release_lane(ticket):
    return run_graph(my_graph, ticket)


release = release_lane  # the plant; release.serve()
```

## The Google ADK dialect

The factory writer's dialect choice also writes the lane as a Google ADK
workflow (`pip install circuitflow[adk]`). Short form: the bridge
assembles the workflow for you — `build_lane_workflow([...],
loopbacks={...})` and `run_lane_workflow(workflow, ticket)` in the lane.
Long form: the workflow written out ADK-style, one editable node
function per station:

```python
from google.adk.workflow import DEFAULT_ROUTE, START, Edge, Workflow, node

from circuitflow import factory, stations
from circuitflow.adk import END_ROUTE, end_node, run_lane_workflow, station_event


@node(name="validate")
async def step_validate(ctx):
    result = stations.validate(ctx.state["work"])
    return station_event(ctx, result, "validate", loopback=("build", 3))


end = end_node()  # give_up/error/exhaustion route here; the branch ends

lane_workflow = Workflow(name="release", edges=[
    (START, step_build),
    Edge(from_node=step_build, to_node=step_validate, route=DEFAULT_ROUTE),
    Edge(from_node=step_build, to_node=end, route=END_ROUTE),
    Edge(from_node=step_validate, to_node=step_build, route="build"),
    Edge(from_node=step_validate, to_node=end, route=END_ROUTE),
])
```

`station_event` performs the merge/attempts/routing (`merge_station_result`
semantics, the route the edges match) so the node body stays a station
call plus one line; the merge stays lib-owned, identical across dialects.
ADK's dynamic form works too: a driver node (`@node(rerun_on_resume=True)`)
looping `await ctx.run_node(step)` imperatively, with the step nodes as
ordinary `@node` functions. Inside a lane the node adapters call through
the plant's station proxy; the workflow runs through an in-memory ADK
session per ticket (`run_lane_workflow`), so no session service is needed
to use ADK graphs as lane bodies.

## The IBM BeeAI dialect

The factory writer's dialect choice also writes the lane as an IBM
BeeAI workflow (`pip install circuitflow[beeai]`; beeai-framework
requires Python >=3.11,<3.14). Short form: the bridge assembles the
workflow for you — `build_lane_workflow([...], loopbacks={...})` and
`run_lane_workflow(workflow, ticket)` in the lane. Long form: the
workflow written out BeeAI-style, one editable step function per
station, routing by the returned step name:

```python
from beeai_framework.workflows import Workflow

from circuitflow import factory, stations
from circuitflow.beeai import LaneState, apply_station_result, run_lane_workflow


def step_validate(state):
    result = stations.validate(state.work)
    return apply_station_result(state, result, "validate",
                                loopback=("build", 3))


lane_workflow = Workflow(schema=LaneState, name="release")
lane_workflow.add_step("build", step_build)
lane_workflow.add_step("validate", step_validate)
```

`apply_station_result` performs the merge/attempts/routing (the next
step's name, the loop-back target within its bound, or `Workflow.END`
for give_up/error/exhaustion) so the step body stays a station call
plus one line. Inside a lane the step adapters call through the plant's
station proxy, exactly as in the other dialects.

## The CrewAI dialect

The factory writer's dialect choice also writes the lane as a CrewAI
Flow (`pip install circuitflow[crewai]`; crewai requires Python
>=3.10,<3.14). Short form: the bridge builds the flow for you —
`build_lane_workflow([...], loopbacks={...})` and
`run_lane_workflow(flow, ticket)` in the lane. Long form: a
`Flow[LaneState]` subclass written CrewAI-style, one editable router
method per station:

```python
from crewai.flow.flow import Flow, router, start

from circuitflow import factory, stations
from circuitflow.crewai import LaneState, apply_station_result, run_lane_workflow


class ReleaseFlow(Flow[LaneState]):
    @start()
    @router("to_build")
    def build(self):
        result = stations.build(self.state.work)
        return apply_station_result(self.state, result, "build",
                                    next_name="validate")

    @router("to_validate")
    def validate(self):
        result = stations.validate(self.state.work)
        return apply_station_result(self.state, result, "validate",
                                    loopback=("build", 3))


lane_flow = ReleaseFlow()
```

Every station is a router returning a label (`to_<next>`, the loop-back
target within its bound, or `to_end` for give_up/error/exhaustion —
the uniform router form is what lets a plain station stop the walk).
`apply_station_result` performs the merge/attempts/routing so the
method body stays a station call plus one line. Inside a lane the
method adapters call through the plant's station proxy, exactly as in
the other dialects.

## The LlamaIndex dialect

The factory writer's dialect choice also writes the lane as a
LlamaIndex Workflow (`pip install circuitflow[llama]`). Short form:
the bridge builds the workflow for you —
`build_lane_workflow([...], loopbacks={...})` and
`run_lane_workflow(workflow, ticket)` in the lane. Long form: the
workflow written out LlamaIndex-style, one editable `@step` method per
station, one event class per station (routing is by event type):

```python
from workflows import Workflow, step
from workflows.events import StartEvent, StopEvent

from circuitflow import factory, stations
from circuitflow.llama import apply_station_result, lane_event_cls, run_lane_workflow

BuildEvent = lane_event_cls("build")
ValidateEvent = lane_event_cls("validate")
EVENTS = {"build": BuildEvent, "validate": ValidateEvent}


class ReleaseWorkflow(Workflow):
    @step
    async def step_validate(self, ev: ValidateEvent) -> BuildEvent | StopEvent:
        result = stations.validate(ev.work)
        return apply_station_result(ev, result, "validate", events=EVENTS,
                                    loopback=("build", 3))
```

`apply_station_result` performs the merge/attempts/routing (the
loop-back target's event within its bound, `StopEvent` carrying the
final state on give_up/error/exhaustion) so the step body stays a
station call plus one line. The lane state rides on the events
themselves (`work`/`exit`/`findings`/`attempts`). Inside a lane the
step adapters call through the plant's station proxy, exactly as in
the other dialects.

## The Strands dialect

The factory writer's dialect choice also writes the lane as a Strands
graph (`pip install circuitflow[strands]`). Short form: the bridge
builds the graph for you — `build_lane_workflow([...],
loopbacks={...})` and `run_lane_workflow(graph, ticket)` in the lane.
Long form: the graph written out Strands-style, one editable executor
class per station on a `GraphBuilder`, edges conditioned on the lane
exit:

```python
from strands.multiagent.graph import GraphBuilder

from circuitflow import factory, stations
from circuitflow.strands import StationExecutor, run_lane_workflow, station_looped_back, station_proceeds


class ValidateNode(StationExecutor):
    def __init__(self):
        super().__init__("validate", loopback=("build", 3))

    def run_station(self, work):
        return stations.validate(work)


builder = GraphBuilder()
builder.add_node(ValidateNode(), node_id="validate")
builder.set_entry_point("build")
builder.add_edge("validate", "build", condition=station_looped_back("validate", "build", 3))
builder.add_edge("validate", "review", condition=station_proceeds("validate", has_loopback=True))
lane_graph = builder.build()
```

Graph nodes must be executors, so the bridge's `StationExecutor` (a
`MultiAgentBase`) is the node unit: it runs the station on the
envelope in the invocation state, merges the result, and records the
exit the edge conditions read. `send_back` within its bound traverses
the loop-back edge; exhaustion and give_up traverse no edge, so the
walk ends with the exit restored for the plant to triage. Inside a
lane the executors call through the plant's station proxy, exactly as
in the other dialects.

## What ships

The runner core (shortform + longform, manager validation, loop-backs,
gate hold, `then`, worktrees, reports), the board protocol with
local/sqlite, Postgres, and custom boards, the served browser board,
the full code↔panel configuration, the AI-backed manager session over
its deterministic floor, and the factory writer in Circuitry — the
factory editor's Python button generating all the code styles above.
Fleets of these factories are coordinated by the
[Fleet Manager](fleet.md) (see also [Fleet design & SDLC](fleet-design.md)).
