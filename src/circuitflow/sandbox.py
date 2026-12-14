"""Sandbox execution backends for harness shell commands.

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

Honest boundary: this contains the *shell*. The file tools are already
project-scoped by construction; a sandbox backend is exactly the seam
a microVM or remote-executor plugs into next, behind the same
`run(command, cwd, timeout)` shape.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("sandbox")

MAX_OUTPUT_CHARS = 8_000  # the harness shell tool's long-standing bound


class LocalSandbox:
    """Run the command on the host, in the project folder (the default)."""

    def run(self, command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]:
        try:
            result = subprocess.run(
                command, shell=True, cwd=str(cwd), capture_output=True,
                text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"exitCode": None, "timedOut": True, "stdout": "",
                    "stderr": "timed out after %ss" % timeout}
        except OSError as exc:
            return {"exitCode": None, "timedOut": False, "stdout": "", "stderr": str(exc)}
        return {
            "exitCode": result.returncode, "timedOut": False,
            "stdout": (result.stdout or "")[:MAX_OUTPUT_CHARS],
            "stderr": (result.stderr or "")[:MAX_OUTPUT_CHARS],
        }


class DockerSandbox:
    """Run the command in a throwaway container with the project mounted.

    Network off unless `network=True`; `--memory`/`--cpus` map to Docker's
    own flags when given. The container shell is `sh -lc` so the model's
    command language stays the familiar one.
    """

    def __init__(self, image: str = "python:3.12-slim", *, network: bool = False,
                 memory: Optional[str] = None, cpus: Optional[float] = None,
                 user: Optional[str] = None) -> None:
        self.image = image
        self.network = network
        self.memory = memory
        self.cpus = cpus
        self.user = user

    def argv(self, command: str, cwd: Path) -> list:
        argv = ["docker", "run", "--rm"]
        if not self.network:
            argv.append("--network=none")
        if self.memory:
            argv += ["--memory", str(self.memory)]
        if self.cpus:
            argv += ["--cpus", str(self.cpus)]
        if self.user:
            argv += ["--user", str(self.user)]
        argv += ["-v", "%s:/workspace" % Path(cwd).resolve(),
                 "-w", "/workspace", self.image, "sh", "-lc", command]
        return argv

    def run(self, command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]:
        if shutil.which("docker") is None:
            raise CircuitFlowError(
                "sandbox='docker' needs Docker on PATH (or use sandbox='local')")
        try:
            result = subprocess.run(
                self.argv(command, cwd), capture_output=True, text=True,
                timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"exitCode": None, "timedOut": True, "stdout": "",
                    "stderr": "timed out after %ss" % timeout}
        except OSError as exc:
            return {"exitCode": None, "timedOut": False, "stdout": "", "stderr": str(exc)}
        return {
            "exitCode": result.returncode, "timedOut": False,
            "stdout": (result.stdout or "")[:MAX_OUTPUT_CHARS],
            "stderr": (result.stderr or "")[:MAX_OUTPUT_CHARS],
        }


def resolve_sandbox(spec: Any) -> Any:
    """A sandbox spec -> a backend object with `.run(command, cwd, timeout)`.

    None/`"local"` → LocalSandbox; `"docker"` or `{"docker": {...}}` /
    `{"image": …, "network": …}` → DockerSandbox; any object with a
    `run` method passes through (your microVM/remote executor).
    """
    if spec is None or spec == "local":
        return LocalSandbox()
    if spec == "docker":
        return DockerSandbox()
    if isinstance(spec, dict):
        options = dict(spec.get("docker") or spec)
        options.pop("docker", None)
        known = {"image", "network", "memory", "cpus", "user"}
        unknown = set(options) - known
        if unknown:
            raise CircuitFlowError(
                "unknown sandbox option(s) %s — known: %s"
                % (sorted(unknown), sorted(known)))
        return DockerSandbox(**options)
    if hasattr(spec, "run"):
        return spec
    raise CircuitFlowError(
        "sandbox must be 'local', 'docker', a dict of Docker options, or an "
        "object with run(command, cwd, timeout) — got %r" % (spec,))


__all__ = ["LocalSandbox", "DockerSandbox", "resolve_sandbox"]
