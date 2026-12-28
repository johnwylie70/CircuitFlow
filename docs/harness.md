# Harness


A harness is a full coding agent rigged as one callable step. Point it
at a project folder with a standing brief and a curated tool set, and it
works the job headless — reading, writing and running code over several
rounds — then finishes through a named exit operation (`complete`,
`fail`, …) and hands back a result and a trace. Whatever called it
decides how to show them.

It drives whichever engine you bind in `model=`. With a cloud or local
model, that is CircuitFlow's own harness: it manages the turn loop and
handles context compaction, the same agent harness used in Circuitry
Studio. Bind an external coding agent directly instead — Claude Code,
OpenCode, Codex, Gemini CLI, Antigravity, Qwen Code and DeepSeek Harness
(`dsh`) are built in, and any other CLI goes in with a custom
`command=` — and the harness delegates the whole job to it, brief,
project folder and all. Same step shape either way: brief in, work
done, exit verdict out (see [CLI agents](#cli-agents) below and
[Models](models.md)).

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

With a cloud or local model, CircuitFlow's harness owns the turn loop
and compacts the session as the window fills (see [Sessions and
compaction](#sessions-and-compaction)). A harness whose model is a CLI
coding agent — built-ins are Claude Code, OpenCode, Codex, Gemini CLI,
Antigravity, Qwen Code and DeepSeek Harness (`dsh`), plus any CLI named
by `command=` — is delegated wholesale instead: the CLI brings its own
tools, loop and memory, so no tool schemas are sent and the session does
not compact. The final text becomes the `complete` summary. Step and
time limits still apply. Which of the CLI's models to run, and at what
effort, is the binding's `model`/`effort` — `models.probe()` lists the
exact names each CLI accepts (see [Models](models.md)).

## Tuning and extension

`max_steps` (default 20) bounds the tool loop; `max_nudges` (default 2) bounds
prose replies; `context_share` (default 0.55) is how much of the window the
conversation may use — tune them decorator-by-decorator. Tools, prompts
(`prompt_file=`), skills, model bindings and sandbox/backend objects are all
plain Python inputs, so swap or add your own without changing the harness.

## Sandboxing

The file tools are project-scoped by construction (every path resolves
inside `project`, only granted tools exist, factory lanes run in
separate worktrees). The `shell` tool runs on the host unless you give
it a sandbox backend — `sandbox="auto"` (this host's OS sandbox),
`"docker"`, `"seatbelt"`/`"bwrap"`/`"systemd"`/`"windows-job"`, your
sandbox *service*, or your own object. Full treatment, including where
each backend runs and how the service endpoint is configured
independently of where the workflow itself runs:
[Sandboxing](sandbox.md).
