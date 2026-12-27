"""Tests for real deploy destinations: Hugging Face Hub and local server."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from circuitflow_finetune import FineTuneJob, fine_tune, push_to_hub


def fake_hf(calls):
    module = types.ModuleType("huggingface_hub")

    class HfApi:
        def create_repo(self, **kwargs):
            calls.append(("create_repo", kwargs))

        def upload_folder(self, **kwargs):
            calls.append(("upload_folder", kwargs))

        def upload_file(self, **kwargs):
            calls.append(("upload_file", kwargs))

    module.HfApi = HfApi
    return module


def make_bundle(tmp_path: Path, with_adapter=True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    csv_path = tmp_path / "cases.csv"
    csv_path.write_text("name,input,expected\nq1,hi,hello\nq2,bye,goodbye\n", encoding="utf-8")
    job = fine_tune("routing", csv_path, kind="evals", out=tmp_path / "bundle")
    job.build()
    (tmp_path / "bundle" / "outputs").mkdir(parents=True, exist_ok=True)
    if with_adapter:
        adapter = tmp_path / "bundle" / "outputs" / "adapter"
        adapter.mkdir(parents=True, exist_ok=True)
        (adapter / "adapter_config.json").write_text("{}")
        (adapter / "adapter_model.safetensors").write_bytes(b"w")
    (tmp_path / "bundle" / "outputs" / "eval.json").write_text(json.dumps({
        "scorecard": {"tuned": {"pass_rate": 1.0, "n": 2}, "base": {"pass_rate": 0.0}},
    }))
    return tmp_path / "bundle"


def test_push_to_hub_adapter_uploads_with_model_card(tmp_path, monkeypatch):
    calls = []
    fake = fake_hf(calls)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake)
    monkeypatch.setenv("HF_TOKEN", "hf_test")
    bundle = make_bundle(tmp_path)
    result = push_to_hub(bundle, "routing", repo="acme/routing", kind="adapter", private=True)
    assert result["repo_id"] == "acme/routing" and result["url"].endswith("acme/routing")
    names = [c[0] for c in calls]
    assert names == ["create_repo", "upload_folder", "upload_file"]
    create = calls[0][1]
    assert create["repo_id"] == "acme/routing" and create["private"] is True and create["exist_ok"] is True
    folder = calls[1][1]
    assert folder["repo_id"] == "acme/routing" and Path(folder["folder_path"]).name == "adapter"
    card_upload = calls[2][1]
    assert card_upload["path_in_repo"] == "README.md" and card_upload["path_or_fileobj"]


def test_push_to_hub_gguf_uploads_file(tmp_path, monkeypatch):
    calls = []
    fake = fake_hf(calls)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake)
    bundle = make_bundle(tmp_path)
    variant_dir = bundle / "outputs" / "variants" / "q4_k_m"
    variant_dir.mkdir(parents=True)
    gguf = variant_dir / "model-q4_k_m.gguf"
    gguf.write_bytes(b"GGUF")
    (bundle / "outputs" / "manifest.json").write_text(json.dumps({
        "variants": [{"id": "q4_k_m", "format": "gguf", "path": str(gguf), "size_bytes": 4}],
    }))
    result = push_to_hub(bundle, "routing", repo="acme/routing-gguf", kind="gguf", token="hf_t", private=False)
    assert result["kind"] == "gguf" and result["private"] is False
    assert [c[0] for c in calls] == ["create_repo", "upload_file", "upload_file"]
    assert calls[0][1]["private"] is False
    assert calls[1][1]["path_in_repo"] == "model-q4_k_m.gguf"


def test_push_to_hub_requires_token_and_adapter(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf([]))
    monkeypatch.delenv("HF_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="HF_TOKEN"):
        push_to_hub(make_bundle(tmp_path), "routing", repo="acme/r", token=None)
    with pytest.raises(FileNotFoundError, match="no adapter"):
        push_to_hub(make_bundle(tmp_path / "b", with_adapter=False), "routing", repo="acme/r", token="t")


def test_job_deploy_huggingface_local_and_unimplemented(tmp_path, monkeypatch):
    bundle = make_bundle(tmp_path)
    job = FineTuneJob.from_bundle(bundle)
    monkeypatch.setenv("HF_TOKEN", "hf_t")
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf([]))
    result = job.deploy("huggingface", repo="acme/routing", kind="adapter")
    assert result["repo_id"] == "acme/routing"

    class FakeServer:
        def __init__(self):
            self.base_url, self.served_model, self.stopped = "http://127.0.0.1:9/v1", "m", False
        def start(self):
            return self
        def stop(self):
            self.stopped = True

    server = FakeServer()
    monkeypatch.setattr(job, "serve", lambda **kw: server)
    returned = job.deploy("local", runtime="transformers")
    assert returned is server and server.base_url.endswith("/v1")
    with pytest.raises(NotImplementedError, match="not automated yet"):
        job.deploy("ssh://user@gpu-box")
    with pytest.raises(ValueError, match="unknown deploy destination"):
        job.deploy("carrier-pigeon")


def test_check_hf_connection_read_only(monkeypatch, tmp_path):
    from circuitflow_finetune import check_hf_connection
    from circuitflow_finetune import hub as hub_mod
    from http import HTTPStatus

    calls = []

    class Err(Exception):
        status_code = 404

    class FakeApi:
        def whoami(self, token=None):
            calls.append(("whoami", token))
            return {"name": "acme-bot", "orgs": [{"name": "acme"}],
                    "auth": {"accessToken": {"role": "write"}}}

        def repo_info(self, repo_id=None, token=None, repo_type=None):
            calls.append(("repo_info", repo_id))
            if repo_id == "acme/missing":
                raise Err("404 not found")
            return {"id": repo_id}

        def create_repo(self, **kw):
            raise AssertionError("check must not write")

        def upload_file(self, **kw):
            raise AssertionError("check must not write")

        def upload_folder(self, **kw):
            raise AssertionError("check must not write")

    module = types.ModuleType("huggingface_hub")
    module.HfApi = FakeApi
    monkeypatch.setitem(sys.modules, "huggingface_hub", module)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    missing = check_hf_connection()
    assert missing["authenticated"] is False and "HF_TOKEN" in missing["reason"]
    res = check_hf_connection(token="hf_x", repo="acme/existing")
    assert res["authenticated"] and res["user"] == "acme-bot" and res["orgs"] == ["acme"]
    assert res["write_access"] is True and res["repo_exists"] is True
    res2 = check_hf_connection(token="hf_x", repo="acme/missing")
    assert res2["repo_exists"] is False


def test_cli_hub_check_exit_codes(monkeypatch, capsys):
    from circuitflow_finetune.__main__ import main

    monkeypatch.delenv("HF_TOKEN", raising=False)
    assert main(["hub-check"]) == 1
    assert "HF_TOKEN" in capsys.readouterr().err

    class Api:
        def whoami(self, token=None):
            return {"name": "u", "auth": {"accessToken": {"role": "read"}}}

        def repo_info(self, **kw):
            return {}

    module = types.ModuleType("huggingface_hub")
    module.HfApi = Api
    monkeypatch.setitem(sys.modules, "huggingface_hub", module)
    assert main(["hub-check", "--token", "hf_x"]) == 1
    assert "no write access" in capsys.readouterr().err
