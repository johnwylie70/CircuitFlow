"""Git worktrees: isolated checkouts for parallel work, with onboarding.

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
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("worktrees")

ONBOARD_MODES = ("symlink", "cow", "copy", "none")
DEFAULT_BASE_DIR = ".circuitflow/worktrees"
DEFAULT_EXCLUDE = (".worktrees/", ".circuitflow/")


def safe_key(raw: Any) -> str:
    """A filesystem-safe worktree key (also safe for branch names)."""
    text = str(raw or "worktree").strip()
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-.")
    return text or "worktree"


def worktree_path(project: Any, name: str, *, base_dir: str = DEFAULT_BASE_DIR) -> Path:
    """Default checkout path for a named worktree."""
    root = Path(project).expanduser().resolve()
    return root / base_dir / safe_key(name)


def _git(root: Path, *args: str, cwd: Optional[Path] = None, timeout: float = 30.0):
    return subprocess.run(
        ["git", "-C", str(cwd or root), *args],
        capture_output=True, text=True, timeout=timeout,
    )


def enumerate_untracked(project: Any,
                        exclude: Iterable[str] = DEFAULT_EXCLUDE) -> List[str]:
    """Collapsed untracked + ignored entries in the main checkout.

    Two ``git ls-files`` passes (``--others --directory`` and the same with
    ``--ignored``) so dependencies and caches are one entry each, not a
    hundred thousand files. Nested worktree/project-state dirs are skipped.
    """
    root = Path(project).expanduser().resolve()
    entries: List[str] = []
    for args in (["--others", "--directory", "--exclude-standard", "-z"],
                 ["--others", "--ignored", "--directory", "--exclude-standard", "-z"]):
        try:
            out = _git(root, "ls-files", *args).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        for rel in out.split("\0"):
            rel = rel.strip()
            if rel and rel not in entries:
                entries.append(rel)
    skips = tuple(str(x) for x in exclude if x)
    return [rel for rel in entries
            if not any(rel == s or rel.startswith(s.rstrip("/") + "/") for s in skips)]


def _copy_entry(source: Path, target: Path) -> None:
    if source.is_dir() and not source.is_symlink():
        shutil.copytree(source, target, symlinks=True)
    else:
        shutil.copy2(source, target, follow_symlinks=False)


def _materialize(project: Path, worktree: Path, rel: str, mode: str) -> str:
    """Materialize one untracked entry; returns ``linked`` / ``copied`` / ``skipped``."""
    source = project / rel
    target = worktree / rel
    if not (source.exists() or source.is_symlink()):
        return "skipped"
    if target.exists() or target.is_symlink():
        return "skipped"
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode == "symlink":
        os.symlink(source, target, target_is_directory=source.is_dir())
        return "linked"
    if mode == "copy":
        _copy_entry(source, target)
        return "copied"
    if mode == "cow":
        if sys.platform == "darwin":
            done = subprocess.run(["cp", "-Rc", str(source), str(target)], timeout=180)
            if done.returncode == 0:
                return "copied"
        elif sys.platform.startswith("linux"):
            done = subprocess.run(["cp", "-a", "--reflink=auto", str(source), str(target)],
                                  capture_output=True, timeout=180)
            if done.returncode == 0:
                return "copied"
        _copy_entry(source, target)
        return "copied"
    return "skipped"


def onboard_worktree(project: Any, worktree: Any, *,
                     mode: str = "symlink",
                     exclude: Iterable[str] = DEFAULT_EXCLUDE) -> Dict[str, Any]:
    """Materialize the main checkout's untracked state into a fresh worktree.

    ``mode`` is one of ``"symlink"`` (share entries), ``"cow"`` (copy-on-write
    clone with copy fallback), ``"copy"``, or ``"none"``. Best-effort per
    entry; a failed entry lands in ``failed`` and never fails the worktree.
    """
    mode = str(mode or "symlink").lower()
    if mode not in ONBOARD_MODES:
        raise ValueError("onboard must be one of %s — got %r" % (", ".join(ONBOARD_MODES), mode))
    summary: Dict[str, Any] = {"mode": mode, "linked": [], "copied": [],
                               "skipped": [], "failed": []}
    if mode == "none":
        return summary
    root = Path(project).expanduser().resolve()
    dest = Path(worktree).expanduser().resolve()
    for rel in enumerate_untracked(root, exclude=exclude):
        try:
            outcome = _materialize(root, dest, rel, mode)
        except Exception as exc:
            _log.warning("worktree onboarding %s failed for %r: %s", mode, rel, exc)
            summary["failed"].append(rel)
            continue
        if outcome == "linked":
            summary["linked"].append(rel)
        elif outcome == "copied":
            summary["copied"].append(rel)
        else:
            summary["skipped"].append(rel)
    return summary


def release_worktree(project: Any, path: Any, *,
                     ignore: Iterable[str] = ()) -> bool:
    """Remove a clean worktree; leave a dirty tree (uncommitted work) alone.

    ``ignore`` names entries materialized by onboarding (relative to the
    worktree): their untracked symlinks/files are baseline state, not work a
    human needs to keep, so a tree carrying only those still counts as clean.
    Returns True when the tree was removed (or already absent)."""
    root = Path(project).expanduser().resolve()
    dest = Path(path).expanduser().resolve()
    if not dest.exists() and not dest.is_symlink():
        return True
    ignored = tuple(str(x).strip("/") for x in ignore if str(x).strip())
    try:
        status = _git(root, "status", "--porcelain", "-z", cwd=dest)
        dirty = False
        for record in status.stdout.split("\0"):
            if len(record) < 4:
                continue
            code, rel = record[:2], record[3:].strip("/")
            if code == "??" and any(rel == e or rel.startswith(e + "/") for e in ignored):
                continue
            dirty = True
            break
        if dirty:
            return False
    except (OSError, subprocess.SubprocessError):
        return False
    result = _git(root, "worktree", "remove", "--force", str(dest))
    return result.returncode == 0


def list_worktrees(project: Any) -> List[Dict[str, Any]]:
    """Parse ``git worktree list --porcelain`` into path/branch/is_main entries."""
    root = Path(project).expanduser().resolve()
    try:
        out = _git(root, "worktree", "list", "--porcelain").stdout
    except (OSError, subprocess.SubprocessError):
        return []
    out_list: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            if cur:
                out_list.append(cur)
            cur = {"path": line[len("worktree "):].strip(), "branch": "detached"}
        elif cur is not None and line.startswith("branch refs/heads/"):
            cur["branch"] = line[len("branch refs/heads/"):].strip()
    if cur:
        out_list.append(cur)
    for index, entry in enumerate(out_list):
        entry["is_main"] = index == 0
    return out_list


class Worktree:
    """One linked worktree: create / onboard / release.

    The path defaults to ``<project>/.circuitflow/worktrees/<key>`` and the
    branch to ``worktree/<key>``. Pass ``branch=`` / ``path=`` for another
    naming policy (the factory uses ``factory/<key>``).

    ``with Worktree(...) as tree:`` creates on entry and releases on exit
    (dirty trees stay put). Without the context manager call ``create()`` and
    ``release()`` explicitly.
    """

    def __init__(self, project: Any = ".", name: Optional[str] = None, *,
                 key: Optional[str] = None,
                 branch: Optional[str] = None,
                 path: Optional[Any] = None,
                 base_dir: str = DEFAULT_BASE_DIR,
                 onboard: str = "symlink",
                 title_slug: str = "",
                 exclude: Iterable[str] = DEFAULT_EXCLUDE) -> None:
        mode = str(onboard or "symlink").lower()
        if mode not in ONBOARD_MODES:
            raise ValueError("onboard must be one of %s — got %r"
                             % (", ".join(ONBOARD_MODES), onboard))
        raw_key = key if key is not None else (name if name is not None else "worktree")
        self.root = Path(project).expanduser().resolve()
        self.name = str(raw_key)
        self.key = safe_key(raw_key)
        self.slug = re.sub(r"[^a-z0-9]+", "-", str(title_slug or "").lower()).strip("-")[:40]
        self.branch = str(branch) if branch else "worktree/%s" % self.key
        self.path = (Path(path).expanduser().resolve() if path is not None
                     else self.root / base_dir / self.key)
        self.onboard_mode = mode
        self.exclude = tuple(exclude)
        self.created = False
        self.existed = False
        self.onboard_summary: Optional[Dict[str, Any]] = None
        self.onboarded_entries: tuple = ()

    def create(self) -> "Worktree":
        """Create the linked worktree (or reuse an existing checkout)."""
        if self.path.exists() or self.path.is_symlink():
            self.existed = True
            return self
        exists = _git(self.root, "rev-parse", "--verify", "--quiet",
                      "refs/heads/%s" % self.branch).returncode == 0
        args = (["worktree", "add", str(self.path), self.branch] if exists else
                ["worktree", "add", "-b", self.branch, str(self.path), "HEAD"])
        result = _git(self.root, *args)
        if result.returncode != 0:
            raise CircuitFlowError("git worktree add failed for %s: %s"
                                   % (self.name, (result.stderr or "").strip()))
        self.created = True
        self.existed = False
        self.onboard_summary = onboard_worktree(
            self.root, self.path, mode=self.onboard_mode, exclude=self.exclude)
        self.onboarded_entries = tuple(
            (self.onboard_summary.get("linked") or [])
            + (self.onboard_summary.get("copied") or []))
        return self

    def release(self) -> bool:
        """Remove this worktree if clean; dirty trees are preserved.

        Entries materialized by onboarding are treated as baseline, not agent
        work; tracked edits or newly created files still keep the tree."""
        return release_worktree(self.root, self.path, ignore=self.onboarded_entries)

    def __enter__(self) -> "Worktree":
        return self.create()

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.created:
            self.release()

    def __repr__(self) -> str:
        return "Worktree(name=%r, branch=%r, path=%r)" % (self.name, self.branch, str(self.path))


__all__ = ["Worktree", "ONBOARD_MODES", "DEFAULT_BASE_DIR", "DEFAULT_EXCLUDE",
           "safe_key", "worktree_path", "enumerate_untracked", "onboard_worktree",
           "release_worktree", "list_worktrees"]
