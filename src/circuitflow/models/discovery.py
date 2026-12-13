"""Where a CLI tool actually lives, by platform — found once per process.

A coding agent installed by npm, Homebrew, the vendor's installer or a
hand-rolled `~/.local/bin` is not always on the PATH the process inherited: a
GUI launcher, an IDE or a daemon can start with a stripped PATH and still be
expected to find `claude` or `opencode`. So the search is, in order:

1. an explicit override (the caller's path, or `CIRCUITFLOW_<TOOL>_PATH`);
2. the PATH the process has;
3. the directories people (and installers) actually use on this platform;
4. extra directories named in `CIRCUITFLOW_BIN_DIRS`.

The answer is cached for the life of the process: a tool does not move between
calls, and a directory scan on every turn is wasted work. Call
`clear_cache()` after an install if a session is long-lived.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Dict, List, Optional

#: What Windows can execute, in preference order.
WINDOWS_EXEC_EXTS = (".exe", ".cmd", ".bat", ".ps1")

_CACHE: Dict[str, Optional[str]] = {}


def user_bin_dirs(platform: Optional[str] = None, home: Optional[str] = None) -> List[str]:
    """The directories an installer is likely to have used on this platform."""
    platform = platform or _platform()
    home = home or str(Path.home())
    if platform == "win32":
        appdata = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        program_files = os.environ.get("PROGRAMFILES") or r"C:\Program Files"
        return _unique(
            [
                os.path.join(appdata, "npm"),
                os.path.join(local, "Programs"),
                os.path.join(local, "Microsoft", "WindowsApps"),
                os.path.join(home, ".local", "bin"),
                os.path.join(home, ".opencode", "bin"),
                os.path.join(home, ".bun", "bin"),
                os.path.join(home, ".circuitry", "npm-global", "bin"),
                os.path.join(program_files, "nodejs"),
            ]
        )
    dirs = [
        os.path.join(home, ".local", "bin"),
        os.path.join(home, "bin"),
        os.path.join(home, ".opencode", "bin"),
        os.path.join(home, ".claude", "local"),
        os.path.join(home, ".bun", "bin"),
        os.path.join(home, ".npm-global", "bin"),
        os.path.join(home, ".circuitry", "npm-global", "bin"),
        os.path.join(home, ".volta", "bin"),
        os.path.join(home, ".deno", "bin"),
        os.path.join(home, ".cargo", "bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/opt/local/bin",
        "/usr/bin",
    ]
    if platform == "darwin":
        dirs.append(os.path.join(home, "Library", "pnpm"))
    else:
        dirs.extend(["/snap/bin", os.path.join(home, ".local", "share", "pnpm")])
    return _unique(dirs)


def _platform() -> str:
    return "win32" if os.name == "nt" else os.uname().sysname.lower() if hasattr(os, "uname") else os.name


def _unique(values: List[str]) -> List[str]:
    seen = set()
    kept = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            kept.append(value)
    return kept


def extra_dirs() -> List[str]:
    raw = os.environ.get("CIRCUITFLOW_BIN_DIRS", "")
    return [part for part in raw.split(os.pathsep) if part]


def _candidates(name: str, platform: str) -> List[str]:
    extensions = WINDOWS_EXEC_EXTS if platform == "win32" else ("",)
    dirs = [*user_bin_dirs(platform), *extra_dirs()]
    if platform == "win32":
        # Per-tool native installers (e.g. %LOCALAPPDATA%\agy\bin\agy.exe),
        # the extra dir Circuitry's candidate scan adds beyond the generic set.
        home = str(Path.home())
        local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        dirs += [
            os.path.join(local, "Programs", name),
            os.path.join(local, "Programs", name, "bin"),
            os.path.join(local, name, "bin"),
        ]
    candidates: List[str] = []
    for directory in dirs:
        for extension in extensions:
            candidates.append(os.path.join(directory, name + extension))
    return candidates


def _executable(path: str) -> bool:
    return os.path.isfile(path) and (os.name == "nt" or os.access(path, os.X_OK))


def find_executable(name: str, override: Optional[str] = None) -> Optional[str]:
    """The full path to a CLI tool, or None. Cached per process."""
    if override:
        return override if _executable(override) else None
    if name in _CACHE:
        return _CACHE[name]
    env_override = os.environ.get("CIRCUITFLOW_%s_PATH" % name.upper().replace("-", "_"))
    if env_override and _executable(env_override):
        _CACHE[name] = env_override
        return env_override
    found = shutil.which(name)
    if not found:
        for candidate in _candidates(name, _platform()):
            if _executable(candidate):
                found = candidate
                break
    _CACHE[name] = found
    return found


def require_executable(name: str, override: Optional[str] = None) -> str:
    """The path, or a failure that says what was searched."""
    found = find_executable(name, override)
    if found:
        return found
    searched = ", ".join(extra_dirs() or user_bin_dirs()[:4])
    raise FileNotFoundError(
        "%r is not installed or not on PATH — looked in PATH and %s" % (name, searched)
    )


def clear_cache() -> None:
    """Forget what was found (call after installing a tool mid-session)."""
    _CACHE.clear()
