"""Tests for Hugging Face downloads and the reference browser chat builder."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from circuitflow_finetune import build_chat_site, download_model, package_artifacts
from circuitflow_finetune.download import DownloadError, _pick_gguf


def fake_hf(tmp_path, *, files=None, gated=False):
    calls = {}
    module = types.ModuleType("huggingface_hub")

    class HfApi:
        def list_repo_files(self, repo_id, revision="main", token=None):
            calls["list"] = (repo_id, revision, token)
            if gated:
                raise RuntimeError("401 Client Error: repository is gated")
            return files or []

    def snapshot_download(repo_id, **kwargs):
        calls["snapshot"] = (repo_id, kwargs)
        target = Path(kwargs["local_dir"])
        target.mkdir(parents=True, exist_ok=True)
        (target / "config.json").write_text("{}")
        (target / "model.safetensors").write_bytes(b"weights")
        return str(target)

    def hf_hub_download(repo_id, filename=None, **kwargs):
        calls["file"] = (repo_id, filename, kwargs)
        target = Path(kwargs["local_dir"]) / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"GGUF" * 10)
        return str(target)

    module.HfApi = HfApi
    module.snapshot_download = snapshot_download
    module.hf_hub_download = hf_hub_download
    return module, calls


def test_download_model_snapshot(tmp_path, monkeypatch):
    fake, calls = fake_hf(tmp_path)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake)
    monkeypatch.setenv("HF_TOKEN", "hf_test_token")
    result = download_model("Qwen/Qwen3-4B", dest=tmp_path / "qwen")
    assert result["kind"] == "snapshot" and result["repo_id"] == "Qwen/Qwen3-4B"
    assert result["size_bytes"] > 0 and "config.json" in result["files"]
    repo_id, kwargs = calls["snapshot"]
    assert repo_id == "Qwen/Qwen3-4B" and kwargs["token"] == "hf_test_token"
    assert "*.bin" in kwargs["ignore_patterns"]


def test_download_model_gguf_single_and_split(tmp_path, monkeypatch):
    files = ["README.md", "Qwen3-4B-Q4_K_M.gguf",
             "qwen3-4b-f16-00001-of-00002.gguf", "qwen3-4b-f16-00002-of-00002.gguf"]
    fake, _ = fake_hf(tmp_path, files=files)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake)
    result = download_model("org/repo-GGUF", gguf_quant="q4_k_m", dest=tmp_path / "gguf")
    assert result["kind"] == "gguf" and result["file"] == "Qwen3-4B-Q4_K_M.gguf"
    assert Path(result["path"]).exists() and result["size_bytes"] == 40
    assert _pick_gguf(files, "f16") == "qwen3-4b-f16-00001-of-00002.gguf"
    with pytest.raises(DownloadError, match="no GGUF matching"):
        _pick_gguf(["model-Q8_0.gguf"], "q4_k_m")


def test_download_model_gated_hint(tmp_path, monkeypatch):
    fake, _ = fake_hf(tmp_path, gated=True)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake)
    with pytest.raises(DownloadError, match="accept the model licence"):
        download_model("meta-llama/Llama-3.1-8B-Instruct", gguf_quant="q4_k_m", dest=tmp_path / "x")


def test_download_model_rejects_bad_repo_id(tmp_path):
    with pytest.raises(ValueError, match="org/model"):
        download_model("just-a-name", dest=tmp_path)


def test_build_chat_site_writes_page_and_manifest(tmp_path):
    model_dir = tmp_path / "models" / "routing"
    model_dir.mkdir(parents=True)
    (model_dir / "model-q4_k_m.gguf").write_bytes(b"GGUF")
    (model_dir / "manifest.json").write_text(json.dumps({"name": "routing", "quant": "q4_k_m"}))
    page = build_chat_site(model_dir, title="Support routing", system_prompt="Answer with a routing code.")
    assert page == model_dir / "index.html" and page.exists()
    html = page.read_text()
    assert "Support routing" in html and "wllama" in html
    manifest = json.loads((model_dir / "manifest.json").read_text())
    assert manifest["gguf"] == "model-q4_k_m.gguf"
    assert manifest["chat"]["title"] == "Support routing"
    assert manifest["chat"]["system_prompt"] == "Answer with a routing code."


def test_build_chat_site_requires_gguf(tmp_path):
    with pytest.raises(ValueError, match="no GGUF"):
        build_chat_site(tmp_path)


def test_deploy_wasm_chat_builds_page(tmp_path):
    bundle = tmp_path / "bundle"
    (bundle / "outputs" / "variants" / "q4_k_m").mkdir(parents=True)
    gguf = bundle / "outputs" / "variants" / "q4_k_m" / "model-q4_k_m.gguf"
    gguf.write_bytes(b"GGUF")
    (bundle / "job.json").write_text(json.dumps({"base": "Qwen/Qwen3-4B"}))
    (bundle / "outputs" / "manifest.json").write_text(json.dumps({
        "name": "t", "variants": [{
            "id": "q4_k_m", "format": "gguf", "path": str(gguf), "size_bytes": 4,
            "scorecard": {"tuned": {"n": 10, "pass_rate": 1.0}},
        }],
    }))
    result = package_artifacts(bundle, "t", "wasm", out_dir=tmp_path / "site", chat=True, title="Tuned chat")
    model_dir = Path(result["model_dir"])
    assert (model_dir / "model-q4_k_m.gguf").exists()
    assert (model_dir / "index.html").exists()
    assert "Tuned chat" in (model_dir / "index.html").read_text()
    assert json.loads((model_dir / "manifest.json").read_text())["gguf"] == "model-q4_k_m.gguf"
