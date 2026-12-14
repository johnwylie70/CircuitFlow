"""The coding tools a harness may be granted: files, search, shell.

These are the tools of a CODING harness — the project folder and a shell. The
editor's own tools (documents, canvas, browser, code patching) are Circuitry's
and are not part of the base library: a host that wants a station to touch
those grants them itself.

Every path resolves inside the project root and nowhere else — the grant is
"this folder", not "this machine". Results are structured dicts (a coding
harness reads them, no one formats them here) and bounded, because one careless
read of a large file must not consume the session's context.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from ..websearch import web_read as _web_read
from ..websearch import web_search as _web_search
from .tokens import MAX_RESULT_CHARS

#: Directories never walked: they are not the user's work and they are huge.
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
             "dist", "build", ".next", ".pytest_cache", ".mypy_cache", ".ruff_cache",
             ".idea", ".DS_Store"}

#: How much of a command's output is kept (each stream).
MAX_OUTPUT_CHARS = 8_000


class Workspace:
    """The project folder a harness is bound to."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        if not self.root.is_dir():
            raise FileNotFoundError("project folder does not exist: %s" % self.root)

    def resolve(self, path: str) -> Path:
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if resolved != self.root and not resolved.is_relative_to(self.root):
            raise ValueError(
                "path is outside the project (%s is not under %s)" % (resolved, self.root)
            )
        return resolved

    def relative(self, path: Path) -> str:
        return str(path.relative_to(self.root)) if path != self.root else "."


def _text_file(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            chunk = handle.read(1024)
        return b"\x00" not in chunk
    except OSError:
        return False


def read_file(workspace: Workspace, path: str, offset: int = 1, limit: Optional[int] = None) -> Dict[str, Any]:
    """Read a text file. `offset` is 1-based; `limit` is a line count."""
    target = workspace.resolve(path)
    if not target.is_file():
        raise FileNotFoundError("no such file: %s" % path)
    with target.open("r", encoding="utf-8", errors="replace") as handle:
        lines = handle.readlines()
    total = len(lines)
    start = max(0, offset - 1)
    selected = lines[start:] if limit is None else lines[start:start + max(0, limit)]
    content = "".join(selected)
    truncated = False
    if len(content) > MAX_RESULT_CHARS:
        content = content[:MAX_RESULT_CHARS] + "\n…[truncated — read a smaller range]"
        truncated = True
    return {
        "path": workspace.relative(target),
        "content": content,
        "offset": start + 1,
        "lineCount": len(selected),
        "totalLines": total,
        "truncated": truncated,
    }


def write_file(workspace: Workspace, path: str, content: str) -> Dict[str, Any]:
    """Create or replace a file. Parent folders are created."""
    target = workspace.resolve(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {"path": workspace.relative(target), "bytes": len(content.encode("utf-8"))}


def list_files(workspace: Workspace, path: str = ".", depth: int = 2, limit: int = 200) -> Dict[str, Any]:
    """List files and folders under a path, skipping dependency and build directories."""
    base = workspace.resolve(path)
    if not base.is_dir():
        raise NotADirectoryError("not a folder: %s" % path)
    entries: List[Dict[str, Any]] = []
    base_depth = len(base.parts)
    for current, dirs, files in os.walk(base):
        dirs[:] = sorted(directory for directory in dirs if directory not in SKIP_DIRS)
        level = len(Path(current).parts) - base_depth
        if level >= depth:
            dirs[:] = []
        for directory in dirs:
            entries.append({"path": workspace.relative(Path(current) / directory), "dir": True})
        for filename in sorted(files):
            full = Path(current) / filename
            try:
                size = full.stat().st_size
            except OSError:
                size = 0
            entries.append({"path": workspace.relative(full), "dir": False, "bytes": size})
        if len(entries) >= limit:
            break
    return {"path": workspace.relative(base), "entries": entries[:limit], "truncated": len(entries) > limit}


def search_files(
    workspace: Workspace,
    query: str,
    path: str = ".",
    regex: bool = False,
    limit: int = 50,
) -> Dict[str, Any]:
    """Find a string (or pattern) in the project's text files."""
    base = workspace.resolve(path)
    pattern = re.compile(query if regex else re.escape(query))
    hits: List[Dict[str, Any]] = []
    for current, dirs, files in os.walk(base):
        dirs[:] = sorted(directory for directory in dirs if directory not in SKIP_DIRS)
        for filename in sorted(files):
            full = Path(current) / filename
            try:
                if full.stat().st_size > 1_000_000 or not _text_file(full):
                    continue
            except OSError:
                continue
            try:
                text = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    hits.append(
                        {
                            "path": workspace.relative(full),
                            "line": number,
                            "text": line.strip()[:300],
                        }
                    )
                    if len(hits) >= limit:
                        return {"hits": hits, "truncated": True}
    return {"hits": hits, "truncated": False}


def run_shell(workspace: Workspace, command: str, timeout: float = 120.0,
              sandbox: Any = None) -> Dict[str, Any]:
    """Run a shell command in the project folder and keep both streams.

    `sandbox` is a backend from `circuitflow.sandbox` (or a spec it
    resolves: "local", "docker", {...}); None is the local host shell,
    the historical behaviour.
    """
    from circuitflow.models.base import CircuitFlowError
    from circuitflow.sandbox import resolve_sandbox

    backend = resolve_sandbox(sandbox)
    try:
        return backend.run(command, workspace.root, timeout)
    except CircuitFlowError as exc:  # e.g. Docker not installed: the model sees why
        return {"exitCode": None, "timedOut": False, "stdout": "", "stderr": str(exc)}


#: The tool set a harness can be granted, by name.
def _sandbox_with_config(sandbox: Any, config: Optional[Dict[str, Any]]) -> Any:
    """Fill a service sandbox's endpoint from deployment config.

    Where the *workflow* runs and where *sandboxes* execute are
    separate deployment choices (Lambda workflow, Fargate sandboxes;
    Vercel API, sandbox service next door), so the endpoint is
    configuration, not code: `CONFIG["sandbox"]["endpoint"]` first,
    then `$CIRCUITFLOW_SANDBOX_ENDPOINT`. A decorator-given endpoint
    always wins.
    """
    import os as _os

    def _configured() -> Dict[str, Any]:
        from_config = dict((config or {}).get("sandbox") or {})
        endpoint = from_config.get("endpoint") or _os.environ.get(
            "CIRCUITFLOW_SANDBOX_ENDPOINT")
        merged = dict(from_config)
        if endpoint:
            merged["endpoint"] = endpoint
        return merged

    if sandbox in ("service", "remote"):
        configured = _configured()
        return {"backend": "service", **configured} if configured else sandbox
    if isinstance(sandbox, dict) and sandbox.get("backend") in ("service", "remote"):
        if "endpoint" not in sandbox:
            return {**_configured(), **sandbox}
    return sandbox


def build_tools(workspace: Workspace, granted: Iterable[str],
                config: Optional[Dict[str, Any]] = None,
                sandbox: Any = None, tool_guards: Any = None) -> Dict[str, Callable[..., Any]]:
    """Named grants (group or tool) -> callables bound to this project.

    The tool's NAME and DOCSTRING are what the model sees, so each one is a
    real function with its own signature and description — not a lambda the
    schema would label `<lambda>`.
    """

    def tool_read(path: str, offset: int = 1, limit: Optional[int] = None) -> Dict[str, Any]:
        """Read a text file from the project.

        path: file path relative to the project root
        offset: first line to read, 1-based
        limit: how many lines to read (omit for the rest of the file)
        """
        return read_file(workspace, path, offset, limit)

    def tool_write(path: str, content: str) -> Dict[str, Any]:
        """Create or replace a file in the project.

        path: file path relative to the project root
        content: the whole new file contents
        """
        return write_file(workspace, path, content)

    def tool_list(path: str = ".", depth: int = 2) -> Dict[str, Any]:
        """List files and folders in the project.

        path: folder to list, relative to the project root
        depth: how many levels below it to show
        """
        return list_files(workspace, path, depth)

    def tool_search(query: str, path: str = ".", regex: bool = False) -> Dict[str, Any]:
        """Find a string or pattern in the project's text files.

        query: what to look for
        path: folder to search, relative to the project root
        regex: treat the query as a regular expression
        """
        return search_files(workspace, query, path, regex)

    def tool_shell(command: str, timeout: float = 120.0) -> Dict[str, Any]:
        """Run a shell command in the project folder.

        command: the command line, run with the project root as its directory
        timeout: seconds before the command is abandoned
        """
        return run_shell(workspace, command, timeout, sandbox=sandbox)

    def tool_web_search(query: str, limit: int = 6) -> Dict[str, Any]:
        """Search the web for pages.

        query: what to look up
        limit: how many results (1-10)
        """
        return _web_search(query, limit, config=config)

    def tool_web_read(url: str, max_chars: int = 12000) -> Dict[str, Any]:
        """Read one web page as text.

        url: the http(s) page to read
        max_chars: how much text to return
        """
        return _web_read(url, max_chars, config=config)

    tool_read.__name__ = "read"
    tool_write.__name__ = "write"
    tool_list.__name__ = "list"
    tool_search.__name__ = "search"
    tool_shell.__name__ = "shell"
    tool_web_search.__name__ = "web_search"
    tool_web_read.__name__ = "web_read"

    available: Dict[str, Callable[..., Any]] = {
        "read": tool_read,
        "write": tool_write,
        "list": tool_list,
        "search": tool_search,
        "shell": tool_shell,
        "web_search": tool_web_search,
        "web_read": tool_web_read,
    }
    granted = expand_grants(granted)
    unknown = [name for name in granted if name not in available]
    if unknown:
        raise ValueError(
            "unknown harness tool %r (available: %s)" % (unknown[0], ", ".join(sorted(available)))
        )
    sandbox = _sandbox_with_config(sandbox, config)
    chosen = {name: available[name] for name in granted}
    if tool_guards:
        from circuitflow.guardrails import normalise_guards, run_guards

        guards = normalise_guards(tool_guards, "tool_guards")

        def guard_wrap(tool_name, fn):
            def wrapped(*args, **kwargs):
                result = fn(*args, **kwargs)
                return run_guards(guards, result, step=tool_name, phase="tool output")

            wrapped.__name__ = fn.__name__
            wrapped.__doc__ = fn.__doc__
            return wrapped

        chosen = {name: guard_wrap(name, fn) for name, fn in chosen.items()}
    return chosen


#: `files`, `shell` and `web` are the group grants a brief can name.
GROUPS = {
    "files": ("read", "write", "list", "search"),
    "shell": ("shell",),
    "web": ("web_search", "web_read"),
}


def expand_grants(granted: Iterable[str]) -> List[str]:
    """Expand group names (`files`, `shell`) and drop duplicates, keeping order."""
    names: List[str] = []
    for grant in granted:
        for name in GROUPS.get(grant, (grant,)):
            if name not in names:
                names.append(name)
    return names
