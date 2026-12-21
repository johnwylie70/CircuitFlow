# Worktrees

A **worktree** is a separate checkout of the same git repository in another
folder, on its own branch — where an agent or worker can edit without
colliding with parallel work. `circuitflow.Worktree` is the reusable lifecycle
primitive behind factory lanes, usable directly from any flow, queue worker or
plain Python script.

```python
from circuitflow import Worktree

with Worktree(".", "fix-123", title_slug="Fix the checkout") as tree:
    print(tree.path)     # /repo/.circuitflow/worktrees/fix-123
    print(tree.branch)   # worktree/fix-123
    # agents/commands run inside tree.path
# clean trees are removed on exit; the branch stays
```

## Creating and reusing

`Worktree(project, name, *, branch=None, path=None, onboard="symlink")`
creates a linked worktree (or reuses an existing checkout at that path) on
`branch` (default `worktree/<name>`). Re-running against an existing branch
re-attaches it; an existing directory is returned untouched.

Use `create()` / `release()` explicitly when you do not want context-manager
release:

```python
tree = Worktree("/srv/project", "feature-auth", branch="feature/auth").create()
try:
    ...
finally:
    tree.release()
```

`release()` never deletes dirty trees: uncommitted changes are preserved for
a human, and the branch is kept. Entries materialized by onboarding are
treated as baseline, not work — an onboarded symlink/copy by itself does not
keep a clean tree around; tracked edits or newly created files do. As a
context manager, `with Worktree(...) as tree:` creates the tree on entry and
releases only trees it actually created on exit; a pre-existing checkout
(`tree.existed` is true) is left untouched. `list_worktrees(project)` returns
the repository’s worktrees (`path`, `branch`, `is_main`) from
`git worktree list`.

## Onboarding untracked state

A fresh git worktree contains only tracked files. Dependencies, `.env`, build
caches and generated assets are untracked/ignored state in the main checkout,
so a fresh tree would otherwise need a full install before it can run.
`Worktree` materializes those entries once, at creation, using
`git ls-files --others --directory` (ignored entries included) and skips
`.worktrees/` and `.circuitflow/`.

| `onboard=` | Behaviour |
|---|---|
| `"symlink"` (default) | Symlink each untracked/ignored entry to the main checkout. Instant and zero-copy: `node_modules`, `.env`, caches and generated files are shared, so each iteration can test immediately without reinstalling. |
| `"cow"` | Copy-on-write clone where the filesystem supports it (APFS `cp -Rc`, Linux `reflink`), with a real-copy fallback. Use this when a bundler (for example Turbopack) rejects a top-level symlinked `node_modules`, or when lanes need isolated dependency trees. |
| `"copy"` | Always make real file copies. |
| `"none"` | Leave the bare git checkout; the caller installs or provisions it. |

Symlinks intentionally share state with the main checkout: a tool that writes
through a shared dependency or cache changes the main copy too. Pick `"cow"`,
`"copy"` or `"none"` when that isolation matters. Onboarding is best-effort
and per entry — a failing entry is reported in `tree.onboard_summary["failed"]`
and never prevents the worktree from existing.

`onboard_worktree(project, worktree, mode=..., exclude=...)` runs the same
step on an existing checkout and returns a summary with `mode`, `linked`,
`copied`, `skipped` and `failed` entries.

## In a factory

`factory(worktrees=True)` uses the same primitive for lane worktrees (with the
factory’s own branch/path convention). It defaults to
`worktree_onboard="symlink"` and accepts `worktree_onboard="cow"` / `"copy"` /
`"none"` to disable sharing; the served board’s config panel exposes the same
choice as **Worktree onboarding**. Factory worktrees remember which entries
onboarding materialized, so cleanup still releases a tree that only carries
those baseline entries while preserving real agent edits.
`worktree_scope` (`ticket` / `spec` / `release`) still decides which tickets
share one tree.

## Where to go next

- [Building your own pipeline](custom-pipelines.md) — compose worktrees with boards, stations, gates and budgets
- [Factory](factory.md) — the opinionated preset built on these mechanics
- [Queues & workers](queues.md) — durable work between runs
