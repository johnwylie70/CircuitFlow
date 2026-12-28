# API Reference — Runtime

Telemetry, run records, boards, serving, scheduling, jobs, sandboxing, cloud/fleet and utilities. Part of the [API Reference](api.md).

## circuitflow.allocation

Pure deterministic allocation helpers — the manager's reusable floor.

These are the mechanics behind a factory's manager: dependency ordering,
feature grouping, worktree decisions and plan validation. They work on plain
ticket dicts and can be called from any custom pipeline or workflow without
declaring a factory.

### DefaultManager

**class**

```python
class DefaultManager(worktree_scope: str = 'ticket', worktrees: bool = False) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `worktree_scope` | str | 'ticket' | positional or keyword |
| `worktrees` | bool | False | positional or keyword |

Deterministic allocation with feature grouping.

The spec is the feature: tickets sharing a parent form one feature, a
`dependsOn` chain is one feature in order, independent tickets are their
own. The lane pool serves one feature per lane; a batch takes each
feature's first eligible ticket (dependencies done), lanes fill feature by
feature, and a chain advances one link per claim. The grouping is stamped
on each assignment as `feature`; the manager also chooses each
assignment's `worktree` decision (key/scope, or False for the main
checkout).

#### plan (method)

```python
def plan(ready: List[Dict[str, Any]], free_lanes: int, done_ids: FrozenSet[str] = frozenset()) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ready` | List[Dict[str, Any]] |  | positional or keyword |
| `free_lanes` | int |  | positional or keyword |
| `done_ids` | FrozenSet[str] | frozenset() | positional or keyword |

### allocation_plan

```python
def allocation_plan(ready: List[Dict[str, Any]], free_lanes: int, *, done_ids: Iterable[str] = (), worktree_scope: str = 'ticket', worktrees: bool = False) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ready` | List[Dict[str, Any]] |  | positional or keyword |
| `free_lanes` | int |  | positional or keyword |
| `done_ids` | Iterable[str] | () | keyword only |
| `worktree_scope` | str | 'ticket' | keyword only |
| `worktrees` | bool | False | keyword only |

Deterministic allocation plan: one feature per lane, dependencies first.

### dependencies

```python
def dependencies(ticket: Dict[str, Any]) -> List[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket` | Dict[str, Any] |  | positional or keyword |

Ticket ids this ticket waits on (`depends_on` / `dependsOn`).

### eligible_tickets

```python
def eligible_tickets(ready: Iterable[Dict[str, Any]], done_ids: Iterable[str] = ()) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ready` | Iterable[Dict[str, Any]] |  | positional or keyword |
| `done_ids` | Iterable[str] | () | positional or keyword |

Ready tickets whose `depends_on` rows are all in ``done_ids``.

### feature_groups

```python
def feature_groups(ready: List[Dict[str, Any]], done_ids: Iterable[str] = ()) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ready` | List[Dict[str, Any]] |  | positional or keyword |
| `done_ids` | Iterable[str] | () | positional or keyword |

Deterministic feature grouping over the eligible ready tickets.

A spec parent forms one feature; a dependency chain roots at its first
member (or its parent spec); standalone tickets are their own feature.
Returns ``[{"id", "reason", "members": [...]}]`` in claim order.

### lands_as_of

```python
def lands_as_of(ticket: Dict[str, Any], board: Any = None) -> Optional[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket` | Dict[str, Any] |  | positional or keyword |
| `board` | Any | None | positional or keyword |

The selector for a ticket: its own, else its parent spec's.

### lands_as_value

```python
def lands_as_value(record: Dict[str, Any]) -> Optional[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `record` | Dict[str, Any] |  | positional or keyword |

### normalise_plan

```python
def normalise_plan(raw: Any, ready: List[Dict[str, Any]]) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `raw` | Any |  | positional or keyword |
| `ready` | List[Dict[str, Any]] |  | positional or keyword |

A manager's answer -> assignment dicts. Ids, tickets or dicts accepted.

### parent_of

```python
def parent_of(ticket: Dict[str, Any]) -> Optional[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket` | Dict[str, Any] |  | positional or keyword |

### validate_plan

```python
def validate_plan(assignments: List[Dict[str, Any]], ready: List[Dict[str, Any]], free_lanes: int) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `assignments` | List[Dict[str, Any]] |  | positional or keyword |
| `ready` | List[Dict[str, Any]] |  | positional or keyword |
| `free_lanes` | int |  | positional or keyword |

Validate a plan: known ready tickets, no duplicates, within lane cap.

### worktree_decision_for_lands

```python
def worktree_decision_for_lands(lands: str, feature_key: Any) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `lands` | str |  | positional or keyword |
| `feature_key` | Any |  | positional or keyword |

### Constants (circuitflow.allocation)

| Name | Value |
|---|---|
| `LANDS_AS_VALUES` | `('shared', 'branch', 'experimental')` |

---

## circuitflow.board

The factory board: where tickets live, claim by claim.

A board is the plant's intake and memory. Tickets wait in a queue; the plant
claims them, works them in flight, parks them at the human gate (``review``),
and finishes them ``done`` or ``triage``. Stations append to a ticket's trail
as they work; the plant writes a report row per pass.

The library ships two boards: ``MemoryBoard`` (ephemeral; tests and custom
embeddings) and ``SqliteBoard`` (the local board — a file in the project, so a
parked pass survives a restart). Any object with this surface is a board — a
Jira/GitHub/custom adapter implements the same methods and the plant feeds
from it without knowing the difference. Tickets are plain dicts throughout:
``id``, ``title``, ``kind`` ("ticket"/"spec"), ``status``, ``labels``,
``depends_on``, ``state``, ``lane``, ``worktree``, ``trail``, ``order``
(the ticket's position within its lane — the served board stamps it on a
drag; unstamped tickets keep insertion order), plus whatever the source
system carries.

### Board

**protocol** — base: Protocol

```python
class Board(*args, **kwargs)
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `args` |  |  | var positional |
| `kwargs` |  |  | var keyword |

The surface a plant needs. Structural: implement it, feed the plant.

#### add (method)

```python
def add(ticket: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket` | Dict[str, Any] |  | positional or keyword |

#### ready (method)

```python
def ready(queue: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | Optional[Dict[str, Any]] | None | positional or keyword |

#### claim (method)

```python
def claim(ticket_id: str, lane: Any = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `lane` | Any | None | positional or keyword |

#### update (method)

```python
def update(ticket_id: str, *, state: Optional[str] = None, trail: Optional[Dict[str, Any]] = None, **fields: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `state` | Optional[str] | None | keyword only |
| `trail` | Optional[Dict[str, Any]] | None | keyword only |
| `fields` | Any |  | var keyword |

#### get (method)

```python
def get(ticket_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### delete (method)

```python
def delete(ticket_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### move (method)

```python
def move(ticket_id: str, *, state: Optional[str] = None, to_list: Optional[str] = None, order: Optional[float] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `state` | Optional[str] | None | keyword only |
| `to_list` | Optional[str] | None | keyword only |
| `order` | Optional[float] | None | keyword only |

#### list (method)

```python
def list(state: Optional[str] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `state` | Optional[str] | None | positional or keyword |

#### report (method)

```python
def report(record: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `record` | Dict[str, Any] |  | positional or keyword |

#### reports (method)

```python
def reports() -> List[Dict[str, Any]]
```

### MemoryBoard

**class**

```python
class MemoryBoard(tickets: Iterable[Dict[str, Any]] = ()) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `tickets` | Iterable[Dict[str, Any]] | () | positional or keyword |

An ephemeral, thread-safe board. Tests and embedded plants.

#### add (method)

```python
def add(ticket: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket` | Dict[str, Any] |  | positional or keyword |

#### ready (method)

```python
def ready(queue: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | Optional[Dict[str, Any]] | None | positional or keyword |

#### claim (method)

```python
def claim(ticket_id: str, lane: Any = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `lane` | Any | None | positional or keyword |

#### update (method)

```python
def update(ticket_id: str, *, state: Optional[str] = None, trail: Optional[Dict[str, Any]] = None, **fields: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `state` | Optional[str] | None | keyword only |
| `trail` | Optional[Dict[str, Any]] | None | keyword only |
| `fields` | Any |  | var keyword |

#### get (method)

```python
def get(ticket_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### delete (method)

```python
def delete(ticket_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### move (method)

```python
def move(ticket_id: str, *, state: Optional[str] = None, to_list: Optional[str] = None, order: Optional[float] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `state` | Optional[str] | None | keyword only |
| `to_list` | Optional[str] | None | keyword only |
| `order` | Optional[float] | None | keyword only |

#### list (method)

```python
def list(state: Optional[str] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `state` | Optional[str] | None | positional or keyword |

#### report (method)

```python
def report(record: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `record` | Dict[str, Any] |  | positional or keyword |

#### reports (method)

```python
def reports() -> List[Dict[str, Any]]
```

### PostgresBoard

**class**

```python
class PostgresBoard(url: Optional[str] = None, *, tickets: Iterable[Dict[str, Any]] = ()) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `url` | Optional[str] | None | positional or keyword |
| `tickets` | Iterable[Dict[str, Any]] | () | keyword only |

The shared board: tickets and reports in a Postgres database.

For deployments where SQLite is the wrong shape — several plants or
replicas reading the same queues, a VM group, a factory that must
survive any one box. One implementation covers the whole Postgres
family (RDS, Cloud SQL, Azure Database for PostgreSQL, Neon,
Supabase's pooled/direct connection strings): it is all the same
wire. The driver is the `postgres` extra (`pip install
circuitflow[postgres]`, psycopg); the core library stays stdlib-only
and imports it lazily. The connection string comes from `url=`, else
`CIRCUITFLOW_BOARD_DATABASE_URL`, else the conventional
`DATABASE_URL` — credentials live in the environment, never the file.

Storage mirrors SqliteBoard (ticket JSON in one row per ticket, a
`seq` for insertion order), with one upgrade: `claim` is a single
conditional UPDATE, so two plants racing for the same ticket cannot
both win it.

#### add (method)

```python
def add(ticket: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket` | Dict[str, Any] |  | positional or keyword |

#### ready (method)

```python
def ready(queue: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | Optional[Dict[str, Any]] | None | positional or keyword |

#### claim (method)

```python
def claim(ticket_id: str, lane: Any = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `lane` | Any | None | positional or keyword |

#### update (method)

```python
def update(ticket_id: str, *, state: Optional[str] = None, trail: Optional[Dict[str, Any]] = None, **fields: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `state` | Optional[str] | None | keyword only |
| `trail` | Optional[Dict[str, Any]] | None | keyword only |
| `fields` | Any |  | var keyword |

#### get (method)

```python
def get(ticket_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### delete (method)

```python
def delete(ticket_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### move (method)

```python
def move(ticket_id: str, *, state: Optional[str] = None, to_list: Optional[str] = None, order: Optional[float] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `state` | Optional[str] | None | keyword only |
| `to_list` | Optional[str] | None | keyword only |
| `order` | Optional[float] | None | keyword only |

#### list (method)

```python
def list(state: Optional[str] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `state` | Optional[str] | None | positional or keyword |

#### report (method)

```python
def report(record: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `record` | Dict[str, Any] |  | positional or keyword |

#### reports (method)

```python
def reports() -> List[Dict[str, Any]]
```

#### close (method)

```python
def close() -> None
```

### SqliteBoard

**class**

```python
class SqliteBoard(path: Any, tickets: Iterable[Dict[str, Any]] = ()) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | Any |  | positional or keyword |
| `tickets` | Iterable[Dict[str, Any]] | () | positional or keyword |

The local board: tickets and reports in a sqlite file in the project.

A parked gate pass is just tickets in ``review`` state in this file, so
killing and restarting the plant resumes exactly where it stopped.

#### add (method)

```python
def add(ticket: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket` | Dict[str, Any] |  | positional or keyword |

#### ready (method)

```python
def ready(queue: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | Optional[Dict[str, Any]] | None | positional or keyword |

#### claim (method)

```python
def claim(ticket_id: str, lane: Any = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `lane` | Any | None | positional or keyword |

#### update (method)

```python
def update(ticket_id: str, *, state: Optional[str] = None, trail: Optional[Dict[str, Any]] = None, **fields: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `state` | Optional[str] | None | keyword only |
| `trail` | Optional[Dict[str, Any]] | None | keyword only |
| `fields` | Any |  | var keyword |

#### get (method)

```python
def get(ticket_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### delete (method)

```python
def delete(ticket_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### move (method)

```python
def move(ticket_id: str, *, state: Optional[str] = None, to_list: Optional[str] = None, order: Optional[float] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `state` | Optional[str] | None | keyword only |
| `to_list` | Optional[str] | None | keyword only |
| `order` | Optional[float] | None | keyword only |

#### list (method)

```python
def list(state: Optional[str] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `state` | Optional[str] | None | positional or keyword |

#### report (method)

```python
def report(record: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `record` | Dict[str, Any] |  | positional or keyword |

#### reports (method)

```python
def reports() -> List[Dict[str, Any]]
```

#### close (method)

```python
def close() -> None
```

### check_board

```python
def check_board(board: Any) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |

Fail early, by name, when a custom board misses part of the surface.

### create_ticket

```python
def create_ticket(board: Any, ticket: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |

Create (add) a ticket on the board. Returns the stored ticket.

### delete_ticket

```python
def delete_ticket(board: Any, ticket_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |
| `ticket_id` | str |  | positional or keyword |

Delete a ticket from the board. Boards without `delete` say so by name.

### get_ticket

```python
def get_ticket(board: Any, ticket_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |
| `ticket_id` | str |  | positional or keyword |

Read one ticket by id, or None.

### list_tickets

```python
def list_tickets(board: Any, state: Optional[str] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |
| `state` | Optional[str] | None | positional or keyword |

List tickets (optionally one state), in the board's lane order.

### move_ticket

```python
def move_ticket(board: Any, ticket_id: str, *, state: Optional[str] = None, to_list: Optional[str] = None, order: Optional[float] = None, before_id: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |
| `ticket_id` | str |  | positional or keyword |
| `state` | Optional[str] | None | keyword only |
| `to_list` | Optional[str] | None | keyword only |
| `order` | Optional[float] | None | keyword only |
| `before_id` | Optional[str] | None | keyword only |

Move a ticket to a state and/or list, optionally before another ticket.

`before_id` inserts the ticket into that ticket's lane at that point:
the lane (same state+list) is restamped with sequential `order`
values, so the move is the order the factory claims from. With no
`state`/`to_list`, the ticket adopts the target ticket's lane.

### update_ticket

```python
def update_ticket(board: Any, ticket_id: str, *, **fields: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |
| `ticket_id` | str |  | positional or keyword |
| `fields` | Any |  | var keyword |

Update fields on a ticket (`state=`, `list=`, `order=`, `trail=`...).

### Constants (circuitflow.board)

| Name | Value |
|---|---|
| `STATES` | `('queued', 'in-flight', 'review', 'done', 'triage')` |

---

## circuitflow.board_server

The board, served by the plant itself (stdlib HTTP, no dependencies).

When a factory runs outside Circuitry there is no host board — so `serve()`
serves one: a direct port of the Circuitry factory board (InboxEditor),
server-rendered by this process over the same board data. Same columns in
the same order (Specs, Issues, Jira, custom lists incl. Backlog, Triage,
Queued, In Progress, Review, Approved, Shipped), same zinc styling
and tints (dark by default; light via the header theme toggle), same
header gestures (New ticket composer, Run/Stop, + List,
the Board/List display-mode switch, the gear that slides the config panel
in from the right, search), drag a
card between lanes (or move it from the card menu's Move submenu — other
lanes only, landing with the target lane scrolled into view; on a phone
the preview and config panels take the whole screen; on touch, long-press
a card to lift it, then drag — a mouse drags immediately), drag a column header to rearrange lanes, collapse a
lane to its shelf strip (tap a lane to select it, tap it again to toggle
its expansion), rename lanes, and the FactoryConfigPanel fields
persisted to the project's `.circuitflow/config.json` for the plant to read.

If a password is set the whole board sits behind a login (one shared
password, a session cookie); the caller decides whether that is wanted.

### BoardConfig

**class**

```python
class BoardConfig(path: Optional[Any] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | Optional[Any] | None | positional or keyword |

The factory config the served board edits — one JSON file in the project.

Keys mirror Circuitry's FactoryConfigPanel/config-core so the same
vocabulary travels both ways. Credentials are never stored here (env).

#### all (method)

```python
def all() -> Dict[str, Any]
```

#### reload (method)

```python
def reload() -> Dict[str, Any]
```

#### get (method)

```python
def get(key: str, default: Any = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `default` | Any | None | positional or keyword |

#### save (method)

```python
def save(values: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `values` | Dict[str, Any] |  | positional or keyword |

#### lane_names (method)

```python
def lane_names() -> Dict[str, str]
```

#### list_names (method)

```python
def list_names() -> Dict[str, str]
```

#### custom_lists (method)

```python
def custom_lists() -> List[str]
```

#### ensure_review_lanes (method)

```python
def ensure_review_lanes() -> List[str]
```

Seed the receiver's review lanes from declared fleet
relationships: every review relationship this board receives gets a
lane — its declared name, else one named after the sender — so the
right lanes appear without hand-editing board config.

#### collapsed (method)

```python
def collapsed() -> List[str]
```

#### board_display_mode (method)

```python
def board_display_mode() -> str
```

#### board_display_mode_explicit (method)

```python
def board_display_mode_explicit() -> bool
```

#### token_usage (method)

```python
def token_usage() -> Dict[str, int]
```

The factory's cumulative tokens-in/out tally (plant-written,
board-read; see Factory._record_token_usage).

#### show_token_usage (method)

```python
def show_token_usage() -> bool
```

The opt-in footer (`showTokenUsage`): default off.

#### board_theme (method)

```python
def board_theme() -> str
```

#### column_order (method)

```python
def column_order() -> List[str]
```

#### lane_widths (method)

```python
def lane_widths() -> Dict[str, int]
```

#### integrations (method)

```python
def integrations() -> Dict[str, Any]
```

#### connected_lanes (method)

```python
def connected_lanes() -> List[str]
```

### BoardServer

**class**

```python
class BoardServer(board: Any, *, password: Optional[str] = None, config: Optional[BoardConfig] = None, project_label: Optional[str] = None, queue: Optional[Dict[str, Any]] = None, on_pause: Optional[Any] = None, on_resume: Optional[Any] = None, is_paused: Optional[Any] = None, board_name: Optional[str] = None, username: Optional[str] = None, station_names: Optional[List[str]] = None, on_spec_split: Optional[Any] = None, users: Optional[Dict[str, Any]] = None, oidc: Optional[Dict[str, Any]] = None, fleet_config: Optional[Dict[str, Any]] = None, fleet_descriptor: Optional[Any] = None, fleet_events: Optional[Any] = None, fleet_token: Optional[str] = None, fleet_action_hook: Optional[Any] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |
| `password` | Optional[str] | None | keyword only |
| `config` | Optional[BoardConfig] | None | keyword only |
| `project_label` | Optional[str] | None | keyword only |
| `queue` | Optional[Dict[str, Any]] | None | keyword only |
| `on_pause` | Optional[Any] | None | keyword only |
| `on_resume` | Optional[Any] | None | keyword only |
| `is_paused` | Optional[Any] | None | keyword only |
| `board_name` | Optional[str] | None | keyword only |
| `username` | Optional[str] | None | keyword only |
| `station_names` | Optional[List[str]] | None | keyword only |
| `on_spec_split` | Optional[Any] | None | keyword only |
| `users` | Optional[Dict[str, Any]] | None | keyword only |
| `oidc` | Optional[Dict[str, Any]] | None | keyword only |
| `fleet_config` | Optional[Dict[str, Any]] | None | keyword only |
| `fleet_descriptor` | Optional[Any] | None | keyword only |
| `fleet_events` | Optional[Any] | None | keyword only |
| `fleet_token` | Optional[str] | None | keyword only |
| `fleet_action_hook` | Optional[Any] | None | keyword only |

Serves one board over HTTP. Start/stop with the plant's serve().

#### oidc_claims (method)

```python
def oidc_claims(token: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `token` | str |  | positional or keyword |

Verified OIDC claims for a bearer token, or None. JWKS is
cached per kid; an unknown kid refetches once (key rotation).

#### display_name (method)

```python
def display_name() -> str
```

The wordmark text: board-edited config, else factory(board_name=), else CircuitFlow.

#### expected_username (method)

```python
def expected_username() -> str
```

The login username: board-edited config, else factory(board_username=), else operator.

#### url `property`

#### move (method)

```python
def move(ticket_id: str, to_state: str, actor: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `to_state` | str |  | positional or keyword |
| `actor` | Optional[str] | None | positional or keyword |

#### move_to_column (method)

```python
def move_to_column(ticket_id: str, column: str, actor: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `column` | str |  | positional or keyword |
| `actor` | Optional[str] | None | positional or keyword |

#### reorder (method)

```python
def reorder(ticket_id: str, column: str, before_id: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `column` | str |  | positional or keyword |
| `before_id` | Optional[str] | None | positional or keyword |

Drop one ticket into `column` before `before_id` (None = the end).

#### reorder_many (method)

```python
def reorder_many(ticket_ids: List[str], column: str, before_id: Optional[str] = None, actor: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_ids` | List[str] |  | positional or keyword |
| `column` | str |  | positional or keyword |
| `before_id` | Optional[str] | None | positional or keyword |
| `actor` | Optional[str] | None | positional or keyword |

Drop a selection of tickets into `column` at `before_id`, as a block.

Circuitry parity (InboxEditor's insertion line + multi-select drag):
intra-lane drags re-sequence only; cross-lane drags move (promoting
mirror issues) and then take their place — the dragged tickets keep
their relative order and land together at the insertion point. The
lane's sequence is stamped as `order` on every ticket in it, so the
rendered order, a restart, and the claim order all agree. Shipped
takes no position — a drop there releases each ticket, as before.

#### duplicate_ticket (method)

```python
def duplicate_ticket(ticket_id: str) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### decline_ticket (method)

```python
def decline_ticket(ticket_id: str) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### delete_ticket (method)

```python
def delete_ticket(ticket_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### dispatch_ticket (method)

```python
def dispatch_ticket(ticket_id: str, station: str) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `station` | str |  | positional or keyword |

Send a queued ticket into the walk at `station` (upstream skipped).

#### spec_split (method)

```python
def spec_split(ticket_id: str) -> List[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

Run the plant's spec-split harness; returns the filed ticket ids.

#### fleet_token (method)

```python
def fleet_token() -> Optional[str]
```

This factory's issued fleet key: explicit > credential file > env.

#### fleet_scopes (method)

```python
def fleet_scopes() -> List[str]
```

#### fleet_allow_queue (method)

```python
def fleet_allow_queue() -> bool
```

#### descriptor (method)

```python
def descriptor(url: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `url` | Optional[str] | None | positional or keyword |

#### fleet_events_since (method)

```python
def fleet_events_since(since: int = 0, limit: int = 500) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `since` | int | 0 | positional or keyword |
| `limit` | int | 500 | positional or keyword |

#### start (method)

```python
def start(host: str, port: int) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `host` | str |  | positional or keyword |
| `port` | int |  | positional or keyword |

#### stop (method)

```python
def stop() -> None
```

### format_token_count

```python
def format_token_count(n: Any) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `n` | Any |  | positional or keyword |

One side of the token-usage footer: millions to two decimals once
the count is worth them (50,000 → "0.05m"), thousands below that,
the raw count under a thousand. Mirrors Circuitry's
formatCompactTokens (lib/factory/token-usage.ts).

### format_token_usage

```python
def format_token_usage(usage: Any) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `usage` | Any |  | positional or keyword |

The footer reading: input/output, e.g. "0.05m/1.25m".

### Constants (circuitflow.board_server)

| Name | Value |
|---|---|
| `ACTION_SCOPES` | `{'ticket.create': 'inbox:receive', 'ticket.review': 'inbox:receive', 'ticket.move': 'ticket.move', 'ticket.flag': 'ticket.flag', 'ticket.reo…` |
| `DEFAULT_SCOPES` | `('events:write', 'tickets:read', 'inbox:receive', 'ticket.comment', 'ticket.flag', 'ticket.reorder', 'ticket.move')` |
| `QUEUE_SCOPE` | `'ticket.queue'` |

---

## circuitflow.budget

Token/spend budgets: a small reusable cap over reported usage.

    budget = Budget(tokens=500_000)
    budget.record({"input": 120, "output": 80})
    budget.used        # 200
    budget.exceeded    # False
    budget.remaining   # 499_800

The budget is deliberately independent of any factory or model wrapper. Pass
``loader=`` / ``saver=`` callables to persist the input/output tally, or use it
in-memory in a flow, agent or custom pipeline. A ``BudgetExceeded`` error is
raised by ``check()`` (or by a consumer that calls it) once the cap is met.

### Budget

**class**

```python
class Budget(tokens: Optional[int] = None, *, loader: Optional[Callable[[], Any]] = None, saver: Optional[Callable[[Dict[str, int]], Any]] = None, input: int = 0, output: int = 0) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `tokens` | Optional[int] | None | positional or keyword |
| `loader` | Optional[Callable[[], Any]] | None | keyword only |
| `saver` | Optional[Callable[[Dict[str, int]], Any]] | None | keyword only |
| `input` | int | 0 | keyword only |
| `output` | int | 0 | keyword only |

A token spend cap with optional persisted input/output tally.

#### cap `property`

#### tokens `property`

#### usage (method)

```python
def usage() -> Dict[str, int]
```

#### input `property`

#### output `property`

#### used `property`

#### exceeded `property`

#### remaining `property`

#### record (method)

```python
def record(usage: Any) -> Dict[str, int]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `usage` | Any |  | positional or keyword |

Add one reported usage object; persists through ``saver`` if given.

#### check (method)

```python
def check() -> None
```

Raise ``BudgetExceeded`` once the cap is met.

#### snapshot (method)

```python
def snapshot() -> Dict[str, Any]
```

### BudgetExceeded

**class** — base: CircuitFlowError

```python
class BudgetExceeded
```

The budget cap has been reached.

### usage_amounts

```python
def usage_amounts(usage: Any) -> Dict[str, int]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `usage` | Any |  | positional or keyword |

Normalise one reported usage object to ``{"input", "output"}``.

Accepts a harness result's ``{"prompt", "completion"}``, a ``Usage``
object's fields, or a custom station's ``{"inputTokens", "outputTokens"}``.
Junk or absent usage is zeros — estimates are never invented.

---

## circuitflow.checklists

Quality checklists for the kinds of things a factory builds.

Mirrors Circuitry's `factory.checklist` data: concrete common-defect checks
for web, mobile apps, desktop apps, 2D/3D games, 3D scenes, APIs, CLIs and
media. Stations pull the relevant one on demand with the `checklist(domain)`
tool instead of carrying every domain's checks in every prompt; the ticket
turn carries a suggested domain hint derived from the ticket text.

Pure data + pure functions (stdlib only) so stations, the spec splitter and
the contract tests can all use it without a model or a project.

### checklist_result

```python
def checklist_result(query: str = '') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `query` | str | '' | positional or keyword |

The tool's object answer: index when no domain, checklist for one.

### render_checklist

```python
def render_checklist(query: str = '') -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `query` | str | '' | positional or keyword |

The text answer stations see from the `checklist` tool.

### resolve_checklist

```python
def resolve_checklist(query: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `query` | str |  | positional or keyword |

### suggest_checklists

```python
def suggest_checklists(text: str) -> List[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `text` | str |  | positional or keyword |

Small hint of which checklists fit the ticket text (never mandatory).

### Constants (circuitflow.checklists)

| Name | Value |
|---|---|
| `CHECKLIST_IDS` | `('web', 'mobile-app', 'app', 'game-2d', 'game-3d', '3d', 'api', 'cli', 'media', 'docs')` |
| `FACTORY_CHECKLISTS` | `[{'id': 'web', 'title': 'Web page / web app', 'when': 'A website, web app, landing page, dashboard or any browser-rendered UI.', 'items': ['…` |

---

## circuitflow.cloud

Circuitry cloud + your-cloud deployment for the CLI (docs/deploy.md).

Stdlib-only (the CLI's rule): HTTP via urllib, JSON everywhere, errors as
one named line. The control plane is Circuitry's own API — machines are
Cloud Circuits provisioned by `/api/cloud-eserver/*` under the caller's
personal access token (`circuitflow login`, device flow); file/command
delivery onto a running machine goes through `/api/cloud-eserver/run`,
which enforces ownership server-side.

External providers (aws/gcp/azure/kubernetes) are the generate-and-shell-out
shape: write the bundle + provider config files the user owns, then run the
provider's own CLI with the user's sign-in when it is present and `--dry-run`
was not passed. Circuitry never holds provider credentials.

### CliError

**class** — base: Exception

```python
class CliError
```

A user-facing CLI failure: one plain sentence, exit 1.

### api_base

```python
def api_base() -> str
```

### bundle_files

```python
def bundle_files(file: str, target: str, entry: Optional[str]) -> Dict[str, str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `file` | str |  | positional or keyword |
| `target` | str |  | positional or keyword |
| `entry` | Optional[str] |  | positional or keyword |

Bundle files for an API flow: {filename: content} (no IO).

### clear_creds

```python
def clear_creds() -> None
```

### creds_path

```python
def creds_path() -> Path
```

### current_token

```python
def current_token() -> Optional[str]
```

### deploy_to_machine

```python
def deploy_to_machine(kind: str, file: str, machine: Optional[str], target: str = 'fastapi', entry: Optional[str] = None) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `kind` | str |  | positional or keyword |
| `file` | str |  | positional or keyword |
| `machine` | Optional[str] |  | positional or keyword |
| `target` | str | 'fastapi' | positional or keyword |
| `entry` | Optional[str] | None | positional or keyword |

### list_machines

```python
def list_machines() -> List[dict]
```

### load_creds

```python
def load_creds() -> Dict[str, Any]
```

### login

```python
def login(no_browser: bool = False, timeout_sec: int = 600) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `no_browser` | bool | False | positional or keyword |
| `timeout_sec` | int | 600 | positional or keyword |

### logout

```python
def logout() -> dict
```

### machine_act

```python
def machine_act(action: str, name: Optional[str], cpus: Optional[int] = None, sleep_minutes: Optional[int] = None, disk_gb: Optional[int] = None) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `action` | str |  | positional or keyword |
| `name` | Optional[str] |  | positional or keyword |
| `cpus` | Optional[int] | None | positional or keyword |
| `sleep_minutes` | Optional[int] | None | positional or keyword |
| `disk_gb` | Optional[int] | None | positional or keyword |

### machine_create

```python
def machine_create(name: str, cpus: int = 2, sleep_minutes: int = 30, disk_gb: int = 0) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `cpus` | int | 2 | positional or keyword |
| `sleep_minutes` | int | 30 | positional or keyword |
| `disk_gb` | int | 0 | positional or keyword |

### machine_logs

```python
def machine_logs(name: str, machine: Optional[str]) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `machine` | Optional[str] |  | positional or keyword |

### machine_shell

```python
def machine_shell(name: Optional[str]) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | Optional[str] |  | positional or keyword |

### machine_wake

```python
def machine_wake(name: Optional[str]) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | Optional[str] |  | positional or keyword |

### open_machine

```python
def open_machine(name: Optional[str]) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | Optional[str] |  | positional or keyword |

### print_token

```python
def print_token() -> str
```

The current token, for saving into a CI secret / env var.

Deliberately a separate, explicit command: login itself never prints the
token (terminal scrollback and CI logs are no place for it), but the
env-var path needs a supported way to read it back.

### provider_deploy

```python
def provider_deploy(kind: str, file: str, provider: str, target: str = 'fastapi', entry: Optional[str] = None, region: Optional[str] = None, name: Optional[str] = None, namespace: Optional[str] = None, out: Optional[str] = None, dry_run: bool = False, force: bool = False, offline: bool = False, enterprise: bool = False, project: Optional[str] = None, subscription: Optional[str] = None, resource_group: Optional[str] = None, environment: Optional[str] = None, image: Optional[str] = None, min_instances: int = 0, job: bool = False, context: Optional[str] = None, execution_role: Optional[str] = None, task_role: Optional[str] = None, infrastructure_role: Optional[str] = None, network: str = 'public') -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `kind` | str |  | positional or keyword |
| `file` | str |  | positional or keyword |
| `provider` | str |  | positional or keyword |
| `target` | str | 'fastapi' | positional or keyword |
| `entry` | Optional[str] | None | positional or keyword |
| `region` | Optional[str] | None | positional or keyword |
| `name` | Optional[str] | None | positional or keyword |
| `namespace` | Optional[str] | None | positional or keyword |
| `out` | Optional[str] | None | positional or keyword |
| `dry_run` | bool | False | positional or keyword |
| `force` | bool | False | positional or keyword |
| `offline` | bool | False | positional or keyword |
| `enterprise` | bool | False | positional or keyword |
| `project` | Optional[str] | None | positional or keyword |
| `subscription` | Optional[str] | None | positional or keyword |
| `resource_group` | Optional[str] | None | positional or keyword |
| `environment` | Optional[str] | None | positional or keyword |
| `image` | Optional[str] | None | positional or keyword |
| `min_instances` | int | 0 | positional or keyword |
| `job` | bool | False | positional or keyword |
| `context` | Optional[str] | None | positional or keyword |
| `execution_role` | Optional[str] | None | positional or keyword |
| `task_role` | Optional[str] | None | positional or keyword |
| `infrastructure_role` | Optional[str] | None | positional or keyword |
| `network` | str | 'public' | positional or keyword |

### require_token

```python
def require_token() -> str
```

### resolve_machine

```python
def resolve_machine(name: Optional[str]) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | Optional[str] |  | positional or keyword |

### run_on_machine

```python
def run_on_machine(instance_id: str, files: List[dict], commands: List[str]) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `instance_id` | str |  | positional or keyword |
| `files` | List[dict] |  | positional or keyword |
| `commands` | List[str] |  | positional or keyword |

### save_creds

```python
def save_creds(creds: Dict[str, Any]) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `creds` | Dict[str, Any] |  | positional or keyword |

### secrets_list

```python
def secrets_list(machine: str) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `machine` | str |  | positional or keyword |

### secrets_set

```python
def secrets_set(machine: str, key: str, value: Optional[str] = None) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `machine` | str |  | positional or keyword |
| `key` | str |  | positional or keyword |
| `value` | Optional[str] | None | positional or keyword |

### service_name_of

```python
def service_name_of(stem: str, override: Optional[str] = None) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `stem` | str |  | positional or keyword |
| `override` | Optional[str] | None | positional or keyword |

Provider-safe service name: lowercase alnum + dashes, ≤63 chars.

Stems are Python identifiers (underscores) for imports; Cloud Run,
Container Apps and Kubernetes names forbid them, so the deployed
service gets the dashed form. An explicit --name wins verbatim.

### stem_of

```python
def stem_of(path: str) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | str |  | positional or keyword |

### undeploy_from_machine

```python
def undeploy_from_machine(kind: str, name: str, machine: Optional[str]) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `kind` | str |  | positional or keyword |
| `name` | str |  | positional or keyword |
| `machine` | Optional[str] |  | positional or keyword |

### usage

```python
def usage(name: Optional[str] = None, all_machines: bool = False) -> dict
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | Optional[str] | None | positional or keyword |
| `all_machines` | bool | False | positional or keyword |

Account usage (the Usage dialog's numbers) and/or per-machine spend.

No name and no --all: the account view — balance, cycle, category
breakdown — plus every machine's month totals. `usage NAME`: one machine.
`--all`: every machine, account totals only.

### whoami

```python
def whoami() -> dict
```

### write_files

```python
def write_files(out: Path, files: Dict[str, str], force: bool = False) -> List[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `out` | Path |  | positional or keyword |
| `files` | Dict[str, str] |  | positional or keyword |
| `force` | bool | False | positional or keyword |

### Constants (circuitflow.cloud)

| Name | Value |
|---|---|
| `APP_ROOT` | `'app/circuitflow-apps'` |
| `AWS_LAMBDA_CLEANUP_SH` | `'#!/usr/bin/env bash\n# Generated by circuitflow deploy. Deletes the HTTP API and the Lambda\n# function from deploy.sh. The shared executio…` |
| `AWS_LAMBDA_DEPLOY_SH` | `'#!/usr/bin/env bash\n# Generated by circuitflow deploy. Packages handler.py + the circuitflow\n# wheel into a Lambda zip, ensures the execu…` |
| `DEFAULT_API_URL` | `'https://circuitry.dev'` |
| `DIALECT_PORTS` | `{'fastapi': 8000, 'starlette': 8000, 'stdlib': 8000, 'flask': 5000}` |
| `DOCKERFILE_API` | `'FROM python:3.12-slim\nWORKDIR /app\nCOPY . /app\nRUN pip install --no-cache-dir -r requirements.txt\nEXPOSE {port}\nCMD {cmd}\n'` |
| `DOCKERFILE_FACTORY` | `'FROM python:3.12-slim\nRUN apt-get update && apt-get install -y --no-install-recommends git  && rm -rf /var/lib/apt/lists/*\nRUN pip instal…` |
| `EXT_REQUIREMENTS` | `{'fastapi': 'fastapi\nuvicorn\n', 'flask': 'flask\ngunicorn\n', 'starlette': 'starlette\nuvicorn\n', 'django': 'django\n', 'lambda': '', 'st…` |
| `LOCAL_API_URL` | `'http://localhost:3001'` |
| `PROXY_SCRIPT` | `'import http.client, sys\nfrom http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\n\nTARGET = int(sys.argv[1]) if len(sys.argv) …` |
| `RUNNER_FACTORY` | `'import runpy, sys\nsys.path.insert(0, ".")\nns = runpy.run_path("{stem}.py", run_name="__main__")\nfor value in ns.values():\n    serve = g…` |
| `RUNNER_FLEET` | `'import runpy, sys\nsys.path.insert(0, ".")\nns = runpy.run_path("{stem}.py", run_name="__main__")\nfor value in ns.values():\n    serve_ui …` |

---

## circuitflow.debuglog

Opt-in debug logging for the whole library, on stdlib `logging`.

Silent by default: importing circuitflow attaches a NullHandler to the
`circuitflow` logger and nothing is printed or written. Debugging is an
explicit opt-in, either in code:

    from circuitflow import configure_logging
    configure_logging("DEBUG")                          # stderr
    configure_logging("DEBUG", filename="factory.log")  # a file

…or from the environment (checked once at import):

    CIRCUITFLOW_LOG=DEBUG CIRCUITFLOW_LOG_FILE=factory.log python my_factory.py

What gets logged: plant lifecycle (claims, passes, gate dispositions,
spec splits), connection-cycle backoff, board actions and split
failures, model/provider failures, and web-search provider refusals —
ids, counts, provider names and truncated error text. Prompts, ticket
notes and credentials are never logged.

### configure_logging

```python
def configure_logging(level: Union[str, int, None] = None, *, filename: Optional[str] = None, stream: Any = None, handlers: Optional[List[logging.Handler]] = None) -> logging.Logger
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `level` | Union[str, int, None] | None | positional or keyword |
| `filename` | Optional[str] | None | keyword only |
| `stream` | Any | None | keyword only |
| `handlers` | Optional[List[logging.Handler]] | None | keyword only |

Turn circuitflow logging on. Calling this is the opt-in.

Level resolution: the `level` argument, else `CIRCUITFLOW_LOG` in the
environment, else DEBUG. Output goes to `filename` when given (else
`CIRCUITFLOW_LOG_FILE` from the env), otherwise to `stream` (stderr
by default). `handlers=` plugs in your own instead — any stdlib or
third-party `logging.Handler` (a JSON stdout handler, a database
handler, your cloud's handler): they are installed as-is, removed
(not closed) when reconfigured, and remain yours to lifecycle.
Re-calling replaces the previously configured handlers. Returns the
`circuitflow` logger.

### get_logger

```python
def get_logger(name: Optional[str] = None) -> logging.Logger
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | Optional[str] | None | positional or keyword |

A child logger: `get_logger("factory")` → `circuitflow.factory`.

---

## circuitflow.fleet

Fleet protocol — many factories, one Fleet Manager.

The wire contract between a factory (a long-lived plant with a served
board) and the Fleet Manager that watches it:

- every factory *declares* a fleet identity (`factory(fleet={...})`) and
  serves `/api/fleet/info` (descriptor + lane counts), `/api/fleet/events`
  (the lifecycle log), `/api/fleet/tickets` (the machine read), and
  `/api/fleet/inbox` + `/api/fleet/actions` (how the Fleet Manager files
  tickets and acts on the board, using the factory's own issued key —
  one key per factory, presented in both directions);
- the Fleet Manager (`FleetManager`, served by `fleet_server.FleetServer`)
  issues those keys, polls factories, dedupes their events, evaluates the
  configured flow, and queues actions for factories that are offline
  (delivered when the factory next polls, which is how a factory behind
  NAT or on a laptop participates).

Payloads are plain dicts, stdlib only. A ticket filed from another
factory always lands in Backlog with provenance and an idempotency key
(`from_ref` + `external_id`); actions (`ticket.move` / `ticket.flag` /
`ticket.reorder` / `ticket.comment` / `ticket.create` / `message.post`)
are applied idempotently against the board by the owning plant.

### FleetError

**class** — base: RuntimeError

```python
class FleetError(message: str, *, status: Optional[int] = None, body: Any = None)
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `message` | str |  | positional or keyword |
| `status` | Optional[int] | None | keyword only |
| `body` | Any | None | keyword only |

A fleet HTTP call failed; carries the status and body when known.

### FleetEventLog

**class**

```python
class FleetEventLog(limit: int = 2000) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `limit` | int | 2000 | positional or keyword |

The factory-side lifecycle log the Fleet Manager polls.

#### append (method)

```python
def append(kind: str, ticket_id: Optional[str] = None, *, **payload: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `kind` | str |  | positional or keyword |
| `ticket_id` | Optional[str] | None | positional or keyword |
| `payload` | Any |  | var keyword |

#### since (method)

```python
def since(seq: int = 0, limit: int = 500) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `seq` | int | 0 | positional or keyword |
| `limit` | int | 500 | positional or keyword |

#### head `property`

### RemoteFactory

**class**

```python
class RemoteFactory(base_url: str, token: Optional[str] = None, *, timeout: float = 10.0)
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `base_url` | str |  | positional or keyword |
| `token` | Optional[str] | None | positional or keyword |
| `timeout` | float | 10.0 | keyword only |

One factory (or the Fleet Manager) over HTTP, keyed by its token.

#### request (method)

```python
def request(method: str, path: str, obj: Any = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `method` | str |  | positional or keyword |
| `path` | str |  | positional or keyword |
| `obj` | Any | None | positional or keyword |

#### info (method)

```python
def info() -> Dict[str, Any]
```

#### events (method)

```python
def events(since: int = 0) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `since` | int | 0 | positional or keyword |

#### tickets (method)

```python
def tickets() -> List[Dict[str, Any]]
```

#### ticket (method)

```python
def ticket(ticket_id: str) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |

#### file_ticket (method)

```python
def file_ticket(message: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `message` | Dict[str, Any] |  | positional or keyword |

#### action (method)

```python
def action(action: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `action` | Dict[str, Any] |  | positional or keyword |

#### wait_ticket (method)

```python
def wait_ticket(ticket_id: str, states: Iterable[str] = ('done',), timeout: float = 60.0, interval: float = 1.0, stop: Optional[Callable[[], bool]] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ticket_id` | str |  | positional or keyword |
| `states` | Iterable[str] | ('done',) | positional or keyword |
| `timeout` | float | 60.0 | positional or keyword |
| `interval` | float | 1.0 | positional or keyword |
| `stop` | Optional[Callable[[], bool]] | None | positional or keyword |

#### enroll (method)

```python
def enroll(key: str, descriptor: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `descriptor` | Dict[str, Any] |  | positional or keyword |

#### heartbeat (method)

```python
def heartbeat() -> Dict[str, Any]
```

#### pending_actions (method)

```python
def pending_actions() -> List[Dict[str, Any]]
```

#### ack_action (method)

```python
def ack_action(action_id: str, result: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `action_id` | str |  | positional or keyword |
| `result` | Dict[str, Any] |  | positional or keyword |

#### report_events (method)

```python
def report_events(events: List[Dict[str, Any]]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `events` | List[Dict[str, Any]] |  | positional or keyword |

### apply_fleet_action

```python
def apply_fleet_action(board: Any, action: Dict[str, Any], *, allow_queue: bool = False) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |
| `action` | Dict[str, Any] |  | positional or keyword |
| `allow_queue` | bool | False | keyword only |

Apply one Fleet Manager action to a board. Returns
``{status: applied|rejected, reason?, ticket?}``; never raises for a
refused gesture — the board's own rules decide.

### clear_fleet_credential

```python
def clear_fleet_credential(config_path: Any) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `config_path` | Any |  | positional or keyword |

### credential_path

```python
def credential_path(config_path: Optional[Any]) -> Optional[Path]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `config_path` | Optional[Any] |  | positional or keyword |

### factory_ref

```python
def factory_ref(config: Dict[str, Any]) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `config` | Dict[str, Any] |  | positional or keyword |

### file_remote_ticket

```python
def file_remote_ticket(board: Any, raw: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |
| `raw` | Any |  | positional or keyword |

Apply an inbox message to a board. Idempotent on
(`from_ref`, `external_id`): a replay returns the existing ticket with
``deduped: True`` instead of filing a twin.

### fleet_info

```python
def fleet_info(board: Any, config: Dict[str, Any], *, running: bool = False, paused: bool = False, url: Optional[str] = None, version: str = '') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |
| `config` | Dict[str, Any] |  | positional or keyword |
| `running` | bool | False | keyword only |
| `paused` | bool | False | keyword only |
| `url` | Optional[str] | None | keyword only |
| `version` | str | '' | keyword only |

### key_digest

```python
def key_digest(token: str) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `token` | str |  | positional or keyword |

### lane_counts

```python
def lane_counts(board: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `board` | Any |  | positional or keyword |

### load_fleet_credential

```python
def load_fleet_credential(config_path: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `config_path` | Any |  | positional or keyword |

### new_factory_key

```python
def new_factory_key(factory_id: str) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_id` | str |  | positional or keyword |

### normalise_fleet_config

```python
def normalise_fleet_config(config: Optional[Dict[str, Any]], default_name: str = '') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `config` | Optional[Dict[str, Any]] |  | positional or keyword |
| `default_name` | str | '' | positional or keyword |

The declaration-side fleet identity. Code supplies the defaults;
the board panel / Fleet Manager enrollment may override operational
fields at runtime (see BoardServer's fleet connection).

### normalise_peer

```python
def normalise_peer(peer: Any) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `peer` | Any |  | positional or keyword |

One peer reference: short ids gain the circuitflow namespace; the
manager's aliases collapse to the reserved ``fleet:manager`` ref.

### normalise_relationships

```python
def normalise_relationships(entries: Any) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `entries` | Any |  | positional or keyword |

Declared inter-factory relationships, the well-known shape every
dialect emits: ``{peer, kind, on?, lane?, deploy?}``.

- ``peer``   who receives (factory ref or ``fleet:manager``);
- ``kind``   review | handoff | notify | file;
- ``on``     the sender event that triggers it (review defaults to
  ``done`` — the pass parks until the receiver grants);
- ``lane``   the receiver-side lane name the artifact lands in
  (review relationships seed a board lane with this name);
- ``deploy`` deploy targets this relationship's releases travel to,
  overriding the sender factory's own ``deploy`` default.

### notify_fleet_station

```python
def notify_fleet_station(factory_ref: str, *, event: str = 'release.pr_opened', url_env: str = 'CIRCUITFLOW_FLEET_URL', token_env: str = 'CIRCUITFLOW_FLEET_TOKEN') -> Callable[[Dict[str, Any]], Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `event` | str | 'release.pr_opened' | keyword only |
| `url_env` | str | 'CIRCUITFLOW_FLEET_URL' | keyword only |
| `token_env` | str | 'CIRCUITFLOW_FLEET_TOKEN' | keyword only |

A deterministic post-gate station: report a release event to the
Fleet Manager (the canvas's Notify Fleet node compiles to this).
Best-effort by design — an unreachable Fleet Manager must never fail
a release whose branch/PR already exists; the factory's own event
log + reporter thread remain the durable path when connected.

### parse_registry_file

```python
def parse_registry_file(path: Any) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | Any |  | positional or keyword |

fleet.json: a list of {url, token_env|token, name?} server entries.

### resolve_deploy_targets

```python
def resolve_deploy_targets(fleet_config: Optional[Dict[str, Any]], ticket: Optional[Dict[str, Any]] = None) -> List[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fleet_config` | Optional[Dict[str, Any]] |  | positional or keyword |
| `ticket` | Optional[Dict[str, Any]] | None | positional or keyword |

Where this factory's releases push: a per-ticket override carried on
the filed ticket's fleet metadata (an edge-level ``deploy`` from the
designed flow) wins over the factory's own ``deploy`` default.

### review_lane_name

```python
def review_lane_name(receiver: Optional[Dict[str, Any]], sender_ref: str) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `receiver` | Optional[Dict[str, Any]] |  | positional or keyword |
| `sender_ref` | str |  | positional or keyword |

The receiver-side lane a review from ``sender_ref`` lands in: the
receiver's declared lane for that peer, else a named-by-sender lane.

### save_fleet_credential

```python
def save_fleet_credential(config_path: Any, record: Dict[str, Any]) -> Optional[Path]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `config_path` | Any |  | positional or keyword |
| `record` | Dict[str, Any] |  | positional or keyword |

### send_for_review_station

```python
def send_for_review_station(peer: str = '', *, lane: str = '') -> Callable[[Dict[str, Any]], Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `peer` | str | '' | positional or keyword |
| `lane` | str | '' | keyword only |

A station whose completion parks the pass for external approval: the
plant hears ``exit: "review"``, parks the ticket awaiting the peer's
grant on its Review state, and reports ``review.requested`` up to the
Fleet Manager (the canvas's Send for Review node compiles to this).

### slugify

```python
def slugify(value: Any) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `value` | Any |  | positional or keyword |

### validate_inbox_message

```python
def validate_inbox_message(raw: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `raw` | Any |  | positional or keyword |

### wait_for_factory_station

```python
def wait_for_factory_station(peers: Optional[Dict[str, Dict[str, str]]] = None, *, timeout: float = 3600.0, interval: float = 5.0) -> Callable[[Dict[str, Any]], Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `peers` | Optional[Dict[str, Dict[str, str]]] | None | positional or keyword |
| `timeout` | float | 3600.0 | keyword only |
| `interval` | float | 5.0 | keyword only |

A station that holds a pass until each cross-factory dependency —
the work ticket's ``depends_on`` rows naming a peer factory — reads
done on the peer's board. ``peers`` maps ``{factory_ref_or_id:
{"url", "token_env"}}``; the canvas's Fleet peer nodes supply it.
Unreachable peers wait (never crash a claim); a timeout sends the
ticket back with a named roadblock rather than passing silently.

### Constants (circuitflow.fleet)

| Name | Value |
|---|---|
| `ACTION_SCOPES` | `{'ticket.create': 'inbox:receive', 'ticket.review': 'inbox:receive', 'ticket.move': 'ticket.move', 'ticket.flag': 'ticket.flag', 'ticket.reo…` |
| `DEFAULT_SCOPES` | `('events:write', 'tickets:read', 'inbox:receive', 'ticket.comment', 'ticket.flag', 'ticket.reorder', 'ticket.move')` |
| `EXECUTIONS` | `('autonomous', 'manned', 'hybrid', 'qa')` |
| `MANAGER_REF` | `'fleet:manager'` |
| `PROTOCOL` | `1` |
| `QUEUE_SCOPE` | `'ticket.queue'` |
| `RELATIONSHIP_KINDS` | `('review', 'handoff', 'notify', 'file')` |

---

## circuitflow.fleet_server

The Fleet Manager server — one watched estate of factories.

`FleetManager` is the declaration (`from circuitflow import FleetManager`);
`FleetServer` is the served interface, in the same stdlib, single-process
spirit as the factory board. The console is a client-rendered shell
(`fleet_ui.py` + assets/fleet/app.js) over the JSON API: one snapshot
endpoint feeds every page (overview map, attention, the fleet board,
specs & backlog, releases, factories, messages, activity, keys), and the
machine API factories use (enroll, heartbeat, event ingest, pending
actions) sits beside it.

State is one sqlite file (registry, keys, deduped events, pending
actions, messages, central backlog). Run one replica until the store is
Postgres-backed; factories keep working locally whenever this server is
down and reconcile on reconnect.

### FleetManager

**class**

```python
class FleetManager(*, name: str = 'Fleet', store_path: Any = '.circuitflow/fleet.db', servers: Optional[List[Dict[str, Any]]] = None, flow: Optional[Dict[str, Any]] = None, password: Optional[str] = None, users: Optional[Dict[str, Any]] = None, oidc: Optional[Dict[str, Any]] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str | 'Fleet' | keyword only |
| `store_path` | Any | '.circuitflow/fleet.db' | keyword only |
| `servers` | Optional[List[Dict[str, Any]]] | None | keyword only |
| `flow` | Optional[Dict[str, Any]] | None | keyword only |
| `password` | Optional[str] | None | keyword only |
| `users` | Optional[Dict[str, Any]] | None | keyword only |
| `oidc` | Optional[Dict[str, Any]] | None | keyword only |

The declaration: name, initial servers, flow, store, human auth.

#### issue_key (method)

```python
def issue_key(factory_id: str, label: str = '', scopes: Optional[List[str]] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_id` | str |  | positional or keyword |
| `label` | str | '' | positional or keyword |
| `scopes` | Optional[List[str]] | None | positional or keyword |

#### revoke_key (method)

```python
def revoke_key(key_id: str) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key_id` | str |  | positional or keyword |

#### register_server (method)

```python
def register_server(url: str, token: Optional[str] = None, token_env: Optional[str] = None, board_url: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `url` | str |  | positional or keyword |
| `token` | Optional[str] | None | positional or keyword |
| `token_env` | Optional[str] | None | positional or keyword |
| `board_url` | Optional[str] | None | positional or keyword |

#### enroll (method)

```python
def enroll(key: str, descriptor: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `descriptor` | Dict[str, Any] |  | positional or keyword |

#### sync_once (method)

```python
def sync_once() -> Dict[str, Any]
```

#### ingest_event (method)

```python
def ingest_event(factory_ref: str, event: Dict[str, Any]) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `event` | Dict[str, Any] |  | positional or keyword |

#### create_action (method)

```python
def create_action(factory_ref: str, kind: str, ticket_id: str, payload: Dict[str, Any], actor: Optional[Dict[str, Any]] = None, backlog_id: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `kind` | str |  | positional or keyword |
| `ticket_id` | str |  | positional or keyword |
| `payload` | Dict[str, Any] |  | positional or keyword |
| `actor` | Optional[Dict[str, Any]] | None | positional or keyword |
| `backlog_id` | Optional[str] | None | positional or keyword |

#### create_backlog (method)

```python
def create_backlog(factory_ref: str, title: str, notes: str = '', kind: str = 'ticket', labels: Optional[List[str]] = None, created_by: str = 'fleet-manager', deliver: bool = True) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `title` | str |  | positional or keyword |
| `notes` | str | '' | positional or keyword |
| `kind` | str | 'ticket' | positional or keyword |
| `labels` | Optional[List[str]] | None | positional or keyword |
| `created_by` | str | 'fleet-manager' | positional or keyword |
| `deliver` | bool | True | positional or keyword |

#### move_board_ticket (method)

```python
def move_board_ticket(tid: str, to_list: str, to_state: str, approver: str = 'fleet-manager') -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `tid` | str |  | positional or keyword |
| `to_list` | str |  | positional or keyword |
| `to_state` | str |  | positional or keyword |
| `approver` | str | 'fleet-manager' | positional or keyword |

Move a manager-board ticket; granting done on a review ticket is
the manager's approval act — it releases the sender's parked ticket
and the designed flow downstream.

#### post_message (method)

```python
def post_message(factory_ref: str, ticket_id: str, author: str, text: str, deliver: bool = True) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `ticket_id` | str |  | positional or keyword |
| `author` | str |  | positional or keyword |
| `text` | str |  | positional or keyword |
| `deliver` | bool | True | positional or keyword |

#### update_backlog (method)

```python
def update_backlog(item_id: str, title: str, notes: str, actor: str = 'fleet-manager') -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |
| `title` | str |  | positional or keyword |
| `notes` | str |  | positional or keyword |
| `actor` | str | 'fleet-manager' | positional or keyword |

#### assign_backlog (method)

```python
def assign_backlog(item_id: str, target_ref: str, actor: str = 'fleet-manager') -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |
| `target_ref` | str |  | positional or keyword |
| `actor` | str | 'fleet-manager' | positional or keyword |

#### apply_lane_shape (method)

```python
def apply_lane_shape(shape_id: str, factory_refs: List[str], actor: str = 'fleet-manager') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `shape_id` | str |  | positional or keyword |
| `factory_refs` | List[str] |  | positional or keyword |
| `actor` | str | 'fleet-manager' | positional or keyword |

#### pending_actions (method)

```python
def pending_actions(factory_ref: str) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |

#### snapshot (method)

```python
def snapshot() -> Dict[str, Any]
```

#### oidc_claims (method)

```python
def oidc_claims(token: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `token` | str |  | positional or keyword |

#### serve_ui (method)

```python
def serve_ui(host: str = '127.0.0.1', port: int = 8100, *, block: bool = True, poll_interval: float = 5.0) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `host` | str | '127.0.0.1' | positional or keyword |
| `port` | int | 8100 | positional or keyword |
| `block` | bool | True | keyword only |
| `poll_interval` | float | 5.0 | keyword only |

#### stop (method)

```python
def stop() -> None
```

### FleetServer

**class**

```python
class FleetServer(manager: FleetManager, host: str, port: int, *, poll_interval: float = 5.0) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `manager` | FleetManager |  | positional or keyword |
| `host` | str |  | positional or keyword |
| `port` | int |  | positional or keyword |
| `poll_interval` | float | 5.0 | keyword only |

HTTP serving for a FleetManager (see module docstring).

#### url `property`

#### start (method)

```python
def start() -> str
```

#### stop (method)

```python
def stop() -> None
```

### FleetStore

**class**

```python
class FleetStore(path: Any = '.circuitflow/fleet.db') -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | Any | '.circuitflow/fleet.db' | positional or keyword |

Sqlite by default; a `postgres://` DSN (path/env) selects the
Postgres-backed store for multi-replica Fleet Managers
(`pip install circuitflow[postgres]`). Same SQL surface both ways.

#### close (method)

```python
def close() -> None
```

#### get_meta (method)

```python
def get_meta(key: str) -> Optional[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |

#### create_board_ticket (method)

```python
def create_board_ticket(title: str, kind: str = 'ticket', lst: str = 'backlog', notes: str = '', labels = None, fleet = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `title` | str |  | positional or keyword |
| `kind` | str | 'ticket' | positional or keyword |
| `lst` | str | 'backlog' | positional or keyword |
| `notes` | str | '' | positional or keyword |
| `labels` |  | None | positional or keyword |
| `fleet` |  | None | positional or keyword |

#### get_board_ticket (method)

```python
def get_board_ticket(tid: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `tid` | str |  | positional or keyword |

#### list_board_tickets (method)

```python
def list_board_tickets() -> List[Dict[str, Any]]
```

#### move_board_ticket (method)

```python
def move_board_ticket(tid: str, to_list: str, to_state: str, note: str = '') -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `tid` | str |  | positional or keyword |
| `to_list` | str |  | positional or keyword |
| `to_state` | str |  | positional or keyword |
| `note` | str | '' | positional or keyword |

#### update_board_ticket (method)

```python
def update_board_ticket(tid: str, title: Optional[str] = None, notes: Optional[str] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `tid` | str |  | positional or keyword |
| `title` | Optional[str] | None | positional or keyword |
| `notes` | Optional[str] | None | positional or keyword |

#### create_epic (method)

```python
def create_epic(title: str, train: str = '', description: str = '', acceptance: str = '', owner: str = '', created_by: str = 'fleet-manager') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `title` | str |  | positional or keyword |
| `train` | str | '' | positional or keyword |
| `description` | str | '' | positional or keyword |
| `acceptance` | str | '' | positional or keyword |
| `owner` | str | '' | positional or keyword |
| `created_by` | str | 'fleet-manager' | positional or keyword |

#### get_epic (method)

```python
def get_epic(eid: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `eid` | str |  | positional or keyword |

#### list_epics (method)

```python
def list_epics() -> List[Dict[str, Any]]
```

#### update_epic (method)

```python
def update_epic(eid: str, *, **fields: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `eid` | str |  | positional or keyword |
| `fields` | str |  | var keyword |

#### upsert_slice (method)

```python
def upsert_slice(epic_id: str, factory_ref: str, version: str = '', lane: str = '', stage: str = 'planning') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `epic_id` | str |  | positional or keyword |
| `factory_ref` | str |  | positional or keyword |
| `version` | str | '' | positional or keyword |
| `lane` | str | '' | positional or keyword |
| `stage` | str | 'planning' | positional or keyword |

#### set_slice_stage (method)

```python
def set_slice_stage(epic_id: str, factory_ref: str, stage: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `epic_id` | str |  | positional or keyword |
| `factory_ref` | str |  | positional or keyword |
| `stage` | str |  | positional or keyword |

#### create_lane_shape (method)

```python
def create_lane_shape(name: str, lanes: List[str]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `lanes` | List[str] |  | positional or keyword |

#### list_lane_shapes (method)

```python
def list_lane_shapes() -> List[Dict[str, Any]]
```

#### get_lane_shape (method)

```python
def get_lane_shape(sid: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `sid` | str |  | positional or keyword |

#### set_meta (method)

```python
def set_meta(key: str, value: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `value` | str |  | positional or keyword |

#### list_factories (method)

```python
def list_factories() -> List[Dict[str, Any]]
```

#### get_factory (method)

```python
def get_factory(ref_or_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ref_or_id` | str |  | positional or keyword |

#### upsert_factory (method)

```python
def upsert_factory(record: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `record` | Dict[str, Any] |  | positional or keyword |

#### touch_factory (method)

```python
def touch_factory(ref: str, seq: Optional[int] = None, snapshot: Optional[Dict[str, Any]] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `ref` | str |  | positional or keyword |
| `seq` | Optional[int] | None | positional or keyword |
| `snapshot` | Optional[Dict[str, Any]] | None | positional or keyword |

#### issue_key (method)

```python
def issue_key(factory_id: str, label: str = '', scopes: Optional[List[str]] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_id` | str |  | positional or keyword |
| `label` | str | '' | positional or keyword |
| `scopes` | Optional[List[str]] | None | positional or keyword |

#### list_keys (method)

```python
def list_keys() -> List[Dict[str, Any]]
```

#### key_by_token (method)

```python
def key_by_token(token: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `token` | str |  | positional or keyword |

#### bind_key (method)

```python
def bind_key(key_id: str, factory_ref: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key_id` | str |  | positional or keyword |
| `factory_ref` | str |  | positional or keyword |

#### revoke_key (method)

```python
def revoke_key(key_id: str) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key_id` | str |  | positional or keyword |

#### register_key_token (method)

```python
def register_key_token(factory_ref: str, token: str, scopes: List[str]) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `token` | str |  | positional or keyword |
| `scopes` | List[str] |  | positional or keyword |

A server added by URL+key: remember an issued credential bound to it.

#### add_event (method)

```python
def add_event(factory_ref: str, event: Dict[str, Any]) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `event` | Dict[str, Any] |  | positional or keyword |

#### list_events (method)

```python
def list_events(limit: int = 100) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `limit` | int | 100 | positional or keyword |

#### add_action (method)

```python
def add_action(factory_ref: str, kind: str, ticket_id: str, payload: Dict[str, Any], actor: Dict[str, Any]) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `kind` | str |  | positional or keyword |
| `ticket_id` | str |  | positional or keyword |
| `payload` | Dict[str, Any] |  | positional or keyword |
| `actor` | Dict[str, Any] |  | positional or keyword |

#### get_action (method)

```python
def get_action(action_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `action_id` | str |  | positional or keyword |

#### list_actions (method)

```python
def list_actions(factory_ref: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | Optional[str] | None | positional or keyword |
| `status` | Optional[str] | None | positional or keyword |

#### set_action_status (method)

```python
def set_action_status(action_id: str, status: str, result: Any = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `action_id` | str |  | positional or keyword |
| `status` | str |  | positional or keyword |
| `result` | Any | None | positional or keyword |

#### add_review (method)

```python
def add_review(sender_ref: str, origin_ticket_id: str, receiver_ref: str, lane: str, deploy: Optional[List[str]] = None, review_ticket_id: str = '') -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `sender_ref` | str |  | positional or keyword |
| `origin_ticket_id` | str |  | positional or keyword |
| `receiver_ref` | str |  | positional or keyword |
| `lane` | str |  | positional or keyword |
| `deploy` | Optional[List[str]] | None | positional or keyword |
| `review_ticket_id` | str | '' | positional or keyword |

#### get_review (method)

```python
def get_review(review_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `review_id` | str |  | positional or keyword |

#### list_reviews (method)

```python
def list_reviews(status: Optional[str] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `status` | Optional[str] | None | positional or keyword |

#### review_by_origin (method)

```python
def review_by_origin(sender_ref: str, origin_ticket_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `sender_ref` | str |  | positional or keyword |
| `origin_ticket_id` | str |  | positional or keyword |

#### set_review_ticket (method)

```python
def set_review_ticket(sender_ref: str, origin_ticket_id: str, ticket_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `sender_ref` | str |  | positional or keyword |
| `origin_ticket_id` | str |  | positional or keyword |
| `ticket_id` | str |  | positional or keyword |

#### set_review_status (method)

```python
def set_review_status(review_id: str, status: str, reason: str = '') -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `review_id` | str |  | positional or keyword |
| `status` | str |  | positional or keyword |
| `reason` | str | '' | positional or keyword |

#### add_message (method)

```python
def add_message(factory_ref: str, ticket_id: str, author: str, text: str) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `ticket_id` | str |  | positional or keyword |
| `author` | str |  | positional or keyword |
| `text` | str |  | positional or keyword |

#### list_messages (method)

```python
def list_messages(limit: int = 100) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `limit` | int | 100 | positional or keyword |

#### get_flow (method)

```python
def get_flow() -> Dict[str, Any]
```

#### set_flow (method)

```python
def set_flow(flow: Dict[str, Any]) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `flow` | Dict[str, Any] |  | positional or keyword |

#### add_backlog (method)

```python
def add_backlog(factory_ref: str, title: str, notes: str, kind: str, labels: List[str], created_by: str) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `title` | str |  | positional or keyword |
| `notes` | str |  | positional or keyword |
| `kind` | str |  | positional or keyword |
| `labels` | List[str] |  | positional or keyword |
| `created_by` | str |  | positional or keyword |

#### get_backlog (method)

```python
def get_backlog(item_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |

#### list_backlog (method)

```python
def list_backlog() -> List[Dict[str, Any]]
```

#### mirror_ticket (method)

```python
def mirror_ticket(factory_ref: str, ticket: Dict[str, Any]) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `ticket` | Dict[str, Any] |  | positional or keyword |

Upsert the Fleet-owned mirror of one factory ticket (Specs /
Backlog shelf stock and anything filed from the fleet). Local
edits on the factory board land here on the next sync.

#### set_factory_enabled (method)

```python
def set_factory_enabled(factory_ref: str, enabled: bool) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |
| `enabled` | bool |  | positional or keyword |

#### delete_factory (method)

```python
def delete_factory(factory_ref: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `factory_ref` | str |  | positional or keyword |

#### delete_backlog (method)

```python
def delete_backlog(item_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |

#### update_backlog (method)

```python
def update_backlog(item_id: str, title: Optional[str] = None, notes: Optional[str] = None, factory_ref: Optional[str] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |
| `title` | Optional[str] | None | positional or keyword |
| `notes` | Optional[str] | None | positional or keyword |
| `factory_ref` | Optional[str] | None | positional or keyword |

#### set_backlog_ticket (method)

```python
def set_backlog_ticket(item_id: str, ticket_id: str, status: str = 'filed') -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |
| `ticket_id` | str |  | positional or keyword |
| `status` | str | 'filed' | positional or keyword |

### decrypt_factory_secret

```python
def decrypt_factory_secret(stored: Any) -> Optional[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `stored` | Any |  | positional or keyword |

### encrypt_factory_secret

```python
def encrypt_factory_secret(token: str) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `token` | str |  | positional or keyword |

At-rest encryption for factory keys the Fleet Manager must present
back to factories. With CIRCUITFLOW_FLEET_ENCRYPTION_KEY set the
stored value is `enc:v1:<nonce>:<tag>:<ciphertext>` (HMAC-stream XOR,
stdlib only); without it the value is stored as-is (loopback/local
development only — docs call this out).

### unquote_id

```python
def unquote_id(segment: str) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `segment` | str |  | positional or keyword |

### Constants (circuitflow.fleet_server)

| Name | Value |
|---|---|
| `DEFAULT_SCOPES` | `('events:write', 'tickets:read', 'inbox:receive', 'ticket.comment', 'ticket.flag', 'ticket.reorder', 'ticket.move')` |
| `MANAGER_REF` | `'fleet:manager'` |
| `PROTOCOL` | `1` |

---

## circuitflow.gate

Approval gates: a small batch hold that any workflow can use.

A **Gate** records items held for a decision and resolves them with
``approve`` / ``reject`` / ``decide``. It is deliberately storage-agnostic:
the factory keeps the visible ticket state on its **Board**'s Review lane and
uses a Gate to track the pass's holds; a custom pipeline can hold anything
(dicts, ids, records) and poll or wait for a decision.

    gate = Gate()
    gate.hold("deploy-7", item={"commit": "abc"}, reason="awaiting sign-off")
    gate.approve("deploy-7", note="ship it")
    gate.decision("deploy-7")["state"]   # "approved"

This is distinct from :mod:`circuitflow.parks`: a Park pauses one running flow
until its answer arrives; a Gate holds a batch and lets the caller continue
claiming/working elsewhere.

### Gate

**class**

```python
class Gate(*, poll_interval: float = 0.05) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `poll_interval` | float | 0.05 | keyword only |

A lightweight in-memory batch approval hold.

#### hold (method)

```python
def hold(item_id: Any, *, item: Any = None, reason: str = '', **meta: Any) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | Any |  | positional or keyword |
| `item` | Any | None | keyword only |
| `reason` | str | '' | keyword only |
| `meta` | Any |  | var keyword |

Register an item as awaiting a decision; re-holding resets it.

#### decide (method)

```python
def decide(item_id: Any, state: str, *, note: str = '', by: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | Any |  | positional or keyword |
| `state` | str |  | positional or keyword |
| `note` | str | '' | keyword only |
| `by` | Optional[str] | None | keyword only |

Record a decision (``approved`` / ``rejected`` / ``done`` / ...).

#### approve (method)

```python
def approve(item_id: Any, *, note: str = '', by: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | Any |  | positional or keyword |
| `note` | str | '' | keyword only |
| `by` | Optional[str] | None | keyword only |

#### reject (method)

```python
def reject(item_id: Any, *, reason: str = '', note: str = '', by: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | Any |  | positional or keyword |
| `reason` | str | '' | keyword only |
| `note` | str | '' | keyword only |
| `by` | Optional[str] | None | keyword only |

#### pending (method)

```python
def pending() -> List[Dict[str, Any]]
```

Held items without a decision, in hold order.

#### pending_ids (method)

```python
def pending_ids() -> List[str]
```

#### resolved (method)

```python
def resolved() -> List[Dict[str, Any]]
```

All hold records that have a decision.

#### decision (method)

```python
def decision(item_id: Any) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | Any |  | positional or keyword |

#### decisions (method)

```python
def decisions() -> Dict[str, str]
```

Map item id -> decision state for every resolved hold.

#### clear (method)

```python
def clear() -> None
```

#### drain (method)

```python
def drain(handler: Callable[[List[Any]], Dict[str, str]]) -> Dict[str, str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `handler` | Callable[[List[Any]], Dict[str, str]] |  | positional or keyword |

Ask ``handler(items)`` for decisions and apply them by id.

The handler receives the pending items (the original ``item`` if given,
else the hold id) and returns ``{item_id: state}``.

#### wait (method)

```python
def wait(*, stop_event: Optional[threading.Event] = None, poll_interval: Optional[float] = None, on_tick: Optional[Callable[['Gate'], Any]] = None) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `stop_event` | Optional[threading.Event] | None | keyword only |
| `poll_interval` | Optional[float] | None | keyword only |
| `on_tick` | Optional[Callable[['Gate'], Any]] | None | keyword only |

Block until no holds are pending (True) or ``stop_event`` is set (False).

``on_tick(gate)`` runs before each pending check, so a caller can sync
decisions from its own board/store. ``poll_interval=None`` uses the
gate's interval.

---

## circuitflow.jobs

A job queue — enqueue a flow run, let a worker process chew through it.

The deploy shape behind `circuitflow worker`: producers enqueue
``(file, entry, input)`` triples into one sqlite file; a worker process
claims jobs one at a time (claiming is atomic — many workers can share
the file), runs each through the trace runner (recorded like any other
run), and stamps the outcome. Stdlib only; sqlite is a perfectly good
queue at this scale, and a Postgres-backed queue implementing the same
methods plugs in the same way `RunStore` backends do.

    from circuitflow.jobs import SqliteJobQueue
    from circuitflow.__main__ import _load  # your loader; the CLI wires its own

    queue = SqliteJobQueue(".circuitflow/jobs.db")
    job_id = queue.enqueue("triage.py", "triage", {"ticket_id": 7})
    process_one(queue, loader)       # claims + runs + stamps one job

    # or shell out:
    circuitflow enqueue triage.py --input '{"ticket_id": 7}'
    circuitflow worker              # loops; --once for one job then exit

### SqliteJobQueue

**class**

```python
class SqliteJobQueue(path: str = ':memory:') -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | str | ':memory:' | positional or keyword |

The default queue: one sqlite file (CLI: `.circuitflow/jobs.db`).
Safe across threads and processes (claims use a single UPDATE … WHERE
status='queued' guarded by the rowcount).

#### enqueue (method)

```python
def enqueue(file: str, entry: str, input_value: Any = None) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `file` | str |  | positional or keyword |
| `entry` | str |  | positional or keyword |
| `input_value` | Any | None | positional or keyword |

#### claim (method)

```python
def claim() -> Optional[Dict[str, Any]]
```

Atomically take the oldest queued job, or None when empty.

#### complete (method)

```python
def complete(job_id: str, result: Any = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `job_id` | str |  | positional or keyword |
| `result` | Any | None | positional or keyword |

#### fail (method)

```python
def fail(job_id: str, error: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `job_id` | str |  | positional or keyword |
| `error` | str |  | positional or keyword |

#### get (method)

```python
def get(job_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `job_id` | str |  | positional or keyword |

#### list_jobs (method)

```python
def list_jobs(limit: int = 20) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `limit` | int | 20 | positional or keyword |

#### close (method)

```python
def close() -> None
```

### process_one (circuitflow.jobs, function)

```python
def process_one(queue: SqliteJobQueue, loader: Callable[[str], Any], *, run_store: Any = None, on_event: Optional[Callable[[dict], None]] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | SqliteJobQueue |  | positional or keyword |
| `loader` | Callable[[str], Any] |  | positional or keyword |
| `run_store` | Any | None | keyword only |
| `on_event` | Optional[Callable[[dict], None]] | None | keyword only |

Claim and run one job. Returns the finished job, or None when the
queue is empty. Load errors and flow errors stamp the job `failed`
(the queue keeps chewing); `KeyboardInterrupt` propagates.

---

## circuitflow.memory

Cross-session memory: a keyed notepad that outlives one agent call.

One @agent call is one session; nothing carries over. Memory is the
smallest durable layer: a key (a customer, a device, a run) with notes
under it. `remember()` files a note; `recall()` brings back the closest
ones, keyword-scored like the knowledge stores — the same honesty: it
is a keyword match, not a semantic index.

The backend is a role: `remember(key, text, now)` and
`recall(key, query, top_k)`. SqliteMemory is the zero-dependency
default, InMemoryMemory the test one, PostgresMemory the shared one —
anything with those two methods plugs in through `persist=`, so an
external memory service joins as a few lines of adapter, never a
dependency of the core.

### InMemoryMemory

**class**

```python
class InMemoryMemory() -> None
```

Notes in a dict — the zero-setup backend for tests and short runs.
Nothing survives the process.

#### remember (method)

```python
def remember(key: str, text: str, now: float) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `text` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### recall (method)

```python
def recall(key: str, query: str = '', top_k: int = 5) -> List[Chunk]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `query` | str | '' | positional or keyword |
| `top_k` | int | 5 | positional or keyword |

### Memory (circuitflow.memory, class)

**class**

```python
class Memory(key: str, backend: Any, top_k: int = 5) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `backend` | Any |  | positional or keyword |
| `top_k` | int | 5 | positional or keyword |

One key's notes: remember() files, recall() retrieves. Built by
`memory(key, ...)`.

#### remember (method)

```python
def remember(text: str) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `text` | str |  | positional or keyword |

File a note under this key. Returns the stored row.

#### recall (method)

```python
def recall(query: str = '', *, top_k: Optional[int] = None) -> List[Chunk]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `query` | str | '' | positional or keyword |
| `top_k` | Optional[int] | None | keyword only |

The closest notes to `query` (newest first when query is empty).

#### tool (method)

```python
def tool(name: str = 'recall', description: Optional[str] = None)
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str | 'recall' | positional or keyword |
| `description` | Optional[str] | None | positional or keyword |

The recall tool for `@agent(tools=[...])` — the model asks,
the notes answer.

### PostgresMemory

**class**

```python
class PostgresMemory(dsn: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `dsn` | Optional[str] | None | positional or keyword |

remember/recall in a shared Postgres table — several processes
(intake + worker) over one memory. Same contract as SqliteMemory;
needs `psycopg` (`[postgres]`), and `dsn=` falls back to
CIRCUITFLOW_MEMORY_DSN, then DATABASE_URL.

#### remember (method)

```python
def remember(key: str, text: str, now: float) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `text` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### recall (method)

```python
def recall(key: str, query: str = '', top_k: int = 5) -> List[Chunk]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `query` | str | '' | positional or keyword |
| `top_k` | int | 5 | positional or keyword |

#### close (method)

```python
def close() -> None
```

### SqliteMemory

**class**

```python
class SqliteMemory(path: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | Optional[str] | None | positional or keyword |

remember/recall in one sqlite file — the zero-dependency default
that survives restarts (`.circuitflow/memory.db`, or CIRCUITFLOW_MEMORY_DB).

#### remember (method)

```python
def remember(key: str, text: str, now: float) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `text` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### recall (method)

```python
def recall(key: str, query: str = '', top_k: int = 5) -> List[Chunk]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `query` | str | '' | positional or keyword |
| `top_k` | int | 5 | positional or keyword |

#### close (method)

```python
def close() -> None
```

### memory (circuitflow.memory, function)

```python
def memory(key: str, *, persist: Any = None, top_k: int = 5) -> Memory
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `key` | str |  | positional or keyword |
| `persist` | Any | None | keyword only |
| `top_k` | int | 5 | keyword only |

One key's cross-session memory.

`persist=` is any object with `remember(key, text, now)` and
`recall(key, query, top_k)` — SqliteMemory (the default, one sqlite
file), InMemoryMemory, PostgresMemory, or your own backend.

---

## circuitflow.oidc

OIDC bearer-token verification, stdlib only (RS256 against a JWKS).

The board's SSO seam: your identity provider issues the tokens, this
module checks them — signature against the provider's published keys,
issuer, audience, expiry — with nothing but `urllib` + raw RSA
(`pow(sig, e, n)` compared against the PKCS#1 v1.5 block). No JWT
library, no crypto dependency; RS256 against a JWKS is small enough to
verify honestly in stdlib, and anything fancier (client-secret flows,
redirect dances) stays in front of the board, where it belongs:

    board = BoardServer(board, oidc={
        "issuer": "https://login.example.com",
        "audience": "circuitflow-board",
        # "jwks_url": "https://login.example.com/.well-known/jwks.json",  # derived
        # "role_claim": "role",   # default
    })

Every failure — malformed token, unknown kid, bad signature, wrong
issuer/audience, expired — is simply "not authenticated" (None), never
an exception leaking into a request handler. Signing keys are fetched
lazily and cached per kid; an unknown kid triggers one refetch (key
rotation), then fails.

### fetch_jwks

```python
def fetch_jwks(url: str) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `url` | str |  | positional or keyword |

GET a JWKS document. Raises OSError/ValueError on any failure —
callers in request paths catch and treat as unauthenticated.

### role_from_claims

```python
def role_from_claims(claims: Dict[str, Any], role_claim: str = 'role') -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `claims` | Dict[str, Any] |  | positional or keyword |
| `role_claim` | str | 'role' | positional or keyword |

Board role from a verified token: valid token, no recognized role
claim → viewer (least privilege).

### verify_token

```python
def verify_token(token: str, *, issuer: Optional[str] = None, audience: Optional[str] = None, jwks: Optional[Dict[str, Any]] = None, jwks_url: Optional[str] = None, fetch: Callable[[str], Dict[str, Any]] = <function fetch_jwks at 0x107089300>, now: Optional[float] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `token` | str |  | positional or keyword |
| `issuer` | Optional[str] | None | keyword only |
| `audience` | Optional[str] | None | keyword only |
| `jwks` | Optional[Dict[str, Any]] | None | keyword only |
| `jwks_url` | Optional[str] | None | keyword only |
| `fetch` | Callable[[str], Dict[str, Any]] | <function fetch_jwks at 0x107089300> | keyword only |
| `now` | Optional[float] | None | keyword only |

Verified claims dict, or None for any failure whatsoever.

---

## circuitflow.parks

Human approval pauses — the park mechanism (DESIGN §75 slice 2).

A `ui.*` call inside a run launched with parking enabled does not prompt
and does not auto-decide: it raises `Parked`, carrying the question
(kind, prompt, options). The runner closes the run record as
``parked`` with the question and the answers already given stored
alongside, and the process may exit. Resuming re-runs the flow from the
top with the stored answers replayed in order — the `ui.*` calls consume
them positionally, and the first call beyond the supplied answers parks
again at the next question:

    try:
        run(module, "triage", (input,), run_store=store, park_at_ui=True)
    except Parked as park:
        pending = park.question          # {"kind": "confirm", "prompt": ...}
        # ... a person answers, later (maybe another process):
    run(module, "triage", (input,), run_store=store, run_id=run_id,
        park_answers=[True])             # replays, then continues

Replay honesty: steps before the park re-run on resume, so they should
be reads or idempotent. That is the price of plain-Python flows — there
is no serialised stack to resume from, and pretending otherwise would be
worse. The factory's `gate="human"` is the same idea at plant scale
(ticket parked at Review); this is the per-run equivalent.

Zero syntax tax: the flow file still just calls `ui.confirm()`. Parking
is a property of how the run is launched (`park_at_ui=`) or of the CLI
(`circuitflow run --park`, `circuitflow resume <id> --answer …`).
Without parking enabled, `ui.*` keeps its terminal/headless behaviour.

### Parked

**class** — base: Exception

```python
class Parked(question: Dict[str, Any], answers: Sequence[Any] = ()) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `question` | Dict[str, Any] |  | positional or keyword |
| `answers` | Sequence[Any] | () | positional or keyword |

A `ui.*` call parked the run. `question` says what was asked.

### consume

```python
def consume(kind: str, detail: Dict[str, Any]) -> Tuple[bool, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `kind` | str |  | positional or keyword |
| `detail` | Dict[str, Any] |  | positional or keyword |

One `ui.*` pause point. Returns (True, answer) when replaying an
answer; raises Parked when parking is active and answers are spent;
(False, None) when no park context is active (legacy behaviour).

### current_state

```python
def current_state() -> Optional[_ParkState]
```

### park_context

```python
def park_context(answers: Sequence[Any] = ()) -> Iterator[_ParkState]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `answers` | Sequence[Any] | () | positional or keyword |

Activate parking/replay for this context (the runner does this).

---

## circuitflow.queues

Named durable queues — the boundary between runs.

A queue is where work waits between *runs*: producers put items in, a worker
flow claims one item at a time, and people can inspect, pause and retry the
queue. It is deliberately not a node inside a flow.

    from circuitflow import flow, worker, Queue

    inbox = Queue("invoices", backend="sqlite", retries=3, lease_seconds=300)

    @worker(queue="invoices", lanes=4)
    @flow
    def handle_invoice(item: dict) -> dict:
            ...

    inbox.put({"id": 7, "total": 42.0}, key="invoice:7")

What a queue gives you, stdlib-only by default:

- **Named queues** — many per program, each with its own policy and backend
  (memory / sqlite / postgres / any object with the same methods).
- **Leases + heartbeats + a reaper** — a worker claims an item for a lease;
  ``process_one`` heartbeats while the handler runs; expired leases return
  to the queue (or dead-letter after the retry budget). A crashed worker no
  longer strands an item in "running" forever.
- **Retries with exponential backoff** and a terminal **dead-letter** state;
  an ``on_fail`` hook (callable or a message/database descriptor) fires once
  when an item dies.
- **Priority, delayed delivery and idempotency keys** — higher priority is
  claimed first; ``delay=`` waits before the item is claimable; a ``key``
  dedupes repeated puts (returning the existing item's id).
- **Pause/resume, concurrency and rate limits** — checked at claim time.
- **Sources** — single-provider intake adapters (database poll, schedule
  tick) driven by ``poll_sources()``; multi-step intake belongs in a feeder
  flow that calls ``queue.put``.
- **Traceable runs** — ``process_one`` runs the handler through the trace
  runner when given a RunStore, so every item attempt lands in the same
  durable run records as any other flow.

### MemoryQueueBackend

**class**

```python
class MemoryQueueBackend() -> None
```

In-process queue store — tests and embedding.

#### put (method)

```python
def put(queue: str, row: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `row` | Dict[str, Any] |  | positional or keyword |

#### claim (method)

```python
def claim(queue: str, worker_id: str, lease_seconds: float, now: float, concurrency: Optional[int], rate_limit: Optional[int]) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `worker_id` | str |  | positional or keyword |
| `lease_seconds` | float |  | positional or keyword |
| `now` | float |  | positional or keyword |
| `concurrency` | Optional[int] |  | positional or keyword |
| `rate_limit` | Optional[int] |  | positional or keyword |

#### get (method)

```python
def get(queue: str, item_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |

#### list (method)

```python
def list(queue: str, state: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `state` | Optional[str] | None | positional or keyword |
| `limit` | int | 50 | positional or keyword |

#### counts (method)

```python
def counts(queue: str) -> Dict[str, int]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |

#### heartbeat (method)

```python
def heartbeat(queue: str, item_id: str, worker_id: Optional[str], lease_expires_at: float, now: float) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `worker_id` | Optional[str] |  | positional or keyword |
| `lease_expires_at` | float |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### complete (method)

```python
def complete(queue: str, item_id: str, worker_id: Optional[str], result_json: Optional[str], now: float) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `worker_id` | Optional[str] |  | positional or keyword |
| `result_json` | Optional[str] |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### mark_failed (method)

```python
def mark_failed(queue: str, item_id: str, worker_id: Optional[str], state: str, available_at: float, error: str, now: float, dead_at: Optional[float] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `worker_id` | Optional[str] |  | positional or keyword |
| `state` | str |  | positional or keyword |
| `available_at` | float |  | positional or keyword |
| `error` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |
| `dead_at` | Optional[float] | None | positional or keyword |

#### reap (method)

```python
def reap(queue: str, now: float, settle: Callable[[Dict[str, Any]], Dict[str, Any]], *, stale_before: Optional[float] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |
| `settle` | Callable[[Dict[str, Any]], Dict[str, Any]] |  | positional or keyword |
| `stale_before` | Optional[float] | None | keyword only |

#### requeue (method)

```python
def requeue(queue: str, item_id: str, now: float) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### set_meta (method)

```python
def set_meta(queue: str, key: str, value: Optional[str]) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `key` | str |  | positional or keyword |
| `value` | Optional[str] |  | positional or keyword |

#### get_meta (method)

```python
def get_meta(queue: str, key: str) -> Optional[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `key` | str |  | positional or keyword |

#### close (method)

```python
def close() -> None
```

### PostgresQueueBackend

**class**

```python
class PostgresQueueBackend(dsn: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `dsn` | str |  | positional or keyword |

Shared queues in Postgres (`pip install circuitflow[postgres]`).

#### put (method)

```python
def put(queue: str, row: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `row` | Dict[str, Any] |  | positional or keyword |

#### claim (method)

```python
def claim(queue: str, worker_id: str, lease_seconds: float, now: float, concurrency: Optional[int], rate_limit: Optional[int]) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `worker_id` | str |  | positional or keyword |
| `lease_seconds` | float |  | positional or keyword |
| `now` | float |  | positional or keyword |
| `concurrency` | Optional[int] |  | positional or keyword |
| `rate_limit` | Optional[int] |  | positional or keyword |

#### get (method)

```python
def get(queue: str, item_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |

#### list (method)

```python
def list(queue: str, state: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `state` | Optional[str] | None | positional or keyword |
| `limit` | int | 50 | positional or keyword |

#### counts (method)

```python
def counts(queue: str) -> Dict[str, int]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |

#### heartbeat (method)

```python
def heartbeat(queue: str, item_id: str, worker_id: Optional[str], lease_expires_at: float, now: float) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `worker_id` | Optional[str] |  | positional or keyword |
| `lease_expires_at` | float |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### complete (method)

```python
def complete(queue: str, item_id: str, worker_id: Optional[str], result_json: Optional[str], now: float) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `worker_id` | Optional[str] |  | positional or keyword |
| `result_json` | Optional[str] |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### mark_failed (method)

```python
def mark_failed(queue: str, item_id: str, worker_id: Optional[str], state: str, available_at: float, error: str, now: float, dead_at: Optional[float] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `worker_id` | Optional[str] |  | positional or keyword |
| `state` | str |  | positional or keyword |
| `available_at` | float |  | positional or keyword |
| `error` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |
| `dead_at` | Optional[float] | None | positional or keyword |

#### reap (method)

```python
def reap(queue: str, now: float, settle: Callable[[Dict[str, Any]], Dict[str, Any]], *, stale_before: Optional[float] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |
| `settle` | Callable[[Dict[str, Any]], Dict[str, Any]] |  | positional or keyword |
| `stale_before` | Optional[float] | None | keyword only |

#### requeue (method)

```python
def requeue(queue: str, item_id: str, now: float) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### set_meta (method)

```python
def set_meta(queue: str, key: str, value: Optional[str]) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `key` | str |  | positional or keyword |
| `value` | Optional[str] |  | positional or keyword |

#### get_meta (method)

```python
def get_meta(queue: str, key: str) -> Optional[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `key` | str |  | positional or keyword |

#### close (method)

```python
def close() -> None
```

### Queue

**class**

```python
class Queue(name: str, *, backend: Any = None, path: Optional[str] = None, dsn: Optional[str] = None, retries: int = 0, lease_seconds: float = 300.0, backoff_seconds: float = 1.0, max_backoff: float = 300.0, priority: float = 0, concurrency: Optional[int] = None, rate_limit: Optional[int] = None, stale_seconds: Optional[float] = None, auto_pause_after: Optional[int] = None, sources: Optional[Iterable[Any]] = None, on_fail: Optional[Any] = None, db: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `backend` | Any | None | keyword only |
| `path` | Optional[str] | None | keyword only |
| `dsn` | Optional[str] | None | keyword only |
| `retries` | int | 0 | keyword only |
| `lease_seconds` | float | 300.0 | keyword only |
| `backoff_seconds` | float | 1.0 | keyword only |
| `max_backoff` | float | 300.0 | keyword only |
| `priority` | float | 0 | keyword only |
| `concurrency` | Optional[int] | None | keyword only |
| `rate_limit` | Optional[int] | None | keyword only |
| `stale_seconds` | Optional[float] | None | keyword only |
| `auto_pause_after` | Optional[int] | None | keyword only |
| `sources` | Optional[Iterable[Any]] | None | keyword only |
| `on_fail` | Optional[Any] | None | keyword only |
| `db` | Optional[str] | None | keyword only |

A named durable queue. See module docstring for the surface.

#### put (method)

```python
def put(item: Dict[str, Any], *, key: Optional[str] = None, priority: Optional[float] = None, delay: float = 0.0) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item` | Dict[str, Any] |  | positional or keyword |
| `key` | Optional[str] | None | keyword only |
| `priority` | Optional[float] | None | keyword only |
| `delay` | float | 0.0 | keyword only |

Enqueue `item`; returns the item id. A repeated `key` dedupes and
returns the existing item's id without creating a new row.

#### paused (method)

```python
def paused() -> bool
```

#### pause (method)

```python
def pause() -> None
```

#### resume (method)

```python
def resume() -> None
```

#### claim (method)

```python
def claim(*, worker_id: Optional[str] = None, lease_seconds: Optional[float] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `worker_id` | Optional[str] | None | keyword only |
| `lease_seconds` | Optional[float] | None | keyword only |

Atomically lease the next due item and return its envelope, or None.

#### heartbeat (method)

```python
def heartbeat(item_id: str, *, worker_id: Optional[str] = None, lease_seconds: Optional[float] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |
| `worker_id` | Optional[str] | None | keyword only |
| `lease_seconds` | Optional[float] | None | keyword only |

#### complete (method)

```python
def complete(item_id: str, result: Any = None, *, worker_id: Optional[str] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |
| `result` | Any | None | positional or keyword |
| `worker_id` | Optional[str] | None | keyword only |

#### fail (method)

```python
def fail(item_id: str, error: str = '', *, worker_id: Optional[str] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |
| `error` | str | '' | positional or keyword |
| `worker_id` | Optional[str] | None | keyword only |

Fail a leased item: retry with backoff, or dead-letter + on_fail.

#### reap (method)

```python
def reap(now: Optional[float] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `now` | Optional[float] | None | positional or keyword |

Return expired (or stale) leases to the queue, or dead-letter them.

#### get (method)

```python
def get(item_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |

#### list (method)

```python
def list(*, state: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `state` | Optional[str] | None | keyword only |
| `limit` | int | 50 | keyword only |

#### stats (method)

```python
def stats() -> Dict[str, int]
```

#### metrics (method)

```python
def metrics(*, sample: int = 1000) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `sample` | int | 1000 | keyword only |

Ops snapshot: counts per state, in-flight, oldest-wait, fail streak,
paused, dead. Plain data — export it wherever you export metrics.

#### retry (method)

```python
def retry(item_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `item_id` | str |  | positional or keyword |

Requeue a dead/failed/done item with a fresh attempt budget.

#### close (method)

```python
def close() -> None
```

#### poll_sources (method)

```python
def poll_sources(*, now: Optional[float] = None, force: bool = False) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `now` | Optional[float] | None | keyword only |
| `force` | bool | False | keyword only |

Run the queue's source adapters once; returns {queued, sources}.

Each source's cadence (`every` seconds) is tracked in queue meta so
restarting the worker does not re-poll faster than declared. A
descriptor without `every` polls on every call.

### SqliteQueueBackend

**class**

```python
class SqliteQueueBackend(path: str = '.circuitflow/queues.db') -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | str | '.circuitflow/queues.db' | positional or keyword |

One sqlite file holding every named queue (`circuitflow/queues.db`).

Safe across threads and processes: claims run inside a `BEGIN IMMEDIATE`
transaction, so two workers (or two plants) cannot claim the same item.

#### put (method)

```python
def put(queue: str, row: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `row` | Dict[str, Any] |  | positional or keyword |

#### claim (method)

```python
def claim(queue: str, worker_id: str, lease_seconds: float, now: float, concurrency: Optional[int], rate_limit: Optional[int]) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `worker_id` | str |  | positional or keyword |
| `lease_seconds` | float |  | positional or keyword |
| `now` | float |  | positional or keyword |
| `concurrency` | Optional[int] |  | positional or keyword |
| `rate_limit` | Optional[int] |  | positional or keyword |

#### get (method)

```python
def get(queue: str, item_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |

#### list (method)

```python
def list(queue: str, state: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `state` | Optional[str] | None | positional or keyword |
| `limit` | int | 50 | positional or keyword |

#### counts (method)

```python
def counts(queue: str) -> Dict[str, int]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |

#### heartbeat (method)

```python
def heartbeat(queue: str, item_id: str, worker_id: Optional[str], lease_expires_at: float, now: float) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `worker_id` | Optional[str] |  | positional or keyword |
| `lease_expires_at` | float |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### complete (method)

```python
def complete(queue: str, item_id: str, worker_id: Optional[str], result_json: Optional[str], now: float) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `worker_id` | Optional[str] |  | positional or keyword |
| `result_json` | Optional[str] |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### mark_failed (method)

```python
def mark_failed(queue: str, item_id: str, worker_id: Optional[str], state: str, available_at: float, error: str, now: float, dead_at: Optional[float] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `worker_id` | Optional[str] |  | positional or keyword |
| `state` | str |  | positional or keyword |
| `available_at` | float |  | positional or keyword |
| `error` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |
| `dead_at` | Optional[float] | None | positional or keyword |

#### reap (method)

```python
def reap(queue: str, now: float, settle: Callable[[Dict[str, Any]], Dict[str, Any]], *, stale_before: Optional[float] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |
| `settle` | Callable[[Dict[str, Any]], Dict[str, Any]] |  | positional or keyword |
| `stale_before` | Optional[float] | None | keyword only |

#### requeue (method)

```python
def requeue(queue: str, item_id: str, now: float) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `item_id` | str |  | positional or keyword |
| `now` | float |  | positional or keyword |

#### set_meta (method)

```python
def set_meta(queue: str, key: str, value: Optional[str]) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `key` | str |  | positional or keyword |
| `value` | Optional[str] |  | positional or keyword |

#### get_meta (method)

```python
def get_meta(queue: str, key: str) -> Optional[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | str |  | positional or keyword |
| `key` | str |  | positional or keyword |

#### close (method)

```python
def close() -> None
```

### find_workers

```python
def find_workers(target: Any) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `target` | Any |  | positional or keyword |

[{name, fn, spec}] for every @worker-marked function on a module/iterable.

### process_one (circuitflow.queues, function)

```python
def process_one(queue: Queue, handler: Callable[..., Any], *, worker_id: Optional[str] = None, heartbeat: bool = True, module: Any = None, entry_name: Optional[str] = None, run_store: Any = None, on_event: Optional[Callable[[dict], None]] = None) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | Queue |  | positional or keyword |
| `handler` | Callable[..., Any] |  | positional or keyword |
| `worker_id` | Optional[str] | None | keyword only |
| `heartbeat` | bool | True | keyword only |
| `module` | Any | None | keyword only |
| `entry_name` | Optional[str] | None | keyword only |
| `run_store` | Any | None | keyword only |
| `on_event` | Optional[Callable[[dict], None]] | None | keyword only |

Claim one item, run `handler(payload)`, and stamp done/failed.

While the handler runs a daemon heartbeat renews the lease every third of
its length, so long work is not mistaken for a dead worker. Returns the
finished envelope (state done/failed/dead), or None when the queue has no
claimable item. A handler exception is recorded on the item and the
queue keeps going; KeyboardInterrupt fails the attempt and propagates.

### run_workers

```python
def run_workers(target: Any, *, queues: Optional[Iterable[Queue]] = None, once: bool = False, interval: float = 1.0, stop_event: Optional[threading.Event] = None, run_store: Any = None, on_event: Optional[Callable[[dict], None]] = None, only: Optional[Iterable[str]] = None, lanes: Optional[int] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `target` | Any |  | positional or keyword |
| `queues` | Optional[Iterable[Queue]] | None | keyword only |
| `once` | bool | False | keyword only |
| `interval` | float | 1.0 | keyword only |
| `stop_event` | Optional[threading.Event] | None | keyword only |
| `run_store` | Any | None | keyword only |
| `on_event` | Optional[Callable[[dict], None]] | None | keyword only |
| `only` | Optional[Iterable[str]] | None | keyword only |
| `lanes` | Optional[int] | None | keyword only |

Run every `@worker` function in `target` (a module or iterable).

Each worker's `lanes` is its concurrency: in loop mode that many worker
threads share the queue; `once=True` drains what is claimable now (and
polls sources once) and returns a summary. A queue object in the module
is reused; a worker naming a queue with no declaration gets a default
Queue with the same name (env/CONFIG resolves its backend).

`only=[...]` restricts the run to the named queues (CLI `--queue`);
`lanes=N` overrides every worker's declared lane count (CLI `--lanes`).

### worker

```python
def worker(fn: Optional[Callable[..., Any]] = None, *, queue: str, lanes: int = 1, lease_seconds: Optional[float] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `fn` | Optional[Callable[..., Any]] | None | positional or keyword |
| `queue` | str |  | keyword only |
| `lanes` | int | 1 | keyword only |
| `lease_seconds` | Optional[float] | None | keyword only |

Mark a function as a queue worker; usable stacked over `@flow`:

    @worker(queue="invoices", lanes=4)
    @flow
    def handle_invoice(item: dict) -> dict:
            ...

The decorator only attaches the binding (like `@schedule`); the body is
the plain handler. `lanes` is the default worker count for the queue.

### Constants (circuitflow.queues)

| Name | Value |
|---|---|
| `STATES` | `('queued', 'leased', 'done', 'failed', 'dead')` |

---

## circuitflow.runstore

Run records — what a flow run did, kept (DESIGN §75 P0).

A `RunStore` is the seam between the trace runner and persistence: the
runner already emits one event per node boundary, and a store keeps them
(run header + ordered events + final status) so a run can be inspected,
audited and — later — resumed after a human-approval pause. Stdlib only:
sqlite is the default backend (the CLI's `.circuitflow/runs.db`), memory
is for tests, custom backends (postgres, a warehouse) implement the same
protocol from outside the package.

Zero syntax tax (the beauty moat): the flow file never mentions stores.
Recording is a property of how the run is *launched* — `circuitflow run`
records by default, the library runner records only when handed a store:

    from circuitflow.core.runner import run
    from circuitflow.runstore import SqliteRunStore

    store = SqliteRunStore("runs.db")
    run_id = store.start_run("triage", ({"ticket": 7},))
    result = run(module, "triage", ({"ticket": 7},),
                 run_store=store, run_id=run_id)
    store.get_run(run_id)["events"]          # [{nodeId, status, ...}, ...]

Outputs are stored as JSON text (non-JSON values fall back to repr), so
the record is portable data, not pickled objects. This is stdlib logging's
cousin, not its replacement: logs narrate, run records answer "what did
that run do, step by step" after the process is gone.

### MemoryRunStore

**class**

```python
class MemoryRunStore() -> None
```

In-process store for tests and embedding. Loses everything on exit.

#### start_run (method)

```python
def start_run(entry: str, args: tuple = ()) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `entry` | str |  | positional or keyword |
| `args` | tuple | () | positional or keyword |

#### record_event (method)

```python
def record_event(run_id: str, event: Dict[str, Any]) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |
| `event` | Dict[str, Any] |  | positional or keyword |

#### finish_run (method)

```python
def finish_run(run_id: str, status: str, *, result: Any = None, error: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |
| `status` | str |  | positional or keyword |
| `result` | Any | None | keyword only |
| `error` | Optional[str] | None | keyword only |

#### park_run (method)

```python
def park_run(run_id: str, question: Dict[str, Any], answers: Sequence[Any] = ()) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |
| `question` | Dict[str, Any] |  | positional or keyword |
| `answers` | Sequence[Any] | () | positional or keyword |

#### resume_run (method)

```python
def resume_run(run_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |

#### get_run (method)

```python
def get_run(run_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |

#### list_runs (method)

```python
def list_runs(limit: int = 20) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `limit` | int | 20 | positional or keyword |

### RunStore

**protocol** — base: Protocol

```python
class RunStore(*args, **kwargs)
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `args` |  |  | var positional |
| `kwargs` |  |  | var keyword |

The run-record seam. Implementations: MemoryRunStore, SqliteRunStore.

#### start_run (method)

```python
def start_run(entry: str, args: tuple = ()) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `entry` | str |  | positional or keyword |
| `args` | tuple | () | positional or keyword |

Open a record for one run; returns its run id.

#### record_event (method)

```python
def record_event(run_id: str, event: Dict[str, Any]) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |
| `event` | Dict[str, Any] |  | positional or keyword |

Append one runner event ({nodeId, status, output, startedAt}).

#### finish_run (method)

```python
def finish_run(run_id: str, status: str, *, result: Any = None, error: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |
| `status` | str |  | positional or keyword |
| `result` | Any | None | keyword only |
| `error` | Optional[str] | None | keyword only |

Close the record: done | error | cancelled.

#### get_run (method)

```python
def get_run(run_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |

One run with its events, newest-record shape; None when unknown.

#### list_runs (method)

```python
def list_runs(limit: int = 20) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `limit` | int | 20 | positional or keyword |

Run summaries, newest first (no events).

#### park_run (method)

```python
def park_run(run_id: str, question: Dict[str, Any], answers: Sequence[Any] = ()) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |
| `question` | Dict[str, Any] |  | positional or keyword |
| `answers` | Sequence[Any] | () | positional or keyword |

Mark the run parked at a `ui.*` question (human approval pause).

#### resume_run (method)

```python
def resume_run(run_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |

Mark a parked run running again (replay in progress).

### SqliteRunStore

**class**

```python
class SqliteRunStore(path: str = ':memory:') -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | str | ':memory:' | positional or keyword |

The default store: one sqlite file, stdlib only.

`path=":memory:"` works for tests; the CLI uses `.circuitflow/runs.db`.
Safe to share across threads (one lock, one connection).

#### start_run (method)

```python
def start_run(entry: str, args: tuple = ()) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `entry` | str |  | positional or keyword |
| `args` | tuple | () | positional or keyword |

#### record_event (method)

```python
def record_event(run_id: str, event: Dict[str, Any]) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |
| `event` | Dict[str, Any] |  | positional or keyword |

#### finish_run (method)

```python
def finish_run(run_id: str, status: str, *, result: Any = None, error: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |
| `status` | str |  | positional or keyword |
| `result` | Any | None | keyword only |
| `error` | Optional[str] | None | keyword only |

#### park_run (method)

```python
def park_run(run_id: str, question: Dict[str, Any], answers: Sequence[Any] = ()) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |
| `question` | Dict[str, Any] |  | positional or keyword |
| `answers` | Sequence[Any] | () | positional or keyword |

#### resume_run (method)

```python
def resume_run(run_id: str) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |

#### get_run (method)

```python
def get_run(run_id: str) -> Optional[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `run_id` | str |  | positional or keyword |

#### list_runs (method)

```python
def list_runs(limit: int = 20) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `limit` | int | 20 | positional or keyword |

#### close (method)

```python
def close() -> None
```

### recent_runs

```python
def recent_runs(store: RunStore, *, hours: float = 24.0, sample: float = 1.0, where: Optional[Callable[[Dict[str, Any]], bool]] = None, entry: Optional[str] = None, limit: int = 1000) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `store` | RunStore |  | positional or keyword |
| `hours` | float | 24.0 | keyword only |
| `sample` | float | 1.0 | keyword only |
| `where` | Optional[Callable[[Dict[str, Any]], bool]] | None | keyword only |
| `entry` | Optional[str] | None | keyword only |
| `limit` | int | 1000 | keyword only |

Run records (with events) from the recent window — the production end
of the eval loop.

Walks the store newest-first inside the window, keeps runs matching
`entry` and `where(run_summary)`, samples each kept run with
probability `sample`, and returns full records (events included),
newest first. Feed them to
`evalkit.cases_from_events(run["events"], args=run["args"])` to turn
what production did into eval cases — see
`recipes/grade_production.py` for the whole loop.

---

## circuitflow.sandbox

Sandbox execution backends for harness shell commands.

A sandbox is anything that can run one shell command in the project
folder and report ``{exitCode, timedOut, stdout, stderr}`` — the
harness `shell` tool's existing shape, so swapping backends changes
where commands run, not what the model sees:

    @harness(brief="…", tools=["files", "shell"], sandbox="docker")
    @harness(..., sandbox={"image": "python:3.12-slim", "network": False})
    @harness(..., sandbox=my_backend)     # any object with .run(...)

- `LocalSandbox` (default): subprocess in the project folder, the
  historical behaviour. Project-scoped paths still apply to the file
  tools; the shell itself is the host's.
- `DockerSandbox`: `docker run --rm` with the project bind-mounted at
  /workspace, network off by default, optional memory/cpu caps. Needs
  Docker on PATH; missing Docker fails with a named error the model
  sees as the tool's stderr, not a crashed session.
- OS-native backends (`sandbox="auto"` picks yours): `SystemdSandbox`
  on Linux servers (`systemd-run` user scope: PrivateTmp, ProtectSystem
  with only the project writable, PrivateNetwork unless allowed,
  memory/cpu caps — no container required), `SeatbeltSandbox`
  on macOS (`sandbox-exec`: writes confined to the project, network
  off unless allowed), `BubblewrapSandbox` on Linux (`bwrap`: root
  read-only, project bind-mounted rw, `unshare-net` unless allowed),
  `WindowsJobSandbox` on Windows (Job Object process/memory limits
  with kill-on-close — process containment, not filesystem isolation,
  and labelled as exactly that).

Honest boundary: this contains the *shell*. The file tools are already
project-scoped by construction; a sandbox backend is exactly the seam
a microVM or remote-executor plugs into next, behind the same
`run(command, cwd, timeout)` shape.

### BubblewrapSandbox

**class**

```python
class BubblewrapSandbox(*, network: bool = False) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `network` | bool | False | keyword only |

Linux bubblewrap: read-only root, project bind-mounted read-write.

`--unshare-net` unless `network=True`; /tmp is a private tmpfs.
Needs `bwrap` on PATH (apt/dnf: bubblewrap). Linux only.

#### argv (method)

```python
def argv(command: str, cwd: Path) -> list
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `command` | str |  | positional or keyword |
| `cwd` | Path |  | positional or keyword |

#### run (method)

```python
def run(command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `command` | str |  | positional or keyword |
| `cwd` | Path |  | positional or keyword |
| `timeout` | float | 120.0 | positional or keyword |

### DockerSandbox

**class**

```python
class DockerSandbox(image: str = 'python:3.12-slim', *, network: bool = False, memory: Optional[str] = None, cpus: Optional[float] = None, user: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `image` | str | 'python:3.12-slim' | positional or keyword |
| `network` | bool | False | keyword only |
| `memory` | Optional[str] | None | keyword only |
| `cpus` | Optional[float] | None | keyword only |
| `user` | Optional[str] | None | keyword only |

Run the command in a throwaway container with the project mounted.

Network off unless `network=True`; `--memory`/`--cpus` map to Docker's
own flags when given. The container shell is `sh -lc` so the model's
command language stays the familiar one.

#### argv (method)

```python
def argv(command: str, cwd: Path) -> list
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `command` | str |  | positional or keyword |
| `cwd` | Path |  | positional or keyword |

#### run (method)

```python
def run(command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `command` | str |  | positional or keyword |
| `cwd` | Path |  | positional or keyword |
| `timeout` | float | 120.0 | positional or keyword |

### LocalSandbox

**class**

```python
class LocalSandbox()
```

Run the command on the host, in the project folder (the default).

#### run (method)

```python
def run(command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `command` | str |  | positional or keyword |
| `cwd` | Path |  | positional or keyword |
| `timeout` | float | 120.0 | positional or keyword |

### SeatbeltSandbox

**class**

```python
class SeatbeltSandbox(*, network: bool = False) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `network` | bool | False | keyword only |

macOS Seatbelt via `sandbox-exec`: project-confined writes.

The profile allows the default policy, denies the network (unless
`network=True`), and denies file writes everywhere except the
project folder (and /dev, so redirects to /dev/null keep working).
Reads are not confined — this contains writes and network, which
is the honest claim for Seatbelt from a shell. macOS only.

#### profile (method)

```python
def profile(cwd: Path) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `cwd` | Path |  | positional or keyword |

#### run (method)

```python
def run(command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `command` | str |  | positional or keyword |
| `cwd` | Path |  | positional or keyword |
| `timeout` | float | 120.0 | positional or keyword |

### ServiceSandbox

**class**

```python
class ServiceSandbox(endpoint: Optional[str] = None, *, token: Optional[str] = None, token_env: Optional[str] = None, network: bool = False, max_bytes: int = 25000000) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `endpoint` | Optional[str] | None | positional or keyword |
| `token` | Optional[str] | None | keyword only |
| `token_env` | Optional[str] | None | keyword only |
| `network` | bool | False | keyword only |
| `max_bytes` | int | 25000000 | keyword only |

Run shell commands on a sandbox *service* over HTTP.

For hosted infrastructure — your own sandbox fleet, or a managed
ephemeral-environment service behind a small adapter endpoint you
control. The contract is deliberately tiny (there is no industry
standard to match, so this one is documented here):

    POST {endpoint}   (JSON, Authorization: Bearer <token> if given)
    {"command": str, "timeout": seconds, "network": bool,
     "files": {relative_path: base64_content}}
    -> {"exitCode", "stdout", "stderr",
        "files": {relative_path: base64_content}}   # files after the run

Each run uploads a snapshot of the project folder (skipping .git,
node_modules, caches; capped by `max_bytes`), the service executes
in its isolation, and returned files are written back (additions
and changes; deletions are never inferred — the service may simply
not echo a file). Paths in responses are validated: absolute or
`..` paths are rejected, never written outside the project.

#### run (method)

```python
def run(command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `command` | str |  | positional or keyword |
| `cwd` | Path |  | positional or keyword |
| `timeout` | float | 120.0 | positional or keyword |

### SystemdSandbox

**class**

```python
class SystemdSandbox(*, network: bool = False, memory: Optional[str] = None, cpus: Optional[float] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `network` | bool | False | keyword only |
| `memory` | Optional[str] | None | keyword only |
| `cpus` | Optional[float] | None | keyword only |

Linux servers/VMs via `systemd-run --user --scope`.

PrivateTmp, ProtectSystem=strict with only the project folder
writable, PrivateNetwork unless `network=True`, optional
MemoryMax/CPUQuota. Needs a systemd user session on the host —
the normal case on a Linux server or CI runner; in a container
without systemd this backend is unavailable and `auto` moves on.

#### argv (method)

```python
def argv(command: str, cwd: Path) -> list
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `command` | str |  | positional or keyword |
| `cwd` | Path |  | positional or keyword |

#### run (method)

```python
def run(command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `command` | str |  | positional or keyword |
| `cwd` | Path |  | positional or keyword |
| `timeout` | float | 120.0 | positional or keyword |

### WindowsJobSandbox

**class**

```python
class WindowsJobSandbox(*, memory_mb: Optional[int] = None, max_processes: Optional[int] = None, network: bool = True) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `memory_mb` | Optional[int] | None | keyword only |
| `max_processes` | Optional[int] | None | keyword only |
| `network` | bool | True | keyword only |

Windows Job Objects: process-tree, memory and lifetime limits.

Containment here is about processes, not the filesystem or network:
the job caps active processes and (optionally) committed memory,
and closing the job kills the tree when the command ends or times
out. Labelled as exactly that — if you need filesystem/network
isolation on Windows, use DockerSandbox. Windows only.

#### run (method)

```python
def run(command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `command` | str |  | positional or keyword |
| `cwd` | Path |  | positional or keyword |
| `timeout` | float | 120.0 | positional or keyword |

### resolve_sandbox

```python
def resolve_sandbox(spec: Any) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `spec` | Any |  | positional or keyword |

A sandbox spec -> a backend object with `.run(command, cwd, timeout)`.

None/`"local"` → LocalSandbox; `"docker"` or `{"docker": {...}}` /
`{"image": …, "network": …}` → DockerSandbox; any object with a
`run` method passes through (your microVM/remote executor).

---

## circuitflow.scheduler

The schedule runner — firing `@schedule` functions when due (§75 slice 3).

`@schedule` marks a function timer-triggered; this module is the timer.
`run_due` is one poll: find the scheduled functions, fire the ones due,
record each firing through the trace runner when handed a run store,
and stamp the state so the next poll knows what already ran. The CLI
loop (`circuitflow schedule FILE`) is just `run_due` on a timer with
state persisted in `.circuitflow/schedule.db`.

    @schedule(every=300)
    def poll_inbox():
            ...

    @schedule(cron="0 9 * * *")
    def morning_digest():
            ...

    from circuitflow.scheduler import run_due
    fired = run_due(module, state=SqliteScheduleState("schedule.db"))

Due semantics, stated plainly:

- `every=N`: due when never fired, else when `now >= last + N`.
- cron: due when the next fire time after the last firing is <= now.
  With no firing recorded, `catch_up=False` fires only if a fire time
  fell in the last minute (you started the runner just in time);
  `catch_up=True` looks back 8 days, so a daily/weekly job missed while
  the runner was down fires once on startup — once, not once per miss.
- A firing is stamped attempted whether it raised or not (the error is
  in the returned entry and the run record); a broken job must not spin
  the poll loop.

Scheduled functions are called with no arguments, or one `{}` input if
they declare a required parameter — the webhook shape, minus the webhook.

### MemoryScheduleState

**class**

```python
class MemoryScheduleState(initial: Optional[Dict[str, _dt.datetime]] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `initial` | Optional[Dict[str, _dt.datetime]] | None | positional or keyword |

In-process last-firing stamps, for tests and embedding.

#### get (method)

```python
def get(name: str) -> Optional[_dt.datetime]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |

#### mark (method)

```python
def mark(name: str, when: _dt.datetime) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `when` | _dt.datetime |  | positional or keyword |

#### close (method)

```python
def close() -> None
```

### PostgresScheduleState

**class**

```python
class PostgresScheduleState(dsn: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `dsn` | Optional[str] | None | positional or keyword |

Last-firing stamps in Postgres — the shared state that lets several
runners fire a schedule exactly once. Same contract as
SqliteScheduleState (get/mark/claim); `dsn` falls back to
CIRCUITFLOW_SCHEDULE_DSN, then DATABASE_URL.

#### get (method)

```python
def get(name: str) -> Optional[_dt.datetime]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |

#### mark (method)

```python
def mark(name: str, when: _dt.datetime) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `when` | _dt.datetime |  | positional or keyword |

#### claim (method)

```python
def claim(name: str, moment: _dt.datetime, boundary: Optional[float] = None) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `moment` | _dt.datetime |  | positional or keyword |
| `boundary` | Optional[float] | None | positional or keyword |

#### close (method)

```python
def close() -> None
```

### SqliteScheduleState

**class**

```python
class SqliteScheduleState(path: str = ':memory:') -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `path` | str | ':memory:' | positional or keyword |

Last-firing stamps in one sqlite file (the CLI's `.circuitflow/schedule.db`).

#### get (method)

```python
def get(name: str) -> Optional[_dt.datetime]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |

#### mark (method)

```python
def mark(name: str, when: _dt.datetime) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `when` | _dt.datetime |  | positional or keyword |

#### claim (method)

```python
def claim(name: str, moment: _dt.datetime, boundary: Optional[float] = None) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `moment` | _dt.datetime |  | positional or keyword |
| `boundary` | Optional[float] | None | positional or keyword |

Atomically claim this firing: True only for the one runner that
stamps it. `boundary` is the occurrence's own fire time (epoch); a
stamp at or beyond it means the occurrence is already taken. Safe
across processes on the same file (BEGIN IMMEDIATE).

#### close (method)

```python
def close() -> None
```

### find_scheduled

```python
def find_scheduled(target: Any) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `target` | Any |  | positional or keyword |

[{name, fn, spec}] for every @schedule function on a module/iterable.

### is_due

```python
def is_due(spec: Dict[str, Any], *, now: _dt.datetime, last: Optional[_dt.datetime], catch_up: bool = False) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `spec` | Dict[str, Any] |  | positional or keyword |
| `now` | _dt.datetime |  | keyword only |
| `last` | Optional[_dt.datetime] |  | keyword only |
| `catch_up` | bool | False | keyword only |

### run_due

```python
def run_due(target: Any, *, now: Optional[_dt.datetime] = None, state: Any = None, catch_up: bool = False, run_store: Any = None, on_event: Optional[Callable[[dict], None]] = None) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `target` | Any |  | positional or keyword |
| `now` | Optional[_dt.datetime] | None | keyword only |
| `state` | Any | None | keyword only |
| `catch_up` | bool | False | keyword only |
| `run_store` | Any | None | keyword only |
| `on_event` | Optional[Callable[[dict], None]] | None | keyword only |

Fire what is due now. Returns one entry per firing:
``{"name", "result"}`` or ``{"name", "error"}`` — a failing job never
stops the others. `state` defaults to a fresh MemoryScheduleState
(everything with no history that is due, fires).

Jobs with `tz` fire on that zone's wall clock. When `state` supports
`claim` (Sqlite/Postgres), the firing is claimed before running —
several runners fire a schedule exactly once. A job's `alert` hook is
called with ``{"name", "error"}`` on failure or
``{"name", "late_seconds"}`` when it fires more than twice its own
interval late; a raising alert is logged, never breaks the loop.

---

## circuitflow.serve

Webhook serving — a flow as an HTTP endpoint (`circuitflow[serve]`).

The writer's webhook-start emission (§22.4) has FastAPI as its default
dialect; this is the runtime it targets. Plain endpoints over plain
functions:

    from circuitflow.serve import build_app, serve

    app = build_app({"/triage": triage_flow})
    serve({"/triage": triage_flow}, port=8000)          # uvicorn, blocking

A POST's JSON body becomes the flow's input (non-object JSON wraps as
``{"value": …}``; no/invalid JSON means ``{}``). The return value maps
like the canvas response node: a dict carrying ``body``/``statusCode``
is honoured as-is, any other dict/list is the JSON response body, and
anything else wraps as ``{"result": …}``. A flow exception is a 500
``{"error": "Type: message"}`` — the endpoint stays up.

Optional shared-token verification: `token=` (or the
CIRCUITFLOW_WEBHOOK_TOKEN environment variable) requires the
``X-CircuitFlow-Token`` header; mismatch is a 401 before the flow runs.
Streaming: `stream=True` on any HTTP dialect turns the endpoint into
server-sent events — each runner event as one `data:` frame as it
happens, closing with the outcome frame. Routes given as
``(module, entry_name)`` tuples stream real node events; plain
callables stream their closing result frame. Lambda does not stream
(API Gateway responses are not SSE) and says so at build time.

An `auth=` callable (your JWT/OIDC verifier, API-key lookup, …) receives
``{"method", "path", "headers", "body", "raw"}`` headers-lowercased and
must return truthy; falsy or raising fails closed with 401. Both may be
set. `raw` is the request body exactly as received (bytes) — signature
verifiers need it, because re-serialised JSON will not HMAC-match. The
built-in `slack_auth` / `github_auth` / `stripe_auth` factories verify
those services' signatures; `slack_route` also answers Slack's URL
verification challenge.

`on_event=` is the analytics seam: the hook sees the request lifecycle —
``{"kind": "request", "path": …}`` on arrival and exactly one terminal
event, ``{"kind": "result", "path": …, "status": …}`` or
``{"kind": "error", "path": …, "error": "Type: msg"}`` for flow
exceptions. Hook errors are logged and dropped — analytics never breaks
the endpoint. (Streaming routes stream their node frames to the client
already; `on_event` covers the lifecycle, not every frame.)

`rate_limit=` is the cheap security seam: at most N requests per 60-second
window, counted per route path, per process; over the cap is a 429 before
anything else runs. Fixed window, stdlib-only, no per-client keys — for
burst shaping or per-client limits use your gateway, or the async shape
(`queue_route` + a queue `rate_limit` checked at claim time).

Every dialect shares one contract — POST JSON in, flow result out,
response-node shape honoured, optional shared-token gate (§22.11's
decided set, FastAPI first; the deploy *bundles* stay deferred P3 per
§22.11b — these are cloud-neutral source, not bundles):

- FastAPI: `build_app` / `webhook_app` / `serve` (uvicorn) — `[serve]`
- Flask: `flask_app` — a WSGI app object for gunicorn, or `serve_flask`
  for local dev — `[flask]`
- Django: `django_view(fn)` + `django_urls(routes)` — views and a
  urlconf for the user's own project (their settings, their urls.py
  includes these) — `[django]`
- Starlette: `starlette_app(routes)` — the lightweight ASGI app
  FastAPI itself is built on, without the validation layer — `[starlette]`
- Lambda: `lambda_handler(routes)` — an API Gateway proxy-format
  handler ready for `aws-lambda-py`; routes by the event path — no extra
- stdlib: `serve_stdlib(routes, ...)` — a zero-dependency
  `http.server` for local testing — no extra

Extras are lazy; importing this module pulls nothing, and building a
dialect without its extra fails naming the exact `pip install`.

### build_app

```python
def build_app(routes: Routes, *, path: str = '/webhook', title: str = 'CircuitFlow', token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None, stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, rate_limit: Optional[int] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `routes` | Routes |  | positional or keyword |
| `path` | str | '/webhook' | keyword only |
| `title` | str | 'CircuitFlow' | keyword only |
| `token` | Optional[str] | None | keyword only |
| `auth` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `stream` | bool | False | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `rate_limit` | Optional[int] | None | keyword only |

A FastAPI app exposing each route path as a POST webhook endpoint.

`routes` is either one flow function (mounted at `path`) or a
``{"/path": flow_fn}`` mapping. Returns the FastAPI app (unrun).
`on_event` sees the request lifecycle; `rate_limit` caps requests
per route per 60-second window (429 when over).

### django_urls

```python
def django_urls(routes: Routes, *, path: str = '/webhook', token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None, stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, rate_limit: Optional[int] = None) -> list
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `routes` | Routes |  | positional or keyword |
| `path` | str | '/webhook' | keyword only |
| `token` | Optional[str] | None | keyword only |
| `auth` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `stream` | bool | False | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `rate_limit` | Optional[int] | None | keyword only |

URLconf entries for the routes — include in the project urls.py.

    # urls.py
    from circuitflow.serve import django_urls
    urlpatterns = [path("api/", include(django_urls({"/triage": triage})))]

Path converters are not interpreted: route keys are literal paths
(leading slash optional), matching the other dialects. One shared
rate limiter counts across the whole urlconf, per path.

### django_view

```python
def django_view(flow_fn: Callable[..., Any], *, token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None, stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, rate_limit: Optional[int] = None, _shared_limiter: Optional[_RateLimiter] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `flow_fn` | Callable[..., Any] |  | positional or keyword |
| `token` | Optional[str] | None | keyword only |
| `auth` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `stream` | bool | False | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `rate_limit` | Optional[int] | None | keyword only |
| `_shared_limiter` | Optional[_RateLimiter] | None | keyword only |

One flow function as a Django view (POST JSON in, JSON out).

Wire it into the project's urlconf directly or via `django_urls`;
the view is csrf-exempt (webhooks carry no session cookie) and
answers the shared contract: token header gate, response-node
shape honoured, flow exceptions as 500 ``{"error": ...}``.
`on_event` and `rate_limit` work as in the HTTP dialects; the
cap counts per request path.

### flask_app

```python
def flask_app(routes: Routes, *, path: str = '/webhook', token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None, stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, rate_limit: Optional[int] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `routes` | Routes |  | positional or keyword |
| `path` | str | '/webhook' | keyword only |
| `token` | Optional[str] | None | keyword only |
| `auth` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `stream` | bool | False | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `rate_limit` | Optional[int] | None | keyword only |

A Flask (WSGI) app exposing each route as a POST webhook endpoint.

The dialect gunicorn/other WSGI servers run directly, e.g.
``gunicorn 'app:flask_app(routes)'``. Same payload/result/token
contract as the FastAPI dialect, including `on_event` and
`rate_limit`.

### github_auth

```python
def github_auth(secret: str) -> Callable[[Dict[str, Any]], bool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `secret` | str |  | positional or keyword |

An `auth=` hook verifying GitHub's ``X-Hub-Signature-256``
(``sha256=<hmac-sha256>`` over the raw body).

### lambda_handler

```python
def lambda_handler(routes: Routes, *, path: str = '/webhook', token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None, stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, rate_limit: Optional[int] = None) -> Callable[..., Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `routes` | Routes |  | positional or keyword |
| `path` | str | '/webhook' | keyword only |
| `token` | Optional[str] | None | keyword only |
| `auth` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `stream` | bool | False | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `rate_limit` | Optional[int] | None | keyword only |

An AWS Lambda handler (API Gateway proxy format) for the flows.

Stdlib only — no Mangum needed for the proxy contract:

    handler = lambda_handler({"/triage": triage_flow})
    # in your Lambda entry module:  handler = lambda_handler(routes)

The event path selects the route (a trailing-path match also
accepts stage prefixes); the JSON body is the flow input and the
result maps through the same response contract as HTTP dialects.
`on_event` and `rate_limit` work as in the HTTP dialects; the rate
cap counts per matched route, and the limiter lives in the handler
instance (one warm container = one window set — for a hard global
cap use the queue intake or your gateway).

### queue_route

```python
def queue_route(queue: Any, *, key: Optional[str] = None, priority: Optional[float] = None, delay: Optional[float] = None) -> Callable[[Dict[str, Any]], Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | Any |  | positional or keyword |
| `key` | Optional[str] | None | keyword only |
| `priority` | Optional[float] | None | keyword only |
| `delay` | Optional[float] | None | keyword only |

A serve route that enqueues a POSTed JSON body onto a named Queue.

Mount it like any flow route:

    from circuitflow.serve import build_app, queue_route
    app = build_app({"/invoices": queue_route(inbox)})

The request returns immediately with `202` and the item id
(`{"id": ..., "queue": ..., "status": "queued"}`); a worker
process drains the queue. Optional `key=` gives every request the
same idempotency key; leave it unset for one item per request.

### serve

```python
def serve(routes: Routes, *, path: str = '/webhook', host: str = '127.0.0.1', port: int = 8000, **kwargs: Any) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `routes` | Routes |  | positional or keyword |
| `path` | str | '/webhook' | keyword only |
| `host` | str | '127.0.0.1' | keyword only |
| `port` | int | 8000 | keyword only |
| `kwargs` | Any |  | var keyword |

Build the app and run it under uvicorn (blocking).

### serve_flask

```python
def serve_flask(routes: Routes, *, path: str = '/webhook', host: str = '127.0.0.1', port: int = 8000, **kwargs: Any) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `routes` | Routes |  | positional or keyword |
| `path` | str | '/webhook' | keyword only |
| `host` | str | '127.0.0.1' | keyword only |
| `port` | int | 8000 | keyword only |
| `kwargs` | Any |  | var keyword |

Run the Flask dialect locally (development; production: gunicorn).

### serve_stdlib

```python
def serve_stdlib(routes: Routes, *, path: str = '/webhook', host: str = '127.0.0.1', port: int = 8000, token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None, stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, rate_limit: Optional[int] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `routes` | Routes |  | positional or keyword |
| `path` | str | '/webhook' | keyword only |
| `host` | str | '127.0.0.1' | keyword only |
| `port` | int | 8000 | keyword only |
| `token` | Optional[str] | None | keyword only |
| `auth` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `stream` | bool | False | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `rate_limit` | Optional[int] | None | keyword only |

Serve the routes on stdlib http.server, blocking. Local testing.

### slack_auth

```python
def slack_auth(signing_secret: str, *, tolerance: float = 300.0) -> Callable[[Dict[str, Any]], bool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `signing_secret` | str |  | positional or keyword |
| `tolerance` | float | 300.0 | keyword only |

An `auth=` hook verifying Slack's request signature.

Slack signs every Events API call with ``X-Slack-Signature``
(``v0=<hmac-sha256>`` over ``v0:<timestamp>:<raw body>``) and
``X-Slack-Request-Timestamp``. The hook recomputes the HMAC over the
raw body and rejects anything whose signature does not match or whose
timestamp falls outside `tolerance` seconds (replay defence):

    serve({"/slack": slack_route(inbox)},
          auth=slack_auth(os.environ["SLACK_SIGNING_SECRET"]))

### slack_route

```python
def slack_route(queue: Any, *, **kwargs: Any) -> Callable[[Dict[str, Any]], Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `queue` | Any |  | positional or keyword |
| `kwargs` | Any |  | var keyword |

A queue route that also answers Slack's URL-verification challenge.

Slack's Events API first POSTs ``{"type": "url_verification",
"challenge": "…"}`` and expects the challenge echoed back as the
response body; every other event is handled like `queue_route`
(202 + id, worker drains). Pair it with the signature hook:

    serve({"/slack": slack_route(inbox)},
          auth=slack_auth(os.environ["SLACK_SIGNING_SECRET"]))

### starlette_app

```python
def starlette_app(routes: Routes, *, path: str = '/webhook', token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None, stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, rate_limit: Optional[int] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `routes` | Routes |  | positional or keyword |
| `path` | str | '/webhook' | keyword only |
| `token` | Optional[str] | None | keyword only |
| `auth` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `stream` | bool | False | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `rate_limit` | Optional[int] | None | keyword only |

A Starlette (ASGI) app — FastAPI's engine without its layer.

Same contract as `build_app`, including `on_event` and `rate_limit`;
run under uvicorn/gunicorn ASGI workers like any Starlette
application.

### stdlib_handler

```python
def stdlib_handler(routes: Routes, *, path: str = '/webhook', token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None, stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, rate_limit: Optional[int] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `routes` | Routes |  | positional or keyword |
| `path` | str | '/webhook' | keyword only |
| `token` | Optional[str] | None | keyword only |
| `auth` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `stream` | bool | False | keyword only |
| `on_event` | Optional[Callable[[Dict[str, Any]], Any]] | None | keyword only |
| `rate_limit` | Optional[int] | None | keyword only |

A zero-dependency `http.server` handler class for the routes.

For local testing and tiny hosts — no extra installed. Pair with
`serve_stdlib`, or mount the class in your own HTTPServer.

### stripe_auth

```python
def stripe_auth(secret: str, *, tolerance: float = 300.0) -> Callable[[Dict[str, Any]], bool]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `secret` | str |  | positional or keyword |
| `tolerance` | float | 300.0 | keyword only |

An `auth=` hook verifying Stripe's ``Stripe-Signature`` header
(``t=<ts>,v1=<sig>,…``): HMAC-SHA256 over ``<ts>.<raw body>``, any of
the listed ``v1`` signatures matching, timestamp within `tolerance`
seconds.

### webhook_app

```python
def webhook_app(flow_fn: Callable[..., Any], path: str = '/webhook', *, **kwargs: Any) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `flow_fn` | Callable[..., Any] |  | positional or keyword |
| `path` | str | '/webhook' | positional or keyword |
| `kwargs` | Any |  | var keyword |

One flow function as one webhook endpoint (the single-route form).

---

## circuitflow.services

`api(...)` — the service catalog resolver: a service id becomes a Plugin.

The catalog is an open, GitHub-hosted set of compact OpenAPI manifests (one per
service, e.g. `google-sheets`, `slack`, `twilio`). `api("google-sheets")`
resolves that id to a manifest and returns the same `Plugin` `load_plugin`
builds — operations callable by attribute, `Plugin.tools` for an agent.

Resolution is OFFLINE-FIRST and once per process (never per call):

    CIRCUITFLOW_SERVICES_DIR  → a local catalog checkout (dev / tests / air-gap)
    on-disk cache             → ~/.circuitflow/services/<name>@<hash>.json
    bundled defaults           → the package's own top-N services
    CDN                        → the catalog repo (hash-pinned, immutable)

Manifests are CONTENT-ADDRESSED: the cache key is the manifest hash, so a
pinned `name@version` never silently changes — a bump is a new hash. `api()` is
called once at module load and returns a Plugin; operation calls are attribute
access on it (O(1), no network, no lookup).

Failures RAISE typed errors (ApiError subclasses) rather than returning
canvas-style dicts — a plugin call is a function call, and its failures should
look like one. The agent tool seam already converts any raise into error text
for the model, so these need no special handling there.

Stdlib only (urllib + json + hashlib): no extra, works air-gapped.

### ApiAuthError

**class** — base: ApiError

```python
class ApiAuthError(message: str, *, service: str = '', operation: str = '')
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `message` | str |  | positional or keyword |
| `service` | str | '' | keyword only |
| `operation` | str | '' | keyword only |

The credential is missing, expired or rejected. The message names the env var.

### ApiError

**class** — base: CircuitFlowError

```python
class ApiError(message: str, *, service: str = '', operation: str = '')
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `message` | str |  | positional or keyword |
| `service` | str | '' | keyword only |
| `operation` | str | '' | keyword only |

Base of integration failures. Carries the service + operation that failed.

### ApiNetwork

**class** — base: ApiError

```python
class ApiNetwork(message: str, *, service: str = '', operation: str = '')
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `message` | str |  | positional or keyword |
| `service` | str | '' | keyword only |
| `operation` | str | '' | keyword only |

The endpoint was unreachable / DNS / connection refused after retries.

### ApiNotFound

**class** — base: ApiError

```python
class ApiNotFound(message: str, *, service: str = '', operation: str = '')
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `message` | str |  | positional or keyword |
| `service` | str | '' | keyword only |
| `operation` | str | '' | keyword only |

The operation no longer exists (removed in a new spec version), or the
resource was not found. Pin an older version or update the call.

### ApiRateLimit

**class** — base: ApiError

```python
class ApiRateLimit(message: str, *, retry_after: Optional[float] = None, service: str = '', operation: str = '')
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `message` | str |  | positional or keyword |
| `retry_after` | Optional[float] | None | keyword only |
| `service` | str | '' | keyword only |
| `operation` | str | '' | keyword only |

The service asked us to slow down; `retry_after` seconds may be set.

### ApiRemovedOperation

**class** — base: ApiError

```python
class ApiRemovedOperation(message: str, *, service: str = '', operation: str = '')
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `message` | str |  | positional or keyword |
| `service` | str | '' | keyword only |
| `operation` | str | '' | keyword only |

The operation was removed in the resolved spec version. Pin `name@version`.

### api

```python
def api(name: str, *, token_env: Optional[str] = None, headers: Optional[Mapping[str, str]] = None, allow_private: bool = False) -> Plugin
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `token_env` | Optional[str] | None | keyword only |
| `headers` | Optional[Mapping[str, str]] | None | keyword only |
| `allow_private` | bool | False | keyword only |

Resolve a service id to a Plugin (operations callable by attribute).

`token_env` names the env var whose value rides as the Bearer token (the
catalog never carries credentials — the environment does). `allow_private`
permits a user-defined service on an intranet host (private IPs blocked by
default for catalog entries; explicit opt-in for your own APIs).

### list_services

```python
def list_services() -> List[str]
```

Every service id resolvable right now: local dir ∪ cache ∪ bundled.

Offline-aware — never reaches the network. Powers `circuitflow services`
and the catalog search.

### preflight

```python
def preflight(names: List[str], *, token_env: Optional[str] = None, allow_private: bool = False) -> Dict[str, Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `names` | List[str] |  | positional or keyword |
| `token_env` | Optional[str] | None | keyword only |
| `allow_private` | bool | False | keyword only |

Probe every service a flow uses before the run — the 2am-failure fix.

Returns {name: probe-result}. Run it at the top of a flow so a dead
credential or removed operation is reported before work begins, not after.

### probe

```python
def probe(name: str, *, token_env: Optional[str] = None, allow_private: bool = False) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `token_env` | Optional[str] | None | keyword only |
| `allow_private` | bool | False | keyword only |

Is the service reachable with these credentials? A cheap, typed check.

Returns {"ok": bool, "service": str, "error": str|None}. A probe REPORTS
failures — it never raises: an unresolvable service, a dead endpoint and a
bad credential all come back as ok=False with the reason, so a preflight
over many services completes and reports the whole picture at once.

### resolve_manifest

```python
def resolve_manifest(name: str, *, pin: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `pin` | Optional[str] | None | keyword only |

Resolve a service id to its compact OpenAPI manifest, offline-first.

Ladder: local dir → on-disk cache → bundled → CDN (skipped when offline).
The result is memoized per (name, pin) for the process.

### Constants (circuitflow.services)

| Name | Value |
|---|---|
| `SERVICES_CDN_ENV` | `'CIRCUITFLOW_SERVICES_CDN'` |
| `SERVICES_DIR_ENV` | `'CIRCUITFLOW_SERVICES_DIR'` |
| `SERVICES_OFFLINE_ENV` | `'CIRCUITFLOW_SERVICES_OFFLINE'` |

---

## circuitflow.telemetry

Telemetry — OpenTelemetry tracing, metrics and trace propagation.

CircuitFlow stays stdlib-only: the OpenTelemetry API is imported lazily, only
when telemetry is actually configured or `otel_sink()` is called without your
own tracer. Every hook is a no-op until `configure_telemetry(...)` runs, so
ordinary library use pays nothing.

Two ways to use it:

1. **Zero-code-ish configuration** — call `configure_telemetry()` once early
   (or run `circuitflow run --otel` / `CIRCUITFLOW_OTEL=1`). The runner emits
   a root run span and child node spans, model calls become `gen_ai.*` chat
   spans with token usage and latency, guardrails record block spans/counters,
   and metrics are recorded alongside.

       from circuitflow.telemetry import configure_telemetry
       configure_telemetry(service_name="my-app")   # pip install circuitflow[otel]
       # or: configure_telemetry(otlp_endpoint="http://localhost:4318")

2. **Explicit sink** — `otel_sink(tracer=...)` turns runner events into one
   span per node, and `inject_events(events, sink)` replays a recorded run's
   events through a sink after the fact.

Redaction is on by default: spans carry ids, statuses, timings, token counts
and model names, never prompts, outputs or credentials. Pass
`capture_content=True` (or `include_output=True` for `otel_sink`) only for data
you are happy to send to your trace backend.

Enterprise systems (Datadog, Honeycomb, Grafana/Tempo, New Relic, Dynatrace,
Splunk, Elastic, AWS X-Ray/ADOT, Azure Monitor, GCP Cloud Trace, Langfuse,
Arize Phoenix, ...) all speak OTLP/OpenTelemetry; point an OTLP exporter at
them and the spans/metrics here flow in without per-vendor code.

### TracedModel

**class**

```python
class TracedModel(inner: Any, *, provider: Optional[str] = None, model_id: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `inner` | Any |  | positional or keyword |
| `provider` | Optional[str] | None | keyword only |
| `model_id` | Optional[str] | None | keyword only |

Wrap a model object: every `complete`/`stream_complete` becomes a GenAI span.

Delegates all attributes/other methods to the wrapped model. Safe to wrap
even when telemetry is off — calls pass straight through with no span.

#### complete (method)

```python
def complete(messages: Any, tools: Any = None, *, **kwargs: Any) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `messages` | Any |  | positional or keyword |
| `tools` | Any | None | positional or keyword |
| `kwargs` | Any |  | var keyword |

#### stream_complete (method)

```python
def stream_complete(messages: Any, tools: Any = None, *, **kwargs: Any) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `messages` | Any |  | positional or keyword |
| `tools` | Any | None | positional or keyword |
| `kwargs` | Any |  | var keyword |

### auto_configure_from_env

```python
def auto_configure_from_env() -> bool
```

Configure telemetry from `CIRCUITFLOW_OTEL` when set.

Values: unset/`0`/`false` do nothing; `1`/`true` uses the globally
configured OTel SDK; any other value is treated as an OTLP endpoint URL
(`http://...` or `grpc://...` selects the OTLP protocol).

### configure_telemetry

```python
def configure_telemetry(service_name: str = 'circuitflow', *, tracer: Any = None, meter: Any = None, tracer_provider: Any = None, meter_provider: Any = None, otlp_endpoint: Optional[str] = None, otlp_protocol: str = 'http', console: bool = False, resource_attributes: Optional[Mapping[str, Any]] = None, sample_ratio: Optional[float] = None, capture_content: bool = False, service_version: Optional[str] = None) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `service_name` | str | 'circuitflow' | positional or keyword |
| `tracer` | Any | None | keyword only |
| `meter` | Any | None | keyword only |
| `tracer_provider` | Any | None | keyword only |
| `meter_provider` | Any | None | keyword only |
| `otlp_endpoint` | Optional[str] | None | keyword only |
| `otlp_protocol` | str | 'http' | keyword only |
| `console` | bool | False | keyword only |
| `resource_attributes` | Optional[Mapping[str, Any]] | None | keyword only |
| `sample_ratio` | Optional[float] | None | keyword only |
| `capture_content` | bool | False | keyword only |
| `service_version` | Optional[str] | None | keyword only |

Turn on OpenTelemetry tracing/metrics for the process.

Pass an existing `tracer=` / `meter=` (or `tracer_provider=` /
`meter_provider=`) to plug CircuitFlow into your configured pipeline, or
let this helper build an SDK provider — optionally with an OTLP exporter
(`otlp_endpoint=`, `otlp_protocol="http"|"grpc"`) and/or `console=True`
(prints each finished span to stdout for a zero-backend local look),
resource attributes and `sample_ratio=`. Without any of those it uses the
globally configured OpenTelemetry tracer/meter (`pip install
circuitflow[otel]`).

Returns a small info dict (`service_name`, `tracer`, `meter`,
`capture_content`). Call `reset_telemetry()` in tests or to turn it off.

### counter

```python
def counter(name: str, value: float = 1, attributes: Optional[Mapping[str, Any]] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `value` | float | 1 | positional or keyword |
| `attributes` | Optional[Mapping[str, Any]] | None | positional or keyword |

Record an OpenTelemetry counter (no-op when no meter is configured).

### current_trace_id

```python
def current_trace_id() -> Optional[str]
```

Hex trace id of the active span, or None when unavailable.

### extract_trace_headers

```python
def extract_trace_headers(carrier: Mapping[str, str]) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `carrier` | Mapping[str, str] |  | positional or keyword |

Extract W3C trace context from incoming headers into an OTel context.

### histogram

```python
def histogram(name: str, value: float, attributes: Optional[Mapping[str, Any]] = None, unit: Optional[str] = None) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `value` | float |  | positional or keyword |
| `attributes` | Optional[Mapping[str, Any]] | None | positional or keyword |
| `unit` | Optional[str] | None | positional or keyword |

Record an OpenTelemetry histogram (no-op when no meter is configured).

### inject_events

```python
def inject_events(events: Iterable[Dict[str, Any]], sink: Callable[[Dict[str, Any]], None]) -> int
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `events` | Iterable[Dict[str, Any]] |  | positional or keyword |
| `sink` | Callable[[Dict[str, Any]], None] |  | positional or keyword |

Replay recorded events through a sink; returns how many were sent.

### inject_trace_headers

```python
def inject_trace_headers(carrier: Optional[Dict[str, str]] = None) -> Dict[str, str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `carrier` | Optional[Dict[str, str]] | None | positional or keyword |

Inject W3C trace context (`traceparent`) into a header dict for propagation.

### instrument_model

```python
def instrument_model(model: Any, *, provider: Optional[str] = None, model_id: Optional[str] = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `model` | Any |  | positional or keyword |
| `provider` | Optional[str] | None | keyword only |
| `model_id` | Optional[str] | None | keyword only |

Wrap any model object so its calls emit GenAI spans/metrics.

### is_configured

```python
def is_configured() -> bool
```

### observe_event

```python
def observe_event(event: Dict[str, Any]) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `event` | Dict[str, Any] |  | positional or keyword |

Feed a runner event to the configured telemetry sink (called by runner).

### otel_log_handler

```python
def otel_log_handler(logger_provider: Any = None, *, endpoint: Optional[str] = None, service_name: str = 'circuitflow', level: Any = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `logger_provider` | Any | None | positional or keyword |
| `endpoint` | Optional[str] | None | keyword only |
| `service_name` | str | 'circuitflow' | keyword only |
| `level` | Any | None | keyword only |

A stdlib `logging.Handler` that ships `circuitflow` logs through OpenTelemetry.

Pass your own `logger_provider=`, or let this helper build one (with an
OTLP/HTTP log exporter when the exporter package is installed). Install it
with `configure_logging(handlers=[otel_log_handler(...)])` or on any
stdlib logger. Requires the `[otel]` extra; raises a named CircuitFlowError
when OpenTelemetry logging support is unavailable.

### otel_sink

```python
def otel_sink(tracer: Any = None, *, service_name: str = 'circuitflow', include_output: bool = False) -> Callable[[Dict[str, Any]], None]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `tracer` | Any | None | positional or keyword |
| `service_name` | str | 'circuitflow' | keyword only |
| `include_output` | bool | False | keyword only |

An `on_event` sink emitting one span per node execution.

`tracer` is anything with OTel's `start_as_current_span(name)` —
normally the library's own (`pip install circuitflow[otel]`), but a
test double or another vendor's tracer with the same protocol works.

### reset_telemetry

```python
def reset_telemetry() -> None
```

Disable telemetry and drop the active tracer/meter (tests, teardown).

### span

```python
def span(name: str, attributes: Optional[Mapping[str, Any]] = None)
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `name` | str |  | positional or keyword |
| `attributes` | Optional[Mapping[str, Any]] | None | positional or keyword |

Context manager for a span; a no-op when telemetry is not configured.

### use_trace_context

```python
def use_trace_context(carrier: Mapping[str, str])
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `carrier` | Mapping[str, str] |  | positional or keyword |

Make an incoming request's trace context current (for serve/worker edges).

---

## circuitflow.worktrees

Git worktrees: isolated checkouts for parallel work, with onboarding.

A worktree is where an agent edits, not the agent itself. This module owns the
mechanical lifecycle a factory lane or any custom pipeline needs:

- create (or reuse) a linked git worktree on its own branch
- onboard the main checkout's untracked + ignored state so the tree works
  immediately (``node_modules``, ``.env``, caches, build outputs) without a
  fresh install every iteration
- release a clean tree safely (dirty trees are preserved for a human)
- list the repo's worktrees

Onboarding modes::

    Worktree(".", "fix-123")                         # symlink (default)
    Worktree(".", "fix-123", onboard="cow")         # CoW clone / copy fallback
    Worktree(".", "fix-123", onboard="copy")        # real copy
    Worktree(".", "fix-123", onboard="none")        # bare git worktree

Symlinks are instant and shared with the main checkout (no copy, no
``npm install`` each iteration). Use ``onboard="cow"`` where a symlinked
``node_modules`` is rejected by a bundler such as Turbopack, or ``"none"`` for
a bare checkout. The main checkout is never mutated when cloning; with symlinks
writes through shared entries intentionally reach the main tree.

### Worktree

**class**

```python
class Worktree(project: Any = '.', name: Optional[str] = None, *, key: Optional[str] = None, branch: Optional[str] = None, path: Optional[Any] = None, base_dir: str = '.circuitflow/worktrees', onboard: str = 'symlink', title_slug: str = '', exclude: Iterable[str] = ('.worktrees/', '.circuitflow/')) -> None
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `project` | Any | '.' | positional or keyword |
| `name` | Optional[str] | None | positional or keyword |
| `key` | Optional[str] | None | keyword only |
| `branch` | Optional[str] | None | keyword only |
| `path` | Optional[Any] | None | keyword only |
| `base_dir` | str | '.circuitflow/worktrees' | keyword only |
| `onboard` | str | 'symlink' | keyword only |
| `title_slug` | str | '' | keyword only |
| `exclude` | Iterable[str] | ('.worktrees/', '.circuitflow/') | keyword only |

One linked worktree: create / onboard / release.

The path defaults to ``<project>/.circuitflow/worktrees/<key>`` and the
branch to ``worktree/<key>``. Pass ``branch=`` / ``path=`` for another
naming policy (the factory uses ``factory/<key>``).

``with Worktree(...) as tree:`` creates on entry and releases on exit
(dirty trees stay put). Without the context manager call ``create()`` and
``release()`` explicitly.

#### create (method)

```python
def create() -> 'Worktree'
```

Create the linked worktree (or reuse an existing checkout).

#### release (method)

```python
def release() -> bool
```

Remove this worktree if clean; dirty trees are preserved.

Entries materialized by onboarding are treated as baseline, not agent
work; tracked edits or newly created files still keep the tree.

### enumerate_untracked

```python
def enumerate_untracked(project: Any, exclude: Iterable[str] = ('.worktrees/', '.circuitflow/')) -> List[str]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `project` | Any |  | positional or keyword |
| `exclude` | Iterable[str] | ('.worktrees/', '.circuitflow/') | positional or keyword |

Collapsed untracked + ignored entries in the main checkout.

Two ``git ls-files`` passes (``--others --directory`` and the same with
``--ignored``) so dependencies and caches are one entry each, not a
hundred thousand files. Nested worktree/project-state dirs are skipped.

### list_worktrees

```python
def list_worktrees(project: Any) -> List[Dict[str, Any]]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `project` | Any |  | positional or keyword |

Parse ``git worktree list --porcelain`` into path/branch/is_main entries.

### onboard_worktree

```python
def onboard_worktree(project: Any, worktree: Any, *, mode: str = 'symlink', exclude: Iterable[str] = ('.worktrees/', '.circuitflow/')) -> Dict[str, Any]
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `project` | Any |  | positional or keyword |
| `worktree` | Any |  | positional or keyword |
| `mode` | str | 'symlink' | keyword only |
| `exclude` | Iterable[str] | ('.worktrees/', '.circuitflow/') | keyword only |

Materialize the main checkout's untracked state into a fresh worktree.

``mode`` is one of ``"symlink"`` (share entries), ``"cow"`` (copy-on-write
clone with copy fallback), ``"copy"``, or ``"none"``. Best-effort per
entry; a failed entry lands in ``failed`` and never fails the worktree.

### release_worktree

```python
def release_worktree(project: Any, path: Any, *, ignore: Iterable[str] = ()) -> bool
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `project` | Any |  | positional or keyword |
| `path` | Any |  | positional or keyword |
| `ignore` | Iterable[str] | () | keyword only |

Remove a clean worktree; leave a dirty tree (uncommitted work) alone.

``ignore`` names entries materialized by onboarding (relative to the
worktree): their untracked symlinks/files are baseline state, not work a
human needs to keep, so a tree carrying only those still counts as clean.
Returns True when the tree was removed (or already absent).

### safe_key

```python
def safe_key(raw: Any) -> str
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `raw` | Any |  | positional or keyword |

A filesystem-safe worktree key (also safe for branch names).

### worktree_path

```python
def worktree_path(project: Any, name: str, *, base_dir: str = '.circuitflow/worktrees') -> Path
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `project` | Any |  | positional or keyword |
| `name` | str |  | positional or keyword |
| `base_dir` | str | '.circuitflow/worktrees' | keyword only |

Default checkout path for a named worktree.

### Constants (circuitflow.worktrees)

| Name | Value |
|---|---|
| `DEFAULT_BASE_DIR` | `'.circuitflow/worktrees'` |
| `DEFAULT_EXCLUDE` | `('.worktrees/', '.circuitflow/')` |
| `ONBOARD_MODES` | `('symlink', 'cow', 'copy', 'none')` |

---

## circuitflow.core.runner

Run the flow's REAL code; observe it. 'Python is the engine, the core is
the observer' — never a re-written copy of the user's logic.

- Import the module, call the @flow function in the sandbox.
- A trace hook (sys.monitoring on 3.12+, fallback sys.settrace) maps line
  spans → node ids and emits status events:
    {nodeId, status: running|done|error, output, startedAt}
- stop() raises FlowCancelled at the next line boundary; breakpoints and
  step-through ride the same hook.
- Attached stores/db (agent kwargs) inject context automatically (agentctx);
  prompt_ref= values are resolved by the HOST and snapshotted on export.
- The canvas's own executor stays untouched: it runs pure canvas workflows.
  This runner serves flows WITH a Python source.

Implemented with sys.settrace (the portable path, matching the editor
runner's fallback): sys.monitoring coexists with coverage tooling but is
3.12+ only, and the event contract is identical either way. Tracing is
current-thread only. Node identity is the function name for functions
defined in the flow module's own file — the editor maps those names to
canvas nodes by its '# node:' markers.

### FlowCancelled

**class** — base: Exception

```python
class FlowCancelled
```

Raised from the trace hook when stop() is requested.

### run

```python
def run(flow_module: Any, entry: str, args: tuple = (), on_event: Optional[Callable[[dict], None]] = None, should_stop: Optional[Callable[[], bool]] = None, run_store: Any = None, run_id: Optional[str] = None, *, park_at_ui: bool = False, park_answers: Any = None) -> Any
```

| Parameter | Type | Default | Kind |
|---|---|---|---|
| `flow_module` | Any |  | positional or keyword |
| `entry` | str |  | positional or keyword |
| `args` | tuple | () | positional or keyword |
| `on_event` | Optional[Callable[[dict], None]] | None | positional or keyword |
| `should_stop` | Optional[Callable[[], bool]] | None | positional or keyword |
| `run_store` | Any | None | positional or keyword |
| `run_id` | Optional[str] | None | positional or keyword |
| `park_at_ui` | bool | False | keyword only |
| `park_answers` | Any | None | keyword only |

Run one @flow function with tracing; return its result.

`on_event(event_dict)` receives one dict per node boundary:
``{"nodeId", "status", "output", "startedAt"}`` where output is the
return value on done, ``"Type: message"`` on error, else None.
`should_stop()` polled at line boundaries (only when given, so the
common path pays no line-tracing cost) raises FlowCancelled.
Exceptions from the flow propagate after their error event.

`park_at_ui=True` makes `ui.*` calls park the run (raise `Parked`,
record status ``parked`` with the question) instead of prompting or
auto-deciding; `park_answers=[...]` replays answers in call order
for a resumed run (see `circuitflow.parks`). Parking implies a
replay context even when no store is attached.

`run_store` (a `circuitflow.runstore.RunStore`) additionally records
the run durably: pass its `start_run` id as `run_id`, or leave it
None and one is opened here. Recording never changes the flow's
behaviour — a store failure is logged and swallowed, not raised into
user code (DESIGN §75: enterprise machinery lives behind the seam).

### Constants (circuitflow.core.runner)

| Name | Value |
|---|---|
| `EVENT_STATUSES` | `('running', 'done', 'error', 'skipped')` |

---

Generated by `scripts/build_api_reference.py`; re-run it when public
signatures or docstrings change.
