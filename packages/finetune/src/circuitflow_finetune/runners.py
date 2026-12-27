"""Runners: execute a training bundle on the target's compute.

All runners share one interface and one bundle. ``local`` runs in this
process; ``ssh`` copies the bundle to a GPU box and runs the trainer there;
``slurm`` submits an sbatch job; ``kubernetes`` creates a Job; ``circuit``
submits through a configured Circuit Cluster command (the cluster CLI/API
contract is environment-specific).
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

EventFn = Callable[[Mapping[str, Any]], None]

_TRAINER = "python3 -m circuitflow_finetune.trainer --bundle {bundle} --json"


class RunnerError(RuntimeError):
    pass


class Runner:
    name = "base"

    def run(self, bundle_dir: Any, *, backend: Any = None, on_event: Optional[EventFn] = None) -> Dict[str, Any]:
        raise NotImplementedError


def _emit_stream(process: Optional[Any], on_event: Optional[EventFn]) -> None:
    """Forward trainer NDJSON events (and plain log lines) to on_event."""
    if process is None or process.stdout is None:
        return
    for raw in process.stdout:
        line = raw.rstrip("\n")
        if not line:
            continue
        try:
            event = json.loads(line)
            if isinstance(event, dict) and "stage" in event:
                if on_event is not None:
                    on_event(event)
                continue
        except json.JSONDecodeError:
            pass
        if on_event is not None:
            on_event({"stage": "log", "line": line})


class LocalRunner(Runner):
    name = "local"

    def run(self, bundle_dir: Any, *, backend: Any = None, on_event: Optional[EventFn] = None) -> Dict[str, Any]:
        from .trainer import train_bundle

        return train_bundle(bundle_dir, backend=backend, on_event=on_event)


def _tar_bundle(bundle: Path) -> Path:
    archive = Path(tempfile.mkstemp(prefix="cf-ft-", suffix=".tar.gz")[1])
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(bundle, arcname=bundle.name)
    return archive


def _run(cmd: List[str], *, on_event: Optional[EventFn] = None, input_text: Optional[str] = None) -> int:
    process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        stdin=subprocess.PIPE if input_text is not None else None,
    )
    if input_text is not None and process.stdin is not None:
        process.stdin.write(input_text)
        process.stdin.close()
    _emit_stream(process, on_event)
    return process.wait()


def _read_report(bundle: Path) -> Dict[str, Any]:
    path = bundle / "outputs" / "report.json"
    if not path.exists():
        raise RunnerError("training finished but no outputs/report.json in %s" % bundle)
    return json.loads(path.read_text(encoding="utf-8"))


class SshRunner(Runner):
    """Copy the bundle to any GPU box, train there, fetch the outputs back."""

    name = "ssh"

    def __init__(self, host: str, *, user: Optional[str] = None, port: int = 22,
                 remote_dir: str = "/tmp/circuitflow-finetune", python: str = "python3",
                 bootstrap: bool = True, **_: Any) -> None:
        if not host:
            raise ValueError("ssh target needs a host, e.g. target='ssh://user@gpu-box'")
        self.host = host
        self.user = user
        self.port = port
        self.remote_dir = remote_dir.rstrip("/")
        self.python = python
        self.bootstrap = bool(bootstrap)

    @classmethod
    def from_target(cls, target: str, **options: Any) -> "SshRunner":
        spec = target[len("ssh://"):] if target.startswith("ssh://") else ""
        user = None
        host = spec
        if "@" in spec:
            user, host = spec.split("@", 1)
        return cls(host, user=user, **options)

    def _ssh(self, command: str) -> List[str]:
        dest = ("%s@%s" % (self.user, self.host)) if self.user else self.host
        return ["ssh", "-p", str(self.port), dest, command]

    def _scp(self, *args: str) -> List[str]:
        return ["scp", "-P", str(self.port), *args]

    def _capture(self, command: str) -> subprocess.CompletedProcess:
        return subprocess.run(self._ssh(command), capture_output=True, text=True)

    def _remote_has_package(self) -> bool:
        probe = subprocess.run(self._ssh("%s -c \"import circuitflow_finetune\"" % self.python),
                               capture_output=True, text=True)
        return probe.returncode == 0

    def _bootstrap_remote(self, on_event: Optional[EventFn]) -> None:
        """Create a venv on the remote, install this package and its backend."""
        if on_event:
            on_event({"stage": "setup", "message": "bootstrapping remote environment on %s" % self.host})
        system_py = None
        for candidate in ("python3", "python", "py -3"):
            probe = self._capture("%s --version" % candidate)
            if probe.returncode == 0:
                system_py = candidate
                break
        if system_py is None:
            raise RunnerError("no python interpreter found on %s to bootstrap" % self.host)
        pkg_root = Path(__file__).resolve().parents[2]
        workdir = Path(tempfile.mkdtemp(prefix="cf-ft-boot-"))
        pkg_tar = workdir / "finetune-pkg.tar.gz"
        with tarfile.open(pkg_tar, "w:gz") as tar:
            tar.add(pkg_root, arcname="finetune")
        bootstrap_py = workdir / "bootstrap_remote.py"
        bootstrap_py.write_text(
            "import os, subprocess, sys, tarfile\n"
            "remote, pkg_tar = sys.argv[1], sys.argv[2]\n"
            "os.makedirs(remote, exist_ok=True)\n"
            "with tarfile.open(pkg_tar) as t: t.extractall(remote)\n"
            "venv = os.path.join(remote, 'venv')\n"
            "if not os.path.exists(venv): subprocess.check_call([sys.executable, '-m', 'venv', venv])\n"
            "bindir = 'Scripts' if os.name == 'nt' else 'bin'\n"
            "py = os.path.join(venv, bindir, 'python.exe' if os.name == 'nt' else 'python')\n"
            "subprocess.check_call([py, '-m', 'pip', 'install', '-q', '--upgrade', 'pip', 'setuptools', 'wheel'])\n"
            "subprocess.check_call([py, '-m', 'pip', 'install', '-q', os.path.join(remote, 'finetune')])\n"
            "subprocess.check_call([py, '-c', 'from circuitflow_finetune import choose_backend; choose_backend()'])\n"
            "print('REMOTE_PYTHON=' + py, flush=True)\n",
            encoding="utf-8",
        )
        dest = ("%s@%s" % (self.user, self.host)) if self.user else self.host
        self._capture("%s -c \"import os; os.makedirs('%s', exist_ok=True)\"" % (system_py, self.remote_dir))
        remote_pkg = "%s/finetune-pkg.tar.gz" % self.remote_dir
        code = _run(self._scp(str(pkg_tar), "%s:%s" % (dest, remote_pkg)), on_event=on_event)
        if code == 0:
            code = _run(self._scp(str(bootstrap_py), "%s:%s/bootstrap_remote.py" % (dest, self.remote_dir)), on_event=on_event)
        result = self._capture("%s %s/bootstrap_remote.py %s %s" % (
            system_py, self.remote_dir, self.remote_dir, remote_pkg)) if code == 0 else None
        if result is None or result.returncode != 0:
            tail = (result.stdout + result.stderr)[-1000:] if result is not None else "upload failed"
            raise RunnerError("remote bootstrap failed: %s" % tail)
        for line in result.stdout.splitlines():
            if line.startswith("REMOTE_PYTHON="):
                self.python = line.split("=", 1)[1].strip()
                break
        else:
            raise RunnerError("remote bootstrap did not report a python: %s" % result.stdout[-500:])
        if on_event:
            on_event({"stage": "setup", "message": "remote ready (%s)" % self.python})

    def run(self, bundle_dir: Any, *, backend: Any = None, on_event: Optional[EventFn] = None) -> Dict[str, Any]:
        for binary in ("ssh", "scp", "tar"):
            if shutil.which(binary) is None:
                raise RunnerError("ssh runner needs %s on PATH" % binary)
        bundle = Path(bundle_dir)
        name = bundle.name
        dest = ("%s@%s" % (self.user, self.host)) if self.user else self.host
        workdir = Path(tempfile.mkdtemp(prefix="cf-ft-ssh-"))
        archive = _tar_bundle(bundle)
        unpack_py = workdir / "unpack.py"
        unpack_py.write_text(
            "import os, sys, tarfile\n"
            "archive, dest = sys.argv[1], sys.argv[2]\n"
            "os.makedirs(dest, exist_ok=True)\n"
            "with tarfile.open(archive) as t: t.extractall(dest)\n",
            encoding="utf-8",
        )
        try:
            if not self._remote_has_package():
                if not self.bootstrap:
                    raise RunnerError(
                        "remote %s has no circuitflow_finetune installed; pass bootstrap=True or install it there"
                        % self.host
                    )
                self._bootstrap_remote(on_event)
            self._capture("%s -c \"import os; os.makedirs('%s', exist_ok=True)\"" % (self.python, self.remote_dir))
            if on_event:
                on_event({"stage": "setup", "message": "uploading bundle to %s" % self.host})
            remote = "%s/%s" % (self.remote_dir, name)
            code = _run(self._scp(str(archive), "%s:%s.tar.gz" % (dest, remote)), on_event=on_event)
            if code == 0:
                code = _run(self._scp(str(unpack_py), "%s:%s/unpack.py" % (dest, self.remote_dir)), on_event=on_event)
            if code != 0:
                raise RunnerError("scp upload failed (%d)" % code)
            code = _run(
                self._ssh("%s %s/unpack.py %s.tar.gz %s" % (
                    self.python, self.remote_dir, remote, self.remote_dir)),
                on_event=on_event,
            )
            if code != 0:
                raise RunnerError("remote unpack failed (%d)" % code)
            train_cmd = "%s -m circuitflow_finetune.trainer --bundle %s --json" % (self.python, remote)
            code = _run(self._ssh(train_cmd), on_event=on_event)
            if code != 0:
                raise RunnerError("remote training failed (%d)" % code)
            (bundle / "outputs").mkdir(parents=True, exist_ok=True)
            code = _run(self._scp("-r", "%s:%s/outputs/." % (dest, remote), str(bundle / "outputs")), on_event=on_event)
            if code != 0:
                raise RunnerError("fetching trained outputs failed (%d)" % code)
            return _read_report(bundle)
        finally:
            archive.unlink(missing_ok=True)
            shutil.rmtree(workdir, ignore_errors=True)


class SlurmRunner(Runner):
    """Submit the trainer as an sbatch job on a shared filesystem."""

    name = "slurm"

    def __init__(self, *, partition: Optional[str] = None, account: Optional[str] = None,
                 gpus: int = 1, cpus: int = 8, mem: str = "48G", time: str = "01:00:00",
                 python: str = "python3", **_: Any) -> None:
        self.partition = partition
        self.account = account
        self.gpus = gpus
        self.cpus = cpus
        self.mem = mem
        self.time = time
        self.python = python

    def run(self, bundle_dir: Any, *, backend: Any = None, on_event: Optional[EventFn] = None) -> Dict[str, Any]:
        if shutil.which("sbatch") is None:
            raise RunnerError("slurm runner needs sbatch on PATH")
        bundle = Path(bundle_dir).resolve()
        log = bundle / "outputs" / "slurm.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        script = bundle / "outputs" / "train.sbatch"
        lines = [
            "#!/usr/bin/env bash",
            "#SBATCH --job-name=cf-ft-%s" % bundle.name,
            "#SBATCH --ntasks=1",
            "#SBATCH --cpus-per-task=%d" % self.cpus,
            "#SBATCH --gres=gpu:%d" % self.gpus,
            "#SBATCH --mem=%s" % self.mem,
            "#SBATCH --time=%s" % self.time,
            "#SBATCH --output=%s" % log,
        ]
        if self.partition:
            lines.append("#SBATCH --partition=%s" % self.partition)
        if self.account:
            lines.append("#SBATCH --account=%s" % self.account)
        lines += ["set -euo pipefail", "%s -m circuitflow_finetune.trainer --bundle %s --json" % (self.python, shlex.quote(str(bundle)))]
        script.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if on_event:
            on_event({"stage": "queue", "message": "sbatch %s" % script})
        code = _run(["sbatch", "--wait", str(script)], on_event=on_event)
        if code != 0:
            raise RunnerError("sbatch job failed (%d) — see %s" % (code, log))
        return _read_report(bundle)


class KubernetesRunner(Runner):
    """Create a Kubernetes Job from the bundle (shared PVC or copied via kubectl)."""

    name = "kubernetes"

    def __init__(self, *, image: str, namespace: str = "default", pvc: Optional[str] = None,
                 gpu_resource: str = "nvidia.com/gpu", gpus: int = 1, context: Optional[str] = None, **_: Any) -> None:
        if not image:
            raise ValueError("kubernetes target needs an image (the pinned trainer image)")
        self.image = image
        self.namespace = namespace
        self.pvc = pvc
        self.gpu_resource = gpu_resource
        self.gpus = gpus
        self.context = context

    def run(self, bundle_dir: Any, *, backend: Any = None, on_event: Optional[EventFn] = None) -> Dict[str, Any]:
        if shutil.which("kubectl") is None:
            raise RunnerError("kubernetes runner needs kubectl on PATH")
        bundle = Path(bundle_dir).resolve()
        if not self.pvc:
            raise RunnerError(
                "kubernetes runner needs pvc=<claim> with the bundle on a shared volume; "
                "point the job at the bundle path inside the claim"
            )
        job_name = "cf-ft-%s" % bundle.name.lower().replace("_", "-")[:40]
        manifest = {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": job_name, "namespace": self.namespace},
            "spec": {
                "backoffLimit": 0,
                "template": {
                    "metadata": {"labels": {"app": job_name}},
                    "spec": {
                        "restartPolicy": "Never",
                        "containers": [{
                            "name": "train",
                            "image": self.image,
                            "command": [sys.executable if False else "python3", "-m", "circuitflow_finetune.trainer",
                                        "--bundle", str(bundle), "--json"],
                            "resources": {"limits": {self.gpu_resource: self.gpus}},
                            "volumeMounts": [{"name": "work", "mountPath": str(bundle.parent)}],
                        }],
                        "volumes": [{"name": "work", "persistentVolumeClaim": {"claimName": self.pvc}}],
                    },
                },
            },
        }
        base = ["kubectl"]
        if self.context:
            base += ["--context", self.context]
        base += ["-n", self.namespace]
        code = _run(base + ["apply", "-f", "-"], input_text=json.dumps(manifest), on_event=on_event)
        if code != 0:
            raise RunnerError("kubectl apply failed (%d)" % code)
        code = _run(base + ["wait", "--for=condition=complete", "job/%s" % job_name, "--timeout=24h"], on_event=on_event)
        _run(base + ["logs", "-f", "job/%s" % job_name], on_event=on_event)
        if code != 0:
            raise RunnerError("kubernetes job failed (%d)" % code)
        return _read_report(bundle)


class CircuitRunner(Runner):
    """Submit through a Circuit Cluster's command (configured per environment)."""

    name = "circuit"

    def __init__(self, *, submit_cmd: Optional[str] = None, **_: Any) -> None:
        self.submit_cmd = submit_cmd or os.environ.get("CIRCUITFLOW_CLUSTER_SUBMIT")

    def run(self, bundle_dir: Any, *, backend: Any = None, on_event: Optional[EventFn] = None) -> Dict[str, Any]:
        if not self.submit_cmd:
            raise RunnerError(
                "no Circuit Cluster submit command configured: set CIRCUITFLOW_CLUSTER_SUBMIT "
                "or pass submit_cmd='...' — it receives {bundle} and runs the trainer there "
                "(python -m circuitflow_finetune.trainer --bundle {bundle})"
            )
        bundle = Path(bundle_dir).resolve()
        command = self.submit_cmd.replace("{bundle}", shlex.quote(str(bundle)))
        code = _run(["bash", "-lc", command], on_event=on_event)
        if code != 0:
            raise RunnerError("circuit submit command failed (%d)" % code)
        return _read_report(bundle)


_RUNNERS = {
    "local": LocalRunner,
    "ssh": SshRunner,
    "slurm": SlurmRunner,
    "kubernetes": KubernetesRunner,
    "circuit": CircuitRunner,
}


def get_runner(target: Any = "auto", **options: Any) -> Runner:
    """Resolve a target name/URI into a Runner."""
    if isinstance(target, Runner):
        return target
    target = "auto" if target in (None, "", "auto") else str(target)
    if target == "auto":
        return LocalRunner()
    if target.startswith("ssh://"):
        return SshRunner.from_target(target, **options)
    name = target.split(":", 1)[0]
    cls = _RUNNERS.get(name)
    if cls is None:
        raise ValueError("unknown target %r (choose from local, circuit, ssh://host, kubernetes, slurm)" % target)
    return cls(**options)


def register_runner(name: str, factory: Callable[..., Runner]) -> None:
    """Register a custom runner for ``target='<name>'`` (or subclass and pass it)."""
    _RUNNERS[name] = factory  # type: ignore[assignment]
