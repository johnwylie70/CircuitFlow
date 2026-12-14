# Harness

> [Docs](README.md) · [Tutorial](tutorial.md) · [API](api.md) · [Models](models.md) · [Agents](agents.md) · [Harness](harness.md) · [Knowledge](knowledge.md) · [Procedures](procedures.md) · [Flows](flows.md) · [Factory](factory.md) · [Board](board.md) · [Issues](issues.md)


A harness is a full coding agent rigged as one callable step. Point it
at a project folder with a standing brief and a curated tool set, and it
works the job headless — reading, writing and running code over several
rounds — then finishes through a named exit operation (`complete`,
`fail`, …) and hands back a result and a trace. Whatever called it
decides how to show them.

It drives whichever engine you bind in `model=`. By default that is
CircuitFlow's own harness loop over any model — cloud, local, or a CLI
coding agent used as the model. Or bind an external coding agent
directly and the harness delegates the whole job to it, brief and
project folder and all: Claude Code, OpenCode, Codex, Gemini CLI,
Antigravity, Qwen Code and DeepSeek Harness (`dsh`) are built in, and
any other CLI goes in with a custom `command=`. Same step shape either
way — brief in, work done, exit verdict out (see
[CLI agents](#cli-agents) below and [Models](models.md)).

Harnesses are the hands; CircuitFlow is the level above them. A
[factory](factory.md) takes a body of work — a ticket off the board, a
spec — and drives stations and harnesses through a pipeline (plan →
build → validate → review, behind a human gate) until the work is
done. In day-to-day use you rarely hand-drive a harness: the factory
does, in parallel lanes, with loop-backs when validation says no.

```python
from circuitflow import harness

@harness(brief_file="briefs/build.md", tools=["files", "shell"], project="/path/to/your-project")
def build(ticket: dict) -> dict:
    pass

result = build({"id": "T-104", "title": "Add CSV export"})
print(result["exit"], result["summary"])
```

## The brief

The brief is the standing role — who this station is, what it may do, how it
must finish. In order of preference:

```python
@harness(brief="You are the build station. ...")
@harness(brief_file="briefs/build.md")
@harness()          # the docstring is the brief
```

A `brief_file` resolves relative to the file that declares the harness and
fails loudly if it is missing — the file is the artifact, so a dangling brief
is an error, not an empty prompt.

`context=` adds material for this run only; `brief` stays the same every time,
which is what makes it cacheable.

## Tools

`tools=` mixes named grants with your own functions and `Tool` specs:

```python
@harness(brief="...", tools=["files", "shell", my_tool])
```

Grant groups:

| Grant | Tools |
|---|---|
| `files` | `read`, `write`, `list`, `search` |
| `shell` | `shell` |
| `web` | `web_search`, `web_read` (providers configurable — see [Models](models.md#web-search); for production agent fleets, configure a keyed provider rather than relying on the keyless default alone) |

Every path resolves inside `project` and nowhere else. Results are bounded, so
one careless read of a large file cannot consume the session.

`knowledge=` works exactly as it does for an agent (see [Knowledge](knowledge.md)),
and `@proc` functions in the module are exposed automatically.

## Exit operations

A harness does not finish by answering; it finishes by calling an operation:

| Operation | Payload |
|---|---|
| `complete` | `summary` |
| `send_back` | `findings`, optional `to` |
| `give_up` | `reason` |
| `file_ticket` | `title`, optional `body` |
| `attach` | `path`, optional `note` |
| `notify` | `message` |

The default set is `complete`, `send_back`, `give_up`. Choose with
`exits=["complete", "send_back", "give_up"]`.

A prose reply is not a result. It is nudged twice ("call one of these now") and
then the session fails with `MissingExit`. An invalid call — `complete` with an
empty summary — is reported back to the model so it can try again.

## The result

```python
{
  "summary": "Added CSV export and a test.",
  "exit": "complete",
  "steps": 7,
  "usage": {"prompt": 8123, "completion": 640},
  "compacted": 1,
  "trace": [
      {"type": "tool", "name": "read", "ok": True, "chars": 512, "step": 1},
      {"type": "compaction", "generation": 1, "before": 24000, "after": 6000},
      {"type": "exit", "name": "complete", "step": 7},
      {"type": "finished", "name": "complete", "step": 7}
  ],
}
```

The payload is merged at the top level, so a flow can pass `result` straight to
the next station. `trace` is the interface a UI or a board formats.

## Sessions and compaction

One harness call is one session: its own brief, its own context, its own
transcript. Nothing is shared with the next station except the payload it
returns.

When the window fills, the session compacts: the older tool rounds are
summarised, the original request is kept in front, and the newest rounds stay
verbatim. A compaction that fails or produces the wrong shape is discarded and
live history is kept; that is why a bad summary can cost a turn but never the
run.

## CLI agents

A harness whose model is a CLI coding agent — built-ins are Claude Code,
OpenCode, Codex, Gemini CLI, Antigravity, Qwen Code and DeepSeek Harness
(`dsh`), plus any CLI named by `command=` — is delegated wholesale: the
CLI brings its own tools, loop and memory, so no tool schemas are sent
and the session does not compact. The final text becomes the `complete`
summary. Step and time limits still apply. Which of the CLI's models to
run, and at what effort, is the binding's `model`/`effort` —
`models.probe()` lists the exact names each CLI accepts (see
[Models](models.md)).

## Limits

`max_steps` (default 20) bounds the tool loop; `max_nudges` (default 2) bounds
prose replies; `context_share` (default 0.55) is how much of the window the
conversation may use.

## Sandboxing

Two boundaries, stated plainly. The file tools are project-scoped by
construction: every path a harness touches resolves inside its
`project` folder and nowhere else, only granted tools exist (see
[Tools](#tools) above), and factory lanes run in separate worktrees so
parallel stations cannot collide. The `shell` tool is the host's own
shell unless you give it a sandbox backend:

```python
@harness(brief="…", tools=["files", "shell"], sandbox="docker")   # any platform with Docker
@harness(brief="…", tools=["files", "shell"], sandbox="auto")     # this host's OS sandbox
@harness(brief="…", tools=["files", "shell"],
         sandbox={"backend": "systemd", "memory": "512M"})        # Linux server, no container
```

Backends, by where your code runs:

- **`"docker"`** — a throwaway container per command, project mounted
  at `/workspace`, network off unless you allow it. Works anywhere
  Docker does: laptop, CI, server.
- **`"auto"`** — the host's own OS sandbox, falling through whatever
  the machine actually has: Seatbelt on macOS (writes confined to the
  project, network off), bubblewrap then systemd-run then docker on
  Linux, Job Objects on Windows. Landing on the unsandboxed local
  shell logs a warning — it never happens silently.
- **`"systemd"`** — `systemd-run` user scope on a Linux server or VM:
  private tmp, read-only system with only the project writable,
  private network, memory/cpu caps. No container required.
- **`"seatbelt"` / `"bwrap"` / `"windows-job"`** — one explicit OS
  backend (Windows Job Objects cap processes/memory and kill the tree
  on close; they do not confine the filesystem, and say so).
- **Your sandbox service** — `sandbox="service"` for hosted
  infrastructure: the project snapshot (skipping .git/caches,
  size-capped) is uploaded, the command runs in *their* isolation,
  and changed files come back and are written into the project
  (paths escaping the project are rejected). This is the shape for
  managed ephemeral environments and your own sandbox fleet alike;
  the tiny JSON contract is documented on `ServiceSandbox`.

Where the workflow runs and where sandboxes execute are **separate
deployment choices, configured separately**. The endpoint is
configuration, not code — `CONFIG["sandbox"]` first, then
`$CIRCUITFLOW_SANDBOX_ENDPOINT`:

```python
CONFIG = {"sandbox": {"endpoint": "https://sandboxes.internal/run",
                      "token_env": "SANDBOX_TOKEN"}}

@harness(brief="…", tools=["files", "shell"], sandbox="service")
def build(ticket: dict) -> dict: ...
```

So a flow bundled to Lambda (`circuitflow bundle --target lambda`)
can execute its shell work in a Fargate/ECS sandbox service; a
Vercel-hosted API can drive sandboxes next door; a Supabase-hosted
endpoint works too, subject to that host's request timeouts (keep
commands short or queue them). Changing sandbox home is an endpoint
change — the flow file, its bundle target, and its harness code do
not move.
- **Your object** — anything else with `run(command, cwd, timeout)`;
  that is the seam a microVM or remote executor plugs into.

Naming a backend the host cannot run fails with a named error the
model sees as the tool's stderr, not a crashed session. Default
remains the local host shell, named as such: see
[Safety and governance](safety.md).
