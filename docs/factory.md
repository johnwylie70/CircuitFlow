# Factory

A **factory** turns a ticket board into a continuous software pipeline. It claims ready work, allocates tickets to parallel lanes with isolated git worktrees, walks each ticket through stations (`plan → build → validate → review`), loops failed checks back with findings, and pauses at a human approval gate before integrating or deploying.

Use `factory(...)` for a standard role-based pipeline, or `@factory` when you want custom Python control flow inside each lane. Both run the same runtime—locally on your machine with a browser-served board, or headless in CI and production.

![The release factory designed in Circuitry Studio](assets/release-factory.png)

---

## Quickstart

```python
from circuitflow import factory

release_factory = factory(
    board="local",
    project="/path/to/your-project",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=3,
    worktrees=True,
    pipeline=["plan", "build", "validate", "review"],
    loopbacks={"validate": "build", "review": "build"},
    gate="human",
    then=["integrate", "deploy", "release-pr"],
)

if __name__ == "__main__":
    release_factory.serve()      # or .once() to run one batch in CI
```

If you design visually in **Circuitry Studio**, the factory canvas generates and syncs two-way with this exact Python file.

---

## How the factory loop works

When you call `serve()`, the plant runs continuously until stopped:

1. **Intake:** Polls the board for claimable **Queued** tickets matching `queue` (keeping new arrivals moving even while earlier batches wait at the gate).
2. **Allocation:** Hands ready tickets to the **manager**, which assigns lanes and creates per-lane git worktrees.
3. **Pipeline:** Runs each ticket through `pipeline` in order. Each station runs as an isolated `@harness` session in the lane's worktree.
4. **Loop-backs:** If a station exits with `send_back`, the ticket returns to the station configured in `loopbacks` with findings attached (bounded by `loopback_retries`; exhausted tickets move to **Triage**).
5. **Human gate:** With `gate="human"`, completed tickets park in **Review** (persisted across restarts) until a person approves or rejects them.
6. **Post-gate (`then`):** Approved batches run `then` steps in order (such as `integrate`, `deploy`, `release-pr`) and record the outcome on the board.

### Testing and quality checklists

Review and Visual QA default to a **headless browser** (Chrome/Chromium via
chrome-devtools, Playwright or Puppeteer from the shell) for web surfaces when
the plant runs headless. A project's `local_test_strategy` /
`cloud_test_strategy`, a station Context note, or the ticket's `TEST STRATEGY`
can name another method — Chrome DevTools, a simulator/emulator, frame capture,
a script — and overrides that default. Non-visual tickets (APIs, libraries,
data changes, pure refactors) or plans marked `skip-visual` complete
immediately: no browser, no checklist and no re-running Validate's tests.

Every station can call `checklist(domain)` for concrete common-defect checks
on demand — `web`, `mobile-app`, `app`, `game-2d`, `game-3d`, `3d`, `api`,
`cli`, `media`, `docs`. The ticket turn suggests the matching domains from the
ticket text. The 3D-game checklist covers z-fighting/polygon flicker,
culling/clipping, lighting and UVs, character proportions, rigging/animation
and "too simplistic" fidelity vs the reference; the docs checklist covers
drift/gap detection for public surfaces and forbids leaking internal notes or
inner workings.

For CI or one-shot runs, call `once()` instead of `serve()` to process one batch and return a summary report.

---

## Built-in station roles

Naming a role string in `pipeline=[...]` or `then=[...]` loads that role's default title, brief (`briefs/<role>.md`), tools, and exit operations:

| Role | Purpose | Key capabilities |
|---|---|---|
| `plan` | Research and write the implementation plan | Reads project guides and web search |
| `build` | Implement the change | Reads guides; owns the lane worktree branch |
| `validate` | Verify correctness and test evidence | `send_back` to the station that can fix findings |
| `review` | Verify rendered UI or behavior | Browser/headless shell + `checklist(domain)`; `attach` screenshots to cards |
| `security` | Audit changes for security/compliance | `send_back` when security issues are found |
| `visualqa` | Inspect rendered output visually | Browser tools and screenshots |
| `integrate` | Merge approved lane worktrees | Batch step; `send_back` on unresolvable conflicts |
| `retro` | Summarize the completed batch | `file_ticket`, `notify` |
| `deploy` | Deploy the batch | Git tools; no loop-back |
| `release-pr` | Open a release pull request | Git tools; no loop-back |

### Customizing a station (`@station`)

Add `@station` only when a role needs project-specific instructions, a different model, or Python hooks:

```python
from circuitflow import station


@station(role="review", model="opencode")
def review(work: dict) -> dict:
    """Use headless Playwright for visual review."""
```

- The **docstring** appends extra instructions to the role's default brief without removing its exit operations or tools.
- `model=` accepts a `CONFIG` binding name, a CLI agent name (`"claude-code"`, `"opencode"`, etc.), or a model object, overriding the factory's default for that station.
- Use `make_station("review", model="opencode")` if you only need to override kwargs inline.

### Station hooks (`before` / `after`)

Wrap any station with deterministic Python functions before or after its model session:

```python
@station(
    role="review",
    before=attach_renders,     # (envelope) -> envelope; raising aborts before model call
    after=verify_captures,     # (result) -> result; raising routes as a station error
)
def review(work: dict) -> dict:
    """Use headless Playwright for visual review."""
```

Both hooks are plain testable Python functions.

### Deterministic stations (no model call)

A plain Python function is a station too — put it in `pipeline=[...]` (or in
`stations=[...]`) and it runs in the lane without a model session. Return an
exit dict like any station: `{"exit": "send_back", "findings": "..."}` loops
back to the station its `loopbacks` entry names (keyed by the function's
`__name__`, so define it as `validate` to match `loopbacks={"validate": "build"}`).
This is how an oracle or checker drives the loop with zero tokens.

A callable that accepts `project=` receives the lane's project folder — the
worktree once Build has opened it — and `work["worktree"]` carries the same
path for every station after Build. With `worktrees=True`, stations after Build
run in that worktree in both shortform pipelines and longform `@factory` lanes.

---

## Custom lane logic (`@factory` longform)

Use the `@factory` decorator when per-ticket routing between stations needs custom Python branching instead of a fixed `pipeline` list:

```python
from circuitflow import factory


@factory(board="local", queue={"status": "Ready for Factory"}, gate="human", name="release")
def release_lane(ticket: dict, stations) -> dict:
    plan = stations.plan(ticket)
    built = stations.build(plan)
    verdict = stations.validate(built)
    if not verdict["passed"]:
        built = stations.build(verdict)
    stations.review(built)
    return built


release = release_lane   # @factory returns the plant object; call release.serve()
```

In longform mode, the runtime still owns intake, manager allocation, worktrees, the gate, `then=[...]` batch steps, and reporting—only the per-ticket lane body is yours. (`stations` can be passed as the second parameter or imported via `from circuitflow import stations`.)

---

## Configuration and the served board

All factory settings can be declared in code on `factory(...)`:

- **Models & limits:** `model`, `utility_model`, `fallback_model`, `max_steps`, `max_duration`, `loopback_retries`
- **Worktrees & concurrency:** `lanes`, `worktrees`, `worktree_scope`, `worktree_onboard` (`symlink` default, or `cow` / `copy` / `none`), `max_worktrees`, `max_threads`, `maximize_throughput`
- **Guides & metadata:** `project`, `house_rules`, `local_test_strategy`, `cloud_test_strategy`, `environment`, `board_name`, `board_project`, `lane_names`, `station_trace`, `show_token_usage`
- **Trackers & fleets:** `github`, `jira`, `fleet`, `triggers`, `spec_split_brief_file`

### Budgets

`budget_tokens=N` puts a spend ceiling on the plant: once the cumulative
tokens in/out reach N the factory stops claiming, and the served status
reports the ceiling, the usage and the exceeded flag. The tally is
persisted, so the ceiling survives restarts; raise it to resume. Station
usage keeps flowing through `show_token_usage` as usual. Applied: CI
plants running unattended nights, per-team caps on shared boards, pilots
where finance wants a number on the wall — the idea and the why live in
[Evaluating your agent §8](evaluating-agents.md).

### Code vs. board precedence

When `serve()` runs with a local or Postgres board, it also serves the interactive Kanban board in your browser (default `http://127.0.0.1:8000`).

- **Code declaration** sets the defaults and structural wiring (`pipeline`, `queue`, `gate`, `board`, `lanes`).
- **Board config panel** (the gear icon, saved to `.circuitflow/config.json`) overrides operational settings at runtime—such as `board_name`, `lane_names`, `loopback_retries`, `house_rules`, `worktree_onboard`, and test strategies—without restarting the process.

### Serving options & authentication

`serve()` accepts `host`, `port`, `password` (or `CIRCUITFLOW_BOARD_PASSWORD`), `users`, `oidc`, `board_ui` (`True`/`False` to force UI on or run headless), `poll_interval`, `start_paused`, and `stop_event`.

- Without `password`, `users`, or `oidc`, `serve()` binds to loopback (`127.0.0.1`) only and refuses non-loopback binds.
- For team deployments, pass per-user roles (`serve(users={"alice": ("…", "operator"), "bob": ("…", "viewer")})`) or OIDC bearer verification (`serve(oidc={"issuer": "…", "audience": "…"})`). See [Safety and governance](safety.md).

---

## The manager (`@manager`)

Every factory has a **manager** that decides lane allocation, worktree grouping, and ticket dependencies—and acts as the stations' line manager when a station gives up:

- **Deterministic floor first:** Well-formed tickets with `parent_id`, `depends_on`, and `order` are scheduled deterministically with no model call.
- **AI utility overlay:** When a `utility_model` is bound, the manager evaluates only ungrouped tickets (reading trails and board state) and never overrides explicit user fields.
- **Triage filtering:** If a station hits an error, the manager classifies it first—re-allocating lane conflicts or retrying transient infra errors—so only blockers needing a human decision reach **Triage**.
- **Validated execution:** The manager outputs a plan; the library validates every ticket ID, lane cap, and worktree before starting sessions.

To customize scheduling policy or enforce deterministic-only scheduling (ideal for CI), declare `@manager`:

```python
from circuitflow import manager


@manager(model="fast", brief_file="manager/policy.md")
def schedule(work: dict) -> dict:
    ...
```

Or pick a built-in deterministic policy explicitly:

```python
@manager(deterministic="fifo")   # or "spec-parenting"
def schedule(work: dict) -> dict:
    ...
```

### Spec splitting

On the served board, **Create backlog tickets** runs a planning harness over a spec to split it into ordered child tickets with `parent_id` and `depends_on` links. Customize its prompt at `<project>/briefs/spec-split.md` or with `factory(spec_split_brief_file=...)`.

---

## Using other frameworks inside a lane

You can run graphs from **LangGraph**, **Google ADK**, **IBM BeeAI**, **CrewAI**, **LlamaIndex Workflows**, **Strands**, or any custom async/sync graph runner directly inside a factory lane—while keeping CircuitFlow's board, worktrees, human gate, and post-gate steps around it:

```python
from circuitflow import factory, run_graph


@factory(board="local", gate="human", name="release")
def release_lane(ticket):
    return run_graph(my_graph, ticket)


release = release_lane
```

See [Framework dialects](dialects.md) for complete lane examples and Circuitry Studio export patterns for LangGraph, ADK, BeeAI, CrewAI, LlamaIndex, and Strands.

---

## Where to go next

- **Board & ticket lifecycle:** [The board](board.md) · [Jira and GitHub issues](issues.md)
- **Multi-factory coordination:** [Fleet design & SDLC](fleet-design.md) · [Fleet Manager](fleet.md)
- **Third-party graph lanes:** [Framework dialects](dialects.md)
- **Production & security:** [In production](enterprise.md) · [Safety and governance](safety.md)
- **Build it yourself:** [Building your own pipeline](custom-pipelines.md) — [Worktrees](worktrees.md) · [Gates](gates.md) · [Budgets](budget.md) · [The board](board.md)

`factory(...)` stays the short, opinionated preset; the mechanics underneath — `Worktree`, `Gate`, `Budget`, `Board`, `Station` and the deterministic allocation helpers — are ordinary library pieces usable from any flow or script (see [Building your own pipeline](custom-pipelines.md)).
