"""Sandbox backends: local (default), docker argv, spec resolution, wiring."""

from __future__ import annotations

import subprocess
import types

import pytest

from circuitflow.harness.tools import Workspace, build_tools, run_shell
from circuitflow.models.base import CircuitFlowError
from circuitflow.sandbox import DockerSandbox, LocalSandbox, resolve_sandbox


def test_local_sandbox_runs_in_cwd(tmp_path):
    (tmp_path / "marker.txt").write_text("here", encoding="utf-8")
    result = LocalSandbox().run("cat marker.txt", tmp_path, 10)
    assert result["exitCode"] == 0
    assert result["stdout"] == "here"


def test_run_shell_defaults_to_local(tmp_path):
    out = run_shell(Workspace(tmp_path), "echo hello")
    assert out["stdout"].strip() == "hello"


def test_docker_argv_shape(tmp_path):
    sandbox = DockerSandbox(memory="512m", cpus=2)
    argv = sandbox.argv("make test", tmp_path)
    assert argv[:3] == ["docker", "run", "--rm"]
    assert "--network=none" in argv
    assert "--memory" in argv and "512m" in argv
    assert "--cpus" in argv and "2" in argv
    assert any(str(tmp_path) in a and ":/workspace" in a for a in argv)
    assert argv[-4:] == ["python:3.12-slim", "sh", "-lc", "make test"]


def test_docker_missing_binary_is_a_tool_error_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setattr("circuitflow.sandbox.shutil.which", lambda name: None)
    out = run_shell(Workspace(tmp_path), "echo hi", sandbox="docker")
    assert out["exitCode"] is None
    assert "Docker on PATH" in out["stderr"]


def test_docker_run_uses_subprocess(monkeypatch, tmp_path):
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        return types.SimpleNamespace(returncode=0, stdout="in container\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr("circuitflow.sandbox.shutil.which", lambda name: "/usr/bin/docker")
    out = DockerSandbox().run("pwd", tmp_path, 5)
    assert out["stdout"] == "in container\n"
    assert seen["argv"][0] == "docker"


def test_resolve_sandbox_specs():
    assert isinstance(resolve_sandbox(None), LocalSandbox)
    assert isinstance(resolve_sandbox("local"), LocalSandbox)
    assert isinstance(resolve_sandbox("docker"), DockerSandbox)
    custom = resolve_sandbox({"image": "alpine:3", "network": True, "memory": "1g"})
    assert custom.image == "alpine:3" and custom.network is True
    nested = resolve_sandbox({"docker": {"image": "alpine:3"}})
    assert nested.image == "alpine:3"

    class Mine:
        def run(self, command, cwd, timeout=0):
            return {}

    mine = Mine()
    assert resolve_sandbox(mine) is mine

    with pytest.raises(CircuitFlowError, match="unknown sandbox option"):
        resolve_sandbox({"bogus": 1})
    with pytest.raises(CircuitFlowError, match="sandbox must be"):
        resolve_sandbox(42)


def test_build_tools_routes_shell_through_sandbox(tmp_path):
    calls = []

    class Recording:
        def run(self, command, cwd, timeout=120.0):
            calls.append((command, cwd))
            return {"exitCode": 7, "timedOut": False, "stdout": "boxed", "stderr": ""}

    tools = build_tools(Workspace(tmp_path), ["shell"], sandbox=Recording())
    out = tools["shell"]("echo hi", 5)
    assert out["stdout"] == "boxed"
    assert calls == [("echo hi", tmp_path)]


def test_harness_sandbox_kwarg_is_accepted():
    from circuitflow import harness

    @harness(brief="do things", sandbox="docker", tools=["shell"])
    def worker(payload):
        """unused body"""
        return payload

    assert worker is not None  # decoration-time: spec resolves lazily at run
