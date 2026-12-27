"""Local model servers: start, wait, point a binding at it, stop.

    from circuitflow_finetune import serve

    with serve("bundle", runtime="mlx") as server:
        predictor = http_predictor(server.base_url, server.model)
        job.evaluate(tuned_predictor=predictor)
    # server stopped

Runtimes are OpenAI-compatible so the rest of CircuitFlow (``models``,
``@agent``, ``http_predictor``) does not care which one is running. Swap the
runtime by stopping and starting another on the same port.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

RUNTIMES = ("mlx", "llamacpp", "vllm", "transformers", "ollama", "custom")

_READY_PATHS = {
    "mlx": "/v1/models",
    "llamacpp": "/health",
    "vllm": "/v1/models",
    "transformers": "/v1/models",
    "ollama": "/api/tags",
    "custom": "/v1/models",
}


class ServerError(RuntimeError):
    """A local model server failed to start, become ready, or stop."""


def _has_mlx() -> bool:
    return sys.platform == "darwin" and importlib.util.find_spec("mlx_lm") is not None


def runtime_available(runtime: str) -> bool:
    if runtime == "mlx":
        return _has_mlx()
    if runtime == "llamacpp":
        return shutil.which("llama-server") is not None or importlib.util.find_spec("llama_cpp") is not None
    if runtime == "vllm":
        return shutil.which("vllm") is not None
    if runtime == "transformers":
        return importlib.util.find_spec("torch") is not None and importlib.util.find_spec("transformers") is not None
    if runtime == "ollama":
        return shutil.which("ollama") is not None
    return False


def available_runtimes() -> List[str]:
    """Runtimes installed on this machine, in auto-preference order."""
    return [name for name in ("mlx", "vllm", "transformers", "llamacpp", "ollama") if runtime_available(name)]


def _ensure_runtime(runtime: str, *, auto_install: Optional[bool], log=None) -> None:
    from .installer import InstallError, ensure_serving_runtime

    try:
        ensure_serving_runtime(
            runtime, available=lambda: runtime_available(runtime), auto=auto_install, log=log,
        )
    except InstallError as exc:
        raise ServerError(
            "serving runtime %r is not available (%s)" % (runtime, exc)
        ) from exc
    if not runtime_available(runtime):
        raise ServerError("serving runtime %r is not available after install" % runtime)


def pick_runtime(
    preferred: str = "auto",
    *,
    auto_install: Optional[bool] = None,
    log=None,
    model: Optional[str] = None,
) -> str:
    if preferred and preferred != "auto":
        if preferred not in RUNTIMES:
            raise ValueError("unknown serving runtime %r (choose from %s)" % (preferred, ", ".join(RUNTIMES)))
        if preferred != "custom" and not runtime_available(preferred):
            _ensure_runtime(preferred, auto_install=auto_install, log=log)
        return preferred
    if model and str(model).lower().endswith(".gguf") and runtime_available("llamacpp"):
        return "llamacpp"
    available = available_runtimes()
    if available:
        return available[0]
    preferred_runtime = "mlx" if sys.platform == "darwin" else "transformers"
    _ensure_runtime(preferred_runtime, auto_install=auto_install, log=log)
    available = available_runtimes()
    if not available:
        raise ServerError("no local model runtime is available")
    return available[0]


def _install_hint(runtime: str) -> str:
    if runtime == "mlx":
        return "pip install 'circuitflow[finetune-mlx]'"
    if runtime == "llamacpp":
        return "install llama.cpp so llama-server is on PATH"
    if runtime == "vllm":
        return "pip install vllm"
    if runtime == "ollama":
        return "install Ollama"
    return "pass command=[...]"


def _free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def build_command(
    runtime: str,
    model: str,
    *,
    adapter: Optional[str] = None,
    host: str = "127.0.0.1",
    port: int = 8080,
    name: Optional[str] = None,
    extra_args: Sequence[str] = (),
    command: Optional[Sequence[str]] = None,
) -> List[str]:
    """The argv for a runtime's OpenAI-compatible server."""
    if runtime == "custom":
        if not command:
            raise ValueError("runtime='custom' needs command=[...]")
        return [str(part).replace("{model}", model).replace("{adapter}", adapter or "")
                .replace("{host}", host).replace("{port}", str(port)) for part in command]
    if runtime == "mlx":
        argv = [sys.executable, "-m", "mlx_lm", "server", "--model", model,
                "--host", host, "--port", str(port)]
        if adapter:
            argv += ["--adapter-path", adapter]
        return argv + list(extra_args)
    if runtime == "llamacpp":
        if shutil.which("llama-server") is not None:
            argv = ["llama-server", "-m", model, "--host", host, "--port", str(port)]
            if adapter:
                argv += ["--lora", adapter]
            return argv + list(extra_args)
        if importlib.util.find_spec("llama_cpp") is not None:
            if adapter:
                raise ServerError(
                    "llama-cpp-python's server does not take LoRA adapters; merge the adapter or use llama.cpp's llama-server"
                )
            return [sys.executable, "-m", "llama_cpp.server", "--model", model,
                    "--host", host, "--port", str(port)] + list(extra_args)
        raise ServerError("llama.cpp runtime is not installed")
    if runtime == "transformers":
        argv = [sys.executable, "-m", "circuitflow_finetune.hfserver", "--model", model,
                "--host", host, "--port", str(port)]
        if adapter:
            argv += ["--adapter", adapter]
        return argv + list(extra_args)
    if runtime == "vllm":
        served = name or "tuned"
        argv = ["vllm", "serve", model, "--host", host, "--port", str(port)]
        if adapter:
            argv += ["--enable-lora", "--lora-modules", "%s=%s" % (served, adapter)]
        return argv + list(extra_args)
    if runtime == "ollama":
        # Ollama runs as a daemon; `ollama create` builds the model from the
        # base + adapter, and the OpenAI-compatible endpoint is /v1.
        served = name or "circuitflow-tuned"
        argv = ["ollama", "create", served]
        if adapter:
            argv += ["-f", adapter]
        return argv + list(extra_args)
    raise ValueError("unknown serving runtime %r" % runtime)


class ModelServer:
    """A managed local OpenAI-compatible model server."""

    def __init__(
        self,
        model: str,
        *,
        adapter: Optional[str] = None,
        runtime: str = "auto",
        host: str = "127.0.0.1",
        port: Optional[int] = None,
        name: Optional[str] = None,
        timeout: float = 120.0,
        log_path: Optional[Any] = None,
        extra_args: Sequence[str] = (),
        command: Optional[Sequence[str]] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> None:
        self.model = str(model)
        self.adapter = str(adapter) if adapter else None
        self.runtime = pick_runtime(runtime, model=str(model)) if runtime != "custom" else "custom"
        self.host = host
        if port:
            self.port = int(port)
        elif self.runtime == "ollama":
            self.port = 11434
        else:
            self.port = _free_port(host)
        self.name = name or ("circuitflow-" + Path(str(model)).name.lower().replace("/", "-"))
        self.timeout = float(timeout)
        self.extra_args = list(extra_args)
        self.command = list(command) if command is not None else None
        self.env = dict(env or {})
        self._log_file = None
        self._log_path = Path(log_path) if log_path else None
        self.process: Optional[subprocess.Popen] = None
        self._owned = False

    # ------------------------------------------------------------ properties

    @property
    def base_url(self) -> str:
        return "http://%s:%d/v1" % (self.host, self.port)

    @property
    def served_model(self) -> str:
        """The model name to send in API requests."""
        if self.runtime == "mlx":
            return self.model  # mlx_lm.server routes by the loaded model id
        if self.runtime == "vllm" and self.adapter:
            return self.name
        if self.runtime == "ollama":
            return self.name
        return self.name if self.runtime == "custom" else self.name

    @property
    def log_text(self) -> str:
        if self._log_path and self._log_path.exists():
            return self._log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
        return ""

    def binding(self, binding: Optional[str] = None) -> Dict[str, Any]:
        """A CircuitFlow ``CONFIG["models"]`` entry pointing at this server."""
        return {"provider": "openai", "base_url": self.base_url, "model": self.served_model}

    def config(self, binding: Optional[str] = None) -> Dict[str, Any]:
        return {"models": {binding or self.name: self.binding(binding)}}

    # -------------------------------------------------------------- lifecycle

    def start(self) -> "ModelServer":
        if self.process is not None:
            return self
        cmd = build_command(
            self.runtime, self.model, adapter=self.adapter, host=self.host,
            port=self.port, name=self.name, extra_args=self.extra_args, command=self.command,
        )
        if self.runtime == "ollama":
            return self._start_ollama(cmd)
        if self._log_path is None:
            handle, path = tempfile.mkstemp(prefix="cf-serve-", suffix=".log")
            os.close(handle)
            self._log_path = Path(path)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_file = self._log_path.open("a", encoding="utf-8")
        env = dict(os.environ)
        env.update(self.env)
        kwargs: Dict[str, Any] = {}
        if os.name == "posix":
            kwargs["start_new_session"] = True
        try:
            self.process = subprocess.Popen(
                cmd, stdout=self._log_file, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, env=env, **kwargs,
            )
        except FileNotFoundError as exc:
            raise ServerError("runtime %r command not found: %s" % (self.runtime, cmd[0])) from exc
        self._owned = True
        try:
            self._wait_ready()
        except Exception:
            self._terminate()
            self.process = None
            self._owned = False
            raise
        return self

    def _start_ollama(self, argv: List[str]) -> "ModelServer":
        # Make sure the daemon answers; start it if not.
        if not self._probe_ready(timeout=1.0):
            log = self._log_path or Path(tempfile.mkstemp(prefix="cf-ollama-", suffix=".log")[1])
            self._log_path = log
            self._log_file = log.open("a", encoding="utf-8")
            self.process = subprocess.Popen(
                ["ollama", "serve"], stdout=self._log_file, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            )
            self._owned = True
            self._wait_ready()
        if self.adapter:
            completed = subprocess.run(argv, capture_output=True, text=True)
            if completed.returncode != 0:
                raise ServerError("ollama create failed: %s" % (completed.stderr or completed.stdout)[-500:])
        self._wait_ready()
        return self

    def _ready_url(self) -> str:
        return "http://%s:%d%s" % (self.host, self.port, _READY_PATHS.get(self.runtime, "/v1/models"))

    def _probe_ready(self, timeout: float = 1.0) -> bool:
        try:
            with urllib.request.urlopen(self._ready_url(), timeout=timeout) as response:
                return 200 <= int(response.status) < 300
        except Exception:
            return False

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + self.timeout
        last_error: Optional[Exception] = None
        while time.monotonic() < deadline:
            if self.process is not None:
                code = self.process.poll()
                if code is not None:
                    raise ServerError(
                        "server process exited (%s) before becoming ready\n%s" % (code, self.log_text[-1500:])
                    )
            try:
                with urllib.request.urlopen(self._ready_url(), timeout=2.0) as response:
                    if 200 <= int(response.status) < 300:
                        return
            except Exception as exc:  # not up yet
                last_error = exc
            time.sleep(0.25)
        raise ServerError("server did not become ready within %.0fs (%s)" % (self.timeout, last_error))

    def stop(self) -> None:
        if self.runtime == "ollama":
            if self.adapter and shutil.which("ollama"):
                subprocess.run(["ollama", "stop", self.name], capture_output=True)
            if self.process is not None and self._owned:
                self._terminate()
            self.process = None
            self._owned = False
            return
        if self.process is None:
            return
        if self._owned:
            self._terminate()
        self.process = None
        self._owned = False

    def _terminate(self) -> None:
        assert self.process is not None
        process = self.process
        try:
            if os.name == "posix":
                try:
                    os.killpg(os.getpgid(process.pid), signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    process.terminate()
            else:
                process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        except ProcessLookupError:
            pass
        finally:
            if self._log_file is not None:
                self._log_file.close()
                self._log_file = None

    def __enter__(self) -> "ModelServer":
        return self.start()

    def __exit__(self, *exc_info: Any) -> None:
        self.stop()


def serve(model: str, *, runtime: str = "auto", adapter: Optional[str] = None, **options: Any) -> ModelServer:
    """Create a local model server (call ``.start()`` or use ``with serve(...)``)."""
    return ModelServer(model, runtime=runtime, adapter=adapter, **options)


@contextlib.contextmanager
def running(server: ModelServer):
    """Start a server, yield it, always stop it."""
    server.start()
    try:
        yield server
    finally:
        server.stop()
