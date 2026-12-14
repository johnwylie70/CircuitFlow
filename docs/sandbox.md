# Sandboxing

```python
@harness(brief="…", tools=["files", "shell"], sandbox="auto")     # this host's OS sandbox
@harness(brief="…", tools=["files", "shell"], sandbox="docker")   # anywhere Docker runs
@harness(brief="…", tools=["files", "shell"], sandbox="service")  # your sandbox service
```

A harness's file tools are project-scoped by construction — every path
resolves inside its `project` folder and nowhere else, only granted
tools exist, and factory lanes run in separate worktrees. The `shell`
tool is the one place a model can reach the machine itself, and that
is what a sandbox backend contains: where shell commands run, and
under what limits. Pick one with `sandbox=` on `@harness` (or pass a
backend to `build_tools`/`run_shell` directly); the tool's shape —
`{exitCode, timedOut, stdout, stderr}` — is the same either way, so
the model never knows or cares which backend ran it.

## Backends, by where your code runs

| `sandbox=` | Runs on | Contains |
|---|---|---|
| *(default)* local host shell | everywhere | Nothing beyond the project cwd — named as such |
| `"docker"` | anywhere Docker runs: laptop, CI, server | Throwaway container per command, project mounted at `/workspace`, network off unless allowed, memory/cpu caps available |
| `"auto"` | everywhere | The host's OS sandbox, falling through whatever the machine has (below); landing on the local shell logs a warning — never silent |
| `"seatbelt"` / `"macos"` | macOS | Writes confined to the project folder and network denied (unless allowed); reads are not confined — said plainly |
| `"bwrap"` / `"linux"` | Linux | bubblewrap: read-only root, project bind-mounted read-write, private `/tmp`, network unshared unless allowed |
| `"systemd"` | Linux servers/VMs | `systemd-run` user scope: private tmp, `ProtectSystem=strict` with only the project writable, private network, `MemoryMax`/`CPUQuota` — no container required |
| `"windows-job"` | Windows | Job Objects: active-process and memory caps, kill-on-close for the tree. Process containment only — no filesystem/network isolation, and it says so |
| `"service"` / `"remote"` | anywhere with HTTPS | Your sandbox service or a managed ephemeral-environment provider (contract below) |
| your object | anywhere | Anything with `run(command, cwd, timeout)` — the microVM/remote-executor seam |

```python
@harness(brief="…", tools=["files", "shell"],
         sandbox={"backend": "systemd", "memory": "512M", "cpus": 2})
@harness(brief="…", tools=["files", "shell"],
         sandbox={"image": "python:3.12-slim", "network": False, "memory": "512m"})  # docker options
```

Naming a backend the host cannot run (no Docker, no bubblewrap, wrong
OS) fails with a named error the model sees as the tool's stderr —
never a crashed session, never a silent downgrade. Only `"auto"`
falls through, and it warns when it lands on the local shell.

## A sandbox service, configured separately

Where the workflow runs and where sandboxes execute are **separate
deployment choices**. The workflow can be bundled to Lambda while its
shell work runs in a Fargate sandbox service; a Vercel-hosted API can
drive sandboxes next door; a Supabase-hosted endpoint works subject
to that host's request timeouts. The endpoint is configuration, not
code — `CONFIG["sandbox"]` first, then `$CIRCUITFLOW_SANDBOX_ENDPOINT`;
a decorator-given endpoint always wins:

```python
CONFIG = {"sandbox": {"endpoint": "https://sandboxes.internal/run",
                      "token_env": "SANDBOX_TOKEN"}}

@harness(brief="…", tools=["files", "shell"], sandbox="service")
def build(ticket: dict) -> dict: ...
```

The wire contract is one POST (documented on `ServiceSandbox`, since
there is no industry standard to match): the project snapshot
(skipping `.git`/caches, size-capped by `max_bytes`) goes up as
base64 files; the service executes in its isolation; resulting files
come back and are written into the project — paths escaping the
project are rejected, and deletions are never inferred from absence.

## What sandboxing is not

- The default shell is the host's. Saying `sandbox=` is absent is
  saying containment is absent; the docs never blur that.
- Worktree isolation (factory lanes) keeps parallel stations from
  colliding; it is not an OS sandbox and is not described as one.
- Seatbelt confines writes and network, not reads. Windows Job
  Objects confine processes, not files or network. Each backend's
  row above states its actual boundary.
