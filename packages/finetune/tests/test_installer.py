"""Tests for auto-detection and package installation."""

from __future__ import annotations

import pytest

from circuitflow_finetune import (
    BackendUnavailable,
    HFBackend,
    InstallError,
    MLXBackend,
    auto_install_enabled,
    choose_backend,
    ensure_backend_deps,
    ensure_llamacpp,
    ensure_ollama,
    ensure_package,
    ensure_serving_runtime,
    pip_install,
    recommended_install_plan,
)
from circuitflow_finetune import installer


def test_conftest_disables_auto_install_by_default():
    assert auto_install_enabled() is False


def test_disabled_install_raises_with_hint(monkeypatch):
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)
    with pytest.raises(InstallError, match="auto-install is disabled"):
        ensure_backend_deps("mlx", available=lambda: False)
    with pytest.raises(InstallError, match="auto-install is disabled"):
        ensure_serving_runtime("mlx", available=lambda: False)
    with pytest.raises(InstallError, match="auto-install is disabled"):
        ensure_llamacpp()
    with pytest.raises(InstallError, match="auto-install is disabled"):
        ensure_ollama()


def test_ensure_backend_installs_once_and_reports_packages(monkeypatch):
    calls = []
    state = {"installed": False}

    def fake_pip(packages, **kwargs):
        calls.append(list(packages))
        state["installed"] = True
        if kwargs.get("log"):
            kwargs["log"]("installing " + " ".join(packages))

    monkeypatch.setattr(installer, "pip_install", fake_pip)
    logs = []
    installed = ensure_backend_deps("mlx", available=lambda: state["installed"], auto=True, log=logs.append)
    assert installed == ["mlx-lm"]
    assert calls == [["mlx-lm"]]
    assert logs and "installing mlx-lm" in logs[0]
    # already available: no second install
    assert ensure_backend_deps("mlx", available=lambda: True, auto=True) == []
    assert len(calls) == 1


def test_ensure_backend_install_failure_when_still_missing(monkeypatch):
    monkeypatch.setattr(installer, "pip_install", lambda *a, **k: None)
    with pytest.raises(InstallError, match="still is not importable"):
        ensure_backend_deps("hf", available=lambda: False, auto=True)


def test_ensure_serving_runtime_llamacpp_uses_pip_when_no_binary(monkeypatch):
    calls = []
    state = {"installed": False}

    def fake_pip(packages, **kwargs):
        calls.append(list(packages))
        state["installed"] = True

    monkeypatch.setattr(installer, "pip_install", fake_pip)
    monkeypatch.setattr(installer, "llama_server_available", lambda: False)
    monkeypatch.setattr(installer, "llamacpp_python_available", lambda: state["installed"])
    installed = ensure_serving_runtime("llamacpp", available=lambda: installer.llama_server_available() or installer.llamacpp_python_available(), auto=True)
    assert installed == ["llama-cpp-python[server]"]
    assert calls == [["llama-cpp-python[server]"]]


def test_ensure_package_installs_optional_module(monkeypatch):
    calls = []
    state = {"installed": False}
    monkeypatch.setattr(installer, "_has_module", lambda name: state["installed"])
    monkeypatch.setattr(installer, "pip_install", lambda packages, **kwargs: (calls.append(list(packages)), state.update(installed=True)))
    assert ensure_package("pypdf", "pypdf", auto=True) is True
    assert calls == [["pypdf"]]
    assert ensure_package("pypdf", "pypdf", auto=True) is False


def test_hf_install_uses_cuda_index_on_nvidia(monkeypatch):
    calls = []
    state = {"installed": False}

    def fake_pip(packages, **kwargs):
        calls.append((list(packages), kwargs.get("index_url")))
        state["installed"] = True

    monkeypatch.setattr(installer, "pip_install", fake_pip)
    monkeypatch.setattr(installer, "_nvidia_present", lambda: True)
    monkeypatch.setattr(installer.sys, "platform", "win32")
    monkeypatch.setattr(installer, "_has_module", lambda name: False)
    installed = ensure_backend_deps("hf", available=lambda: state["installed"], auto=True, log=lambda m: None)
    assert calls[0] == (["torch"], installer.TORCH_CUDA_INDEX)
    assert calls[1][0] == ["transformers", "peft", "accelerate", "bitsandbytes"]
    assert installed == ["transformers", "peft", "accelerate", "bitsandbytes"]


def test_choose_backend_auto_installs_when_enabled(monkeypatch):
    state = {"installed": False}
    calls = []

    def fake_ensure(backend, *, available, auto, log):
        calls.append(backend)
        state["installed"] = True
        return ["mlx-lm"]

    monkeypatch.setattr(installer, "ensure_backend_deps", fake_ensure)
    monkeypatch.setattr(MLXBackend, "available", lambda self: state["installed"])
    monkeypatch.setattr(HFBackend, "available", lambda self: False)
    monkeypatch.delenv("CIRCUITFLOW_FINETUNE_BACKEND", raising=False)
    backend = choose_backend("mlx", auto_install=True)
    assert backend.name == "mlx"
    assert calls == ["mlx"]


def test_choose_backend_disabled_gives_hint(monkeypatch):
    monkeypatch.delenv("CIRCUITFLOW_FINETUNE_BACKEND", raising=False)
    monkeypatch.setattr(MLXBackend, "available", lambda self: False)
    monkeypatch.setattr(HFBackend, "available", lambda self: False)
    with pytest.raises(BackendUnavailable, match="no trainer backend"):
        choose_backend()


def test_recommended_install_plan_has_train_and_serve():
    plan = recommended_install_plan()
    assert any(key.startswith("train") for key in plan)
    assert plan.get("serve (llama.cpp)") == ["llama-cpp-python[server]"]


def test_pip_install_prefers_uv_and_falls_back(monkeypatch):
    commands = []

    class Result:
        def __init__(self, code):
            self.returncode = code
            self.stdout = ""
            self.stderr = "boom" if code else ""

    def fake_run(cmd, **kwargs):
        commands.append(cmd)
        return Result(0 if cmd[0] == "uv" else 1)

    monkeypatch.setattr(installer.shutil, "which", lambda name: "/usr/bin/uv" if name == "uv" else None)
    monkeypatch.setattr(installer.subprocess, "run", fake_run)
    pip_install(["mlx-lm"], log=lambda m: None)
    assert commands[0][:5] == ["uv", "pip", "install", "--python", installer.sys.executable]
    assert commands[0][-1] == "mlx-lm"
    assert commands[0].count("install") == 1
    commands.clear()
    pip_install(["torch"], log=lambda m: None, index_url="https://example.invalid/cu")
    assert "--index-url" in commands[0] and "https://example.invalid/cu" in commands[0]


def test_pip_install_reports_failure(monkeypatch):
    class Result:
        returncode = 1
        stdout = "no network"
        stderr = "no network"

    monkeypatch.setattr(installer.shutil, "which", lambda name: None)
    monkeypatch.setattr(installer.subprocess, "run", lambda cmd, **k: Result())
    with pytest.raises(InstallError, match="could not install mlx-lm"):
        pip_install(["mlx-lm"], log=lambda m: None)


def test_cli_install_what_calls_installer(monkeypatch, capsys):
    from circuitflow_finetune.__main__ import main

    calls = []
    monkeypatch.setattr(installer, "pip_install", lambda packages, **kwargs: calls.append(list(packages)))
    assert main(["install", "--what", "vllm"]) == 0
    assert calls == [["vllm"]]
    assert "[install] done" in capsys.readouterr().out

    calls.clear()
    monkeypatch.setattr(installer, "ensure_llamacpp", lambda **kwargs: calls.append("llamacpp"))
    assert main(["install", "--what", "llamacpp"]) == 0
    assert calls == ["llamacpp"]
