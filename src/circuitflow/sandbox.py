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


# ── OS-native backends ────────────────────────────────────────────────────

def _os_result(proc_result, timeout_note=None):
    return {
        "exitCode": proc_result.returncode, "timedOut": False,
        "stdout": (proc_result.stdout or "")[:MAX_OUTPUT_CHARS],
        "stderr": (proc_result.stderr or "")[:MAX_OUTPUT_CHARS],
    }


class SeatbeltSandbox:
    """macOS Seatbelt via `sandbox-exec`: project-confined writes.

    The profile allows the default policy, denies the network (unless
    `network=True`), and denies file writes everywhere except the
    project folder (and /dev, so redirects to /dev/null keep working).
    Reads are not confined — this contains writes and network, which
    is the honest claim for Seatbelt from a shell. macOS only.
    """

    def __init__(self, *, network: bool = False) -> None:
        self.network = network

    def profile(self, cwd: Path) -> str:
        real = str(Path(cwd).resolve())
        lines = ["(version 1)", "(allow default)"]
        if not self.network:
            lines.append("(deny network*)")
        lines.append('(deny file-write* (require-not (subpath "%s")))' % real)
        lines.append('(allow file-write* (subpath "/dev"))')
        return "\n".join(lines) + "\n"

    def run(self, command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]:
        import sys as _sys
        import tempfile

        if _sys.platform != "darwin":
            raise CircuitFlowError(
                "the seatbelt sandbox runs on macOS only (this is %s) — "
                "use sandbox='auto' for this platform's backend" % _sys.platform)
        exe = shutil.which("sandbox-exec")
        if exe is None:
            raise CircuitFlowError("sandbox-exec not found on this macOS install")
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".sb", delete=False, encoding="utf-8")
        try:
            handle.write(self.profile(cwd))
            handle.close()
            try:
                result = subprocess.run(
                    [exe, "-f", handle.name, "sh", "-lc", command],
                    cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                return {"exitCode": None, "timedOut": True, "stdout": "",
                        "stderr": "timed out after %ss" % timeout}
            except OSError as exc:
                return {"exitCode": None, "timedOut": False, "stdout": "", "stderr": str(exc)}
            return _os_result(result)
        finally:
            try:
                Path(handle.name).unlink()
            except OSError:
                pass


class BubblewrapSandbox:
    """Linux bubblewrap: read-only root, project bind-mounted read-write.

    `--unshare-net` unless `network=True`; /tmp is a private tmpfs.
    Needs `bwrap` on PATH (apt/dnf: bubblewrap). Linux only.
    """

    def __init__(self, *, network: bool = False) -> None:
        self.network = network

    def argv(self, command: str, cwd: Path) -> list:
        root = str(Path(cwd).resolve())
        argv = ["bwrap", "--die-with-parent",
                "--ro-bind", "/", "/",
                "--bind", root, root,
                "--tmpfs", "/tmp",
                "--dev", "/dev", "--proc", "/proc"]
        if not self.network:
            argv.append("--unshare-net")
        argv += ["--", "sh", "-lc", command]
        return argv

    def run(self, command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]:
        import sys as _sys

        if not _sys.platform.startswith("linux"):
            raise CircuitFlowError(
                "the bubblewrap sandbox runs on Linux only (this is %s) — "
                "use sandbox='auto' for this platform's backend" % _sys.platform)
        if shutil.which("bwrap") is None:
            raise CircuitFlowError(
                "sandbox='bwrap' needs bubblewrap on PATH "
                "(apt install bubblewrap / dnf install bubblewrap)")
        try:
            result = subprocess.run(
                self.argv(command, cwd), cwd=str(cwd), capture_output=True,
                text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"exitCode": None, "timedOut": True, "stdout": "",
                    "stderr": "timed out after %ss" % timeout}
        except OSError as exc:
            return {"exitCode": None, "timedOut": False, "stdout": "", "stderr": str(exc)}
        return _os_result(result)


class WindowsJobSandbox:
    """Windows Job Objects: process-tree, memory and lifetime limits.

    Containment here is about processes, not the filesystem or network:
    the job caps active processes and (optionally) committed memory,
    and closing the job kills the tree when the command ends or times
    out. Labelled as exactly that — if you need filesystem/network
    isolation on Windows, use DockerSandbox. Windows only.
    """

    def __init__(self, *, memory_mb: Optional[int] = None,
                 max_processes: Optional[int] = None, network: bool = True) -> None:
        self.memory_mb = memory_mb
        self.max_processes = max_processes
        # Accepted for spec symmetry; Job Objects cannot sever networking.
        self.network = network

    def run(self, command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]:
        import sys as _sys

        if _sys.platform != "win32":
            raise CircuitFlowError(
                "the windows job sandbox runs on Windows only (this is %s) — "
                "use sandbox='auto' for this platform's backend" % _sys.platform)
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]

        class _BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_ulong),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_ulong),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_ulong),
                ("SchedulingClass", ctypes.c_ulong),
            ]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise CircuitFlowError("windows job sandbox: CreateJobObjectW failed")
        try:
            info = _BasicLimit()
            LIMIT_ACTIVE_PROCESS = 0x00000008
            LIMIT_JOB_MEMORY = 0x00000100
            LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
            info.LimitFlags = LIMIT_KILL_ON_JOB_CLOSE
            if self.max_processes:
                info.LimitFlags |= LIMIT_ACTIVE_PROCESS
                info.ActiveProcessLimit = int(self.max_processes)
            if self.memory_mb:
                info.LimitFlags |= LIMIT_JOB_MEMORY
                info.JobMemoryLimit = int(self.memory_mb) * 1024 * 1024  # type: ignore[attr-defined]
            if not kernel32.SetInformationJobObject(job, 2, ctypes.byref(info), ctypes.sizeof(info)):
                raise CircuitFlowError("windows job sandbox: SetInformationJobObject failed")
            proc = subprocess.Popen(
                command, shell=True, cwd=str(cwd),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            kernel32.AssignProcessToJobObject(job, proc._handle)  # noqa: SLF001
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
                return {"exitCode": proc.returncode, "timedOut": False,
                        "stdout": (stdout or "")[:MAX_OUTPUT_CHARS],
                        "stderr": (stderr or "")[:MAX_OUTPUT_CHARS]}
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                return {"exitCode": None, "timedOut": True, "stdout": "",
                        "stderr": "timed out after %ss" % timeout}
        finally:
            kernel32.CloseHandle(job)


class SystemdSandbox:
    """Linux servers/VMs via `systemd-run --user --scope`.

    PrivateTmp, ProtectSystem=strict with only the project folder
    writable, PrivateNetwork unless `network=True`, optional
    MemoryMax/CPUQuota. Needs a systemd user session on the host —
    the normal case on a Linux server or CI runner; in a container
    without systemd this backend is unavailable and `auto` moves on.
    """

    def __init__(self, *, network: bool = False, memory: Optional[str] = None,
                 cpus: Optional[float] = None) -> None:
        self.network = network
        self.memory = memory
        self.cpus = cpus

    def argv(self, command: str, cwd: Path) -> list:
        root = str(Path(cwd).resolve())
        argv = ["systemd-run", "--user", "--scope",
                "-p", "PrivateTmp=yes",
                "-p", "ProtectSystem=strict",
                "-p", "ReadWritePaths=" + root,
                "--working-directory=" + root]
        if not self.network:
            argv += ["-p", "PrivateNetwork=yes"]
        if self.memory:
            argv += ["-p", "MemoryMax=" + str(self.memory)]
        if self.cpus:
            argv += ["-p", "CPUQuota=%s%%" % int(float(self.cpus) * 100)]
        argv += ["sh", "-lc", command]
        return argv

    def run(self, command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]:
        import sys as _sys

        if not _sys.platform.startswith("linux"):
            raise CircuitFlowError(
                "the systemd sandbox runs on Linux only (this is %s) — "
                "use sandbox='auto' for this platform's backend" % _sys.platform)
        if shutil.which("systemd-run") is None:
            raise CircuitFlowError(
                "sandbox='systemd' needs systemd-run on PATH (any systemd Linux host)")
        try:
            result = subprocess.run(
                self.argv(command, cwd), cwd=str(cwd), capture_output=True,
                text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"exitCode": None, "timedOut": True, "stdout": "",
                    "stderr": "timed out after %ss" % timeout}
        except OSError as exc:
            return {"exitCode": None, "timedOut": False, "stdout": "", "stderr": str(exc)}
        return _os_result(result)


def _auto_sandbox() -> Any:
    """This platform's OS sandbox, falling through whatever the host
    actually has — servers differ: a VM has systemd, a container may
    have docker but no user namespaces, a Mac mini has Seatbelt.
    Landing on the local shell logs a warning; explicit backend names
    never fall through silently."""
    import sys as _sys

    plat = _sys.platform
    if plat == "darwin":
        if shutil.which("sandbox-exec"):
            return SeatbeltSandbox()
    elif plat.startswith("linux"):
        if shutil.which("bwrap"):
            return BubblewrapSandbox()
        if shutil.which("systemd-run"):
            return SystemdSandbox()
        if shutil.which("docker"):
            return DockerSandbox()
    elif plat == "win32":
        return WindowsJobSandbox()
    _log.warning(
        "sandbox='auto': no OS sandbox backend found on this host (%s); "
        "falling back to the local shell — install bubblewrap, systemd, "
        "or docker for containment", plat)
    return LocalSandbox()



_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".circuitflow"}


class ServiceSandbox:
    """Run shell commands on a sandbox *service* over HTTP.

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
    """

    def __init__(self, endpoint: Optional[str] = None, *,
                 token: Optional[str] = None, token_env: Optional[str] = None,
                 network: bool = False, max_bytes: int = 25_000_000) -> None:
        self.endpoint = endpoint
        self.token = token
        self.token_env = token_env
        self.network = network
        self.max_bytes = int(max_bytes)

    def _snapshot(self, cwd: Path) -> Dict[str, bytes]:
        import base64

        files: Dict[str, bytes] = {}
        total = 0
        root = Path(cwd).resolve()
        for current, dirs, names in __import__("os").walk(root):
            dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
            for name in names:
                path = Path(current) / name
                try:
                    data = path.read_bytes()
                except OSError:
                    continue
                total += len(data)
                if total > self.max_bytes:
                    raise CircuitFlowError(
                        "service sandbox snapshot exceeds max_bytes=%d "
                        "(project too large to upload)" % self.max_bytes)
                files[str(path.relative_to(root))] = data
        return files

    def run(self, command: str, cwd: Path, timeout: float = 120.0) -> Dict[str, Any]:
        import base64
        import os

        if not self.endpoint:
            raise CircuitFlowError(
                "ServiceSandbox needs an endpoint= URL (your sandbox service)")
        from .models.transport import request_json as _request_json

        files = self._snapshot(cwd)
        headers: Dict[str, str] = {}
        token = self.token or (os.environ.get(self.token_env) if self.token_env else None)
        if token:
            headers["Authorization"] = "Bearer " + token
        data = _request_json(
            self.endpoint,
            payload={"command": command, "timeout": timeout,
                     "network": self.network,
                     "files": {k: base64.b64encode(v).decode("ascii")
                               for k, v in files.items()}},
            headers=headers, timeout=float(timeout) + 30.0, model="sandbox-service")
        root = Path(cwd).resolve()
        for rel, encoded in (data.get("files") or {}).items():
            target = (root / rel).resolve()
            if root != target and root not in target.parents:
                raise CircuitFlowError(
                    "sandbox service returned a path outside the project: %r" % rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(base64.b64decode(encoded))
        return {
            "exitCode": data.get("exitCode"), "timedOut": bool(data.get("timedOut")),
            "stdout": str(data.get("stdout") or "")[:MAX_OUTPUT_CHARS],
            "stderr": str(data.get("stderr") or "")[:MAX_OUTPUT_CHARS],
        }


def _backend_with_options(backend: Any, options: Dict[str, Any]) -> Any:
    classes = {"seatbelt": SeatbeltSandbox, "macos": SeatbeltSandbox,
               "bwrap": BubblewrapSandbox, "bubblewrap": BubblewrapSandbox,
               "linux": BubblewrapSandbox, "systemd": SystemdSandbox,
               "windows-job": WindowsJobSandbox, "windows": WindowsJobSandbox,
               "job": WindowsJobSandbox, "docker": DockerSandbox,
               "local": LocalSandbox, "service": ServiceSandbox,
               "remote": ServiceSandbox}
    cls = classes.get(str(backend))
    if cls is None:
        raise CircuitFlowError("unknown sandbox backend %r" % (backend,))
    return cls(**options)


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
    if spec in ("auto", "sandboxed", "os"):
        return _auto_sandbox()
    if spec in ("seatbelt", "macos"):
        return SeatbeltSandbox()
    if spec in ("bwrap", "bubblewrap", "linux"):
        return BubblewrapSandbox()
    if spec == "systemd":
        return SystemdSandbox()
    if spec in ("service", "remote"):
        return ServiceSandbox()
    if spec in ("windows-job", "windows", "job"):
        return WindowsJobSandbox()
    if isinstance(spec, dict):
        backend = spec.get("backend")
        if backend is not None:
            options = {k: v for k, v in spec.items() if k != "backend"}
            return resolve_sandbox(backend) if not options else _backend_with_options(backend, options)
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
        "sandbox must be 'local', 'docker', 'auto' (this platform's OS sandbox), "
        "'seatbelt' (macOS), 'bwrap'/'systemd' (Linux), 'windows-job' (Windows), a dict of "
        "options, or an object with run(command, cwd, timeout) — got %r" % (spec,))


__all__ = ["LocalSandbox", "DockerSandbox", "SeatbeltSandbox",
           "BubblewrapSandbox", "WindowsJobSandbox", "SystemdSandbox",
           "ServiceSandbox", "resolve_sandbox"]
