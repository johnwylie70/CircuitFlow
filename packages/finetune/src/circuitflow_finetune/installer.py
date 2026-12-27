"""Detect and install what a training or serving target needs.

The library is easy to get started with: when a backend or runtime is missing
it installs the packages into the current Python environment (``pip`` or
``uv``), unless installation is disabled with
``CIRCUITFLOW_FINETUNE_NO_INSTALL=1``. Callers can also pre-install with
``circuitflow finetune install``.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from typing import Callable, Dict, List, Optional, Sequence

NO_INSTALL_ENV = "CIRCUITFLOW_FINETUNE_NO_INSTALL"
TORCH_CUDA_INDEX = "https://download.pytorch.org/whl/cu128"

#: packages per training backend
BACKEND_PACKAGES: Dict[str, List[str]] = {
    "mlx": ["mlx-lm"],
    "hf": ["torch", "transformers", "peft", "accelerate", "bitsandbytes"],
}

#: packages per serving runtime (ollama is a system binary)
RUNTIME_PACKAGES: Dict[str, List[str]] = {
    "mlx": ["mlx-lm"],
    "llamacpp": ["llama-cpp-python[server]"],
    "vllm": ["vllm"],
    "transformers": ["torch", "transformers", "peft", "accelerate"],
}

INSTALL_HINTS: Dict[str, str] = {
    "mlx": "pip install 'circuitflow[finetune-mlx]'",
    "hf": "pip install 'circuitflow[finetune-cuda]'",
    "llamacpp": "install llama.cpp (llama-server) or pip install 'llama-cpp-python[server]'",
    "vllm": "pip install vllm",
    "transformers": "pip install torch transformers peft accelerate",
    "ollama": "install Ollama from https://ollama.com",
}


class InstallError(RuntimeError):
    """A needed dependency could not be installed."""


def auto_install_enabled() -> bool:
    return os.environ.get(NO_INSTALL_ENV, "").strip().lower() not in ("1", "true", "yes", "on")


def _default_log(message: str) -> None:
    print("[finetune] %s" % message, file=sys.stderr, flush=True)


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _nvidia_present() -> bool:
    if shutil.which("nvidia-smi") is None:
        return False
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=5,
        )
        return result.returncode == 0 and bool(result.stdout.strip())
    except Exception:
        return False


def pip_install(
    packages: Sequence[str],
    *,
    python: Optional[str] = None,
    log: Optional[Callable[[str], None]] = None,
    index_url: Optional[str] = None,
) -> None:
    """Install packages into the current (or given) Python environment."""
    if not packages:
        return
    python = python or sys.executable
    log = log or _default_log
    args: List[str] = ["install"]
    if index_url:
        args += ["--index-url", index_url]
    args += list(packages)
    log("installing %s" % " ".join(packages))

    commands: List[List[str]] = []
    if shutil.which("uv"):
        commands.append(["uv", "pip", "install", "--python", python] + args[1:])
    commands.append([python, "-m", "pip"] + args)
    errors: List[str] = []
    for command in commands:
        try:
            result = subprocess.run(command, capture_output=True, text=True)
        except FileNotFoundError as exc:
            errors.append("%s: %s" % (command[0], exc))
            continue
        if result.returncode == 0:
            return
        errors.append("%s (exit %d): %s" % (" ".join(command[:3]), result.returncode, (result.stderr or result.stdout)[-800:]))
    raise InstallError("could not install %s:\n%s" % (", ".join(packages), "\n".join(errors)))


def preferred_backend_packages() -> tuple:
    """(backend name, packages) appropriate for this machine."""
    if sys.platform == "darwin":
        return "mlx", BACKEND_PACKAGES["mlx"]
    return "hf", list(BACKEND_PACKAGES["hf"])


def ensure_backend_deps(
    backend: str,
    *,
    available: Callable[[], bool],
    auto: Optional[bool] = None,
    log: Optional[Callable[[str], None]] = None,
) -> List[str]:
    """Make ``backend`` importable, installing its packages if needed.

    Returns the list of packages installed (empty when already available).
    """
    if available():
        return []
    enabled = auto_install_enabled() if auto is None else bool(auto)
    packages = BACKEND_PACKAGES.get(backend)
    if packages is None:
        raise InstallError("unknown backend %r" % backend)
    if not enabled:
        raise InstallError(
            "backend %r is not installed and auto-install is disabled (%s=1): %s"
            % (backend, NO_INSTALL_ENV, INSTALL_HINTS.get(backend, ""))
        )
    log = log or _default_log
    if backend == "hf" and not _has_module("torch") and sys.platform != "darwin" and _nvidia_present():
        # Windows/Linux with an NVIDIA GPU: install the CUDA build of torch.
        pip_install(["torch"], log=log, index_url=TORCH_CUDA_INDEX)
        packages = [package for package in packages if package != "torch"]
    if packages:
        pip_install(packages, log=log)
    if not available():
        raise InstallError(
            "installed %s but backend %r still is not importable in this interpreter (restart may be needed)"
            % (", ".join(packages + (["torch"] if backend == "hf" else [])), backend)
        )
    return list(packages)


def llama_server_available() -> bool:
    return shutil.which("llama-server") is not None


def llamacpp_python_available() -> bool:
    return _has_module("llama_cpp")


def ensure_llamacpp(*, auto: Optional[bool] = None, log: Optional[Callable[[str], None]] = None) -> List[str]:
    if llama_server_available() or llamacpp_python_available():
        return []
    enabled = auto_install_enabled() if auto is None else bool(auto)
    if not enabled:
        raise InstallError("llama.cpp is not installed and auto-install is disabled: %s" % INSTALL_HINTS["llamacpp"])
    pip_install(RUNTIME_PACKAGES["llamacpp"], log=log or _default_log)
    if not (llama_server_available() or llamacpp_python_available()):
        raise InstallError("installed llama-cpp-python but it is not importable in this interpreter")
    return list(RUNTIME_PACKAGES["llamacpp"])


def ensure_ollama(*, auto: Optional[bool] = None, log: Optional[Callable[[str], None]] = None) -> List[str]:
    if shutil.which("ollama") is not None:
        return []
    enabled = auto_install_enabled() if auto is None else bool(auto)
    if not enabled:
        raise InstallError("ollama is not installed and auto-install is disabled: %s" % INSTALL_HINTS["ollama"])
    log = log or _default_log
    if sys.platform == "darwin" and shutil.which("brew"):
        log("installing ollama with Homebrew")
        result = subprocess.run(["brew", "install", "ollama"], capture_output=True, text=True)
        if result.returncode != 0:
            raise InstallError("brew install ollama failed: %s" % (result.stderr or result.stdout)[-800:])
    else:
        raise InstallError(
            "Ollama is a system application and cannot be installed silently on this platform — %s"
            % INSTALL_HINTS["ollama"]
        )
    return ["ollama"]


def ensure_serving_runtime(
    runtime: str,
    *,
    available: Callable[[], bool],
    auto: Optional[bool] = None,
    log: Optional[Callable[[str], None]] = None,
) -> List[str]:
    """Make a serving runtime available, installing it when needed."""
    if available():
        return []
    if runtime == "custom":
        return []
    enabled = auto_install_enabled() if auto is None else bool(auto)
    if runtime == "llamacpp":
        return ensure_llamacpp(auto=enabled, log=log)
    if runtime == "ollama":
        return ensure_ollama(auto=enabled, log=log)
    packages = RUNTIME_PACKAGES.get(runtime)
    if packages is None:
        raise InstallError("unknown serving runtime %r" % runtime)
    if not enabled:
        raise InstallError(
            "serving runtime %r is not installed and auto-install is disabled: %s"
            % (runtime, INSTALL_HINTS.get(runtime, ""))
        )
    pip_install(packages, log=log or _default_log)
    if not available():
        raise InstallError("installed %s but runtime %r still is not available" % (", ".join(packages), runtime))
    return list(packages)


def ensure_package(module: str, package: str, *, auto: Optional[bool] = None, log: Optional[Callable[[str], None]] = None) -> bool:
    """Make an optional module importable (for example pypdf for PDFs)."""
    if _has_module(module):
        return False
    enabled = auto_install_enabled() if auto is None else bool(auto)
    if not enabled:
        raise ImportError("%s is needed: pip install %s" % (module, package))
    pip_install([package], log=log or _default_log)
    if not _has_module(module):
        raise ImportError("installed %s but %s is still not importable" % (package, module))
    return True


def recommended_install_plan() -> Dict[str, List[str]]:
    """What this machine needs for training and serving, for display or install."""
    plan: Dict[str, List[str]] = {}
    if sys.platform == "darwin":
        plan["train (mlx)"] = list(BACKEND_PACKAGES["mlx"])
    else:
        plan["train (hf)"] = list(BACKEND_PACKAGES["hf"])
        if sys.platform.startswith("linux") and _nvidia_present() and _has_module("torch"):
            plan["optional (qlora)"] = ["bitsandbytes"]
    plan["serve (llama.cpp)"] = list(RUNTIME_PACKAGES["llamacpp"])
    return plan
