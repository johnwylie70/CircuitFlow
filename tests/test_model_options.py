"""Per-picker model options (CLI sub-model + effort from the config
panels): registry binding construction, hosted effort on the wire, the
plant's modelOptions resolution, and the board's probe endpoint."""

from __future__ import annotations

import json
import threading
import urllib.request

import pytest

import importlib

probe_mod = importlib.import_module("circuitflow.models.probe")
from circuitflow import factory
from circuitflow.board import MemoryBoard
from circuitflow.models.cli import CliModel
from circuitflow.models.openai_compat import OpenAICompatModel
from circuitflow.models.registry import binding_model
from support import Served, chat_reply


def _responder(text="ok"):
    def respond(*args):
        return 200, {}, chat_reply(text)
    return respond


def test_binding_model_cli_carries_sub_model_and_effort():
    model = binding_model({"provider": "cli", "cli": "claude-code",
                           "model": "claude-sonnet-5-5", "effort": "low"})
    assert isinstance(model, CliModel)
    assert model.name == "claude-code"
    assert model.model_id == "claude-sonnet-5-5"
    assert model.effort == "low"


def test_binding_model_opencode_effort_is_the_variant():
    model = binding_model({"provider": "cli", "cli": "opencode",
                           "model": "opencode-go/kimi-k3.1-pro", "effort": "deep"})
    assert isinstance(model, CliModel)
    assert model.model_id == "opencode-go/kimi-k3.1-pro"
    assert model.effort == "deep"


def test_hosted_effort_rides_the_wire_as_reasoning_effort(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    with Served(_responder()) as server:
        model = binding_model({"provider": "openai", "model": "gpt-x",
                               "base_url": server.url,
                               "effort": "high"})
        assert isinstance(model, OpenAICompatModel)
        assert model.effort == "high"
        model.complete([{"role": "user", "content": "hi"}])
        body = server.requests[-1]["body"]
        assert body["reasoning_effort"] == "high"

        plain = binding_model({"provider": "openai", "model": "gpt-x",
                               "base_url": server.url,
                               "effort": "off"})
        plain.complete([{"role": "user", "content": "hi"}])
        assert "reasoning_effort" not in server.requests[-1]["body"]


def _build(work):
    return {"exit": "complete"}


def _plant(tmp_path, config_json):
    cfg_dir = tmp_path / ".circuitflow"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(json.dumps(config_json))
    return factory(board=MemoryBoard([]), project=str(tmp_path),
                   queue={"status": "Ready", "label": "factory-ready"},
                   lanes=1, pipeline=[_build])


def test_factory_honors_panel_cli_model_options(tmp_path):
    plant = _plant(tmp_path, {
        "model": "claude-code",
        "modelOptions": {"main": {"cli": "claude-code", "model": "claude-sonnet-5-5", "effort": "low"}},
    })
    model = plant._resolved_model(plant._effective_model())
    assert isinstance(model, CliModel)
    assert model.model_id == "claude-sonnet-5-5"
    assert model.effort == "low"


def test_factory_honors_panel_utility_and_fallback_options(tmp_path):
    plant = _plant(tmp_path, {
        "model": "claude-code",
        "utilityModel": "opencode",
        "fallbackModel": "codex",
        "modelOptions": {
            "utility": {"cli": "opencode", "model": "opencode-go/kimi-k3.1-pro", "effort": "deep"},
            "fallback": {"cli": "codex", "model": "gpt-5-codex", "effort": "high"},
        },
    })
    utility = plant._resolved_model(plant._picker_model("utility"))
    assert isinstance(utility, CliModel) and utility.name == "opencode"
    assert utility.model_id == "opencode-go/kimi-k3.1-pro" and utility.effort == "deep"
    fallback = plant._resolved_model(plant._picker_model("fallback"))
    assert isinstance(fallback, CliModel) and fallback.name == "codex"
    assert fallback.effort == "high"


def test_factory_honors_panel_hosted_effort(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    plant = _plant(tmp_path, {
        "model": "gpt-5",
        "modelOptions": {"main": {"effort": "high"}},
    })
    model = plant._resolved_model(plant._effective_model())
    assert isinstance(model, OpenAICompatModel)
    assert model.effort == "high"


def test_factory_without_model_options_keeps_the_plain_name(tmp_path):
    plant = _plant(tmp_path, {"model": "claude-code"})
    assert plant._picker_model("main") == "claude-code"


def test_board_cli_models_endpoint_and_panel_controls(tmp_path, monkeypatch):
    monkeypatch.setattr(probe_mod, "probe", lambda cli, **kw: {
        "cli": cli, "models": [{"id": "acme/big", "efforts": ["deep"]}],
        "efforts": ["deep"], "notes": ""})
    plant = factory(board=MemoryBoard([]), project=str(tmp_path),
                    queue={"status": "Ready", "label": "factory-ready"},
                    lanes=1, pipeline=[_build], gate=None)
    stop = threading.Event()
    thread = threading.Thread(
        target=lambda: plant.serve(poll_interval=0.05, stop_event=stop, port=0, board_ui=True),
        daemon=True)
    thread.start()
    try:
        deadline = threading.Event()
        while plant.board_url is None and not deadline.wait(0.02):
            pass
        assert plant.board_url is not None
        base = plant.board_url if plant.board_url.endswith("/") else plant.board_url + "/"
        with urllib.request.urlopen(base + "api/cli-models?cli=opencode", timeout=5) as resp:
            info = json.loads(resp.read().decode())
        assert info["models"] == [{"id": "acme/big", "efforts": ["deep"]}]
        assert info["efforts"] == ["deep"]
        with urllib.request.urlopen(base, timeout=5) as resp:
            page = resp.read().decode()
        # the per-picker CLI controls ride the config panel
        assert "name='cli-main'" in page
        assert "Search CLI models" in page
        assert "cliModel-utility" in page
        assert "resize:vertical" in page  # the model list is resizable
    finally:
        stop.set()
