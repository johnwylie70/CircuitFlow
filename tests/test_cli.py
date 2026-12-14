"""CLI models: discovery by platform, the process cache, and the invocation."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from circuitflow.models import clear_cache, find_executable, user_bin_dirs
from circuitflow.models.base import ModelReplyError, ProviderDown
from circuitflow.models.cli import CliModel, _parse_opencode
from circuitflow.models.discovery import require_executable
from circuitflow.models.probe import model_ids_from_bytes, parse_claude_help, parse_opencode_models, probe


def test_macos_dirs_include_homebrew_and_the_user_bin():
    dirs = user_bin_dirs("darwin", home="/Users/tester")
    assert "/opt/homebrew/bin" in dirs
    assert "/Users/tester/.local/bin" in dirs
    assert "/Users/tester/.opencode/bin" in dirs


def test_linux_dirs_include_snap():
    assert "/snap/bin" in user_bin_dirs("linux", home="/home/tester")


def test_windows_dirs_include_npm_and_the_native_installer_root(monkeypatch):
    monkeypatch.setenv("APPDATA", r"C:\Users\tester\AppData\Roaming")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\tester\AppData\Local")
    dirs = [d.replace("/", "\\") for d in user_bin_dirs("win32", home=r"C:\Users\tester")]
    assert any(d.endswith(r"AppData\Roaming\npm") for d in dirs)
    assert any(d.endswith(r"AppData\Local\Programs") for d in dirs)


def test_an_extra_directory_is_searched_and_then_remembered(tmp_path, monkeypatch):
    clear_cache()
    directory = tmp_path / "bin"
    directory.mkdir()
    tool = directory / "hello-tool"
    tool.write_text("#!/bin/sh\necho hi\n")
    tool.chmod(0o755)
    monkeypatch.setenv("CIRCUITFLOW_BIN_DIRS", str(directory))

    assert find_executable("hello-tool") == str(tool)
    tool.unlink()
    # The answer is cached for the process: a tool does not move between calls.
    assert find_executable("hello-tool") == str(tool)
    clear_cache()
    assert find_executable("hello-tool") is None


def test_an_override_variable_wins(tmp_path, monkeypatch):
    clear_cache()
    tool = tmp_path / "custom-claude"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setenv("CIRCUITFLOW_CUSTOM_CLAUDE_PATH", str(tool))
    assert find_executable("custom-claude") == str(tool)


def test_a_missing_tool_says_where_it_looked():
    clear_cache()
    with pytest.raises(FileNotFoundError, match="not installed"):
        require_executable("definitely-not-a-real-tool-xyz")


def test_opencode_json_lines_become_text_and_usage():
    stdout = "\n".join(
        [
            '{"type":"step_start","part":{}}',
            '{"type":"text","part":{"type":"text","text":"Hello!"}}',
            '{"type":"step_finish","part":{"reason":"stop","tokens":{"input":3,"output":8}}}',
        ]
    )
    reply = _parse_opencode(stdout)
    assert reply.text == "Hello!"
    assert reply.usage.prompt_tokens == 3
    assert reply.finish_reason == "stop"


def test_opencode_without_text_is_an_error():
    with pytest.raises(ModelReplyError, match="no text"):
        _parse_opencode('{"type":"step_start","part":{}}')


def test_a_prompt_template_becomes_an_argument():
    model = CliModel("custom", command=[sys.executable, "-c", "print(1)", "{prompt}"])
    argv, stdin = model._argv("say hello")
    assert argv[-1] == "say hello"
    assert stdin is None


def test_without_a_template_the_prompt_goes_on_stdin():
    model = CliModel("custom", command=[sys.executable, "-c", "print(1)"])
    argv, stdin = model._argv("say hello")
    assert stdin == "say hello"
    assert argv == [sys.executable, "-c", "print(1)"]


def test_a_model_can_be_run_end_to_end_with_stdin():
    model = CliModel(
        "echoer",
        command=[sys.executable, "-c", "import sys; print('HELLO', sys.stdin.read().strip())"],
    )
    reply = model.complete([{"role": "user", "content": "from the test"}])
    assert reply.text.startswith("HELLO USER:")
    assert "from the test" in reply.text


def test_an_absent_binary_names_itself():
    clear_cache()
    model = CliModel("ghost-cli", command=["ghost-cli-xyz", "run"])
    with pytest.raises(ProviderDown, match="ghost-cli-xyz"):
        model.complete([{"role": "user", "content": "hi"}])


def test_a_non_zero_exit_carries_the_message():
    model = CliModel(
        "failing",
        command=[sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"],
    )
    with pytest.raises(ProviderDown, match="exited with 3.*boom"):
        model.complete([{"role": "user", "content": "hi"}])


# -- model + effort selection, and the probe that lists the exact names -------


def test_cli_model_and_effort_flags_are_spelled_per_cli():
    claude = CliModel("claude-code", model_id="sonnet", effort="high")
    argv, _ = claude._argv("p")
    assert argv[-4:] == ["--model", "sonnet", "--effort", "high"]

    opencode = CliModel("opencode", model_id="openai/gpt-5-codex", effort="deep")
    argv, _ = opencode._argv("p")
    assert argv[-2:] == ["--model", "openai/gpt-5-codex#deep"]

    codex = CliModel("codex", model_id="gpt-5.4-codex", effort="xhigh")
    argv, _ = codex._argv("p")
    assert argv[-4:] == ["-m", "gpt-5.4-codex", "-c", 'model_reasoning_effort="xhigh"']

    gemini = CliModel("gemini", model_id="gemini-2.5-pro")
    argv, _ = gemini._argv("p")
    assert argv[-2:] == ["-m", "gemini-2.5-pro"]


def test_cli_effort_is_validated_against_the_clis_own_names():
    with pytest.raises(ValueError, match="effort.*not a claude-code effort"):
        CliModel("claude-code", effort="turbo")
    with pytest.raises(ValueError, match="no effort setting"):
        CliModel("gemini", effort="high")
    with pytest.raises(ValueError, match="set model_id too"):
        CliModel("opencode", effort="deep")


def test_probe_parsers_read_the_clis_own_words():
    claude_help = (
        "  --effort <level>                      Effort level for the current session\n"
        "                                        (low, medium, high, xhigh, max)\n"
        "  --model <model>                       Model for the current session. Provide\n"
        "                                        an alias for the latest model (e.g.\n"
        "                                        'fable', 'opus', or 'sonnet') or a\n"
        "                                        model's full name.\n"
    )
    info = parse_claude_help(claude_help)
    assert info["efforts"] == ["low", "medium", "high", "xhigh", "max"]
    assert [m["id"] for m in info["models"]] == ["fable", "opus", "sonnet"]

    info = parse_opencode_models("openai/gpt-5-codex\na/provider/model#deep\nUSAGE\n")
    assert info["models"] == [
        {"id": "openai/gpt-5-codex", "efforts": []},
        {"id": "a/provider/model", "efforts": ["deep"]},
    ]
    assert info["efforts"] == ["deep"]


def test_bare_cli_name_resolves_as_a_cli_model():
    from circuitflow.models import make

    model = make("claude-code")
    assert isinstance(model, CliModel) and model.name == "claude-code"
    # bare "claude-code" is configured: Opus 5.5, high thinking effort
    assert model.model_id == "claude-opus-5-5" and model.effort == "high"
    argv, _ = model._argv("p")
    assert argv[-4:] == ["--model", "claude-opus-5-5", "--effort", "high"]
    bound = make("builder", {"models": {"builder": {
        "provider": "cli", "cli": "claude-code", "model": "sonnet", "effort": "high"}}})
    assert bound.model_id == "sonnet" and bound.effort == "high"


def test_antigravity_argv_places_model_flags_before_the_prompt():
    model = CliModel("antigravity", model_id="gemini-4-hydrogen-high", effort="high")
    argv, stdin = model._argv("say hello")
    assert argv == ["agy", "--dangerously-skip-permissions",
                    "--model", "gemini-4-hydrogen-high", "--effort", "high",
                    "-p", "say hello"]
    assert stdin is None
    # unset placeholders take their flags with them — never a dangling --model
    bare = CliModel("antigravity")
    argv, _ = bare._argv("say hello")
    assert argv == ["agy", "--dangerously-skip-permissions", "-p", "say hello"]


def test_qwen_is_model_only_and_yolo():
    model = CliModel("qwen", model_id="qwen-max")
    argv, stdin = model._argv("say hello")
    assert argv == ["qwen", "--yolo", "-p", "say hello", "-m", "qwen-max"]
    assert stdin is None
    with pytest.raises(ValueError, match="no effort setting"):
        CliModel("qwen", model_id="qwen-max", effort="high")


def test_dsh_overlay_and_ndjson_reply():
    from circuitflow.models.cli import _dsh_overlay, _parse_dsh
    patches = _dsh_overlay("openrouter/deepseek-chat", "high")
    row = patches[-1]
    assert row == {"id": "agent-default-model",
                   "config": {"provider": "openrouter", "model": "deepseek-chat",
                              "reasoningEffort": "high"}}
    bare = _dsh_overlay("deepseek-chat", None)[-1]
    assert bare["config"] == {"provider": "deepseek-official", "model": "deepseek-chat"}
    # an effort alone never writes a model row (it would move the user's route)
    assert all(p.get("id") != "agent-default-model" for p in _dsh_overlay(None, "high"))
    stdout = "\n".join([
        '{"type":"session","sessionId":"session-1"}',
        '{"type":"text","text":"working"}',
        '{"type":"final","text":"done"}',
    ])
    assert _parse_dsh(stdout).text == "done"
    with pytest.raises(Exception, match="boom"):
        _parse_dsh('{"type":"error","message":"boom"}')
    # dsh effort scale is its own: off|low|high|max
    with pytest.raises(ValueError, match="not a dsh effort"):
        CliModel("dsh", effort="medium")
    assert CliModel("dsh", model_id="deepseek-chat", effort="high")._argv("p") == \
        (["dsh", "headless", "--json", "-"], "p")


def test_agy_models_parse_skips_the_banner():
    from circuitflow.models.probe import parse_agy_models
    text = "Fetching available models...\ngemini-x\tGemini X (High)\ngemini-y\tGemini Y\n"
    assert parse_agy_models(text) == [
        {"id": "gemini-x", "efforts": []}, {"id": "gemini-y", "efforts": []}]


def test_discovery_includes_the_circuitry_managed_bin_dir():
    dirs = user_bin_dirs("darwin", home="/Users/tester")
    assert "/Users/tester/.circuitry/npm-global/bin" in dirs


def test_model_ids_extracted_from_binary_bytes_are_numbered_and_sorted():
    blob = b"noise claude-sonnet-4-5 claude-sonnet-5-5 claude-sonnet-5-5-v1 claude-opus-4-8 x claude-sonnet-4-5-20250929-"
    assert model_ids_from_bytes(blob) == ["claude-sonnet-5-5", "claude-sonnet-4-5-20250929", "claude-sonnet-4-5", "claude-opus-4-8"]


def test_probe_reports_a_missing_cli_honestly():
    info = probe("ghost-cli-xyz-probe")
    assert info["executable"] is None
    assert "not installed" in info["notes"]



def test_bundle_fastapi_writes_runnable_entrypoint(tmp_path, capsys):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from circuitflow.__main__ import main

    flow_file = tmp_path / "triage.py"
    flow_file.write_text(
        "from circuitflow import flow\n\n\n"
        "@flow\ndef triage(input):\n"
        "    return {'echo': input}\n",
        encoding="utf-8",
    )
    out = tmp_path / "deploy"
    assert main(["bundle", str(flow_file), "--out", str(out)]) == 0
    assert (out / "app.py").exists()
    assert (out / "triage.py").exists()
    assert "circuitflow[serve]" in (out / "requirements.txt").read_text()

    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("bundle_app", out / "app.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["bundle_app"] = module
    sys.path.insert(0, str(out))
    try:
        spec.loader.exec_module(module)
        from fastapi.testclient import TestClient

        client = TestClient(module.app, raise_server_exceptions=False)
        resp = client.post("/webhook", json={"x": 1})
        assert resp.status_code == 200
        assert resp.json() == {"echo": {"x": 1}}
    finally:
        sys.path.remove(str(out))


def test_bundle_lambda_handler_runs(tmp_path):
    from circuitflow.__main__ import main

    flow_file = tmp_path / "triage.py"
    flow_file.write_text(
        "from circuitflow import flow\n\n\n"
        "@flow\ndef triage(input):\n"
        "    return {'echo': input}\n",
        encoding="utf-8",
    )
    out = tmp_path / "deploy"
    assert main(["bundle", str(flow_file), "--target", "lambda",
                 "--out", str(out)]) == 0
    assert (out / "requirements.txt").read_text() == "circuitflow\n"

    import importlib.util
    import json as _json
    import sys

    spec = importlib.util.spec_from_file_location("bundle_handler", out / "handler.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["bundle_handler"] = module
    sys.path.insert(0, str(out))
    try:
        spec.loader.exec_module(module)
        result = module.handler({"path": "/webhook", "headers": {},
                                 "body": _json.dumps({"x": 2})})
        assert result["statusCode"] == 200
        assert _json.loads(result["body"]) == {"echo": {"x": 2}}
    finally:
        sys.path.remove(str(out))


def test_bundle_refuses_non_empty_dir_without_force(tmp_path, capsys):
    from circuitflow.__main__ import main

    flow_file = tmp_path / "triage.py"
    flow_file.write_text("from circuitflow import flow\n\n\n@flow\ndef triage(input):\n    return input\n",
                         encoding="utf-8")
    out = tmp_path / "deploy"
    out.mkdir()
    (out / "keep.txt").write_text("mine", encoding="utf-8")
    assert main(["bundle", str(flow_file), "--out", str(out)]) == 1
    assert "already exists" in capsys.readouterr().out
    assert (out / "keep.txt").read_text() == "mine"
